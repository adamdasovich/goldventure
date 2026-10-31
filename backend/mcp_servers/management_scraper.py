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
     every one of them loads as a team page, that is the read: a routine
     recheck costs those pages, not a site sweep. A page reached earlier in
     the same read (one known page's sibling is the next known page) counts
     as loaded. A known page that is a release is dropped (`refused`), not
     failed: the others still make the read.
  3. Discovery: homepage links labelled as a team page, then About /
     Corporate pages, then conventional paths (only when the site answered
     at all), and the homepage itself last (one-page sites). Every team page
     found has its own team links followed, so Management leads to Board
     wherever it is first reached.
A link is a team link when its text or its last path segment is a team
page's label ("Board of Directors", "/management-team/"), not merely holds a
team word: a release slug ("...-appointed-as-executive-chairman") does too. A
page counts as a team page when its text carries enough role titles (CEO,
Director, VP, Président, Administrateur ...) and it is not a dated post or one
of the company's own news releases (an appointment release carries as many
titles as a small team page).

A page "loads" only on a 2xx/3xx answer that is neither a bot challenge nor a
soft 404; crawl4ai itself reports success for any HTML, error pages included.
Relative links and images resolve against the URL actually served (after
redirects, or a <base href>), and that URL passes the SSRF gate too. The
homepage's served host (a website that redirects to a new domain) is on-site.

The onboarding scraper's heuristic (company_scraper._scrape_team_page) is left
alone: its names still feed the project guard in claude_validator, but none of
its rows is ever displayed.
"""

import asyncio
import hashlib
import json
import logging
import re
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup, NavigableString

from .egress_proxy import crawl4ai_proxy_config, requests_proxies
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
# Three pages cut at MAX_PAGE_CHARS, with their '[... page truncated]'
# markers, fit (exactly three times MAX_PAGE_CHARS left the third out).
MAX_TOTAL_CHARS = 3 * (MAX_PAGE_CHARS + 100)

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
    r"meeting|minutes|careers?|jobs|contact|"
    # Release sections, English and French, as whole words: 'wordpress' and
    # 'express' are not one.
    r"(?<![a-z])(?:news\w*|press(?:e|room|releases?)?|communiqu\w*|nouvelles|actualit\w*|blog\w*)(?![a-z])",
    re.IGNORECASE,
)
# The words a team page's own label is made of. A nav label ("Board of
# Directors", "Notre équipe", "/management-team/") is nothing but these; a
# headline or a release slug carries a company name, a verb or a person
# ("/xyz-announces-jane-doe-appointed-as-executive-chairman/"), and so does
# an ESG or event page ("/our-people-and-communities/", "/meet-management-at-pdac/").
_TEAM_LABEL_WORDS = frozenset((
    'management leadership board boards directors director team teams executive executives '
    'officers officer people our the and of meet senior corporate company key personnel staff '
    'technical advisory advisors advisers advisor governance members member committee bios bio '
    'biographies profiles exploration operations geological '
    'equipe equipes direction dirigeants conseil administration administrateurs gestion haute '
    'comite gouvernance d de la le du des l les notre nos et'
).split())
# A site section's label, not a release's: an About-style page often holds
# the team, so a news scrape that stored '/about-us/' as a release must not
# exclude it (release_keys).
_ABOUT_LABEL_WORDS = frozenset((
    'about us who we are company corporate profile overview our the and a information history '
    'mission vision values governance home index propos qui sommes nous entreprise societe '
    'corporatif en fr'
).split())
# A label that short passes on a team word alone ("/xyz-leadership/").
_SHORT_LABEL_WORDS = 3
# An about link is a stepping stone (read only when no team page turned up),
# so its rule is looser; a long slug is an article, never a section.
_MAX_ABOUT_SLUG_WORDS = 5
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
    r'chef\s+de\s+l[\'’]exploitation|tr[ée]sori(?:er|[èe]re)|'
    r'directeur|directrice|administrat(?:eur|rice)s?|secr[ée]taire|g[ée]ologue)(?![a-z])',
    re.IGNORECASE,
)
TEAM_PAGE_MIN_ROLES = 4

# Filename words that are never a headshot. Whole words only: 'barrow',
# 'sparrow', 'bannerman' and 'closeup' are people and portraits.
# A file named with one of these is never a portrait.
_NOT_PHOTO_WORDS = {
    'logo', 'icon', 'favicon', 'sprite', 'placeholder', 'spinner', 'loader', 'linkedin', 'twitter',
    'facebook', 'youtube', 'instagram', 'chevron', 'arrow', 'social', 'banner', 'flag', 'menu', 'search',
    'map', 'background',
}
# Also a portrait word ('close-up-portrait.jpg', 'jane-close.jpg'): not a
# portrait only when the name is made of nothing else, with _FILE_NOISE
# ('close.png', 'close-btn-white.png'). A surname that is one of the words
# above (Banner, Flag) costs that person their photo; a team-page banner
# ('team-banner.jpg', 'about-us-banner.jpg') taken for a headshot would cost
# more.
_NOT_PHOTO_WEAK = {'close'}
_FILE_NOISE = {'bg', 'img', 'image', 'home', 'hero', 'header', 'footer', 'top', 'bottom', 'left', 'right',
               'white', 'black', 'dark', 'light', 'small', 'large', 'mobile', 'desktop', 'up', 'down',
               'btn', 'button', 'nav', 'main', 'page', 'site', 'default', 'new', 'x', 'v'}
_BG_URL = re.compile(r'background(?:-image)?\s*:[^;]*url\(\s*[\'"]?([^\'")]+)[\'"]?\s*\)', re.IGNORECASE)
_LINKEDIN = re.compile(r'^https?://([a-z]{1,3}\.)?linkedin\.com/(?:in|pub)/', re.IGNORECASE)
# A headshot rendered at 44-64 px needs no more than this from a srcset.
_PHOTO_MIN_WIDTH = 160


@dataclass
class RenderedPage:
    url: str
    text: str
    images: Set[str] = field(default_factory=set)
    linkedin: Set[str] = field(default_factory=set)
    role_hits: int = 0
    # A dated post or one of the company's own releases: never a team page,
    # however many titles it names.
    is_post: bool = False
    # The text past MAX_PAGE_CHARS, which Claude is not sent: a person named
    # only there has not left the page.
    cut_text: str = ''
    # A copy of the team in another language than the read's ('/fr/equipe'
    # beside '/en/our-team' on a bilingual site): never a team page.
    other_language: bool = False
    # page_keys this page answers to: the URL asked for and the one served.
    keys: Set[str] = field(default_factory=set)

    @property
    def is_team_page(self) -> bool:
        return self.role_hits >= TEAM_PAGE_MIN_ROLES and not self.is_post and not self.other_language


@dataclass
class TeamPages:
    pages: List[RenderedPage] = field(default_factory=list)
    pages_fetched: int = 0
    reached_site: bool = False
    # Pages that should have been read but were not (a known team page or the
    # override that did not load or no longer reads as a team page): the read
    # is partial, and nobody listed only there may be retired on its evidence.
    failed: List[str] = field(default_factory=list)
    # Known pages dropped for good, not failed: one of the company's own
    # releases, or a page marked up as a post. Nothing to wait for.
    refused: List[str] = field(default_factory=list)
    # Their page_keys (asked for and served): nobody is listed there any
    # more, so a person read from one earlier is gone from it.
    refused_keys: Set[str] = field(default_factory=set)
    # The caller's deadline passed before the read finished.
    out_of_time: bool = False
    # Team pages that loaded but did not fit in MAX_TOTAL_CHARS.
    overflow: List[RenderedPage] = field(default_factory=list)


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
# The words a date, clock or quote widget changes between visits ('Last
# updated Oct 1, 2026 4:00 PM EDT', 'Up 0.01'), English and French, accents
# folded. None says who is on the team; dropping them everywhere costs the
# hash nothing ('May' the surname included).
_VOLATILE_WORDS = frozenset((
    'january february march april may june july august september october november december '
    'jan feb mar apr jun jul aug sep sept oct nov dec '
    'janvier fevrier mars avril mai juin juillet aout septembre octobre novembre decembre '
    'janv fevr avr juil '
    'monday tuesday wednesday thursday friday saturday sunday '
    'mon tue tues wed thu thur thurs fri sat sun '
    'lundi mardi mercredi jeudi vendredi samedi dimanche '
    'am pm est edt et pst pdt mst mdt cst cdt utc gmt '
    'up down unch unchanged open closed'
).split())


def _hash_text(text: str) -> str:
    """The page text as it matters to who is on it: letters only, less the
    words date and quote widgets change. Share prices, dates, percentages and
    image cache-busters change daily on half the team pages measured (header
    quote widgets) and say nothing about the team."""
    text = _URL_QUERY.sub('', text or '')
    text = unicodedata.normalize('NFKD', text)
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return ' '.join(w for w in re.sub(r'[\W\d_]+', ' ', text.lower()).split()
                    if w not in _VOLATILE_WORDS)


def content_hash(pages: Iterable[RenderedPage], salt: str = '') -> str:
    """`salt`: what else a stored answer depends on (the extraction model and
    rules), so changing them makes every page read as changed."""
    h = hashlib.sha256(salt.encode('utf-8'))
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
    words = [w for w in (re.sub(r'\d+', '', w) for w in re.split(r'[-_.\s]+', stem)) if w]
    if any(w in _NOT_PHOTO_WORDS for w in words):
        return True
    return any(w in _NOT_PHOTO_WEAK for w in words) and all(w in _NOT_PHOTO_WEAK | _FILE_NOISE for w in words)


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
    # <header> holds the page title and stays. Themes that wrap the site
    # header in a <div> name it: WordPress 'site-header' / #masthead,
    # Elementor and Divi header templates, Wix #SITE_HEADER.
    for tag in soup.select('[role="navigation"], [role="banner"], [role="complementary"], body > header, '
                           '.site-header, #masthead, #header, #SITE_HEADER, '
                           '[data-elementor-type="header"], .elementor-location-header, .et-l--header'):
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
        page.cut_text = text[MAX_PAGE_CHARS:]
        text = text[:MAX_PAGE_CHARS] + '\n[... page truncated]'
    page.text = text
    page.role_hits = len(_ROLE.findall(text))
    return page


# Schema.org types of a dated post. Not 'Article': some SEO plugins mark
# ordinary pages with it.
_POST_LD_TYPES = {'newsarticle', 'blogposting', 'reportagenewsarticle', 'pressrelease'}
# WordPress body classes of a single post ('single-post'), or of a single
# news / press-release custom post ('single-news', 'single-press_release').
_POST_BODY_CLASS = re.compile(r'^single-(?:post|[\w-]*(?:news|press|release|communique)[\w-]*)$', re.IGNORECASE)


def _ld_types(node, depth: int = 0):
    if depth > 4:
        return
    if isinstance(node, list):
        for item in node:
            yield from _ld_types(item, depth + 1)
    elif isinstance(node, dict):
        t = node.get('@type')
        for v in (t if isinstance(t, list) else [t]):
            if isinstance(v, str):
                yield v.lower()
        if '@graph' in node:
            yield from _ld_types(node['@graph'], depth + 1)


def looks_like_post(soup) -> bool:
    """A dated post (a news release, a blog entry) by its own markup: the
    body class WordPress gives a single post, or schema.org data naming a
    news article. Read before render_page drops <head>."""
    body = soup.body
    if body is not None and any(_POST_BODY_CLASS.match(c) for c in (body.get('class') or [])):
        return True
    for script in soup.find_all('script', attrs={'type': 'application/ld+json'}):
        try:
            data = json.loads(script.string or '')
        except (ValueError, TypeError):
            continue
        if any(t in _POST_LD_TYPES for t in _ld_types(data)):
            return True
    return False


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


def _label_words(text: str) -> List[str]:
    text = unicodedata.normalize('NFKD', text or '')
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return re.sub(r'[\W\d_]+', ' ', text.lower()).split()


def _last_segment(path: str) -> str:
    segment = path.rstrip('/').rsplit('/', 1)[-1]
    return re.sub(r'\.(?:html?|php|aspx?|jsp)$', '', segment, flags=re.IGNORECASE)


def _team_label(words: List[str]) -> bool:
    """A team page's label: names a team, and is either made only of team
    words ('Board of Directors') or short ('XYZ Leadership')."""
    if not words or not _TEAM_LINK.search(' '.join(words)):
        return False
    return len(words) <= _SHORT_LABEL_WORDS or all(w in _TEAM_LABEL_WORDS for w in words)


def discover_team_links(html, base_url: str,
                        site_hosts: Optional[Set[str]] = None) -> Tuple[List[str], List[str]]:
    """(team, about) on-site links, in page order. Team links are labelled
    as a team page; about links name a page that often holds one. `html` may
    be an already parsed soup (read before render_page mutates it)."""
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
        text_words = _label_words(text)
        segment_words = _label_words(_last_segment(path))
        if _team_label(text_words) or _team_label(segment_words):
            seen.add(key)
            team.append(full)
        elif (_ABOUT_LINK.search(blob.replace('-', ' ').replace('_', ' '))
              and len(segment_words) <= _MAX_ABOUT_SLUG_WORDS):
            seen.add(key)
            about.append(full)
    return team, about


# A query parameter naming an item by number: '?p=45', 'id=123', Joomla's
# 'id=1141:xyz-appoints-ceo', 'NewsID=55', 'content_id=1141', 'articleid=77'.
_ITEM_ID_PARAM = re.compile(r'(?:^|&)(?:p|[a-z_]*id|post|article|news|item)=\d+(?::[^&]*)?(?:&|$)',
                            re.IGNORECASE)
# A path's first segment naming a language: the site's copies of its pages.
_LANGUAGE_SEGMENTS = frozenset(
    'en fr es de pt it nl zh ja ko ru sv en-us en-ca en-gb fr-ca fr-fr es-mx pt-br zh-cn zh-tw'.split())


def language_of(url: str) -> str:
    """'fr' for 'https://x.com/fr/equipe/', '' for a path with no language."""
    first = urlparse(url).path.strip('/').split('/', 1)[0].lower()
    return first if first in _LANGUAGE_SEGMENTS else ''


def loose_key(url_or_key: str) -> str:
    """A page_key without its scheme: a release stored as http:// is the
    same page served over https://."""
    return url_or_key.split('://', 1)[-1]


def release_keys(urls: Iterable[str], website: str) -> Set[str]:
    """loose_keys of a company's own news releases, which are never its team
    page. Left out, because they are not releases: a stored "release" whose
    path is nothing but a team or About-style label ('/management/',
    '/about-us/': nav links some news scrape took for one), the website
    itself (with its path: '/en/'), a bare domain, and a WordPress page by id
    ('?page_id=12'). A URL whose query names the page ('?p=45',
    'index.php?content_id=1141') is a release whatever its path says."""
    website = website or ''
    base = website if website.startswith(('http://', 'https://')) else 'https://' + website
    home = loose_key(page_key(base))
    keys = set()
    for u in urls:
        try:
            full = urljoin(base, (u or '').strip())
        except Exception:
            continue
        parsed = urlparse(full)
        # A query that names an item by number ('index.php?content_id=1141',
        # '?p=45', '?option=com_content&id=12') makes the URL a release,
        # whatever the path's words. Not a WordPress page by id, nor a nav
        # link's language or version switch ('?hsLang=en', '?ver=2').
        by_query = bool(_ITEM_ID_PARAM.search(re.sub(r'(?:^|&)page_id=\d+', '', parsed.query)))
        if not by_query:
            words = _label_words(_last_segment(parsed.path))
            if not words or all(w in _TEAM_LABEL_WORDS or w in _ABOUT_LABEL_WORDS for w in words):
                continue
        key = loose_key(page_key(full))
        if key != home:
            keys.add(key)
    return keys


# What _fetch_page returns for a page that did not load for a reason that may
# not last (a timeout, a reset, a 5xx, 429, 403; a bot challenge served with
# 200 counts the same, see visit()): None is a page that is gone (404 / 410,
# a soft 404) or refused for being unsafe.
_NOT_LOADED = ('', '')


async def _fetch_page(crawler, url: str, config) -> Optional[Tuple[str, str]]:
    """(html, served URL) for a page that really loaded; None for one that is
    gone (404, 410) or unsafe; _NOT_LOADED for any other failure. Never
    raises, except the task's soft time limit."""
    try:
        result = await crawler.arun(url=url, config=config)
    except SoftTimeLimitExceeded:
        raise
    except Exception as e:
        logger.debug(f"[MGMT] fetch failed {url}: {e}")
        return _NOT_LOADED
    status = getattr(result, 'status_code', None)
    if isinstance(status, int) and status in (404, 410):
        return None
    if not result or not getattr(result, 'success', False) or not getattr(result, 'html', None):
        return _NOT_LOADED
    if isinstance(status, int) and not 200 <= status < 400:
        return _NOT_LOADED
    served = getattr(result, 'redirected_url', None) or url
    if served != url and not is_safe_candidate_url(served):
        return None
    return result.html, served


_PLAIN_HEADERS = {
    'User-Agent': ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
                   'Chrome/126.0 Safari/537.36'),
    'Accept': 'text/html,application/xhtml+xml',
}
_PLAIN_TIMEOUT_S = 10
# The whole request, redirects and body included: a read's deadline is only
# checked between pages. Each socket wait is capped at what is left of it,
# so the request runs over by at most one wait.
_PLAIN_BUDGET_S = 30.0
_PLAIN_MAX_BYTES = 3_000_000
_PLAIN_MAX_REDIRECTS = 5


def _fetch_plain(url: str, proxy_url: str = '') -> Optional[Tuple[str, str]]:
    """(html, served URL) from a plain HTTP request, or None. The second
    route for a page the browser was served a bot challenge on: some hosts
    challenge headless Chromium and answer an ordinary request (Chesapeake
    Gold, 2026-10-04). Redirects are followed by hand so every hop passes
    the SSRF gate. A body over _PLAIN_MAX_BYTES or past _PLAIN_BUDGET_S is
    no answer: a page cut short is not the page. Never raises.
    `proxy_url`: the company's egress proxy (egress_proxy.proxy_url_for),
    '' for the direct route; with one, every hop goes through it."""
    import requests
    from bs4.dammit import UnicodeDammit

    transport = {'proxies': requests_proxies(proxy_url)} if proxy_url else {}
    current, started = url, time.monotonic()
    try:
        for _ in range(_PLAIN_MAX_REDIRECTS + 1):
            left = _PLAIN_BUDGET_S - (time.monotonic() - started)
            if left <= 0 or not is_safe_candidate_url(current):
                return None
            resp = requests.get(current, headers=_PLAIN_HEADERS, timeout=min(_PLAIN_TIMEOUT_S, left),
                                allow_redirects=False, stream=True, **transport)
            try:
                location = resp.headers.get('Location')
                if resp.is_redirect and location:
                    current = urljoin(current, location)
                    continue
                if resp.status_code != 200:
                    return None
                chunks, size = [], 0
                for chunk in resp.iter_content(65536):
                    chunks.append(chunk)
                    size += len(chunk)
                    if size > _PLAIN_MAX_BYTES or time.monotonic() - started > _PLAIN_BUDGET_S:
                        return None
                # The charset comes from the document, not from requests'
                # Latin-1 default.
                html = UnicodeDammit(b''.join(chunks), is_html=True).unicode_markup
                return (html, current) if html else None
            finally:
                resp.close()
    except Exception as e:
        logger.debug(f"[MGMT] plain fetch failed {url}: {e}")
    return None


# The page a host serves while its bot check runs, by its own title:
# SiteGround's sgcaptcha (HTTP 202, fourteen company sites on 2026-10-04) and
# the 'One moment, please...' loader (Fury, Wealth, Electrum). The check is
# script the browser passes by itself in a few seconds, so the page is asked
# for again with a wait (_CHALLENGE_WAIT_S). Cloudflare's 'Just a moment...'
# is listed so it is not read as a page; waiting does not pass it.
# Measured on the server 2026-10-04: a pass does not carry to the site's next
# page (each one is challenged afresh), and 12 s passed about half the time
# where 20 s passed, so every challenged page gets its own wait, up to
# _CHALLENGE_WAITS_PER_READ a read.
_CHALLENGE_TITLE = re.compile(r'(?:robot challenge screen|one moment, please|just a moment)', re.IGNORECASE)
_CHALLENGE_WAIT_S = 20.0
_CHALLENGE_WAITS_PER_READ = 4


def _unusable(soup) -> str:
    """'challenge' for a bot challenge served with HTTP 200 (the page may load
    another night), 'not_found' for a soft 404 (it is gone), '' otherwise."""
    from core.financing_extraction import looks_like_challenge, looks_like_not_found
    body = soup.body or soup
    full = re.sub(r'\s+', ' ', body.get_text(' ', strip=True))
    text = full[:2500]
    if looks_like_challenge(text):
        return 'challenge'
    title = soup.title.get_text(' ', strip=True) if soup.title else ''
    if _CHALLENGE_TITLE.match(title) and len(full) < 2000:
        return 'challenge'
    return 'not_found' if looks_like_not_found(text) else ''


def _run_configs(proxy_url: str = ''):
    """(crawler_config, patient_config) for one company's page loads. With
    a proxy URL both carry a crawl4ai ProxyConfig. crawl4ai keeps one
    Playwright context per distinct run-config proxy_config
    (BrowserManager._make_config_signature, both 0.7 and 0.9), so on the
    run's shared browser a proxied company browses in a context of its own
    and the next company, whose configs carry no proxy_config, is back on
    the run's direct context: nothing of the proxy outlives the company."""
    from crawl4ai import CacheMode, CrawlerRunConfig

    transport = {}
    proxy = crawl4ai_proxy_config(proxy_url)
    if proxy is not None:
        transport['proxy_config'] = proxy
    crawler_config = CrawlerRunConfig(cache_mode=CacheMode.BYPASS, page_timeout=_PAGE_TIMEOUT_MS, **transport)
    # For a page that came back as a bot challenge: the same load, held open
    # long enough for the challenge's own script to pass.
    patient_config = CrawlerRunConfig(cache_mode=CacheMode.BYPASS, page_timeout=_PAGE_TIMEOUT_MS,
                                      delay_before_return_html=_CHALLENGE_WAIT_S, **transport)
    return crawler_config, patient_config


async def gather_team_pages(website: str, override: str = '',
                            known_urls: Optional[List[str]] = None, crawler=None,
                            exclude: Optional[Set[str]] = None,
                            deadline: Optional[float] = None,
                            proxy_url: str = '') -> TeamPages:
    """
    Fetch a company's team page(s). Returns the pages that read as team pages
    (at most _MAX_TEAM_PAGES), within _MAX_PAGES_PER_COMPANY page loads.
    `crawler`: an AsyncWebCrawler already started (the nightly run shares one
    across companies); otherwise one is started and closed here.
    `exclude`: page_keys that are never a team page (the company's own news
    releases); not loaded. `deadline`: a time.monotonic() after which no page
    is loaded, and the result says out_of_time. `proxy_url`: the company's
    egress proxy (egress_proxy.proxy_url_for) or '' for the direct route;
    every page load and plain request of this read goes through it.
    """
    result = TeamPages()
    if not website:
        return result
    if not website.startswith(('http://', 'https://')):
        website = 'https://' + website
    args = (website, override, known_urls or [], exclude or set(), deadline, result, proxy_url)

    if crawler is None:
        from crawl4ai import AsyncWebCrawler, BrowserConfig
        async with AsyncWebCrawler(config=BrowserConfig(headless=True, verbose=False)) as own:
            return await _gather(own, *args)
    return await _gather(crawler, *args)


async def _gather(crawler, website: str, override: str, known_urls: List[str], exclude: Set[str],
                  deadline: Optional[float], result: TeamPages, proxy_url: str = '') -> TeamPages:
    crawler_config, patient_config = _run_configs(proxy_url)
    waits_left = [_CHALLENGE_WAITS_PER_READ]
    plain_left = [_CHALLENGE_WAITS_PER_READ]
    # Every page asked for or served, by page_key: its _Visit, or None when it
    # did not load. A page reached twice (a known page that now redirects to
    # the homepage, then the homepage) is loaded once and answers both times.
    visits: Dict[str, Optional[_Visit]] = {}
    texts: Set[str] = set()
    hosts: Set[str] = set()
    for u in [website, override, *known_urls]:
        if u:
            hosts |= _site_hosts(None, u)
    home_key = page_key(website)
    # The language of the first team page kept; a team page in another
    # (a coded '/fr/' copy) is a translation, not more of the team.
    read_language: List[Optional[str]] = [None]
    known_keys = {page_key(u) for u in known_urls}
    # Pages that did not load for a reason that may not last: a team link
    # among them is a failure to look at again tomorrow, not proof that the
    # site has no team page.
    not_loaded: Set[str] = set()
    # Where conventional paths are guessed: the website, on the host its
    # homepage is served from.
    root = [website]

    def excluded(key: str) -> bool:
        # The company's own releases, never the website itself.
        return key != home_key and loose_key(key) in exclude

    def at_home(served: str, soup=None):
        # A website that redirects to another domain: its links are on that
        # domain, and so are the paths worth guessing.
        hosts.update(_site_hosts(soup, served) if soup is not None
                     else {(urlparse(served).hostname or '').lower().removeprefix('www.')} - {''})
        s, w = urlparse(served), urlparse(website)
        if (s.hostname or '').lower() != (w.hostname or '').lower():
            root[0] = urlunparse((s.scheme, s.netloc, w.path, '', '', ''))

    def in_time(seconds: float) -> bool:
        return deadline is None or time.monotonic() + seconds <= deadline

    async def past_challenge(url: str):
        """A challenged page asked for again: (soup, served URL, route) once
        it is past the challenge, route 'wait' or 'plain'; None when the page
        behind the challenge is gone (404, 410, a soft 404); _NOT_LOADED when
        it is still challenged. Neither route starts when the read's deadline
        would pass before it could finish."""
        if waits_left[0] > 0 and in_time(_PAGE_TIMEOUT_MS / 1000 + _CHALLENGE_WAIT_S):
            waits_left[0] -= 1
            waited = await _fetch_page(crawler, url, patient_config)
            if waited is None:
                return None
            if waited is not _NOT_LOADED:
                soup = parse_html(waited[0])
                state = 'challenge' if soup is None else _unusable(soup)
                if state == 'not_found':
                    return None
                if not state:
                    logger.info(f"[MGMT] bot challenge passed after a {_CHALLENGE_WAIT_S:.0f} s wait: {url}")
                    return soup, waited[1], 'wait'
        if plain_left[0] > 0 and in_time(_PLAIN_BUDGET_S + _PLAIN_TIMEOUT_S):
            plain_left[0] -= 1
            plain = await asyncio.to_thread(_fetch_plain, url, proxy_url)
            soup = parse_html(plain[0]) if plain else None
            if soup is not None and not _unusable(soup):
                # A plain answer counts only with the team in it. A page
                # that builds its people in script answers a plain request
                # with a shell, and taken as loaded that shell reads as the
                # page without its people: two such reads would agree and
                # retire the team. That holds for the admin's override too
                # (the browser route runs the script; this one does not).
                # Decided here, before the site counts as reached, so a
                # refused shell does not start the conventional-path sweep.
                hits = len(_ROLE.findall(soup.get_text(' ', strip=True)))
                if hits < TEAM_PAGE_MIN_ROLES:
                    logger.info(f"[MGMT] plain request answered without the team ({hits} role words): {url}")
                    return _NOT_LOADED
                logger.info(f"[MGMT] browser challenged, plain request answered: {url}")
                return soup, plain[1], 'plain'
        return _NOT_LOADED

    async def visit(url: str, accept: bool = False) -> Optional[_Visit]:
        """Fetch, check and render one page; keep it when it reads as a team
        page, or whenever `accept` (the admin's override) and it has text."""
        key = page_key(url)
        if key in visits:
            return visits[key]
        if excluded(key) and not accept:
            visits[key] = None
            return None
        if result.pages_fetched >= _MAX_PAGES_PER_COMPANY:
            return None
        if deadline is not None and time.monotonic() > deadline:
            result.out_of_time = True
            return None
        visits[key] = None
        if not is_safe_candidate_url(url):
            return None
        if result.pages_fetched:
            await asyncio.sleep(_PER_PAGE_DELAY_S)
        result.pages_fetched += 1
        fetched = await _fetch_page(crawler, url, crawler_config)
        if fetched is _NOT_LOADED:
            not_loaded.add(key)
        if not fetched or fetched is _NOT_LOADED:
            return None
        html, served = fetched
        served_key = page_key(served)

        def loaded_already() -> Optional[_Visit]:
            # Served a page this read already loaded (the website now served
            # from the page a known URL redirected to): that page answers to
            # this URL too, so people read from it are from that page.
            if served_key == key or not visits.get(served_key):
                return None
            if key == home_key:
                at_home(served)
            visits[key] = visits[served_key]
            visits[key].page.keys.add(key)
            return visits[key]

        if loaded_already():
            return visits[key]
        soup = parse_html(html)
        unusable = '' if soup is None else _unusable(soup)
        route = ''
        if unusable == 'challenge':
            past = await past_challenge(url)
            if past is None:
                visits.setdefault(served_key, None)
                return None
            if past is not _NOT_LOADED:
                soup, served, route = past
                served_key = page_key(served)
                unusable = ''
                # The retry may have been redirected to a page already read.
                if loaded_already():
                    return visits[key]
        if soup is None or unusable:
            if unusable == 'challenge':
                not_loaded.add(key)
            visits.setdefault(served_key, None)
            return None
        result.reached_site = True
        if home_key in (key, served_key):
            at_home(served, soup)
        team, about = discover_team_links(soup, served, hosts)
        is_post = not accept and (excluded(served_key) or looks_like_post(soup))
        page = render_page(None, served, soup=soup)
        page.is_post = is_post
        page.keys = {key, served_key}
        language = language_of(served)
        if not accept and read_language[0] is not None and language and language != read_language[0]:
            page.other_language = True
        keep = page.is_team_page or (accept and bool(page.text))
        if keep and read_language[0] is None:
            read_language[0] = language
        # Tabbed team widgets serve one page under several URLs.
        if keep and page.text not in texts and len(result.pages) < _MAX_TEAM_PAGES:
            texts.add(page.text)
            result.pages.append(page)
        found = _Visit(page, team, about)
        visits[key] = visits[served_key] = found
        return found

    def full() -> bool:
        return (len(result.pages) >= _MAX_TEAM_PAGES
                or result.pages_fetched >= _MAX_PAGES_PER_COMPANY)

    async def labelled(url: str, strict: bool) -> Optional[_Visit]:
        """visit() of a link the site labels as a team page. On a discovery
        read (strict) one that did not load is a failure of this read, looked
        at again tomorrow rather than taken as a site with no team page. On a
        recheck of known pages it is not: the known pages loaded, and the
        sibling was not where last time's team came from."""
        found = await visit(url)
        if strict and not found and page_key(url) in not_loaded and url not in result.failed:
            result.failed.append(url)
        return found

    async def drain(urls: List[str], strict: bool = False):
        # Every team page's own team links are followed: Management links to
        # Board in a sub-menu the homepage does not always carry.
        pending = [u for u in urls if page_key(u) not in visits]
        while pending and not full():
            found = await labelled(pending.pop(0), strict)
            if found and found.page.is_team_page:
                pending.extend(u for u in found.team_links if page_key(u) not in visits)

    if override:
        found = await visit(override, accept=True)
        if found and result.pages:
            await drain(found.team_links)
            return _within_budget(result)
        result.failed.append(override)

    if known_urls and not override:
        # Every known page first (at most _MAX_TEAM_PAGES loads), siblings
        # after: a recheck reads what it read last time before anything new.
        loaded = []
        for url in known_urls:
            found = await visit(url)
            if found and found.page.is_team_page:
                loaded.append(found)
            elif found and found.page.other_language:
                continue  # last time's other-language copy: not read, not missing
            elif excluded(page_key(url)) or (found and found.page.is_post):
                # A release stored as a team page before releases were
                # refused: dropped, and the read goes on without it.
                result.refused.append(url)
                result.refused_keys |= found.page.keys if found else {page_key(url)}
            else:
                result.failed.append(url)
        for found in loaded:
            await drain(found.team_links)
        if not result.failed and result.pages:
            return _within_budget(result)

    home = await visit(website)
    # The homepage is kept aside, not counted: it is only a team page when
    # nothing better turns up (or when last time's read was of it).
    home_page = None
    team, about = [], []
    if home:
        home_page = home.page
        if home_page in result.pages and home_key not in known_keys:
            result.pages.remove(home_page)
            texts.discard(home_page.text)
        team, about = home.team_links, home.about_links

    await drain(team, strict=True)
    if not result.pages:
        # About / Corporate pages: a team section, or the links to one.
        for url in about[:3]:
            if full():
                break
            found = await labelled(url, strict=True)
            if found:
                await drain(found.team_links, strict=True)
    if not result.pages and result.reached_site:
        # Only on a site that answered: on a dead host every path is another
        # 25 s timeout.
        for path in _CONVENTIONAL_PATHS:
            if full() or result.pages:
                break
            found = await visit(urljoin(root[0].rstrip('/') + '/', path.lstrip('/')))
            if found and found.page.is_team_page:
                await drain(found.team_links)
    if not result.pages and home_page and home_page.is_team_page:
        result.pages.append(home_page)
    return _within_budget(result)


def _within_budget(result: TeamPages) -> TeamPages:
    """Send pages, in order, that fit in MAX_TOTAL_CHARS; the rest go to
    `overflow`: loaded team pages Claude is not sent, whose people are still
    listed (refresh_company checks names against their text)."""
    total = 0
    kept, overflow = [], []
    for page in result.pages:
        if total + len(page.text) > MAX_TOTAL_CHARS:
            overflow.append(page)
            continue
        total += len(page.text)
        kept.append(page)
    result.pages = kept
    result.overflow = overflow
    return result


class SharedCrawler:
    """One headless browser for a whole run, used by each company's
    gather_team_pages through `gather` and closed at the end. The nightly run
    reads up to 40 companies; a browser start per company was the slowest
    part of an unchanged recheck.

    The browser is replaced before a company once it is RECYCLE_AFTER_S old:
    core.tasks.cleanup_browser_processes_task kills every Chromium older than
    600 s each quarter-hour, and one company's read browses for up to ~4
    minutes (8 loads of up to 25 s). It is also replaced when it has died
    (killed, out of memory), and a read that reached nothing because it had
    is done once more."""

    RECYCLE_AFTER_S = 300

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.crawler = None
        self.started = 0.0
        self._start()

    def _start(self):
        from crawl4ai import AsyncWebCrawler, BrowserConfig
        self.crawler = AsyncWebCrawler(config=BrowserConfig(headless=True, verbose=False))
        self.loop.run_until_complete(self.crawler.start())
        self.started = time.monotonic()

    def _stop(self):
        try:
            self.loop.run_until_complete(self.crawler.close())
        except Exception:
            logger.exception('[MGMT] closing the shared browser failed')

    def _restart(self, why: str):
        logger.info(f'[MGMT] Restarting the shared browser: {why}')
        self._stop()
        self._start()

    def alive(self) -> bool:
        """False once the browser process has gone. A crawl4ai whose layout
        hides the browser counts as alive."""
        try:
            browser = self.crawler.crawler_strategy.browser_manager.browser
        except AttributeError:
            return True
        try:
            return browser is None or browser.is_connected()
        except Exception:
            return False

    def _run(self, website, override, known_urls, exclude, deadline, proxy_url='') -> TeamPages:
        return self.loop.run_until_complete(gather_team_pages(
            website, override, known_urls, crawler=self.crawler, exclude=exclude, deadline=deadline,
            proxy_url=proxy_url))

    def gather(self, website: str, override: str = '', known_urls=None, exclude=None,
               deadline: Optional[float] = None, proxy_url: str = '') -> TeamPages:
        """`proxy_url`: this company's egress proxy or ''. It goes on the
        read's run configs, never on the shared browser, so it reaches the
        company's own Playwright context only (see _run_configs)."""
        if not self.alive():
            self._restart('it had died')
        elif time.monotonic() - self.started > self.RECYCLE_AFTER_S:
            self._restart('due for replacement')
        result = self._run(website, override, known_urls, exclude, deadline, proxy_url)
        if not result.reached_site and not self.alive():
            self._restart('it died during a read')
            result = self._run(website, override, known_urls, exclude, deadline, proxy_url)
        return result

    def close(self):
        try:
            self._stop()
        finally:
            self.loop.close()
