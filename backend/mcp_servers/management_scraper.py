"""
Team pages on a company website: management, board, advisors.

Finds the page(s) a junior miner lists its people on ("Management", "Board of
Directors", "Leadership", "Our Team", usually under an About or Corporate
menu) and renders each as compact text for core/management_extraction.py to
read with Claude. Nothing here decides who is a person; that is the model's
job, checked against this text afterwards.

An admin override (ManagementScrapeState.team_url_override) replaces
discovery: that page is read whatever its role-word count, with the team
pages it links to, and discovery runs only if it does not load. Otherwise:
homepage links whose text or path names a team page, then About / Corporate
pages (the team links on them are followed too), then conventional paths, and
the homepage itself last (one-page sites list the team there). A discovered
page counts as a team page when its text carries enough role titles (CEO,
Director, VP ...) to be one.

The onboarding scraper's heuristic (company_scraper._scrape_team_page, CSS
selectors plus h3/h4 pairs) is left alone: its names still feed the project
guard in claude_validator, but none of its rows is ever displayed.
"""

import asyncio
import hashlib
import logging
import re
from dataclasses import dataclass, field
from typing import List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup, NavigableString

from .financial_hunter import _dominant_link_host, _ir_parent
from .report_hunter import _fetch, is_safe_candidate_url

logger = logging.getLogger(__name__)

# crawl4ai's own default is 60s per page; most speculative paths 404 fast,
# and a team page that takes longer than this is not worth the slot.
_PAGE_TIMEOUT_MS = 25000
_MAX_PAGES_PER_COMPANY = 8
# Management, board, advisors and a technical team is the most any site splits
# its people across.
_MAX_TEAM_PAGES = 4
_PER_PAGE_DELAY_S = 1.0

# What reaches Claude. A team page with full bios renders to 10-25k
# characters; a page past this is a site-wide mega-menu or a staff directory.
MAX_PAGE_CHARS = 40_000
MAX_TOTAL_CHARS = 120_000

# Link text or path naming a team page ...
_TEAM_LINK = re.compile(
    r'(?<![a-z])(?:management|leadership|board|directors|team|executives?|officers|people)(?![a-z])',
    re.IGNORECASE,
)
# ... or a page that often holds one.
_ABOUT_LINK = re.compile(
    r'(?<![a-z])(?:about|corporate|company|who[\s_-]+we[\s_-]+are|governance|overview)(?![a-z])',
    re.IGNORECASE,
)
# 'Management' also names the MD&A, the information circular, and a dozen
# ESG pages; 'board' names meetings and mandates.
_NOT_TEAM = re.compile(
    r"discussion|md&a|(?<![a-z])mda(?![a-z])|circular|risk[\s_-]+management|"
    r"(?:water|waste|tailings|environmental|asset|land|property|data)[\s_-]+management|"
    r"management[\s_-]+systems?|analysis|mandate|charter|polic(?:y|ies)|code[\s_-]+of|"
    r"meeting|minutes|careers?|jobs|contact|news|press",
    re.IGNORECASE,
)
# A link to a file, not a page: 'Management Information Form.pdf',
# 'Corporate_Presentation.pdf'.
_FILE_PATH = re.compile(
    r'\.(?:pdf|docx?|xlsx?|pptx?|zip|jpe?g|png|gif|webp|mp4|mp3)$', re.IGNORECASE)

_CONVENTIONAL_PATHS = [
    '/management', '/team', '/leadership', '/board-of-directors', '/our-team',
    '/about/management', '/about-us/management', '/about/team', '/about-us/team',
    '/about/leadership', '/about/board-of-directors', '/about-us/board-of-directors',
    '/corporate/management', '/corporate/board-of-directors', '/corporate/team',
    '/company/management', '/company/team', '/management-team', '/management-and-board',
    '/directors', '/people',
]

# Role titles. A team page carries several; a news or project page rarely
# carries more than the one 'President and CEO' in a quote.
_ROLE = re.compile(
    r'(?<![a-z])(?:ceo|cfo|coo|c\.e\.o|c\.f\.o|president|director|chair(?:man|woman|person)?|'
    r'chief|vice[\s-]+president|vp|secretary|geologist|officer|founder|treasurer|'
    r'general[\s-]+manager)(?![a-z])',
    re.IGNORECASE,
)
TEAM_PAGE_MIN_ROLES = 4

# Images that are never a headshot.
_NOT_PHOTO = re.compile(
    r'logo|icon|favicon|sprite|arrow|social|placeholder|banner|flag|spinner|loader|'
    r'linkedin|twitter|facebook|youtube|instagram|chevron|close|menu|search|map',
    re.IGNORECASE,
)
_BG_URL = re.compile(r'background(?:-image)?\s*:[^;]*url\(\s*[\'"]?([^\'")]+)[\'"]?\s*\)', re.IGNORECASE)
_LINKEDIN = re.compile(r'^https?://([a-z]{2,3}\.)?linkedin\.com/(?:in|pub)/', re.IGNORECASE)


@dataclass
class RenderedPage:
    url: str
    text: str
    images: Set[str] = field(default_factory=set)
    linkedin: Set[str] = field(default_factory=set)
    role_hits: int = 0

    @property
    def is_team_page(self) -> bool:
        return self.role_hits >= TEAM_PAGE_MIN_ROLES


@dataclass
class TeamPages:
    pages: List[RenderedPage] = field(default_factory=list)
    pages_fetched: int = 0
    reached_site: bool = False
    tried: List[str] = field(default_factory=list)

    @property
    def total_chars(self) -> int:
        return sum(len(p.text) for p in self.pages)


def page_key(url: str) -> str:
    """Dedupe key: scheme, host, path and query; no fragment, no trailing
    slash. The query stays: '/?page_id=12' and '/?page_id=14' are two pages on
    a WordPress site without permalinks."""
    try:
        p = urlparse(url)
        host = (p.hostname or '').lower().removeprefix('www.')
        return urlunparse((p.scheme.lower(), host, p.path.rstrip('/'), '', p.query, ''))
    except Exception:
        return (url or '').rstrip('/').lower()


def content_hash(pages: List[RenderedPage]) -> str:
    h = hashlib.sha256()
    for p in pages:
        h.update(page_key(p.url).encode('utf-8'))
        h.update(b'\0')
        h.update(p.text.encode('utf-8'))
        h.update(b'\0')
    return h.hexdigest()


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------

def _img_src(img, base_url: str) -> str:
    """The real image URL behind lazy-loading attributes, or ''."""
    candidates = [img.get('data-src'), img.get('data-lazy-src'), img.get('data-original')]
    for attr in ('data-srcset', 'srcset', 'data-lazy-srcset'):
        srcset = img.get(attr)
        if srcset:
            candidates.append(srcset.split(',')[0].strip().split(' ')[0])
    candidates.append(img.get('src'))
    for raw in candidates:
        raw = (raw or '').strip()
        if not raw or raw.startswith('data:'):
            continue
        try:
            full = urljoin(base_url, raw)
        except Exception:
            continue
        if not full.startswith(('http://', 'https://')):
            continue
        path = urlparse(full).path.lower()
        if path.endswith(('.svg', '.gif')) or _NOT_PHOTO.search(path.rsplit('/', 1)[-1]):
            continue
        return full[:1000]
    return ''


def _too_small(img) -> bool:
    for attr in ('width', 'height'):
        try:
            if int(str(img.get(attr) or '').replace('px', '')) < 60:
                return True
        except ValueError:
            continue
    return False


def render_page(html: str, url: str) -> RenderedPage:
    """
    The page as plain lines: headings marked '## ', each image as
    '[image <url> alt="..."]' where it sat, each LinkedIn profile link as
    '[linkedin <url>]'. Navigation, footers, scripts and forms are dropped.
    """
    page = RenderedPage(url=url, text='')
    try:
        soup = BeautifulSoup(html or '', 'html.parser')
    except Exception:
        return page

    for tag in soup(['script', 'style', 'noscript', 'svg', 'iframe', 'form', 'nav', 'footer',
                     'template', 'select', 'button', 'input', 'head']):
        tag.decompose()
    for tag in soup.select('[role="navigation"]'):
        tag.decompose()

    # Headshots set as a CSS background (Elementor and Divi team widgets).
    for el in soup.find_all(style=_BG_URL):
        m = _BG_URL.search(el.get('style') or '')
        if not m:
            continue
        try:
            full = urljoin(url, m.group(1).strip())
        except Exception:
            continue
        name = urlparse(full).path.rsplit('/', 1)[-1]
        if full.startswith(('http://', 'https://')) and not _NOT_PHOTO.search(name):
            page.images.add(full[:1000])
            el.insert(0, NavigableString(f'\n[image {full[:1000]}]\n'))

    for img in soup.find_all('img'):
        src = '' if _too_small(img) else _img_src(img, url)
        if not src:
            img.decompose()
            continue
        page.images.add(src)
        alt = re.sub(r'\s+', ' ', (img.get('alt') or '')).strip()[:80]
        marker = f'[image {src}' + (f' alt="{alt}"' if alt else '') + ']'
        img.replace_with(NavigableString(f'\n{marker}\n'))

    for a in soup.find_all('a', href=True):
        try:
            href = urljoin(url, (a.get('href') or '').strip())
        except Exception:
            continue
        if _LINKEDIN.match(href):
            href = href.split('?')[0][:500]
            page.linkedin.add(href)
            a.insert_after(NavigableString(f' [linkedin {href}] '))

    for h in soup.find_all(['h1', 'h2', 'h3', 'h4', 'h5', 'h6']):
        text = h.get_text(' ', strip=True)
        h.replace_with(NavigableString(f'\n## {text}\n' if text else '\n'))

    lines, last = [], None
    for raw in soup.get_text('\n').split('\n'):
        line = re.sub(r'\s+', ' ', raw).strip()
        if not line or line == last:
            continue
        lines.append(line)
        last = line
    text = '\n'.join(lines)
    if len(text) > MAX_PAGE_CHARS:
        text = text[:MAX_PAGE_CHARS] + '\n[... page truncated]'
    page.text = text
    page.role_hits = len(_ROLE.findall(text))
    return page


# --------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------

def _site_hosts(soup, base_url: str) -> Set[str]:
    host = (urlparse(base_url).hostname or '').lower().removeprefix('www.')
    return {h for h in (host, _dominant_link_host(soup, base_url) if soup is not None else '') if h}


def _own_site(url: str, site_hosts: Set[str]) -> bool:
    link_host = (urlparse(url).hostname or '').lower().removeprefix('www.')
    if not link_host:
        return False
    for host in site_hosts:
        if link_host == host or link_host.endswith('.' + host) or _ir_parent(link_host) == host:
            return True
    return False


def discover_team_links(html: str, base_url: str,
                        site_hosts: Optional[Set[str]] = None) -> Tuple[List[str], List[str]]:
    """(team, about) on-site links, in page order. Team links name a team
    page; about links name a page that often holds one."""
    try:
        soup = BeautifulSoup(html or '', 'html.parser')
    except Exception:
        return [], []
    hosts = site_hosts or _site_hosts(soup, base_url)
    team, about, seen = [], [], set()
    for link in soup.find_all('a', href=True):
        href = (link.get('href') or '').strip()
        if not href or href.startswith(('mailto:', 'tel:', 'javascript:', '#')):
            continue
        text = link.get_text(' ', strip=True) or ''
        try:
            full = urljoin(base_url, href).split('#')[0]
        except Exception:
            continue
        if not full.startswith(('http://', 'https://')) or not _own_site(full, hosts):
            continue
        path = urlparse(full).path
        if _FILE_PATH.search(path):
            continue
        blob = f'{path} {text}'
        if _NOT_TEAM.search(blob):
            continue
        key = page_key(full)
        if key in seen or key == page_key(base_url):
            continue
        if _TEAM_LINK.search(blob.replace('-', ' ').replace('_', ' ')):
            seen.add(key)
            team.append(full)
        elif _ABOUT_LINK.search(blob.replace('-', ' ').replace('_', ' ')):
            seen.add(key)
            about.append(full)
    return team, about


async def gather_team_pages(website: str, override: str = '') -> TeamPages:
    """
    Fetch a company's team page(s). Returns the pages that read as team pages
    (at most _MAX_TEAM_PAGES), within _MAX_PAGES_PER_COMPANY page loads.
    """
    from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig

    result = TeamPages()
    if not website:
        return result
    if not website.startswith(('http://', 'https://')):
        website = 'https://' + website

    browser_config = BrowserConfig(headless=True, verbose=False)
    crawler_config = CrawlerRunConfig(cache_mode="bypass", page_timeout=_PAGE_TIMEOUT_MS)
    seen: Set[str] = set()
    texts: Set[str] = set()
    site_hosts: Set[str] = set()

    async def visit(crawler, url: str, accept: bool = False) -> Optional[Tuple[str, RenderedPage]]:
        """Fetch and render one page; keep it when it reads as a team page,
        or whenever `accept` (the admin's override) and it has any text."""
        key = page_key(url)
        if key in seen or result.pages_fetched >= _MAX_PAGES_PER_COMPANY:
            return None
        seen.add(key)
        if not is_safe_candidate_url(url):
            return None
        if result.pages_fetched:
            await asyncio.sleep(_PER_PAGE_DELAY_S)
        result.pages_fetched += 1
        result.tried.append(url)
        html = await _fetch(crawler, url, crawler_config)
        if not html:
            return None
        result.reached_site = True
        page = render_page(html, url)
        keep = page.is_team_page or (accept and bool(page.text))
        # Tabbed team widgets serve one page under several URLs.
        if keep and page.text not in texts and len(result.pages) < _MAX_TEAM_PAGES:
            texts.add(page.text)
            result.pages.append(page)
        return html, page

    def full() -> bool:
        return (len(result.pages) >= _MAX_TEAM_PAGES
                or result.pages_fetched >= _MAX_PAGES_PER_COMPANY)

    async def drain(crawler, urls: List[str]):
        # Team pages link to their siblings (Management <-> Board) in a
        # sub-menu the homepage does not always carry.
        pending = list(urls)
        while pending and not full():
            found = await visit(crawler, pending.pop(0))
            if found and found[1].is_team_page:
                more, _ = discover_team_links(found[0], found[1].url, site_hosts)
                pending.extend(u for u in more if page_key(u) not in seen)

    async with AsyncWebCrawler(config=browser_config) as crawler:
        if override:
            # The admin's page is read whatever its role-word count (a small
            # team: "President & CEO", "CFO", "Corporate Secretary"), with the
            # team pages it links to, and nothing is discovered. Discovery
            # runs only when the page does not load.
            found = await visit(crawler, override, accept=True)
            if found and result.pages:
                site_hosts = _site_hosts(None, website) | _site_hosts(None, override)
                more, _ = discover_team_links(found[0], override, site_hosts)
                await drain(crawler, [u for u in more if page_key(u) not in seen])
                return _within_budget(result)

        home = await visit(crawler, website)
        # The homepage is kept aside, not counted: it is only a team page
        # when nothing better turns up.
        home_page = None
        if home:
            home_html, home_page = home
            if home_page in result.pages:
                result.pages.remove(home_page)
                texts.discard(home_page.text)
            try:
                site_hosts = _site_hosts(BeautifulSoup(home_html, 'html.parser'), website)
            except Exception:
                site_hosts = _site_hosts(None, website)
            team, about = discover_team_links(home_html, website, site_hosts)
        else:
            site_hosts = _site_hosts(None, website)
            team, about = [], []

        await drain(crawler, team)
        if not result.pages:
            # About / Corporate pages: a team section, or the links to one.
            for url in about[:3]:
                if full():
                    break
                found = await visit(crawler, url)
                if found and not found[1].is_team_page:
                    more, _ = discover_team_links(found[0], found[1].url, site_hosts)
                    await drain(crawler, [u for u in more if page_key(u) not in seen])
        if not result.pages:
            for path in _CONVENTIONAL_PATHS:
                if full() or result.pages:
                    break
                await visit(crawler, urljoin(website.rstrip('/') + '/', path.lstrip('/')))
        if not result.pages and home_page and home_page.is_team_page:
            result.pages.append(home_page)

    return _within_budget(result)


def _within_budget(result: TeamPages) -> TeamPages:
    """Keep pages in order until MAX_TOTAL_CHARS of text."""
    total = 0
    kept = []
    for page in result.pages:
        if total + len(page.text) > MAX_TOTAL_CHARS:
            break
        total += len(page.text)
        kept.append(page)
    result.pages = kept
    return result
