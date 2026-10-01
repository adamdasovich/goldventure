"""
Team pages on a company website: management, board, advisors.

Finds the page(s) a junior miner lists its people on ("Management", "Board of
Directors", "Leadership", "Our Team", "Équipe", "Conseil d'administration",
usually under an About or Corporate menu) and renders each as compact text for
core/management_extraction.py to read with Claude. Nothing here decides who is
a person; that is the model's job, checked against this text afterwards.

Order of reads:
  1. An admin override (ManagementScrapeState.team_url_override) replaces
     discovery: that page is read whatever its role-word count, with the team
     pages it links to. Discovery runs only if it does not load.
  2. Last time's team pages (team_urls), with their sibling team links. When
     every one of them loads, that is the read: a routine recheck costs those
     pages, not a site sweep.
  3. Discovery: homepage links whose text or path names a team page, then
     About / Corporate pages, then conventional paths (only when the site
     answered at all), and the homepage itself last (one-page sites). Every
     team page found has its own team links followed, so Management leads to
     Board wherever it is first reached.
A page counts as a team page when its text carries enough role titles (CEO,
Director, VP, Président, Administrateur ...) to be one.

A page "loads" only on a 2xx/3xx answer that is neither a bot challenge nor a
soft 404; crawl4ai itself reports success for any HTML, error pages included.
Relative links and images resolve against the URL actually served (after
redirects, or a <base href>), and that URL passes the SSRF gate too.

The onboarding scraper's heuristic (company_scraper._scrape_team_page) is left
alone: its names still feed the project guard in claude_validator, but none of
its rows is ever displayed.
"""

import asyncio
import hashlib
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup, NavigableString

from .financial_hunter import _dominant_link_host, _ir_parent
from .report_hunter import is_safe_candidate_url

try:  # the nightly task must be able to stop on its soft time limit
    from celery.exceptions import SoftTimeLimitExceeded
except ImportError:  # pragma: no cover - celery is installed wherever this runs
    class SoftTimeLimitExceeded(Exception):
        pass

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

# Link text or path naming a team page (English and French) ...
_TEAM_LINK = re.compile(
    r'(?<![a-z])(?:management|leadership|board|directors|team|executives?|officers|people|'
    r'[ée]quipe|direction|dirigeants|conseil|administrateurs)(?![a-z])',
    re.IGNORECASE,
)
# ... or a page that often holds one.
_ABOUT_LINK = re.compile(
    r'(?<![a-z])(?:about|corporate|company|who[\s_-]+we[\s_-]+are|governance|overview|'
    r'[àa][\s_-]+propos|entreprise|soci[ée]t[ée]|corporatif|qui[\s_-]+sommes)(?![a-z])',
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
    '/directors', '/people', '/equipe', '/notre-equipe', '/direction',
]

# Role titles, English and French. A team page carries several; a news or
# project page rarely carries more than the one 'President and CEO' in a quote.
_ROLE = re.compile(
    r'(?<![a-z])(?:ceo|cfo|coo|c\.e\.o|c\.f\.o|president|director|chair(?:man|woman|person)?|'
    r'chief|vice[\s-]+president|vp|secretary|geologist|officer|founder|treasurer|'
    r'general[\s-]+manager|'
    r'pr[ée]sidente?|vice-pr[ée]sidente?|chef\s+de\s+la\s+direction|chef\s+des\s+finances|'
    r'directeur|directrice|administrat(?:eur|rice)s?|secr[ée]taire|g[ée]ologue)(?![a-z])',
    re.IGNORECASE,
)
TEAM_PAGE_MIN_ROLES = 4

# Filename words that are never a headshot. Whole words only: 'barrow',
# 'sparrow', 'bannerman' and 'closeup' are people and portraits.
_NOT_PHOTO_WORDS = {
    'logo', 'icon', 'favicon', 'sprite', 'arrow', 'social', 'placeholder', 'banner', 'flag',
    'spinner', 'loader', 'linkedin', 'twitter', 'facebook', 'youtube', 'instagram', 'chevron',
    'close', 'menu', 'search', 'map', 'background',
}
_BG_URL = re.compile(r'background(?:-image)?\s*:[^;]*url\(\s*[\'"]?([^\'")]+)[\'"]?\s*\)', re.IGNORECASE)
_LINKEDIN = re.compile(r'^https?://([a-z]{2,3}\.)?linkedin\.com/(?:in|pub)/', re.IGNORECASE)
# A headshot rendered at 44-64 px needs no more than this from a srcset.
_PHOTO_MIN_WIDTH = 160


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
    # Pages that should have been read but did not load (a known team page,
    # the override): the read is partial, and nobody listed only there may be
    # retired on its evidence.
    failed: List[str] = field(default_factory=list)

    @property
    def total_chars(self) -> int:
        return sum(len(p.text) for p in self.pages)


@dataclass
class _Visit:
    page: RenderedPage
    team_links: List[str]
    about_links: List[str]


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


_URL_QUERY = re.compile(r'\?[^\s\]"]*')


def _hash_text(text: str) -> str:
    """The page text as it matters to who is on it: letters only. Share
    prices, dates, percentages and image cache-busters change daily on half
    the team pages measured (header quote widgets) and say nothing about the
    team."""
    text = _URL_QUERY.sub('', text or '')
    text = unicodedata.normalize('NFKD', text)
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return ' '.join(re.sub(r'[\W\d_]+', ' ', text.lower()).split())


def content_hash(pages: Iterable[RenderedPage]) -> str:
    h = hashlib.sha256()
    for p in sorted(pages, key=lambda p: page_key(p.url)):
        h.update(page_key(p.url).encode('utf-8'))
        h.update(b'\0')
        h.update(_hash_text(p.text).encode('utf-8'))
        h.update(b'\0')
    return h.hexdigest()


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------

def _not_photo(path: str) -> bool:
    name = path.rsplit('/', 1)[-1].lower()
    if name.endswith(('.svg', '.gif')):
        return True
    stem = name.rsplit('.', 1)[0]
    return any(re.sub(r'\d+', '', w) in _NOT_PHOTO_WORDS for w in re.split(r'[-_.\s]+', stem) if w)


def _pick_srcset(srcset: str) -> str:
    """One URL from a srcset: the smallest at least _PHOTO_MIN_WIDTH wide.
    Candidates are separated by a comma AND whitespace; a URL may itself hold
    commas (Cloudinary 'c_fill,w_300', Wix 'w_160,h_160')."""
    candidates = []
    for part in re.split(r',\s+', (srcset or '').strip()):
        bits = part.strip().split()
        if not bits:
            continue
        width = None
        if len(bits) > 1 and bits[1].lower().endswith('w'):
            try:
                width = int(bits[1][:-1])
            except ValueError:
                width = None
        candidates.append((bits[0].rstrip(','), width))
    sized = sorted((w, u) for u, w in candidates if w)
    for width, url in sized:
        if width >= _PHOTO_MIN_WIDTH:
            return url
    if sized:
        return sized[-1][1]
    return candidates[0][0] if candidates else ''


def _img_src(img, base_url: str) -> str:
    """The real image URL behind srcset and lazy-loading attributes, or ''."""
    candidates = [_pick_srcset(img.get(attr) or '')
                  for attr in ('data-srcset', 'srcset', 'data-lazy-srcset')]
    candidates += [img.get('data-src'), img.get('data-lazy-src'), img.get('data-original'), img.get('src')]
    for raw in candidates:
        raw = (raw or '').strip()
        if not raw or raw.startswith('data:'):
            continue
        try:
            full = urljoin(base_url, raw)
        except Exception:
            continue
        if not full.startswith(('http://', 'https://')) or _not_photo(urlparse(full).path):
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


def parse_html(html: str):
    try:
        return BeautifulSoup(html or '', 'html.parser')
    except Exception:
        return None


def _base_url(soup, url: str) -> str:
    """The page's <base href>, resolved, else its own URL."""
    base = soup.find('base', href=True) if soup is not None else None
    if base:
        try:
            return urljoin(url, base['href'].strip())
        except Exception:
            pass
    return url


def render_page(html: Optional[str], url: str, soup=None) -> RenderedPage:
    """
    The page as plain lines: headings marked '## ', each image as
    '[image <url> alt="..."]' where it sat, each LinkedIn profile link as
    '[linkedin <url>]'. Navigation, the site header and footer, sidebars and
    scripts are dropped. Forms and buttons are unwrapped, not dropped: an
    ASP.NET page is one <form>, and accordion team cards keep the name and
    title inside a <button>. Mutates `soup` when one is passed.
    """
    page = RenderedPage(url=url, text='')
    soup = soup if soup is not None else parse_html(html)
    if soup is None:
        return page
    base = _base_url(soup, url)

    for tag in soup(['script', 'style', 'noscript', 'svg', 'iframe', 'nav', 'footer', 'template',
                     'select', 'option', 'input', 'textarea', 'head', 'aside']):
        tag.decompose()
    # The site-wide header (logo, menu, share-price ticker); an article's own
    # <header> holds the page title and stays.
    for tag in soup.select('[role="navigation"], [role="banner"], [role="complementary"], body > header'):
        tag.decompose()
    for tag in soup(['form', 'button']):
        tag.unwrap()

    # Headshots set as a CSS background (Elementor and Divi team widgets).
    for el in soup.find_all(style=_BG_URL):
        m = _BG_URL.search(el.get('style') or '')
        if not m:
            continue
        try:
            full = urljoin(base, m.group(1).strip())
        except Exception:
            continue
        if full.startswith(('http://', 'https://')) and not _not_photo(urlparse(full).path):
            page.images.add(full[:1000])
            el.insert(0, NavigableString(f'\n[image {full[:1000]}]\n'))

    for img in soup.find_all('img'):
        src = '' if _too_small(img) else _img_src(img, base)
        if not src:
            img.decompose()
            continue
        page.images.add(src)
        alt = re.sub(r'\s+', ' ', (img.get('alt') or '')).strip()[:80]
        marker = f'[image {src}' + (f' alt="{alt}"' if alt else '') + ']'
        img.replace_with(NavigableString(f'\n{marker}\n'))

    for a in soup.find_all('a', href=True):
        try:
            href = urljoin(base, (a.get('href') or '').strip())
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


def discover_team_links(html, base_url: str,
                        site_hosts: Optional[Set[str]] = None) -> Tuple[List[str], List[str]]:
    """(team, about) on-site links, in page order. Team links name a team
    page; about links name a page that often holds one. `html` may be an
    already parsed soup (read before render_page mutates it)."""
    soup = html if isinstance(html, BeautifulSoup) else parse_html(html)
    if soup is None:
        return [], []
    base = _base_url(soup, base_url)
    hosts = site_hosts or _site_hosts(soup, base_url)
    team, about, seen = [], [], set()
    for link in soup.find_all('a', href=True):
        href = (link.get('href') or '').strip()
        if not href or href.startswith(('mailto:', 'tel:', 'javascript:', '#')):
            continue
        text = link.get_text(' ', strip=True) or ''
        try:
            full = urljoin(base, href).split('#')[0]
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
        spaced = blob.replace('-', ' ').replace('_', ' ')
        if _TEAM_LINK.search(spaced):
            seen.add(key)
            team.append(full)
        elif _ABOUT_LINK.search(spaced):
            seen.add(key)
            about.append(full)
    return team, about


async def _fetch_page(crawler, url: str, config) -> Optional[Tuple[str, str]]:
    """(html, served URL) for a page that really loaded, else None. Never
    raises, except the task's soft time limit."""
    try:
        result = await crawler.arun(url=url, config=config)
    except SoftTimeLimitExceeded:
        raise
    except Exception as e:
        logger.debug(f"[MGMT] fetch failed {url}: {e}")
        return None
    if not result or not getattr(result, 'success', False) or not getattr(result, 'html', None):
        return None
    status = getattr(result, 'status_code', None)
    if isinstance(status, int) and not 200 <= status < 400:
        return None
    served = getattr(result, 'redirected_url', None) or url
    if served != url and not is_safe_candidate_url(served):
        return None
    return result.html, served


def _unusable(soup) -> bool:
    """A bot challenge or a soft 404 served with HTTP 200."""
    from core.financing_extraction import looks_like_challenge, looks_like_not_found
    body = soup.body or soup
    text = re.sub(r'\s+', ' ', body.get_text(' ', strip=True))[:2500]
    return looks_like_challenge(text) or looks_like_not_found(text)


async def gather_team_pages(website: str, override: str = '',
                            known_urls: Optional[List[str]] = None, crawler=None) -> TeamPages:
    """
    Fetch a company's team page(s). Returns the pages that read as team pages
    (at most _MAX_TEAM_PAGES), within _MAX_PAGES_PER_COMPANY page loads.
    `crawler`: an AsyncWebCrawler already started (the nightly run shares one
    across companies); otherwise one is started and closed here.
    """
    result = TeamPages()
    if not website:
        return result
    if not website.startswith(('http://', 'https://')):
        website = 'https://' + website

    if crawler is None:
        from crawl4ai import AsyncWebCrawler, BrowserConfig
        async with AsyncWebCrawler(config=BrowserConfig(headless=True, verbose=False)) as own:
            return await _gather(own, website, override, known_urls or [], result)
    return await _gather(crawler, website, override, known_urls or [], result)


async def _gather(crawler, website: str, override: str, known_urls: List[str],
                  result: TeamPages) -> TeamPages:
    from crawl4ai import CacheMode, CrawlerRunConfig

    crawler_config = CrawlerRunConfig(cache_mode=CacheMode.BYPASS, page_timeout=_PAGE_TIMEOUT_MS)
    seen: Set[str] = set()
    texts: Set[str] = set()
    hosts: Set[str] = set()
    for u in [website, override, *known_urls]:
        if u:
            hosts |= _site_hosts(None, u)

    async def visit(url: str, accept: bool = False) -> Optional[_Visit]:
        """Fetch, check and render one page; keep it when it reads as a team
        page, or whenever `accept` (the admin's override) and it has text."""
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
        fetched = await _fetch_page(crawler, url, crawler_config)
        if not fetched:
            return None
        html, served = fetched
        seen.add(page_key(served))
        soup = parse_html(html)
        if soup is None or _unusable(soup):
            return None
        result.reached_site = True
        team, about = discover_team_links(soup, served, hosts)
        page = render_page(None, served, soup=soup)
        keep = page.is_team_page or (accept and bool(page.text))
        # Tabbed team widgets serve one page under several URLs.
        if keep and page.text not in texts and len(result.pages) < _MAX_TEAM_PAGES:
            texts.add(page.text)
            result.pages.append(page)
        return _Visit(page, team, about)

    def full() -> bool:
        return (len(result.pages) >= _MAX_TEAM_PAGES
                or result.pages_fetched >= _MAX_PAGES_PER_COMPANY)

    async def drain(urls: List[str]):
        # Every team page's own team links are followed: Management links to
        # Board in a sub-menu the homepage does not always carry.
        pending = [u for u in urls if page_key(u) not in seen]
        while pending and not full():
            found = await visit(pending.pop(0))
            if found and found.page.is_team_page:
                pending.extend(u for u in found.team_links if page_key(u) not in seen)

    if override:
        found = await visit(override, accept=True)
        if found and result.pages:
            await drain(found.team_links)
            return _within_budget(result)
        result.failed.append(override)

    if known_urls and not override:
        for url in known_urls:
            if full():
                break
            found = await visit(url)
            if not found or not found.page.is_team_page:
                result.failed.append(url)
            else:
                await drain(found.team_links)
        if not result.failed:
            return _within_budget(result)

    home = await visit(website)
    # The homepage is kept aside, not counted: it is only a team page when
    # nothing better turns up.
    home_page = None
    team, about = [], []
    if home:
        home_page = home.page
        if home_page in result.pages:
            result.pages.remove(home_page)
            texts.discard(home_page.text)
        team, about = home.team_links, home.about_links

    await drain(team)
    if not result.pages:
        # About / Corporate pages: a team section, or the links to one.
        for url in about[:3]:
            if full():
                break
            found = await visit(url)
            if found:
                await drain(found.team_links)
    if not result.pages and result.reached_site:
        # Only on a site that answered: on a dead host every path is another
        # 25 s timeout.
        for path in _CONVENTIONAL_PATHS:
            if full() or result.pages:
                break
            found = await visit(urljoin(website.rstrip('/') + '/', path.lstrip('/')))
            if found and found.page.is_team_page:
                await drain(found.team_links)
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


class SharedCrawler:
    """One headless browser for a whole run: started once, used by each
    company's gather_team_pages through `run`, closed at the end. The nightly
    run reads up to 40 companies; a browser start per company was the slowest
    part of an unchanged recheck."""

    def __init__(self):
        from crawl4ai import AsyncWebCrawler, BrowserConfig
        self.loop = asyncio.new_event_loop()
        self.crawler = AsyncWebCrawler(config=BrowserConfig(headless=True, verbose=False))
        self.loop.run_until_complete(self.crawler.start())

    def gather(self, website: str, override: str = '', known_urls=None) -> TeamPages:
        return self.loop.run_until_complete(
            gather_team_pages(website, override, known_urls, crawler=self.crawler))

    def close(self):
        try:
            self.loop.run_until_complete(self.crawler.close())
        except Exception:
            logger.exception('[MGMT] closing the shared browser failed')
        finally:
            self.loop.close()
