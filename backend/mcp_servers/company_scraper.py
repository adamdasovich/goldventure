"""
Company Auto-Population Scraper
Uses Crawl4AI to automatically extract comprehensive company information from mining company websites.
"""

import asyncio
import html
import logging
import re
import sys
import unicodedata
import requests
from urllib.parse import urljoin, urlparse
from typing import Dict, List, Optional, Any, Tuple
from datetime import datetime
from bs4 import BeautifulSoup
from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig
from core.security_utils import check_url_safety as is_safe_url
# The project-name rules every Project writer shares (see the PROJECT WRITE
# RULES block there). claude_validator imports this module only inside
# functions, so there is no import cycle.
from core.claude_validator import project_name_rejection_reason, tidy_project_name
# Shared with website_crawler deliberately. The two scrapers are otherwise
# independent (see CLAUDE.md), but both had to infer a year for dates published
# without one, and both got it wrong the same way. One implementation so the
# next fix cannot land in only half the codebase.
from mcp_servers.website_crawler import infer_year_for_month_day
# Same reasoning (2026-10-24): the host-anchored media filter, the numeric
# date parser with its range checks, and the capped aiohttp body read.
from mcp_servers.website_crawler import is_media_coverage_url, parse_date_comprehensive, _read_json_capped

logger = logging.getLogger(__name__)

# Fix Windows console encoding
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')


# ============================================================================
# THE COMPANY'S LOGO
#
# The selectors below, '[class*="logo"] img' above all, also match the images
# cookie-consent plugins and ad tags put in a page. On 2026-12-01 13 companies
# had one stored as their logo (11 the GDPR Cookie Compliance plugin's
# gdpr-logo.png, a doubleclick tracking pixel, CookieLawInfo's "revisit"
# icon), shown on their profiles, the Core Shack card and /forums; they were
# cleared that day (backup /root/gdpr_logos_backup_2026_12_01.json). The logo
# is only written at onboarding, so this is where it is kept out.
# ============================================================================

LOGO_SELECTORS = [
    'header img[src*="logo"]', '.logo img', 'img.logo',
    'header img', '[class*="logo"] img', 'a.navbar-brand img',
]

# Hosts that serve no company's logo: ad and analytics tags (their
# pixels) and consent-banner vendors.
_NOT_A_LOGO_HOST = re.compile(
    r'(?:^|\.)(?:doubleclick\.net|googleadservices\.com|google-analytics\.com'
    r'|googletagmanager\.com|cookielaw\.org|onetrust\.com|cookiebot\.com'
    r'|iubenda\.com|termly\.io|osano\.com|consentmanager\.net)$',
    re.IGNORECASE,
)
# A consent plugin's own folder (WordPress: /wp-content/plugins/
# gdpr-cookie-compliance/..., /plugins/cookie-law-info/...). The path only,
# never the host or any folder: a company at cookie-creek-gold.com, or a
# logo under /consent-gold/, is not one (code review, 2026-12-01).
_CONSENT_PLUGIN_PATH = re.compile(r'/plugins/[^/]*(?:gdpr|cookie|consent)', re.IGNORECASE)
# A tracking pixel by its own name (/pixel, /pixel.gif, /pixel/...), not
# /img/pixel-ridge-logo.png.
_PIXEL_PATH = re.compile(r'/pixel(?:\.(?:gif|png|jpe?g))?(?:/|$)', re.IGNORECASE)
# A consent banner around the image (id, class or alt): the plugin's own
# markup, e.g. <div id="moove_gdpr_cookie_info_bar">.
_CONSENT_MARKUP = re.compile(r'gdpr|cookie|consent', re.IGNORECASE)
# How far up the tree a banner is looked for. Not to <body>: some themes put
# a "cookies-accepted" class there, which would reject every image.
_CONSENT_DEPTH = 6


def _image_src(element) -> str:
    """The image's address. A lazy-loaded image carries a data: placeholder
    in src and the real address in data-src (or data-lazy-src)."""
    src = (element.get('src') or '').strip()
    if not src or src.lower().startswith('data:'):
        src = (element.get('data-src') or element.get('data-lazy-src') or '').strip()
    return src


def is_not_a_logo(url: str, element=None) -> bool:
    """True for an image that cannot be the company's logo: no address, an
    inline data: image, a consent plugin's badge, an ad or analytics pixel,
    or an image inside a cookie / consent banner."""
    if not url or url.lower().startswith('data:'):
        return True
    parts = urlparse(url)
    host = (parts.hostname or '').lower()
    path = parts.path or ''
    if _NOT_A_LOGO_HOST.search(host):
        return True
    if host.endswith('facebook.com') and path.rstrip('/') == '/tr':
        return True
    if _CONSENT_PLUGIN_PATH.search(path) or _PIXEL_PATH.search(path):
        return True
    if element is not None:
        node, depth = element, 0
        while node is not None and depth <= _CONSENT_DEPTH:
            if getattr(node, 'name', None) in ('body', 'html', '[document]'):
                break
            if hasattr(node, 'get'):
                ident = ' '.join([
                    node.get('id') or '',
                    ' '.join(node.get('class') or []),
                    node.get('alt') or '' if node is element else '',
                ])
                if _CONSENT_MARKUP.search(ident):
                    return True
            node, depth = node.parent, depth + 1
    return False


def pick_logo(soup, base_url: str) -> Optional[str]:
    """The page's logo: LOGO_SELECTORS in order, and in each the first image
    is_not_a_logo lets through (until 2026-12-01 the first match of each,
    whatever it was). None when nothing qualifies."""
    for selector in LOGO_SELECTORS:
        for element in soup.select(selector):
            src = _image_src(element)
            if not src:
                continue
            url = urljoin(base_url, src)
            if is_not_a_logo(url, element):
                continue
            return url
    return None


# ============================================================================
# CHECKED HTTP FETCHES
#
# The scraper probes URLs taken off company pages with `requests` (does this
# link serve a PDF? what is in the stock-quote iframe?). Until 2026-10-24 those
# followed redirects unchecked and read bodies whole, so a hostile page could
# point them at an internal address via a 302, or hand back gigabytes. Every
# hop is validated here and bodies are capped. Synchronous on purpose: the
# async callers run them through asyncio.to_thread.
# ============================================================================

_PROBE_HEADERS = {'User-Agent': 'Mozilla/5.0'}
_PROBE_MAX_REDIRECTS = 5
_IFRAME_MAX_BYTES = 1024 * 1024


# An address as a contact field holds it (2026-12-11). The domain's last
# label is letters in one case or Capitalised, so a word glued on after it
# ("info@getchellgold.comPhone", "IR@bigridgegold.comTel") or digits
# ("info@southpacificmetals.ca604") fail the whole match; 14 active companies'
# stored addresses were text run together like that, two of them in the
# December badge emails' drafts.
_EMAIL = re.compile(
    r'[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.(?:[a-z]{2,}|[A-Z]{2,}|[A-Z][a-z]+)')
# Candidates in page text read with a separator between elements; the
# boundaries keep a neighbouring word or number off either end.
_EMAIL_IN_TEXT = re.compile(
    r'(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?![A-Za-z0-9-])')


def clean_email(raw: str) -> str:
    """The one address a mailto: value or a text match holds, or '' when it
    is not one: URL escapes undone ('ir@...com%20'), the first of a list
    ('info@..., robl@...'), a trailing full stop off."""
    from urllib.parse import unquote
    text = unquote(raw or '').strip()
    for part in re.split(r'[,;\s]+', text):
        part = part.strip().strip('.<>()[]"\'')
        if part and _EMAIL.fullmatch(part):
            return part
    return ''


def _same_host(netloc_a: str, netloc_b: str) -> bool:
    """Case-insensitive host comparison that treats www.x.com and x.com as one."""
    def fold(netloc: str) -> str:
        host = (netloc or '').lower().strip()
        return host[4:] if host.startswith('www.') else host
    a, b = fold(netloc_a), fold(netloc_b)
    return bool(a) and a == b


def _get_checked(url: str, timeout: int = 10) -> Optional[requests.Response]:
    """A streaming GET of `url`, each redirect hop passed through is_safe_url.
    Returns the open response at the final hop (caller closes), or None."""
    current = url
    for _ in range(_PROBE_MAX_REDIRECTS + 1):
        if not is_safe_url(current):
            logger.debug(f"[FETCH] refused unsafe URL {current[:120]}")
            return None
        resp = requests.get(current, headers=_PROBE_HEADERS, stream=True,
                            timeout=timeout, allow_redirects=False)
        location = resp.headers.get('Location')
        if resp.is_redirect and location:
            resp.close()
            current = urljoin(current, location)
            continue
        return resp
    return None


def _probe_pdf(url: str, timeout: int = 10) -> Tuple[bool, str]:
    """(serves a PDF, final URL) for a link without a .pdf extension.
    Reads ten bytes at most; never raises on a refused or failed fetch."""
    try:
        resp = _get_checked(url, timeout)
    except Exception as e:
        logger.debug(f"[FETCH] probe failed {url}: {e}")
        return False, url
    if resp is None:
        return False, url
    try:
        content_type = resp.headers.get('Content-Type', '').lower()
        is_pdf = 'application/pdf' in content_type
        if not is_pdf and resp.status_code == 200:
            is_pdf = resp.raw.read(10).startswith(b'%PDF')
        return is_pdf, resp.url
    except Exception as e:
        logger.debug(f"[FETCH] probe failed {url}: {e}")
        return False, url
    finally:
        resp.close()


def _fetch_text_capped(url: str, timeout: int = 5, limit: int = _IFRAME_MAX_BYTES) -> Optional[str]:
    """Body of a 200 at `url` as text, or None if refused, failed or over `limit`."""
    resp = _get_checked(url, timeout)
    if resp is None:
        return None
    try:
        if resp.status_code != 200:
            return None
        chunks, size = [], 0
        for chunk in resp.iter_content(65536):
            size += len(chunk)
            if size > limit:
                logger.debug(f"[FETCH] {url[:120]} over {limit} bytes, dropped")
                return None
            chunks.append(chunk)
        return b''.join(chunks).decode(resp.encoding or 'utf-8', errors='replace')
    finally:
        resp.close()


# ============================================================================
# COMMODITY AND LOCATION SCORING
#
# Both used to be "first hit from a fixed-order list, anywhere on the page":
#
#     for loc in ['Canada', 'USA', 'Mexico', 'Peru', ...]:
#         if loc.lower() in page_text.lower(): location = loc; break
#
# So a footer address or a TSX listing note decided the location, and 'Canada'
# won because it sat first. Rio Silver's Peruvian projects were labelled
# Canada. Commodity had the identical flaw with 'gold' first, which tagged
# Skyharbour -- an Athabasca uranium company -- as gold.
#
# These score by weight of evidence instead: count how often each candidate is
# actually mentioned and take the strongest, with assay notation ("g/t Au",
# "% U3O8") counted heavily because it is unambiguous in a way prose is not.
# Return None rather than guessing when nothing stands out.
# ============================================================================

# Full-word mentions. Deliberately no bare chemical symbols: \bag\b and \bau\b
# match German company suffixes and stray initials often enough to matter.
#
# Keys are Project.COMMODITY_TYPES keys. They used to be 'moly', 'pgm' and
# 'ree', which the model does not define, so a project tagged with them fell
# outside the companies filter. With the name guessers' codes, 16 projects
# held such a code on 2026-09-28.
_COMMODITY_WORDS = {
    'gold': ['gold'],
    'silver': ['silver'],
    'copper': ['copper'],
    'zinc': ['zinc'],
    'lead': ['galena'],
    'nickel': ['nickel'],
    'lithium': ['lithium', 'spodumene'],
    'uranium': ['uranium'],
    'cobalt': ['cobalt'],
    'molybdenum': ['molybdenum'],
    'graphite': ['graphite'],
    'manganese': ['manganese'],
    'vanadium': ['vanadium'],
    'tin': ['cassiterite'],
    'tungsten': ['tungsten', 'scheelite'],
    # These three were missing: NioBay's "Crevier niobium and tantalum
    # project" scored nothing at all.
    'antimony': ['antimony', 'stibnite'],
    'niobium': ['niobium', 'pyrochlore'],
    'tantalum': ['tantalum', 'tantalite'],
    'platinum': ['platinum', 'palladium'],
    # 'ree' as a word: "REE-Niobium" (Bandito) carried no other rare-earth term.
    'rare_earths': ['rare earth', 'rare earths', 'rare-earth', 'ree', 'rees',
                    'neodymium', 'praseodymium', 'dysprosium', 'terbium'],
}

# Assay and grade notation. Strong evidence: nobody writes "g/t Au" casually.
# Metal-equivalent grades (CuEq, AuEq) count for their metal: Element 29's
# Elida reads "0.58% CuEq (0.44% Cu, 0.04% Mo, 4.09 g/t Ag)", and without the
# CuEq form the silver grade outscored copper on a copper porphyry.
_COMMODITY_ASSAY = {
    'gold': [r'g/t\s*au(?:eq)?\b', r'\bg/t\s*gold\b', r'\boz\s*au\b', r'\bau(?:eq)?\s*g/t\b'],
    'silver': [r'g/t\s*ag(?:eq)?\b', r'\bag(?:eq)?\s*g/t\b', r'\boz\s*ag\b'],
    'copper': [r'%\s*cu(?:eq)?\b', r'\bcu(?:eq)?\s*%'],
    'zinc': [r'%\s*zn(?:eq)?\b', r'\bzn(?:eq)?\s*%'],
    'lead': [r'%\s*pb\b', r'\bpb\s*%'],
    'nickel': [r'%\s*ni(?:eq)?\b', r'\bni(?:eq)?\s*%'],
    'lithium': [r'%\s*li2o\b', r'li\s*2\s*o', r'\bppm\s*li\b'],
    'uranium': [r'%\s*e?u3o8\b', r'u\s*3\s*o\s*8', r'\bppm\s*u\b'],
    'cobalt': [r'%\s*co\b'],
    'molybdenum': [r'%\s*mo(?:s2)?\b'],
    'antimony': [r'%\s*sb\b'],
    'tungsten': [r'%\s*wo3\b'],
    'niobium': [r'\bnb\s*2\s*o\s*5\b'],
    'tantalum': [r'\bta\s*2\s*o\s*5\b'],
    'rare_earths': [r'%\s*treo\b', r'\btreo\b'],
}

ASSAY_WEIGHT = 3
MIN_COMMODITY_SCORE = 2


def score_commodity(page_text: str, emphasis_text: str = '') -> Optional[str]:
    """Dominant commodity on a page, or None when the evidence is thin.

    `emphasis_text` (title, h1) is counted twice: a project page names its
    commodity up top, while the body may mention neighbours and comparisons.

    A tie goes to the metal named first, emphasis before body -- the industry
    orders a project's metals by importance. It used to go to whichever came
    first in _COMMODITY_WORDS, so SEGO's Granby, a copper-gold porphyry with
    four mentions of each, came out gold.
    """
    if not page_text:
        return None
    body = page_text.lower()
    emphasis = (emphasis_text or '').lower()

    scores = {}
    patterns = {}
    for commodity, words in _COMMODITY_WORDS.items():
        score = 0
        word_patterns = [r'\b' + re.escape(w) + r'\b' for w in words]
        for pattern in word_patterns:
            score += len(re.findall(pattern, body))
            score += 2 * len(re.findall(pattern, emphasis))
        for pat in _COMMODITY_ASSAY.get(commodity, []):
            score += ASSAY_WEIGHT * len(re.findall(pat, body))
        if score:
            scores[commodity] = score
            patterns[commodity] = word_patterns + _COMMODITY_ASSAY.get(commodity, [])

    if not scores:
        return None
    best_score = max(scores.values())
    if best_score < MIN_COMMODITY_SCORE:
        return None
    leaders = [c for c, s in scores.items() if s == best_score]
    if len(leaders) == 1:
        return leaders[0]

    combined = emphasis + '\n' + body

    def first_mention(commodity):
        hits = [m.start() for m in (re.search(p, combined) for p in patterns[commodity]) if m]
        return min(hits) if hits else len(combined)

    return min(leaders, key=first_mention)


# Subnational regions mapped to the country they belong to. The country column
# previously held values like "Nevada" and "Ontario" -- 39 and 26 rows -- which
# made country filtering meaningless.
_REGION_TO_COUNTRY = {
    # Canada
    'ontario': 'Canada', 'quebec': 'Canada', 'québec': 'Canada',
    'british columbia': 'Canada', 'alberta': 'Canada', 'saskatchewan': 'Canada',
    'manitoba': 'Canada', 'yukon': 'Canada', 'nunavut': 'Canada',
    'newfoundland': 'Canada', 'labrador': 'Canada', 'nova scotia': 'Canada',
    'new brunswick': 'Canada', 'northwest territories': 'Canada',
    'athabasca basin': 'Canada', 'abitibi': 'Canada', 'golden triangle': 'Canada',
    'red lake': 'Canada', 'timmins': 'Canada', 'matagami': 'Canada',
    # United States
    'nevada': 'USA', 'alaska': 'USA', 'arizona': 'USA', 'colorado': 'USA',
    'idaho': 'USA', 'montana': 'USA', 'utah': 'USA', 'wyoming': 'USA',
    'california': 'USA', 'new mexico': 'USA', 'south dakota': 'USA',
    'carlin trend': 'USA', 'walker lane': 'USA',
    # Mexico
    'chihuahua': 'Mexico', 'sonora': 'Mexico', 'durango': 'Mexico',
    'zacatecas': 'Mexico', 'puebla': 'Mexico', 'oaxaca': 'Mexico',
    'guerrero': 'Mexico', 'sinaloa': 'Mexico',
    # Elsewhere
    'western australia': 'Australia', 'queensland': 'Australia',
    'new south wales': 'Australia', 'northern territory': 'Australia',
    'atacama': 'Chile', 'antofagasta': 'Chile',
}

_COUNTRIES = [
    'Canada', 'USA', 'United States', 'Mexico', 'Peru', 'Chile', 'Argentina',
    'Brazil', 'Colombia', 'Ecuador', 'Bolivia', 'Guyana', 'Suriname',
    'Australia', 'Ghana', 'Mali', 'Burkina Faso', 'Tanzania', 'Zambia',
    'South Africa', 'Namibia', 'Botswana', 'Morocco', 'Finland', 'Sweden',
    'Norway', 'Spain', 'Portugal', 'Ireland', 'Serbia', 'Turkey', 'Kazakhstan',
    'Mongolia', 'Indonesia', 'Philippines', 'Papua New Guinea', 'Fiji',
    # Accented, as the country writes it. Matching folds accents, so "Cote
    # d'Ivoire" in page text still counts; the stored spelling had drifted
    # between the two (4 rows vs 2 on 2026-09-28).
    'Cambodia', 'Laos', 'Nigeria', 'Côte d\'Ivoire', 'Senegal', 'Guinea',
]


def _fold_place(text: str) -> str:
    """Lower-case, accents and curly apostrophes removed, for place matching."""
    text = unicodedata.normalize('NFKD', text or '')
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return text.replace('’', "'").lower()


# Folded once. 'quebec' and 'québec' collapse to one key here, so a page
# mention is not counted twice.
_FOLDED_REGIONS = {_fold_place(region): country for region, country in _REGION_TO_COUNTRY.items()}
_FOLDED_COUNTRIES = {
    _fold_place(country): ('USA' if country == 'United States' else country)
    for country in _COUNTRIES
}


def score_location(page_text: str, emphasis_text: str = '') -> Optional[str]:
    """Most-supported COUNTRY on a page, or None.

    Subnational names count toward their country, so "Nevada" three times and
    "USA" once resolves to USA rather than storing a state in a country column.
    """
    if not page_text:
        return None
    body = _fold_place(page_text)
    emphasis = _fold_place(emphasis_text or '')

    scores = {}

    def add(country, n):
        if n:
            scores[country] = scores.get(country, 0) + n

    for folded, country in _FOLDED_COUNTRIES.items():
        pattern = r'\b' + re.escape(folded) + r'\b'
        n = len(re.findall(pattern, body)) + 2 * len(re.findall(pattern, emphasis))
        add(country, n)

    for region, country in _FOLDED_REGIONS.items():
        pattern = r'\b' + re.escape(region) + r'\b'
        n = len(re.findall(pattern, body)) + 2 * len(re.findall(pattern, emphasis))
        add(country, n)

    if not scores:
        return None
    return max(scores.items(), key=lambda kv: kv[1])[0]


_NOT_A_PLACE = {
    'unknown', 'n/a', 'na', 'none', 'null', 'tbd', '-', '--', 'not specified',
    'not captured', 'not available',
}
_COUNTRY_ALIASES = {
    'us': 'USA', 'u.s': 'USA', 'u.s.a': 'USA', 'united states of america': 'USA',
    'ivory coast': "Côte d'Ivoire", 'png': 'Papua New Guinea',
}
# Words that may sit around place names without making the string something
# else: "Province of Quebec", "State of Nevada".
_PLACE_FILLER = r'\b(?:the|of|and|province|state|territory|region|district|near)\b'


def normalize_country(value, keep_unknown: bool = True) -> str:
    """Canonical country for a location string written to Project.country.

    "Nevada" -> "USA", "Ontario, Canada" -> "Canada", "Cote d'Ivoire" ->
    "Côte d'Ivoire", "Unknown" -> "". A string that is not recognisably a
    place is returned as given when `keep_unknown`, else ''.
    """
    text = re.sub(r'\s+', ' ', str(value or '')).strip(' .,;')
    if not text:
        return ''
    folded = _fold_place(text).strip(' .')
    if folded in _NOT_A_PLACE:
        return ''
    if folded in _COUNTRY_ALIASES:
        return _COUNTRY_ALIASES[folded]
    if folded in _FOLDED_COUNTRIES:
        return _FOLDED_COUNTRIES[folded]
    if folded in _FOLDED_REGIONS:
        return _FOLDED_REGIONS[folded]

    # Composites -- "Nevada, USA", "Ontario Canada", "Red Lake, Ontario" --
    # resolve by weight of mention, but only when nothing else is in the
    # string: "Peru Gold" is not a location.
    residue = folded
    for place in sorted(list(_FOLDED_COUNTRIES) + list(_FOLDED_REGIONS), key=len, reverse=True):
        residue = re.sub(r'\b' + re.escape(place) + r'\b', ' ', residue)
    residue = re.sub(_PLACE_FILLER, ' ', residue)
    if residue != folded and not re.search(r'[a-z]{2,}', residue):
        found = score_location(text)
        if found:
            return found
    return text if keep_unknown else ''

# ---------------------------------------------------------------------------
# Company name cleanup
#
# The name is taken from the homepage <title>, which is written for humans and
# search engines, not for us. Fifteen live companies had to be repaired by hand
# on 2026-08-25 because the raw title went straight into the database and from
# there into the <h1>, <title>, meta description, JSON-LD and the URL slug:
#
#   "Rokmaster Resources Website"
#   "Waratah Minerals - ASX:WTM"
#   "Nouveau Monde Graphite >> Solutions zero-carbone(tm)"
#   "GR Silver Mining (GRSL)"
#   "LAHONTAN GOLD CORP"
#
# clean_company_name() is deliberately conservative: it only removes material
# it can positively identify as page furniture. It is validated against every
# name already in the database, and must be a no-op on all of them.
# ---------------------------------------------------------------------------

# Separators sites put between their name and a tagline. Ordered longest-first
# so " - " is tried before a bare hyphen.
_NAME_SEPARATORS = [
    '|', '»', '«', '‹', '›', '•', '·', '≫', '≪', '—', '–',
    ' -- ', ' - ', ':: ', ': ',
]

# A hyphen glued to the preceding word but followed by a space, as in
# "Blackrock Silver- Silver, Gold & Lithium Exploration".
_GLUED_HYPHEN = re.compile(r'(?<=\w)-\s+')

# Page furniture that is not part of any company name.
_FURNITURE_WORDS = {
    'home', 'homepage', 'website', 'web site', 'official website',
    'official site', 'welcome', 'index', 'main', 'menu', 'overview',
    'landing page', 'site',
}

# A trailing exchange listing, e.g. "ASX:WTM", "(TSXV: ABC)", "- TSX.V:RKR".
_LISTING_TAIL = re.compile(
    r'[\s\-–—•·|,]*\(?\b(?:TSXV|TSX\.?V?|CSE|CNSX|ASX|NYSE(?:\s*American)?|NASDAQ|'
    r'OTCQB|OTCQX|OTC|LSE|AIM|FSE|FRA)\s*[:.]\s*[A-Z0-9.]{1,8}\)?\s*$',
    re.IGNORECASE,
)

# A bare trailing ticker in brackets, e.g. "(GRSL)", "(MAX.V)".
_PAREN_TICKER = re.compile(r'\s*\(\s*[A-Z]{1,6}(?:\.[A-Z]{1,3})?\s*\)\s*$')

# A truncated listing left dangling, e.g. 'Galway Metals Inc. (TSX.V'.
_UNCLOSED_BRACKET = re.compile(r'\s*\([^()]*$')

# Trademark and copyright marks.
_SYMBOLS = re.compile(r'[™®©℠]')

# Strong corporate suffixes -- the surest sign a fragment is the real name.
_CORPORATE = (
    'corp', 'corporation', 'inc', 'incorporated', 'ltd', 'limited',
    'llc', 'plc', 'company', 'co.',
)
# Sector words: suggestive but far weaker than a corporate suffix.
_SECTOR = (
    'resources', 'metals', 'mining', 'minerals', 'exploration', 'ventures',
    'holdings', 'group', 'energy', 'capital', 'royalt',
)
_COMMODITY = (
    'gold', 'silver', 'copper', 'nickel', 'lithium', 'uranium', 'cobalt',
    'graphite', 'zinc', 'platinum', 'potash', 'antimony', 'tungsten',
)
# Marketing language -- a fragment containing this is a tagline, not a name.
_TAGLINE_WORDS = (
    'unlocking', 'discovering', 'exploring', 'developing', 'building',
    'focused on', 'leading', 'premier', 'innovative', 'potential',
    'opportunity', 'future', 'investment in', 'investing in', 'committed to',
    'creating', 'delivering', 'advancing', 'powering', 'solutions',
    'next generation', 'welcome to',
)


def _is_acronym(word: str) -> bool:
    """A ticker-like token that should keep its capitals (BWR, NMG, STLLR)."""
    stripped = re.sub(r'[^A-Za-z]', '', word)
    return len(stripped) <= 3 or not re.search(r'[AEIOUaeiou]', stripped)


def _link_label(link) -> str:
    """
    Recover a label for an anchor that has no text of its own.

    Mining sites routinely link their projects as image cards, so the anchor
    wraps an <img> and `get_text()` is empty. Chesapeake Gold links both of its
    projects that way -- the homepage carries /metates/ and /lucy-project/, and
    nav extraction dropped both for having no text, so project discovery fell
    back to guessing /projects/ and /project/ and found nothing.

    The alt text is usually better than any visible label would have been:
    "Lucy gold project in Sinaloa, Mexico" names the commodity and the country
    as well as the project.

    Falls back to the URL slug last, and never to a file download.
    """
    for attr in ('title', 'aria-label'):
        value = (link.get(attr) or '').strip()
        if value:
            return value

    img = link.find('img')
    if img:
        alt = (img.get('alt') or '').strip()
        if alt:
            return alt

    path = urlparse(link.get('href', '') or '').path.rstrip('/')
    slug = path.split('/')[-1] if path else ''
    if slug and '.' not in slug:
        return slug.replace('-', ' ').replace('_', ' ')
    return ''


def _strip_furniture(text: str) -> str:
    """Remove trailing listings, bracketed tickers and nav words, repeatedly."""
    prev = None
    while prev != text:
        prev = text
        text = _LISTING_TAIL.sub('', text).strip()
        text = _PAREN_TICKER.sub('', text).strip()
        # Trailing furniture word, with or without a separator in front.
        lowered = text.lower()
        for word in sorted(_FURNITURE_WORDS, key=len, reverse=True):
            for joiner in (' - ', ' | ', ' ', ''):
                tail = joiner + word
                if joiner and lowered.endswith(tail):
                    text = text[: -len(tail)].strip(' -|–—:·•')
                    break
                if not joiner and lowered.endswith(' ' + word):
                    text = text[: -(len(word) + 1)].strip(' -|–—:·•')
                    break
            lowered = text.lower()
    return text


def _score_name_part(part: str, is_first: bool) -> int:
    """How likely this fragment of a <title> is the company name."""
    low = part.lower()
    score = 0
    if any(f' {k}' in f' {low}' for k in _CORPORATE):
        score += 10
    if any(k in low for k in _SECTOR):
        score += 3
    if any(k in low for k in _COMMODITY):
        score += 1
    if any(k in low for k in _TAGLINE_WORDS):
        score -= 6
    # Real names are short. Taglines run on.
    if len(part) < 30:
        score += 2
    elif len(part) > 45:
        score -= 2
    # A sentence fragment ("... in British Columbia") is prose, not a name.
    if re.search(r'\b(?:in|for|across|throughout|with)\b', low):
        score -= 2
    if is_first:
        score += 1
    return score


def clean_company_name(raw: str) -> str:
    """
    Reduce a homepage <title> to the company name.

    Returns the input unchanged when nothing is confidently identifiable as
    furniture -- a slightly long name is much cheaper than a mangled one.
    """
    if not raw:
        return ''

    text = _SYMBOLS.sub('', raw).replace('\u00a0', ' ')
    text = re.sub(r'\s+', ' ', text).strip()
    text = _strip_furniture(text)

    # An unclosed trailing bracket is a truncated listing, e.g.
    # 'Trident Resources Corp (TSX-V: ROCK'. Drop it before the separator
    # split runs, or the ': ' split keeps the dangling bracket.
    text = _UNCLOSED_BRACKET.sub('', text).strip()

    # Normalise a glued hyphen so the separator split can see it.
    text = _GLUED_HYPHEN.sub(' - ', text)

    parts = None
    for sep in _NAME_SEPARATORS:
        if sep in text:
            candidates = [p.strip() for p in text.split(sep) if p.strip()]
            if len(candidates) >= 2:
                parts = candidates
                break

    if parts:
        best = max(
            parts,
            key=lambda p: (_score_name_part(p, p == parts[0]), -parts.index(p)),
        )
        # Only accept the split if it actually improved things.
        if _score_name_part(best, best == parts[0]) > 0:
            text = best

    text = _strip_furniture(text).strip(' -|–—:·•,')

    # SHOUTED names ("LAHONTAN GOLD CORP") come from a styled logo or header.
    # Short all-caps tokens are acronyms and are left alone.
    words = text.split()
    if len(words) >= 2 and text == text.upper() and re.search(r'[A-Z]{2}', text):
        text = ' '.join(w if _is_acronym(w) else w.capitalize() for w in words)

    return text.strip()


# ---------------------------------------------------------------------------
# Whose listing a ticker is
# ---------------------------------------------------------------------------

# A listing written right after an issuer's name is that issuer's: a bio
# ("Past CEO of Vizsla Copper Corp. (TSXV: VCU)"), a peer table, a partner.
# Karus Mining's homepage (2026-12-03) gives its own listing in its title and
# footer (CSE: KARU) and five other issuers' in its management bios; the
# whole-page search tried TSXV before CSE, took Vizsla Copper's, and the
# onboarding then answered with Vizsla Copper, the company holding VCU. The
# name is the run of capitalised words just before the listing (an opening
# bracket between them is fine), and it must end in a word an issuer's name
# ends in, so "Listed (TSXV: ABC)" names nobody.
_LISTING_OWNER = re.compile(
    r"((?:[A-Z0-9][^\s(),;:|\[\]]*\s+){0,5}[A-Z0-9][^\s(),;:|\[\]]*)[\s(\[]*$"
)
_ISSUER_NAME_ENDINGS = frozenset({
    'corp', 'corporation', 'inc', 'incorporated', 'ltd', 'limited', 'llc', 'plc',
    'co', 'company', 'group', 'holdings', 'resources', 'resource', 'metals',
    'metal', 'mining', 'mines', 'minerals', 'mineral', 'exploration',
    'explorations', 'ventures', 'royalties', 'royalty', 'capital', 'energy',
    'gold', 'silver', 'copper', 'uranium', 'lithium', 'nickel', 'zinc',
    'cobalt', 'graphite', 'discoveries', 'developments', 'industries',
})


def listing_owner(text: str, start: int) -> str:
    """The issuer name written right before the listing at text[start:]
    ("Vizsla Copper Corp." before "(TSXV: VCU)"), or ''."""
    tail = (text or '')[max(0, start - 150):start]
    match = _LISTING_OWNER.search(tail)
    if not match:
        return ''
    name = match.group(1).strip()
    last = re.sub(r'[^a-z]', '', name.split()[-1].lower())
    return name if last in _ISSUER_NAME_ENDINGS else ''


def other_issuers_listing(text: str, start: int, company_name: str) -> str:
    """The other issuer's name when the listing at text[start:] is written
    right after a name that is not `company_name`'s (names_agree, the share
    count refresh's issuer test); '' when the name before it is ours, when
    no name is written there, and when our own name is not known."""
    if not company_name:
        return ''
    owner = listing_owner(text, start)
    if not owner:
        return ''
    from core.tasks_share_counts import names_agree
    return '' if names_agree(company_name, owner) else owner


# ---------------------------------------------------------------------------
# Company description validation
# ---------------------------------------------------------------------------

_BIO_VERBS = (
    r'(?:continues|brings|has|is|was|serves|served|joined|leads|led|holds|held|'
    r'spent|worked|oversaw|managed|built|established|founded|pioneered)'
)
# Case-SENSITIVE on the name. These ran with re.IGNORECASE, which turned
# "[A-Z][a-z]+ [A-Z][a-z]+ is" into "any two words, then is", so an opening
# like "Alaska Silver is a mineral exploration company" was discarded as a
# person's biography.
_BIO_START = re.compile(r'^([A-Z][a-z]+)\s+([A-Z][a-z]+)\s+' + _BIO_VERBS + r'\b')
_BIO_START_HONORIFIC = re.compile(
    r'^(?:[Mm]rs?|[Mm]s|[Dd]r)\.\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\s+'
    r'(?:continues|brings|has|is|was|serves)\b'
)
_BIO_START_INITIAL = re.compile(
    r'^[A-Z][a-z]+\s+[A-Z]\.\s+[A-Z][a-z]+\s+(?:continues|brings|has|is|was|serves)\b'
)
# A leading pair containing one of these is a company, a place-and-metal name
# or a pronoun phrase ("The Company is"), not a person.
_COMPANY_WORDS = {
    'gold', 'silver', 'copper', 'nickel', 'lithium', 'uranium', 'zinc', 'cobalt',
    'graphite', 'metal', 'metals', 'mining', 'mines', 'mineral', 'minerals',
    'resource', 'resources', 'energy', 'exploration', 'ventures', 'royalty',
    'royalties', 'capital', 'corp', 'corporation', 'inc', 'ltd', 'limited',
    'group', 'holdings', 'critical', 'battery', 'rare', 'precious', 'platinum',
    'palladium', 'vanadium', 'tungsten', 'antimony', 'iron', 'potash',
    'diamonds', 'the', 'our', 'this', 'we', 'company',
}
_DESCRIPTION_GARBAGE = [
    'page not found', '404', 'sorry', 'apologies',
    "can't find", "cannot find", 'check your spelling',
    "couldn't find", "could not find", 'the page you were looking for',
    'use the navigation', 'explore other pages', 'page does not exist',
    'this page has been moved', 'page has been removed',
    'chairman ceo cfo', 'ceo cfo', 'director director',
    'president vice president', 'corporate secretary',
    'click here to', 'go back to', 'return to homepage',
    'sign-up to follow', 'subscribe to', 'newsletter sign up',
    # Bio indicators
    'years of experience', 'his career', 'her career', 'his expertise', 'her expertise',
    'previously served as', 'before joining', 'prior to joining', 'background includes',
    # Technical/geological content (drill results, resource estimates)
    'block model', 'exploration target', 'drill program', 'drill hole',
    'g/t ag', 'g/t au', 'g/t zn', 'g/t cu', 'g/t pb',  # grades
    'mineral resource', 'ore reserves', 'jorc', 'ni 43-101', 'ni43-101',
    'inferred resource', 'indicated resource', 'measured resource',
    'tonnes @', 'mt @', 'zneq', 'aueq', 'ageq', 'cueq',  # equiv grades
    'omnigeo', 'intercept', 'assay', 'mineralization',
]


def _starts_like_a_bio(desc: str, company_name: str = '') -> bool:
    if _BIO_START_HONORIFIC.search(desc) or _BIO_START_INITIAL.search(desc):
        return True
    match = _BIO_START.search(desc)
    if not match:
        return False
    first, second = match.group(1), match.group(2)
    if first.lower() in _COMPANY_WORDS or second.lower() in _COMPANY_WORDS:
        return False
    # The company's own name opening its own overview.
    if company_name and f'{first} {second}'.lower() in company_name.lower():
        return False
    return True


def is_valid_company_description(desc: str, company_name: str = '') -> bool:
    """True when `desc` reads as a company overview rather than page garbage,
    a person's bio or technical results."""
    if not desc or len(desc) < 50:
        return False
    if _starts_like_a_bio(desc, company_name):
        return False
    desc_lower = desc.lower()
    if any(ind in desc_lower for ind in _DESCRIPTION_GARBAGE):
        return False
    # Check if it looks like a list of roles (many job titles)
    role_words = ['ceo', 'cfo', 'coo', 'director', 'president', 'chairman', 'secretary', 'officer']
    role_count = sum(1 for word in role_words if word in desc_lower)
    if role_count >= 3 and len(desc) < 200:
        return False
    return True


# ---------------------------------------------------------------------------
# Filing types from file names
#
# On 2026-09-28, 10,824 of 17,848 CompanyDocument rows were 'other', most of
# them statements behind a link reading "VIEW" whose only clue is the file
# name: "Q32024_FS.pdf", "MDA-YE-2024.pdf", "2021-aif-vlcl.pdf",
# "2024-01-17-NR-WR.pdf". The phrase checks in _classify_document need
# "quarterly" or "financial" spelled out, and 'q2 ' needs a trailing space
# that "FS-Q2-2025" never has.
#
# Only types that queue no GPU work are assigned here. ni43101, pea and
# presentation create DocumentProcessingJobs on save, so a looser rule for
# those would spend droplet money on misfiled PDFs.
# ---------------------------------------------------------------------------

_FILING_PERIOD = re.compile(
    r'\bq[1-4]\b|\bq[1-4] ?20\d{2}\b|\b20\d{2} ?q[1-4]\b|\bh[12]\b|\binterim\b|\bquarter'
)
_FILING_FINANCIAL = re.compile(
    r'\bmd ?& ?a\b|\bmda\b|\bmdna\b|\bmanagement ?s? discussion\b|\bfinancials?\b'
    r'|\b(?:consolidated|condensed|interim|quarterly|annual|audited|unaudited) statements?\b'
)
# A bare "statement" is financial only beside a quarter: "ESG statement 2023"
# and "proxy statements 2024" also sit among the stored 'other' rows.
_FILING_STATEMENT = re.compile(r'\bstatements?\b')
# "FS" beside a year is also a feasibility study when the name says so in
# other words: "NI_43_101_FS_2023.pdf", "Project-FS-2023.pdf".
_FILING_TECHNICAL = re.compile(
    r'feasib|\b43 101\b|\bni ?43|\btechnical\b|\bpfs\b|\bdfs\b|\bpea\b|\bproject\b'
)
_FILING_ANNUAL = re.compile(r'\baif\b|\bannual information form\b|\bannual report\b')
_FILING_NEWS = re.compile(r'\bnr\b|\bnews release\b|\bpress release\b')


def filing_type_from_filename(text: str) -> str:
    """CompanyDocument.document_type implied by a link's text and URL, or 'other'."""
    from urllib.parse import unquote

    joined = ' '.join(t for t in re.split(r'[^a-z0-9&]+', unquote(text or '').lower()) if t)
    if _FILING_ANNUAL.search(joined):
        return 'annual_report'
    financial = bool(_FILING_FINANCIAL.search(joined)) or bool(
        _FILING_STATEMENT.search(joined) and _FILING_PERIOD.search(joined)
    )
    # "FS" is financial statements beside a period or year, but it is also
    # the usual short form of "feasibility study".
    if not financial and re.search(r'\bfs\b', joined) and not _FILING_TECHNICAL.search(joined) \
            and re.search(r'20\d{2}|\bye\b|annual|\bq[1-4]', joined):
        financial = True
    if financial:
        return 'quarterly_report' if _FILING_PERIOD.search(joined) else 'financial_report'
    if _FILING_NEWS.search(joined):
        return 'news_release'
    return 'other'



class CompanyDataScraper:
    """
    Comprehensive scraper for mining company websites.
    Extracts company info, team members, documents, and news.
    """

    def __init__(self):
        self.base_url = ""
        self.domain = ""
        self.visited_urls = set()
        self.extracted_data = {
            'company': {},
            'people': [],
            'documents': [],
            'news': [],
            'projects': [],
            'contacts': {},
            'social_media': {},
        }
        self.errors = []
        self.scrape_start_time = None
        self.max_scrape_seconds = 480  # 8 minutes default

    def _time_remaining(self) -> float:
        """Returns seconds remaining in time budget, or infinity if not tracking."""
        if not self.scrape_start_time:
            return float('inf')
        elapsed = (datetime.now() - self.scrape_start_time).total_seconds()
        return self.max_scrape_seconds - elapsed

    def _should_continue_scraping(self, section_name: str = "") -> bool:
        """
        Check if we have enough time to continue scraping.
        Logs a message if skipping due to time constraints.
        """
        remaining = self._time_remaining()
        if remaining < 30:  # Less than 30 seconds remaining
            elapsed = (datetime.now() - self.scrape_start_time).total_seconds()
            logger.info(f"[TIME-LIMIT] {elapsed:.0f}s elapsed, skipping {section_name or 'remaining sections'} (need 30s buffer)")
            return False
        return True

    async def scrape_company(
        self,
        website_url: str,
        max_depth: int = 2,
        sections: List[str] = None
    ) -> Dict[str, Any]:
        """
        Main entry point for scraping a company website.

        Args:
            website_url: Company website URL
            max_depth: How deep to crawl
            sections: Specific sections to scrape (None = all)
                     Options: ['homepage', 'about', 'team', 'investors', 'projects', 'news', 'contact']

        Returns:
            Dictionary with extracted data
        """
        if sections is None:
            sections = ['homepage', 'about', 'team', 'investors', 'projects', 'news', 'contact']

        self.base_url = website_url.rstrip('/')
        self.domain = urlparse(website_url).netloc
        self.visited_urls = set()
        self.extracted_data = {
            'company': {},
            'people': [],
            'documents': [],
            'news': [],
            'projects': [],
            'contacts': {},
            'social_media': {},
        }
        self.errors = []

        # Track time budget - Celery task has 600s hard limit, aim to finish in 480s (8 min)
        # to leave buffer for post-processing and database saves
        self.scrape_start_time = datetime.now()
        self.max_scrape_seconds = 480  # 8 minutes max for scraping

        browser_config = BrowserConfig(
            headless=True,
            verbose=False
        )

        # Fast config - reduced delays to fit within time budget
        # With ~50 potential pages, need to keep per-page time low
        crawler_config = CrawlerRunConfig(
            cache_mode="bypass",
            delay_before_return_html=2.0,  # 2 seconds (was 5s - too slow for 50 pages)
            page_timeout=30000,  # 30 second timeout (was 90s - too long for failed pages)
            wait_until="domcontentloaded",
        )

        async with AsyncWebCrawler(config=browser_config) as crawler:
            # 1. Scrape homepage first (gets basic info, nav structure).
            #
            # Unconditional, as the previous comment already claimed it was.
            # It used to be gated on `'homepage' in sections`, so a caller
            # asking only for ['projects'] never fetched the homepage, which is
            # where _nav_links comes from -- making _find_potential_project_urls
            # return nothing and leaving project discovery with only its guessed
            # URLs (/projects/, /project/, /project).
            #
            # Scorpio Gold publishes its ground at /manhattan-district/, linked
            # from the nav. With the gate in place the scraper probed three
            # non-existent URLs and gave up; without it, discovery finds the
            # page. Every other section's URL discovery depends on nav
            # structure the same way, so this must not be optional.
            logger.info(f"[SCRAPE] Scraping homepage: {self.base_url}")
            await self._scrape_homepage(crawler, crawler_config)

            # 2. Find and scrape About/Corporate section
            if ('about' in sections or 'team' in sections) and self._should_continue_scraping('about'):
                about_urls = self._find_section_urls(['about', 'corporate', 'company', 'who-we-are'])
                for url in about_urls[:2]:  # Limit to 2 about pages
                    if not self._should_continue_scraping('about pages'):
                        break
                    logger.info(f"[SCRAPE] Scraping about page: {url}")
                    await self._scrape_about_page(crawler, crawler_config, url)

            # 3. Find and scrape Team/Management section
            if 'team' in sections and self._should_continue_scraping('team'):
                team_urls = self._find_section_urls(['team', 'management', 'leadership', 'board', 'directors', 'executives'])
                for url in team_urls[:3]:  # Limit to 3 team pages
                    if not self._should_continue_scraping('team pages'):
                        break
                    logger.info(f"[SCRAPE] Scraping team page: {url}")
                    await self._scrape_team_page(crawler, crawler_config, url)

            # 4. Find and scrape Investors section
            if 'investors' in sections and self._should_continue_scraping('investors'):
                investor_urls = self._find_section_urls([
                    'investor', 'shareholders', 'financial', 'reports',
                    'presentations', 'presentation',
                    'factsheet', 'fact-sheet', 'fact_sheet',
                ])
                for url in investor_urls[:5]:
                    if not self._should_continue_scraping('investor pages'):
                        break
                    logger.info(f"[SCRAPE] Scraping investor page: {url}")
                    await self._scrape_investor_page(crawler, crawler_config, url)

            # 5. Find and scrape Projects section
            if 'projects' in sections and self._should_continue_scraping('projects'):
                project_urls = self._find_section_urls(['project', 'property', 'properties', 'assets', 'operations', 'exploration'])
                for url in project_urls[:3]:
                    if not self._should_continue_scraping('project pages'):
                        break
                    logger.info(f"[SCRAPE] Scraping projects page: {url}")
                    await self._scrape_projects_page(crawler, crawler_config, url)

                # ENHANCED: Also look for potential project pages in nav_links
                if self._should_continue_scraping('potential projects'):
                    potential_project_urls = self._find_potential_project_urls()
                    for url in potential_project_urls[:5]:
                        if not self._should_continue_scraping('potential project pages'):
                            break
                        if url not in self.visited_urls:
                            logger.info(f"[SCRAPE] Scraping potential project page: {url}")
                            await self._scrape_projects_page(crawler, crawler_config, url)

                # ENHANCED: Scrape project pages found in navigation dropdown menus
                if self._should_continue_scraping('nav dropdown projects'):
                    nav_dropdown_projects = self.extracted_data.get('_nav_dropdown_projects', [])
                    for url in nav_dropdown_projects[:10]:
                        if not self._should_continue_scraping('nav dropdown project pages'):
                            break
                        if url not in self.visited_urls:
                            logger.info(f"[SCRAPE] Scraping nav dropdown project page: {url}")
                            await self._scrape_projects_page(crawler, crawler_config, url)

                # After scraping listing pages, visit individual project detail pages
                if self._should_continue_scraping('project details'):
                    detail_urls_to_visit = []
                    for project in self.extracted_data.get('projects', []):
                        source_url = project.get('source_url', '')
                        if source_url and source_url not in self.visited_urls:
                            path = urlparse(source_url).path.rstrip('/')
                            parts = [p for p in path.split('/') if p]
                            if len(parts) >= 2 and parts[0] in ['projects', 'project', 'properties', 'property']:
                                detail_urls_to_visit.append(source_url)

                    for url in detail_urls_to_visit[:10]:
                        if not self._should_continue_scraping('project detail pages'):
                            break
                        logger.info(f"[SCRAPE] Scraping project detail page: {url}")
                        await self._scrape_projects_page(crawler, crawler_config, url)

            # 6. Find and scrape News section
            if 'news' in sections and self._should_continue_scraping('news'):
                news_urls = self._find_section_urls(['news', 'press', 'media', 'releases'])
                for url in news_urls[:20]:  # Allow more patterns for year-based archives
                    if not self._should_continue_scraping('news pages'):
                        break
                    logger.info(f"[SCRAPE] Scraping news page: {url}")
                    await self._scrape_news_page(crawler, crawler_config, url)

            # 7. Find and scrape Contact section (lowest priority - skip if short on time)
            if 'contact' in sections and self._should_continue_scraping('contact'):
                contact_urls = self._find_section_urls(['contact', 'connect'])
                for url in contact_urls[:1]:
                    logger.info(f"[SCRAPE] Scraping contact page: {url}")
                    await self._scrape_contact_page(crawler, crawler_config, url)

        # Post-process and deduplicate
        self._post_process_data()

        return {
            'data': self.extracted_data,
            'errors': self.errors,
            'urls_visited': list(self.visited_urls),
        }

    def _find_section_urls(self, keywords: List[str]) -> List[str]:
        """Find URLs that match section keywords from discovered links."""
        matching_urls = []

        # Check stored nav links from homepage
        nav_links = self.extracted_data.get('_nav_links', [])

        for link in nav_links:
            url_lower = link.get('url', '').lower()
            text_lower = link.get('text', '').lower()

            for keyword in keywords:
                if keyword in url_lower or keyword in text_lower:
                    full_url = urljoin(self.base_url, link['url'])
                    if full_url not in matching_urls:
                        matching_urls.append(full_url)
                    break

        # Also construct common URL patterns
        current_year = datetime.utcnow().year
        prev_year = current_year - 1

        for keyword in keywords:
            common_patterns = [
                f"{self.base_url}/{keyword}/",
                f"{self.base_url}/{keyword}",
            ]
            # Only add plural 's' suffix if keyword doesn't already end in 's'
            # (e.g., 'news' is already plural - don't create '/newss/')
            if not keyword.endswith('s'):
                common_patterns.extend([
                    f"{self.base_url}/{keyword}s/",
                    f"{self.base_url}/{keyword}s",
                ])

            # For news, add multiple year-based URL patterns that mining company sites commonly use
            if keyword in ['news', 'press', 'releases']:
                # Try current year, previous year, and year before that for better coverage
                years_to_try = [current_year, prev_year, prev_year - 1]

                for year in years_to_try:
                    common_patterns.extend([
                        # Pattern: /news/2025/ or /news/2024/
                        f"{self.base_url}/{keyword}/{year}/",
                        # Tinka Resources pattern: /{year}-2/ (e.g., /2025-2/, /2024-2/)
                        # Put early as these sites organize ALL news by year archive pages
                        f"{self.base_url}/{year}-2/",
                        # Pattern: /2025/news/ or /2024/news/
                        f"{self.base_url}/{year}/{keyword}/",
                        # Pattern: /news-2025/ or /news-2024/
                        f"{self.base_url}/{keyword}-{year}/",
                        # Pattern: /news/news-2025/ (ATEX Resources uses this pattern)
                        f"{self.base_url}/{keyword}/{keyword}-{year}/",
                        # Pattern: /press-releases/2025/
                        f"{self.base_url}/press-releases/{year}/",
                        # Pattern: /news-releases/2025/
                        f"{self.base_url}/news-releases/{year}/",
                    ])

                # Also add non-year-specific news URLs
                common_patterns.extend([
                    f"{self.base_url}/press-releases/",
                    f"{self.base_url}/news-releases/",
                    # Tectonic Metals pattern: /news/news-releases/
                    f"{self.base_url}/news/news-releases/",
                    # Additional patterns for sites with nested news structures
                    f"{self.base_url}/news-media/news-releases/",
                    f"{self.base_url}/news-media/press-releases/",
                    f"{self.base_url}/media/news-releases/",
                    f"{self.base_url}/media/press-releases/",
                    f"{self.base_url}/investors/news/",
                    f"{self.base_url}/investors/press-releases/",
                    # Multilingual investor patterns (Starcore: /en/investors/news/)
                    f"{self.base_url}/en/investors/",
                    f"{self.base_url}/en/investors/news/",
                ])

                # Year-based patterns for nested news structures (e.g., Clean Air Metals)
                for year in years_to_try:
                    common_patterns.extend([
                        f"{self.base_url}/news-media/news-releases/{year}/",
                        f"{self.base_url}/news-media/press-releases/{year}/",
                        f"{self.base_url}/media/news-releases/{year}/",
                        f"{self.base_url}/media/press-releases/{year}/",
                        f"{self.base_url}/investors/news/{year}/",
                        f"{self.base_url}/investors/press-releases/{year}/",
                        # Multilingual investor patterns (Starcore: /en/investors/news/YYYY/)
                        f"{self.base_url}/en/investors/news/{year}/",
                        # Transition Metals / Gridbox pattern: /{year} (recent) and /{year}-press-releases (older)
                        f"{self.base_url}/{year}",  # Just year path
                        f"{self.base_url}/{year}-press-releases",  # year-press-releases for older
                    ])

            for pattern in common_patterns:
                if pattern not in matching_urls:
                    matching_urls.append(pattern)

        return matching_urls

    def _extract_ticker_from_page(self, soup, page_text: str = None, page_name: str = "page"):
        """
        Extract ticker symbol and exchange from a page.

        This is a simplified version of the ticker extraction logic that can be
        called on any page (investor page, about page, etc.) when the ticker
        wasn't found on the homepage.

        Args:
            soup: BeautifulSoup object of the page
            page_text: Optional pre-extracted page text (saves re-extraction)
            page_name: Name for logging (e.g., "investor page")
        """
        if page_text is None:
            page_text = soup.get_text()

        ticker, exchange = self._find_listing(page_text, page_name)
        if ticker:
            self.extracted_data['company']['ticker_symbol'] = ticker
            self.extracted_data['company']['exchange'] = exchange
            logger.info(f"[TICKER] Found on {page_name}: {exchange}:{ticker}")
            return True
        return False

    def _find_listing(self, text: str, where: str = "page", check_owner: bool = True):
        """
        (ticker, exchange) of the first Canadian listing in `text`, trying the
        patterns in order and each pattern's matches in page order, or
        (None, None).

        With `check_owner`, a listing written right after another issuer's
        name is passed over (other_issuers_listing): an about page's bios
        name the directors' other companies with their tickers. The page's
        own <title> is read without it.
        """
        # Clean the text - remove zero-width spaces and other invisible characters
        # that can break ticker pattern matching (e.g., North Peak uses TSXV:​NPR with &#8203;)
        page_text = (text or '').replace('\u200b', '').replace('\u200c', '').replace('\u200d', '')
        page_text = page_text.replace('\ufeff', '').replace('\xa0', ' ')
        company_name = self.extracted_data['company'].get('name') or ''

        # Ticker patterns to look for (using [\s\u200b]* to match spaces and zero-width chars)
        ticker_patterns = [
            # TSX Venture patterns: "TSX.V: NPR", "TSXV: NPR", "TSX-V: NPR"
            (r'\b(TSX[.\-\s]?V|TSXV)[:\s]*([A-Z]{2,5})\b', lambda m: (m.group(2).upper(), 'TSXV')),
            # Ticker.V format: "NPR.V" (common format for TSXV)
            (r'\b([A-Z]{2,5})\.(V)\b', lambda m: (m.group(1).upper(), 'TSXV')),
            # TSX main patterns: "TSX: NPR"
            (r'\b(TSX)(?![.\-]?V)[:\s]*([A-Z]{2,5})\b', lambda m: (m.group(2).upper(), 'TSX')),
            # CSE patterns: "CSE: NPR"
            (r'\b(CSE)[:\s]*([A-Z]{2,5})\b', lambda m: (m.group(2).upper(), 'CSE')),
            # NEO patterns: "NEO: NPR"
            (r'\b(NEO)[:\s]*([A-Z]{2,5})\b', lambda m: (m.group(2).upper(), 'NEO')),
            # Reverse patterns: "NPR: TSXV" or "NPR: TSX.V"
            (r'\b([A-Z]{2,5})[:\s]+(TSX[.\-\s]?V|TSXV)\b', lambda m: (m.group(1).upper(), 'TSXV')),
            (r'\b([A-Z]{2,5})[:\s]+(TSX)(?![.\-]?V)\b', lambda m: (m.group(1).upper(), 'TSX')),
            (r'\b([A-Z]{2,5})[:\s]+(CSE|NEO)\b', lambda m: (m.group(1).upper(), m.group(2).upper())),
            # TICKER (EXCHANGE) format: "GDP (TSX-V):" or "GDP (TSXV)"
            (r'\b([A-Z]{2,5})\s*\((TSX[.\-\s]?V|TSXV)\)', lambda m: (m.group(1).upper(), 'TSXV')),
            (r'\b([A-Z]{2,5})\s*\((TSX)\)', lambda m: (m.group(1).upper(), 'TSX')),
            (r'\b([A-Z]{2,5})\s*\((CSE|NEO)\)', lambda m: (m.group(1).upper(), m.group(2).upper())),
        ]

        # Invalid tickers to skip
        invalid_tickers = {'OTCQX', 'OTCQB', 'TSX', 'TSXV', 'CSE', 'NEO', 'NYSE', 'NASDAQ', 'ASX', 'AIM', 'OTC', 'US', 'GOLD'}

        # Search page text for ticker patterns
        for pattern, extractor in ticker_patterns:
            for match in re.finditer(pattern, page_text, re.IGNORECASE):
                try:
                    ticker, exchange = extractor(match)
                except (IndexError, AttributeError):
                    continue
                # Validate. The `ticker in match.group(0)` test requires the
                # ticker to appear UPPERCASE in the source text — the search
                # runs with IGNORECASE, so lowercase prose ("listed on the
                # TSX" -> "THE") would otherwise pass as a ticker.
                if not (ticker and 2 <= len(ticker) <= 5
                        and ticker in match.group(0)
                        and ticker.upper() not in invalid_tickers):
                    continue
                other = other_issuers_listing(page_text, match.start(), company_name) if check_owner else ''
                if other:
                    logger.info(f"[TICKER] Passed over {exchange}:{ticker} on {where}: written after {other!r}")
                    continue
                return ticker, exchange

        return None, None

    def _find_potential_project_urls(self) -> List[str]:
        """
        Find nav links that look like project pages even if they don't contain 'project' keyword.
        Many mining company sites use direct URLs like /laird-lake/ or /golden-summit/
        instead of /projects/laird-lake/.

        Uses patterns to identify likely project names:
        - Geographic names (lakes, mountains, rivers, creeks, springs)
        - Mining-related terms in link text
        - Short, clean URL slugs at root level
        """
        potential_urls = []
        nav_links = self.extracted_data.get('_nav_links', [])

        # Skip these common non-project pages
        skip_keywords = {
            'about', 'contact', 'news', 'media', 'investor', 'team', 'leadership',
            'board', 'management', 'corporate', 'governance', 'esg', 'sustainability',
            'careers', 'home', 'privacy', 'terms', 'legal', 'disclaimer',
            'presentation', 'factsheet', 'report', 'financial', 'sedar',
            'subscribe', 'login', 'sign', 'register'
        }

        # Geographic suffixes that often indicate project names
        project_indicators = [
            'lake', 'river', 'creek', 'mountain', 'hill', 'valley', 'springs',
            'ridge', 'peak', 'basin', 'gulch', 'canyon', 'flat', 'mine',
            'deposit', 'project', 'property', 'claim', 'belt', 'district',
            # Section names some companies use instead of "projects".
            # Peruvian Metals publishes its properties under /operations, which
            # nothing here matched, so the page was never visited.
            'operations', 'asset', 'portfolio', 'exploration',
        ]

        for link in nav_links:
            url = link.get('url', '')
            text = link.get('text', '').lower().strip()

            # Skip external links
            if not self._is_internal_link(url):
                continue

            # Parse URL path
            path = urlparse(url).path.rstrip('/').lower()
            parts = [p for p in path.split('/') if p]

            # Skip if path has more than 2 levels (likely not a top-level project page)
            if len(parts) > 2:
                continue

            # Skip if any skip keywords in URL or text
            url_lower = url.lower()
            if any(kw in url_lower or kw in text for kw in skip_keywords):
                continue

            # Check if link text or URL contains project indicators
            combined = url_lower + ' ' + text
            has_project_indicator = any(ind in combined for ind in project_indicators)

            # The label must name a project outright. The old fallback -- any
            # short name at a root-level hyphenated slug -- cannot tell a
            # project from a person, and team bios fit it exactly: Centurion
            # Minerals yielded 'David Tafel', 'Dennis LaPoint', 'Jeremy Wright'
            # and 'Director' as project candidates through that branch, whether
            # the label was the anchor's own text or recovered from an image.
            #
            # The indicator list is broad enough to keep the real ones:
            # /north-star-project/, /treasure-island-project, /dunlop-deposit/,
            # /manhattan-district/, and Chesapeake's /metates/ whose alt text
            # reads "Metates gold and silver project in Durango, Mexico".
            # A bare slug with no descriptive text anywhere is now missed, and
            # that is the right trade against writing people into the projects
            # table.
            if has_project_indicator:
                full_url = urljoin(self.base_url, url)

                # Drop the fragment. A nav item reading "Projects" that points
                # at an on-page anchor (/#projects) resolves to the homepage,
                # and scraping the homepage *as a project listing* harvests
                # everything on it -- Centurion Minerals contributed its three
                # directors and the word "Director" as project names that way,
                # which no amount of filtering the names would have fixed.
                full_url = full_url.split('#', 1)[0]

                # The homepage is already scraped, on its own terms.
                if not urlparse(full_url).path.strip('/'):
                    continue

                if full_url not in potential_urls:
                    potential_urls.append(full_url)
                    logger.debug(f"[DISCOVER] Potential project page: {text} -> {full_url}")

        return potential_urls

    def _extract_nav_dropdown_projects(self, soup) -> List[str]:
        """
        Extract project URLs from navigation dropdown menus.

        Many mining company sites have a structure like:
        <nav>
          <li class="has-dropdown">
            <a href="/projects">Projects</a>
            <ul class="dropdown">
              <li><a href="/projects/minera-don-nicolas">Minera Don Nicolas</a></li>
              <li><a href="/projects/lagoa-salgada">Lagoa Salgada</a></li>
            </ul>
          </li>
        </nav>

        This method finds such structures and extracts the child project URLs.
        """
        project_urls = []
        project_keywords = ['project', 'propert', 'asset', 'operation', 'portfolio', 'mine']

        # Common dropdown indicators in class names
        dropdown_parent_classes = ['has-dropdown', 'has-submenu', 'has-children', 'menu-item-has-children', 'dropdown']
        dropdown_child_classes = ['dropdown', 'sub-menu', 'submenu', 'g-dropdown', 'children', 'dropdown-menu']

        # Find all nav elements and menu containers
        nav_containers = soup.find_all(['nav', 'header', 'div'], class_=lambda x: x and any(
            c in str(x).lower() for c in ['nav', 'menu', 'header']
        ))

        # Also check direct nav tags
        nav_containers.extend(soup.find_all('nav'))

        for container in nav_containers:
            # Find list items that might be dropdown parents
            for li in container.find_all('li'):
                li_classes = ' '.join(li.get('class', [])).lower()

                # Check if this li has dropdown indicators
                has_dropdown = any(cls in li_classes for cls in dropdown_parent_classes)

                # Also check if it contains a nested ul
                nested_ul = li.find('ul')
                if not nested_ul and not has_dropdown:
                    continue

                # Get the parent link text
                parent_link = li.find('a', recursive=False)
                if not parent_link:
                    # Try to find direct child anchor
                    for child in li.children:
                        if hasattr(child, 'name') and child.name == 'a':
                            parent_link = child
                            break

                if not parent_link:
                    continue

                parent_text = parent_link.get_text(strip=True).lower()

                # Check if this is a projects dropdown
                is_project_parent = any(kw in parent_text for kw in project_keywords)

                if not is_project_parent:
                    continue

                logger.debug(f"[NAV-DROPDOWN] Found projects dropdown menu: '{parent_link.get_text(strip=True)}'")

                # Extract child links from the dropdown
                if nested_ul:
                    for child_li in nested_ul.find_all('li'):
                        child_link = child_li.find('a', href=True)
                        if child_link:
                            href = child_link.get('href', '')
                            text = child_link.get_text(strip=True)

                            # Skip empty or anchor-only links
                            if not href or href == '#' or href.startswith('javascript:'):
                                continue

                            # Skip if it looks like a section header
                            if not text or len(text) > 100:
                                continue

                            full_url = urljoin(self.base_url, href)

                            if full_url not in project_urls and self._is_internal_link(href):
                                project_urls.append(full_url)
                                logger.debug(f"[NAV-DROPDOWN] Found project: '{text}' -> {full_url}")

        return project_urls

    def _english_alternate(self, soup) -> Optional[str]:
        """URL of this page's English version, when the page is not English.

        Bilingual sites often land on the other language: midlandexploration.com
        serves lang="fr-FR" at the root with <title>Accueil - Midland</title>,
        and the company was stored as "Accueil" (French for "Home") with the
        same word as its tagline. Such sites declare the English side with
        <link rel="alternate" hreflang="en"> or a language-switcher link, so
        the switch is made from the site's own declaration and never guessed.

        Returns None when the page is already English, declares no language
        and no alternate, or the alternate is off-domain or the same URL.
        """
        html_tag = soup.find('html')
        lang = (html_tag.get('lang') or '').strip().lower() if html_tag else ''
        if lang.startswith('en'):
            return None

        candidates = []
        for link in soup.find_all('link', attrs={'rel': 'alternate', 'hreflang': True}):
            if (link.get('hreflang') or '').strip().lower().startswith('en'):
                candidates.append(link.get('href') or '')
        for a in soup.find_all('a', href=True):
            hreflang = (a.get('hreflang') or '').strip().lower()
            text = a.get_text(strip=True).lower()
            path = urlparse(urljoin(self.base_url, a['href'])).path.rstrip('/')
            if hreflang.startswith('en') or (text in ('en', 'english', 'eng') and path.endswith('/en')):
                candidates.append(a['href'])

        current = self.base_url.rstrip('/').lower()
        for href in candidates:
            url = urljoin(self.base_url, href.strip())
            parsed = urlparse(url)
            if parsed.scheme not in ('http', 'https'):
                continue
            if parsed.netloc.replace('www.', '') != self.domain.replace('www.', ''):
                continue
            if url.rstrip('/').lower() == current:
                continue
            return url
        return None

    async def _scrape_homepage(self, crawler, config):
        """Scrape homepage for basic company info and navigation."""
        try:
            # Try initial crawl - may fail on Cloudflare-protected sites
            result = None
            cloudflare_indicators = ['one moment', 'just a moment', 'please wait', 'checking your browser',
                                    'cloudflare', 'ddos protection', 'attention required']

            try:
                result = await crawler.arun(url=self.base_url, config=config)
            except Exception as crawl_error:
                error_msg = str(crawl_error).lower()
                # If navigation error, wait and retry with longer delay
                if 'navigating' in error_msg or 'content' in error_msg:
                    logger.warning(f"[CLOUDFLARE] Page navigation detected, waiting and retrying...")
                    await asyncio.sleep(8)  # Wait 8 seconds for Cloudflare to complete
                    from crawl4ai import CrawlerRunConfig
                    retry_config = CrawlerRunConfig(
                        cache_mode="bypass",
                        delay_before_return_html=5.0,  # 5 second delay for Cloudflare
                        page_timeout=45000,  # 45 second timeout for Cloudflare retry
                        wait_until="domcontentloaded",
                    )
                    result = await crawler.arun(url=self.base_url, config=retry_config)
                else:
                    raise crawl_error

            if not result or not result.success:
                self.errors.append(f"Failed to load homepage: {self.base_url}")
                return

            self.visited_urls.add(self.base_url)
            soup = BeautifulSoup(result.html, 'html.parser')

            # Detect Cloudflare challenge pages and retry with longer wait
            title = soup.find('title')
            title_text = title.get_text(strip=True) if title else ""
            if any(indicator in title_text.lower() for indicator in cloudflare_indicators):
                logger.warning(f"[CLOUDFLARE] Detected challenge page in title, retrying with longer wait...")
                # Wait and retry with longer delay
                await asyncio.sleep(8)  # Wait 8 seconds for Cloudflare to complete
                from crawl4ai import CrawlerRunConfig
                retry_config = CrawlerRunConfig(
                    cache_mode="bypass",
                    delay_before_return_html=5.0,  # 5 second delay for Cloudflare
                    page_timeout=45000,  # 45 second timeout for Cloudflare retry
                    wait_until="domcontentloaded",
                )
                result = await crawler.arun(url=self.base_url, config=retry_config)
                if not result.success:
                    self.errors.append(f"Failed to bypass Cloudflare for: {self.base_url}")
                    return
                soup = BeautifulSoup(result.html, 'html.parser')
                title = soup.find('title')
                title_text = title.get_text(strip=True) if title else ""
                # If still showing Cloudflare, give up
                if any(indicator in title_text.lower() for indicator in cloudflare_indicators):
                    self.errors.append(f"Could not bypass Cloudflare protection for: {self.base_url}")
                    return

            # A non-English landing page names the company in that language.
            # If the site declares an English version, scrape that instead:
            # base_url moves so every later section (about, news, projects)
            # is discovered from the English navigation too.
            english_url = self._english_alternate(soup)
            if english_url:
                logger.info(f"[LANG] {self.base_url} is not English; switching to {english_url}")
                self.base_url = english_url.rstrip('/')
                switched = await crawler.arun(url=self.base_url, config=config)
                if switched and switched.success:
                    self.visited_urls.add(self.base_url)
                    soup = BeautifulSoup(switched.html, 'html.parser')
                else:
                    self.errors.append(f"Failed to load English homepage: {self.base_url}")

            # Extract company name from title or header
            title = soup.find('title')
            if title:
                title_text = title.get_text(strip=True)
                # Clean up common suffixes
                for suffix in [' - Home', ' | Home', ' - Official', ' | Official', ' - Mining', ' | Mining']:
                    title_text = title_text.replace(suffix, '')
                # Clean up common prefixes like "Welcome to"
                for prefix in ['Welcome to ', 'Welcome To ', 'Home - ', 'Home | ']:
                    if title_text.startswith(prefix):
                        title_text = title_text[len(prefix):]

                # Handle titles with taglines (e.g., "Company Name | Tagline" or "Company – Tagline")
                # Split on common separators: |, –, -, :
                separators = ['|', ' – ', ' - ', ' — ', ': ']
                parts = None
                for sep in separators:
                    if sep in title_text:
                        parts = [p.strip() for p in title_text.split(sep)]
                        break

                if parts and len(parts) >= 2:
                    # Company identifiers that indicate a proper company name (not just keywords)
                    company_suffixes = ['corp', 'corporation', 'inc', 'incorporated', 'ltd', 'limited',
                                       'llc', 'lp', 'co.', 'company', 'plc', 'resources', 'metals',
                                       'mining', 'exploration', 'minerals', 'gold', 'silver', 'copper',
                                       'nickel', 'energy', 'ventures', 'capital', 'holdings', 'group']
                    # Tagline indicators (words that suggest this is NOT the company name)
                    tagline_indicators = ['unlocking', 'discovering', 'exploring', 'developing',
                                         'focused on', 'leading', 'premier', 'innovative',
                                         'potential', 'opportunity', 'future', 'investment in',
                                         'investing in', 'committed to']

                    # Score each part - higher score = more likely to be company name
                    best_part = None
                    best_score = -1
                    for part in parts:
                        part_lower = part.lower()
                        score = 0
                        # Company suffix is strong indicator (+10)
                        if any(kw in part_lower for kw in company_suffixes):
                            score += 10
                        # Tagline indicator is negative (-5)
                        if any(kw in part_lower for kw in tagline_indicators):
                            score -= 5
                        # Shorter parts more likely to be company names (+2 if < 30 chars)
                        if len(part) < 30:
                            score += 2
                        # First part gets slight preference (+1)
                        if part == parts[0]:
                            score += 1

                        if score > best_score:
                            best_score = score
                            best_part = part

                    if best_part:
                        title_text = best_part

                self.extracted_data['company']['name'] = title_text.strip()

            # FALLBACK: If no company name extracted from title, try other sources
            # Some sites (like ProcessWire CMS) may be missing the <title> tag
            if not self.extracted_data['company'].get('name'):
                # Try 1: og:site_name meta tag
                og_site_name = soup.find('meta', attrs={'property': 'og:site_name'})
                if og_site_name and og_site_name.get('content'):
                    self.extracted_data['company']['name'] = og_site_name['content'].strip()

                # Try 2: RSS feed title attribute
                if not self.extracted_data['company'].get('name'):
                    rss_link = soup.find('link', attrs={'type': 'application/rss+xml'})
                    if rss_link and rss_link.get('title'):
                        rss_title = rss_link['title']
                        # Clean up "... RSS Feed" suffix
                        rss_title = rss_title.replace(' RSS Feed', '').replace(' RSS', '').strip()
                        if rss_title and len(rss_title) > 5:
                            self.extracted_data['company']['name'] = rss_title

                # Try 3: Logo alt text with company identifiers
                if not self.extracted_data['company'].get('name'):
                    company_suffixes = ['corp', 'corporation', 'inc', 'ltd', 'limited', 'resources', 'metals', 'mining']
                    for img in soup.find_all('img', alt=True):
                        alt_text = img.get('alt', '').strip()
                        if alt_text and any(kw in alt_text.lower() for kw in company_suffixes):
                            self.extracted_data['company']['name'] = alt_text
                            break

                # Try 4: H1 tag with company identifiers
                if not self.extracted_data['company'].get('name'):
                    for h1 in soup.find_all('h1'):
                        h1_text = h1.get_text(strip=True)
                        # Remove common prefixes like "Welcome to"
                        for prefix in ['Welcome to ', 'Welcome To ']:
                            if h1_text.startswith(prefix):
                                h1_text = h1_text[len(prefix):]
                        if h1_text and any(kw in h1_text.lower() for kw in company_suffixes):
                            self.extracted_data['company']['name'] = h1_text
                            break

            # One cleanup pass over whichever source won above. The title,
            # og:site_name, RSS title, logo alt and h1 are all written for
            # humans, so any of them can arrive carrying a tagline, a nav
            # word or a ticker.
            raw_name = self.extracted_data['company'].get('name') or ''
            if raw_name:
                cleaned = clean_company_name(raw_name)
                if cleaned:
                    if cleaned != raw_name:
                        logger.info(
                            f"[NAME] cleaned {raw_name!r} -> {cleaned!r}"
                        )
                    self.extracted_data['company']['name'] = cleaned

            # Extract tagline/slogan (usually in hero section)
            hero_selectors = [
                'h1', '.hero h1', '.hero-title', '.tagline', '.slogan',
                '[class*="hero"] h1', '[class*="banner"] h1'
            ]
            for selector in hero_selectors:
                element = soup.select_one(selector)
                if element:
                    text = element.get_text(strip=True)
                    if text and len(text) < 200:
                        self.extracted_data['company']['tagline'] = text
                        break

            # Extract logo: the first image the selectors find that is not a
            # consent badge or an ad pixel (pick_logo)
            logo_url = pick_logo(soup, self.base_url)
            if logo_url:
                self.extracted_data['company']['logo_url'] = logo_url

            # Extract description from meta tags - prefer og:description over name="description"
            # og:description often has more detailed content
            og_desc = soup.find('meta', attrs={'property': 'og:description'})
            meta_desc = soup.find('meta', attrs={'name': 'description'})

            desc_content = None
            if og_desc and og_desc.get('content'):
                desc_content = og_desc['content']
            elif meta_desc and meta_desc.get('content'):
                desc_content = meta_desc['content']

            # Fallback: Try to extract description from JSON-LD schema (Yoast SEO, etc.)
            # Some sites like Corcel Exploration only have description in JSON-LD
            if not desc_content:
                for script in soup.find_all('script', type='application/ld+json'):
                    try:
                        import json
                        schema_data = json.loads(script.string)

                        # Handle @graph structure (common in Yoast SEO)
                        if isinstance(schema_data, dict) and '@graph' in schema_data:
                            for item in schema_data['@graph']:
                                if isinstance(item, dict):
                                    # Look for WebSite or Organization description
                                    if item.get('@type') in ['WebSite', 'Organization', 'Corporation']:
                                        if item.get('description'):
                                            desc_content = item['description']
                                            logger.debug(f"[DESC] Found description in JSON-LD ({item.get('@type')})")
                                            break
                        # Direct schema object
                        elif isinstance(schema_data, dict) and schema_data.get('description'):
                            desc_content = schema_data['description']
                            logger.debug(f"[DESC] Found description in JSON-LD")

                        if desc_content:
                            break
                    except (json.JSONDecodeError, TypeError, AttributeError):
                        continue

            if desc_content:
                # Basic validation - skip if it looks like error page or garbage
                desc_lower = desc_content.lower()
                garbage_keywords = ['page not found', '404', 'apologies', "can't find", 'click here']
                if not any(kw in desc_lower for kw in garbage_keywords):
                    self.extracted_data['company']['description'] = desc_content

            # Also try to extract company description from homepage content
            # Look for "About" sections or first substantial paragraphs
            about_selectors = [
                '[class*="about"]', 'section[id*="about"]', '#about',
                '.company-description', '.overview', '[class*="overview"]',
                '.intro', '[class*="intro"]', 'main section'
            ]
            homepage_desc = None

            # First, try to find "About [Company]" or "Welcome to [Company]" h2 headers and extract following paragraphs
            # This handles sites like Athena Gold where About section is marked by h2 header
            # Also handles sites like Eastfield Resources where description is under "Welcome to" header
            for header in soup.find_all(['h2', 'h3']):
                header_text = header.get_text(strip=True).lower()
                if 'about' in header_text or 'welcome to' in header_text:
                    # Found About header, get next sibling paragraphs
                    parent = header.find_parent(['div', 'section'])
                    if parent:
                        paragraphs = parent.find_all('p')
                        for p in paragraphs[:5]:
                            p_text = p.get_text(strip=True)
                            p_lower = p_text.lower()
                            if len(p_text) > 80:
                                company_indicators = ['company', 'corporation', 'advancing', 'developing',
                                                     'exploring', 'project', 'mine', 'mineral', 'resource',
                                                     'property', 'hectare', 'land package', 'producer',
                                                     'exploration', 'production', 'asset', 'operations',
                                                     'junior', 'hunting', 'gold', 'silver', 'copper']
                                bio_indicators = ['cpa', 'cfo', 'ceo', 'years of experience',
                                                 'previously served', 'his career', 'her career',
                                                 'results oriented', 'accomplished', 'executive']
                                has_company = any(ind in p_lower for ind in company_indicators)
                                has_bio = any(ind in p_lower for ind in bio_indicators)
                                if has_company and not has_bio:
                                    homepage_desc = p_text
                                    break
                        if homepage_desc:
                            break

            # Fallback: try CSS selectors if h2 method didn't work
            if not homepage_desc:
                for selector in about_selectors:
                    section = soup.select_one(selector)
                    if section:
                        paragraphs = section.find_all('p')
                        for p in paragraphs[:5]:
                            p_text = p.get_text(strip=True)
                            # Look for company-related text (not bios)
                            p_lower = p_text.lower()
                            if len(p_text) > 80:
                                # Check if it talks about the company (not a person)
                                company_indicators = ['company', 'corporation', 'advancing', 'developing',
                                                     'exploring', 'project', 'mine', 'mineral', 'resource',
                                                     'property', 'hectare', 'land package', 'producer',
                                                     'exploration', 'production', 'asset', 'operations',
                                                     'junior', 'hunting', 'gold', 'silver', 'copper']
                                bio_indicators = ['cpa', 'cfo', 'ceo', 'years of experience',
                                                 'previously served', 'his career', 'her career',
                                                 'results oriented', 'accomplished', 'executive']
                                has_company = any(ind in p_lower for ind in company_indicators)
                                has_bio = any(ind in p_lower for ind in bio_indicators)
                                if has_company and not has_bio:
                                    homepage_desc = p_text
                                    break
                        if homepage_desc:
                            break

            # Last resort: If still no description, scan main content area for company-related paragraphs
            # This handles sites where description isn't in a labeled section
            if not homepage_desc:
                # Look in main, article, or the largest content div
                main_content = soup.find('main') or soup.find('article') or soup.find('div', class_=lambda x: x and ('content' in str(x).lower() or 'main' in str(x).lower()))
                if main_content:
                    paragraphs = main_content.find_all('p')
                    for p in paragraphs[:10]:  # Check first 10 paragraphs
                        p_text = p.get_text(strip=True)
                        p_lower = p_text.lower()
                        if len(p_text) > 100:  # Need substantial text
                            company_indicators = ['company', 'corporation', 'ltd', 'inc', 'advancing', 'developing',
                                                 'exploring', 'project', 'mine', 'mineral', 'resource',
                                                 'property', 'hectare', 'land package', 'producer',
                                                 'exploration', 'production', 'asset', 'operations',
                                                 'junior', 'gold', 'silver', 'copper', 'lithium',
                                                 'partners', 'investors', 'venture']
                            bio_indicators = ['cpa', 'cfo', 'ceo', 'president', 'years of experience',
                                             'previously served', 'his career', 'her career',
                                             'results oriented', 'accomplished', 'executive', 'mr.', 'ms.', 'dr.']
                            # Count company indicators vs bio indicators
                            company_count = sum(1 for ind in company_indicators if ind in p_lower)
                            bio_count = sum(1 for ind in bio_indicators if ind in p_lower)
                            # Accept if it has multiple company indicators and few bio indicators
                            if company_count >= 2 and bio_count == 0:
                                homepage_desc = p_text
                                logger.debug(f"[DESC] Found description from main content scan")
                                break

            # Use homepage description if it's better than meta description
            current_desc = self.extracted_data['company'].get('description', '')
            if homepage_desc and (not current_desc or len(homepage_desc) > len(current_desc)):
                self.extracted_data['company']['description'] = homepage_desc

            # Extract ticker symbol (often in header or stock ticker bar)
            # Note: Be careful with OTC patterns - "OTCQB" and "OTCQX" are market tiers, not exchanges

            # FIRST: Check for TradingView widgets (common on mining company websites)
            # These contain the ticker in URL-encoded format: "symbol":"TSXV:MFG"
            tradingview_pattern = r'tradingview[^"]*%22symbol%22%3A%22([A-Z]+)%3A([A-Z]+)%22'
            raw_html = str(soup)
            tv_matches = re.findall(tradingview_pattern, raw_html, re.IGNORECASE)
            widget_listing = None
            if tv_matches:
                for exchange_code, ticker_code in tv_matches:
                    exchange_code = exchange_code.upper()
                    ticker_code = ticker_code.upper()
                    # Map TradingView exchange codes to our format
                    exchange_map = {'TSXV': 'TSXV', 'TSX': 'TSX', 'CSE': 'CSE', 'NEO': 'NEO'}
                    if exchange_code in exchange_map and len(ticker_code) >= 2 and len(ticker_code) <= 5:
                        self.extracted_data['company']['ticker_symbol'] = ticker_code
                        self.extracted_data['company']['exchange'] = exchange_map[exchange_code]
                        widget_listing = (ticker_code, exchange_map[exchange_code])
                        logger.info(f"[TICKER] Found TradingView widget: {exchange_code}:{ticker_code}")
                        # The site's own quote widget: only the page title
                        # is read before it (below).
                        break

            # If TradingView didn't find ticker, use pattern matching
            ticker_patterns = [
                # TSX Venture patterns: "TSX.V: SSE", "TSX-V: AMM", "TSXV: AMM", "TSXV:SGN" (no space)
                r'\b(TSX[.\-\s]?V|TSXV)[:\s]*([A-Z]{2,5})\b',
                # Ticker.V format: "SGN.V" (common format for TSXV)
                r'\b([A-Z]{2,5})\.(V)\b',
                # TSX main patterns: "TSX: AMM" or "TSX:AMM" (only match if NOT followed by V)
                r'\b(TSX)(?![.\-]?V)[:\s]*([A-Z]{2,5})\b',
                # CSE patterns: "CSE: AMM" or "CSE:AMM"
                r'\b(CSE)[:\s]*([A-Z]{2,5})\b',
                # NEO patterns: "NEO: AMM" or "NEO:AMM"
                r'\b(NEO)[:\s]*([A-Z]{2,5})\b',
                # ASX/AIM patterns
                r'\b(ASX|AIM)[:\s]*([A-Z]{2,5})\b',
                # OTC patterns - specifically look for OTCQB/OTCQX followed by ticker
                r'\b(?:OTCQB|OTCQX)[:\s]*([A-Z]{3,5})\b',
                # US OTC pattern: "US: SSEBF" or "OTC: SSEBF"
                r'\b(?:US|OTC)[:\s]*([A-Z]{4,5})\b',
                # Reverse patterns: "AMM: TSX"
                r'\b([A-Z]{2,5})[:\s]+(TSX[.\-\s]?V|TSXV|TSX|CSE|NEO|ASX|AIM)\b',
                # Parenthetical format: "(TSX-V: SGN)" or "(TSXV: SGN)"
                r'\((TSX[.\-\s]?V|TSXV)[:\s]*([A-Z]{2,5})\)',
                r'\((TSX)[:\s]*([A-Z]{2,5})\)',
                r'\((CSE)[:\s]*([A-Z]{2,5})\)',
                # TICKER (EXCHANGE) format: "GDP (TSX-V):" or "GDP (TSXV)"
                r'\b([A-Z]{2,5})\s*\((TSX[.\-\s]?V|TSXV)\)',
                r'\b([A-Z]{2,5})\s*\((TSX)\)',
                r'\b([A-Z]{2,5})\s*\((CSE|NEO)\)',
            ]

            # First, try to find ticker in specific stock ticker elements (often JS-rendered)
            # Look for elements with class names containing 'stock', 'ticker', 'quote'
            ticker_selectors = [
                '[class*="stock"]', '[class*="ticker"]', '[class*="quote"]',
                '[id*="stock"]', '[id*="ticker"]', '[id*="quote"]',
                '.stock-info', '.stock-price', '.stock-ticker',
                'header', '.topbar', '.top-bar', '[class*="topbar"]'
            ]
            ticker_text = ""
            for selector in ticker_selectors:
                elements = soup.select(selector)
                for elem in elements:
                    elem_text = elem.get_text(separator=' ')
                    # Only use if it contains exchange-like text
                    if any(ex in elem_text.upper() for ex in ['TSX', 'CSE', 'NEO', 'ASX', 'OTC', 'NYSE', 'NASDAQ']):
                        ticker_text += " " + elem_text

            # Check for stock quote iframes (common pattern for mining company websites)
            # These load ticker info from external services like quotemedia, adnetcms, brighterir, etc.
            stock_iframes = soup.find_all('iframe', class_=lambda x: x and any(
                kw in ' '.join(x).lower() for kw in ['quote', 'stock', 'ticker', 'bir-']
            ))
            if not stock_iframes:
                # Also check for iframes with stock-related src URLs
                stock_iframes = soup.find_all('iframe', src=lambda x: x and any(
                    kw in x.lower() for kw in ['quote', 'stock', 'feed.adnet', 'brighterir', 'quotemedia']
                ))

            # Fetch iframe content if found
            for iframe in stock_iframes[:2]:  # Limit to first 2 iframes
                iframe_src = iframe.get('src', '')
                # The src is the page's own text: is_safe_url on every hop, no
                # body over 1 MB (_fetch_text_capped), off the event loop.
                if iframe_src and iframe_src.startswith(('http://', 'https://')):
                    try:
                        iframe_content = await asyncio.to_thread(_fetch_text_capped, iframe_src, 5)
                        if iframe_content:
                            # Look for ticker patterns in iframe content
                            ticker_text += " " + iframe_content
                            # Also check for data attributes like data-qmod-params
                            iframe_soup = BeautifulSoup(iframe_content, 'html.parser')
                            for elem in iframe_soup.find_all(attrs={'data-qmod-params': True}):
                                qmod_data = elem.get('data-qmod-params', '')
                                if qmod_data:
                                    ticker_text += " " + qmod_data
                    except Exception as e:
                        logger.warning(f"[WARN] Failed to fetch iframe: {iframe_src}: {e}")

            # Helper function to normalize exchange names
            def normalize_exchange(ex):
                ex_clean = ex.upper().replace(' ', '').replace('-', '').replace('.', '')
                # Map variations to standard codes
                if ex_clean in ['TSXV', 'TSXV', 'TSXVENTURE']:
                    return 'TSXV'
                if ex_clean == 'TSX':
                    return 'TSX'
                if ex_clean == 'CSE':
                    return 'CSE'
                if ex_clean == 'NEO':
                    return 'NEO'
                if ex_clean in ['ASX', 'AIM']:
                    return ex_clean
                return ex_clean

            # Helper function to validate ticker symbol
            def is_valid_ticker(ticker):
                """Check if a string looks like a valid stock ticker."""
                if not ticker or len(ticker) < 2 or len(ticker) > 5:
                    return False
                # Must be all letters
                if not ticker.isalpha():
                    return False
                # Should not be a common word or exchange name
                invalid_tickers = ['OTCQX', 'OTCQB', 'TSX', 'TSXV', 'CSE', 'NEO', 'NYSE', 'NASDAQ', 'ASX', 'AIM', 'OTC', 'US', 'GOLD']
                if ticker.upper() in invalid_tickers:
                    return False
                return True

            # Helper function to extract ticker from match
            def extract_ticker_from_match(match, pattern_idx):
                groups = match.groups()

                # Searches run with IGNORECASE (for "Tsx"-style markup), so the
                # [A-Z]{2,5} ticker group can match lowercase prose ("listed on
                # the TSX" -> ticker "the"). Require the source text itself to
                # be uppercase before accepting it as a ticker.
                def _ticker_ok(raw):
                    return raw.isupper() and is_valid_ticker(raw.upper())

                # Handle OTCQB/OTCQX/US pattern (only has ticker, no exchange group)
                if len(groups) == 1:
                    if not _ticker_ok(groups[0]):
                        return None, None
                    return groups[0].upper(), 'OTC'

                # Determine which group is exchange vs ticker.
                # Compare by EQUALITY after separator stripping: the old
                # substring test ('V' in g0) misrouted any ticker containing
                # the letter V (VZLA, SVE, GVR) as if it were the exchange.
                exchange_keywords = {'TSX', 'TSXV', 'CSE', 'NEO', 'ASX', 'AIM', 'V'}
                g0_upper = groups[0].upper().replace(' ', '').replace('-', '').replace('.', '')
                g1_upper = groups[1].upper().replace(' ', '').replace('-', '').replace('.', '')

                # Check for .V format (ticker.V means TSXV)
                if g1_upper == 'V':
                    if not _ticker_ok(groups[0]):
                        return None, None
                    return groups[0].upper(), 'TSXV'
                elif g0_upper in exchange_keywords:
                    if not _ticker_ok(groups[1]):
                        return None, None
                    return groups[1].upper(), normalize_exchange(groups[0])
                else:
                    if not _ticker_ok(groups[0]):
                        return None, None
                    return groups[0].upper(), normalize_exchange(groups[1])

            # Canadian exchange patterns (prioritized - these are primary listings)
            canadian_patterns = ticker_patterns[:6]  # TSX, TSXV, CSE, NEO patterns
            # OTC patterns (secondary - often dual-listed)
            otc_patterns = ticker_patterns[6:8]  # OTCQB/OTCQX patterns
            # Reverse and parenthetical patterns (ticker first, then exchange)
            reverse_patterns = ticker_patterns[8:]

            company_name = self.extracted_data['company'].get('name') or ''

            def own_listing(patterns, text, index_of, where):
                """The first listing `patterns` find in `text` (pattern order,
                then page order) that is not written right after another
                issuer's name (other_issuers_listing). `index_of` maps a
                pattern's place in `patterns` to its place in ticker_patterns."""
                for idx, pattern in enumerate(patterns):
                    for match in re.finditer(pattern, text, re.IGNORECASE):
                        ticker, exchange = extract_ticker_from_match(match, index_of(idx))
                        if not (ticker and exchange):
                            continue
                        other = other_issuers_listing(text, match.start(), company_name)
                        if other:
                            logger.info(f"[TICKER] Passed over {exchange}:{ticker} in {where}: written after {other!r}")
                            continue
                        return ticker, exchange
                return None, None

            def take(found, how):
                ticker, exchange = found
                if not ticker:
                    return False
                self.extracted_data['company']['ticker_symbol'] = ticker
                self.extracted_data['company']['exchange'] = exchange
                logger.info(f"[TICKER] {how}: {exchange}:{ticker}")
                return True

            # Priority 0: the page's own <title> and og:title. A site names
            # its own listing there ("Karus Mining Inc. (CSE: KARU) —
            # Emerging Canadian Gold Explorer"); its body may name other
            # issuers' (bios, peer tables), which a whole-page search reads
            # TSXV before CSE.
            page_titles = []
            if soup.title:
                page_titles.append(soup.title.get_text(' ', strip=True))
            og_title = soup.find('meta', attrs={'property': 'og:title'})
            if og_title and og_title.get('content'):
                page_titles.append(og_title['content'])
            ticker_found = bool(page_titles) and take(
                self._find_listing(' | '.join(page_titles), 'page title', check_owner=False),
                'Found in the page title')

            # Priority 0b: the site's own TradingView quote widget, when the
            # title names no listing. Until 2026-12-03 the widget's symbol
            # was stored above and then overwritten by whatever the ticker
            # elements or the page text gave, another issuer's included.
            if not ticker_found and widget_listing:
                ticker_found = take(widget_listing, 'Kept from the TradingView widget')

            # Priority 1: Look for ANY Canadian pattern in targeted ticker elements FIRST
            # This includes both "TSX.V: SYH" and "SYH: TSX.V" formats
            # IMPORTANT: Check ticker elements with ALL patterns before searching full page
            # to avoid picking up other companies' tickers mentioned in body text
            all_canadian_with_reverse = canadian_patterns + reverse_patterns
            if not ticker_found:
                ticker_found = take(
                    own_listing(all_canadian_with_reverse, ticker_text,
                                lambda idx: idx if idx < 6 else idx - 6 + 8, 'ticker elements'),
                    'Found Canadian exchange in ticker elements')

            # Priority 2: Look for OTC tickers in targeted ticker elements
            if not ticker_found:
                ticker_found = take(
                    own_listing(otc_patterns, ticker_text, lambda idx: idx + 6, 'ticker elements'),
                    'Found OTC in ticker elements')

            # Priority 3: Look for Canadian exchange tickers in full page text
            # WARNING: This can pick up other companies' tickers mentioned in body text
            # Only use this as a fallback when ticker elements don't have the info
            if not ticker_found:
                full_page_text = soup.get_text()
                ticker_found = take(
                    own_listing(canadian_patterns, full_page_text, lambda idx: idx, 'page text'),
                    'Found Canadian exchange in page text')

            # Priority 4: Other patterns (reverse patterns, parenthetical) in full page
            if not ticker_found:
                ticker_found = take(
                    own_listing(reverse_patterns, full_page_text, lambda idx: idx + 8, 'page text'),
                    'Found via reverse pattern')

            if not ticker_found:
                logger.info(f"[TICKER] No ticker found on page")

            # Extract navigation links for later use
            nav_links = []
            for link in soup.find_all('a', href=True):
                href = link.get('href', '')
                if not href:
                    continue
                text = link.get_text(strip=True)
                # A long label is a sentence inside body copy, not navigation.
                if len(text) >= 50:
                    continue
                derived = False
                if not text:
                    text = _link_label(link)
                    derived = True
                if not text:
                    continue
                # Only internal links
                if self._is_internal_link(href):
                    nav_links.append({
                        'url': href,
                        'text': text[:120],
                        # True when the label came from alt/title/slug rather
                        # than the anchor's own text. Project discovery trusts
                        # these less -- see _find_potential_project_urls.
                        'derived': derived,
                    })
            self.extracted_data['_nav_links'] = nav_links

            # Extract project URLs from dropdown navigation menus
            dropdown_project_urls = self._extract_nav_dropdown_projects(soup)
            if dropdown_project_urls:
                self.extracted_data['_nav_dropdown_projects'] = dropdown_project_urls
                logger.debug(f"[NAV-DROPDOWN] Found {len(dropdown_project_urls)} project URLs from dropdown menus")

            # Extract social media links
            self._extract_social_media(soup)

            # ENHANCED: Extract direct document links from homepage (presentations, fact sheets)
            # Many mining company homepages have "CORPORATE PRESENTATION" buttons linking directly to PDFs
            await self._extract_homepage_documents(soup)

            # Projects the homepage names in its headings. This loop does not
            # detect the flagship by itself -- _is_valid_project_name rejects a
            # "Flagship Project" heading as a section title, which is right for
            # the name but used to throw the signal away with it, so onboarding
            # never set is_flagship. _find_homepage_flagship reads it instead.
            page_text = soup.get_text()
            project_keywords = ['deposit', 'mine', 'project', 'property']

            flagship_name = self._find_homepage_flagship(soup)
            if flagship_name:
                for existing in self.extracted_data['projects']:
                    if existing.get('name', '').lower() == flagship_name.lower():
                        existing['is_flagship'] = True
                        break
                else:
                    self.extracted_data['projects'].append({
                        'name': flagship_name[:200],
                        'description': '',
                        'location': None,
                        'source_url': self.base_url,
                        'is_flagship': True,
                    })

            # Look for project mentions in headers
            for header in soup.find_all(['h1', 'h2', 'h3']):
                header_text = header.get_text(strip=True)
                header_lower = header_text.lower().strip()

                # A flagship heading is a label, not a name, and
                # _find_homepage_flagship has already read the name it points
                # to. _is_valid_project_name passes "Flagship Gold Project" and
                # "Flagship Project: Shorty Creek", so without this they were
                # stored as projects of their own.
                if self._parse_flagship_heading(header.get_text(' ', strip=True)) is not None:
                    continue

                # Use intelligent validation to skip invalid project names
                if not self._is_valid_project_name(header_text):
                    continue

                # Skip all-caps short headers (likely company name)
                if header_text.isupper() and len(header_text.split()) <= 3:
                    continue

                # Check if header mentions a project
                if any(kw in header_lower for kw in project_keywords):
                    # Get description from following content
                    description = ''
                    for sibling in header.find_next_siblings(['p', 'div'])[:2]:
                        sib_text = sibling.get_text(strip=True)
                        if sib_text and len(sib_text) > 30:
                            description = sib_text[:500]
                            break

                    # Scored, not first hit from a fixed list: 'Canada' sat
                    # first there, which is how Rio Silver's Peruvian projects
                    # were labelled Canada. The list also returned states and
                    # provinces ('Nevada') for a country column.
                    location = score_location(header_text + ' ' + description, header_text)

                    project = {
                        'name': header_text[:200],
                        'description': description,
                        'location': location,
                        'source_url': self.base_url
                    }

                    # Avoid duplicates (case-insensitive)
                    if not any(p.get('name', '').lower() == project['name'].lower() for p in self.extracted_data['projects']):
                        self.extracted_data['projects'].append(project)

            logger.info(f"[OK] Homepage scraped: {self.extracted_data['company'].get('name', 'Unknown')}")

        except Exception as e:
            self.errors.append(f"Homepage scraping error: {str(e)}")
            logger.error(f"[ERROR] Homepage: {str(e)}")

    async def _scrape_about_page(self, crawler, config, url: str):
        """Scrape about/corporate page for company details."""
        if url in self.visited_urls:
            return

        try:
            # First, check if this URL serves a PDF directly (like /corp-presentation/)
            # Some sites serve PDFs from URLs without .pdf extension
            try:
                # Checked per hop and off the event loop (_probe_pdf); the
                # bare requests.get here followed redirects unchecked.
                is_pdf, _final_url = await asyncio.to_thread(_probe_pdf, url, 10)

                if is_pdf:
                    # This URL serves a PDF directly - add it as a document
                    self.visited_urls.add(url)
                    url_lower = url.lower()
                    doc_type = 'other'
                    if any(kw in url_lower for kw in ['presentation', 'corp-presentation', 'corporate-presentation']):
                        doc_type = 'presentation'
                    elif any(kw in url_lower for kw in ['fact', '1pager', 'one-pager']):
                        doc_type = 'fact_sheet'

                    path = urlparse(url).path.rstrip('/')
                    slug = path.split('/')[-1] if path else 'document'
                    title = slug.replace('-', ' ').replace('_', ' ').title()

                    doc = {
                        'source_url': url,
                        'title': title,
                        'document_type': doc_type,
                        'extracted_at': datetime.utcnow().isoformat(),
                    }
                    self.extracted_data['documents'].append(doc)
                    logger.info(f"[OK] Direct PDF detected at {url}: {title} ({doc_type})")
                    return
            except Exception as pdf_check_error:
                logger.debug(f"[DEBUG] PDF check failed for {url}: {pdf_check_error}")

            result = await crawler.arun(url=url, config=config)
            if not result.success:
                return

            self.visited_urls.add(url)
            soup = BeautifulSoup(result.html, 'html.parser')

            # Extract longer description - try multiple strategies
            description = ''

            # Helper function to detect if text is a biography
            def is_biography_text(text):
                """Check if text appears to be a person's biography."""
                if not text or len(text) < 50:
                    return False
                text_lower = text.lower()

                # Bio indicator patterns
                bio_indicators = [
                    'years of experience', 'years experience', 'extensive experience',
                    r'over \d+ years', r'more than \d+ years',
                    'has served as', 'served as', 'previously served',
                    'formerly', 'former', 'prior to', 'prior to that',
                    'currently serves', 'currently the', 'was the',
                    r'joined .* in \d{4}', 'joined the company',
                    'holds a degree', 'received his', 'received her', 'earned his', 'earned her',
                    'graduated from', 'bachelor', 'master', 'mba', r'ph\.?d',
                    'professional geologist', r'p\.geo', r'p\.eng',
                    r'^he has', r'^she has', r'^he is', r'^she is', r'^mr\.', r'^ms\.', r'^mrs\.',
                    'his career', 'her career', 'his expertise', 'her expertise',
                    'brings .* years', 'brings extensive', 'brings over',
                    'responsible for', 'oversees', 'manages', 'leads the',
                    'board of directors', 'advisory board', 'audit committee',
                    r'^[A-Z][a-z]+\s+[A-Z][a-z]+\s+(has|is|was|brings|joined|serves)',
                    'successful entrepreneur', 'founded several', 'founded multiple',
                    'worked at', 'worked for', 'employed at', 'employed by',
                    r'spent \d+ years', 'where he', 'where she',
                    'managing director', 'vice president', 'chief financial officer',
                    'chief executive', 'portfolio manager', 'investment banker',
                    # Professional credential patterns (CPAs, engineers, etc.)
                    r'\bcpa\b', r'\bca\b.*finance', 'chartered accountant', 'certified public accountant',
                    'senior finance leadership', 'finance leadership', 'finance executive',
                    # Accomplishment/result patterns for bios
                    'results oriented', 'results-oriented', 'accomplished', 'accomplished mining',
                    'demonstrated history', 'proven track record', 'track record of',
                    # Mining executive bio patterns
                    'mining executive', 'mining professional', 'exploration geologist',
                    'mine development', 'mining industry', 'mining operations',
                ]

                for ind in bio_indicators:
                    if re.search(ind, text_lower):
                        return True

                # Check if text starts with a person's name pattern
                name_start_pattern = r'^[A-Z][a-z]+\s+(?:\([^)]+\)\s+)?[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\s+(is|has|was|brings|joined|serves|holds)'
                if re.match(name_start_pattern, text):
                    return True

                # Check for multiple executive titles in short text (likely team page content)
                exec_titles = ['ceo', 'cfo', 'coo', 'president', 'chairman', 'director',
                              'vice president', 'vp', 'chief', 'officer', 'executive']
                title_count = sum(1 for t in exec_titles if t in text_lower)
                if title_count >= 2 and len(text) < 300:
                    return True

                return False

            # Strategy 1: Look for specific content areas
            content_selectors = [
                'article', '.content', '.main-content', '#content',
                '[class*="about"]', '[class*="corporate"]', 'main', '.uk-section'
            ]
            for selector in content_selectors:
                element = soup.select_one(selector)
                if element:
                    # Get all paragraphs but filter out biographies
                    paragraphs = element.find_all('p')
                    if paragraphs:
                        valid_paras = []
                        for p in paragraphs[:10]:  # Check up to 10 paragraphs
                            p_text = p.get_text(strip=True)
                            if len(p_text) > 50 and not is_biography_text(p_text):
                                valid_paras.append(p_text)
                            if len(valid_paras) >= 5:
                                break
                        if valid_paras:
                            desc_text = ' '.join(valid_paras)
                            if len(desc_text) > len(description):
                                description = desc_text
                    break

            # Strategy 2: If no specific container, look for first substantial paragraphs on page
            # But SKIP paragraphs that are in team/leadership/management sections
            if not description or len(description) < 100:
                all_paragraphs = soup.find_all('p')
                substantial_paras = []
                for p in all_paragraphs:
                    text = p.get_text(strip=True)
                    # Look for company-describing paragraphs (not navigation, not person bios)
                    if len(text) > 80:
                        text_lower = text.lower()

                        # Check if this paragraph is inside a team/leadership section
                        # by looking at parent containers
                        in_team_section = False
                        for parent in p.parents:
                            if parent.name in ['section', 'div', 'article']:
                                parent_class = ' '.join(parent.get('class', []))
                                parent_id = parent.get('id', '')
                                parent_text = parent_class + ' ' + parent_id
                                team_indicators = ['team', 'leadership', 'management', 'executive',
                                                  'director', 'officer', 'board', 'people', 'staff']
                                if any(ind in parent_text.lower() for ind in team_indicators):
                                    in_team_section = True
                                    break
                                # Also check for nearby headers that indicate team section
                                prev_header = parent.find_previous(['h1', 'h2', 'h3'])
                                if prev_header:
                                    header_text = prev_header.get_text(strip=True).lower()
                                    if any(ind in header_text for ind in team_indicators):
                                        in_team_section = True
                                        break

                        if in_team_section:
                            continue

                        # Comprehensive bio detection - much more thorough than before
                        bio_indicators = [
                            # Experience patterns
                            'years of experience', 'years experience', 'extensive experience',
                            'over \\d+ years', 'more than \\d+ years',
                            # Role/position history
                            'has served as', 'served as', 'previously served',
                            'formerly', 'former', 'prior to', 'prior to that',
                            'currently serves', 'currently the', 'is the', 'was the',
                            'joined .* in \\d{4}', 'joined the company',
                            # Education/credentials
                            'holds a degree', 'received his', 'received her', 'earned his', 'earned her',
                            'graduated from', 'bachelor', 'master', 'mba', 'ph\\.?d',
                            'professional geologist', 'p\\.geo', 'p\\.eng',
                            # Personal pronouns indicating biography
                            '^he has', '^she has', '^he is', '^she is', '^mr\\.', '^ms\\.', '^mrs\\.',
                            'his career', 'her career', 'his expertise', 'her expertise',
                            'his role', 'her role', 'his responsibilities', 'her responsibilities',
                            # Career narrative
                            'brings .* years', 'brings extensive', 'brings over',
                            'responsible for', 'oversees', 'manages', 'leads the',
                            'board of directors', 'advisory board', 'audit committee',
                            # Name patterns (John Smith has...)
                            r'^[A-Z][a-z]+\s+[A-Z][a-z]+\s+(has|is|was|brings|joined|serves)',
                            # Entrepreneur/founder bio patterns
                            'successful entrepreneur', 'founded several', 'founded multiple',
                            'led the .* division', 'exploration division', 'mining division',
                            # Work history
                            'worked at', 'worked for', 'employed at', 'employed by',
                            'spent \\d+ years', 'where he', 'where she',
                            # Professional credential patterns (CPAs, engineers, etc.)
                            '\\bcpa\\b', '\\bca\\b.*finance', 'chartered accountant', 'certified public accountant',
                            'senior finance leadership', 'finance leadership', 'finance executive',
                            # Accomplishment/result patterns for bios
                            'results oriented', 'results-oriented', 'accomplished', 'accomplished mining',
                            'demonstrated history', 'proven track record', 'track record of',
                            # Mining executive bio patterns
                            'mining executive', 'mining professional', 'exploration geologist',
                            'mine development', 'mining industry', 'mining operations',
                        ]

                        is_bio = False
                        for ind in bio_indicators:
                            if re.search(ind, text_lower):
                                is_bio = True
                                break

                        # Additional check: if text starts with a person's name pattern
                        # Pattern: "FirstName LastName is/has/was/brings..."
                        name_start_pattern = r'^[A-Z][a-z]+\s+(?:\([^)]+\)\s+)?[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\s+(is|has|was|brings|joined|serves|holds)'
                        if re.match(name_start_pattern, text):
                            is_bio = True

                        # Check if text mentions too many executive titles (likely team page content)
                        exec_titles = ['ceo', 'cfo', 'coo', 'president', 'chairman', 'director',
                                      'vice president', 'vp', 'chief', 'officer', 'executive']
                        title_count = sum(1 for t in exec_titles if t in text_lower)
                        if title_count >= 2 and len(text) < 300:
                            is_bio = True

                        if not is_bio:
                            substantial_paras.append(text)
                            if len(substantial_paras) >= 3:
                                break

                if substantial_paras:
                    combined = ' '.join(substantial_paras)
                    if len(combined) > len(description):
                        description = combined

            # Validate and update description if we found something better
            def is_valid_description(desc):
                return is_valid_company_description(
                    desc, self.extracted_data['company'].get('name', '')
                )

            # Check if current description is already good (from homepage)
            # Don't replace a good homepage description with content from about pages
            # (which often have team/bio mixed in)
            current_desc = self.extracted_data['company'].get('description', '')
            current_is_good = is_valid_description(current_desc) and len(current_desc) > 100

            # Only update description if:
            # 1. We found a valid one AND
            # 2. Either we don't have one OR the new one is significantly better
            if description and is_valid_description(description):
                # If we already have a good description, only replace if new one is much longer
                # and doesn't look like it came from a team page
                if current_is_good:
                    # Only replace if new description is at least 50% longer
                    if len(description) > len(current_desc) * 1.5:
                        self.extracted_data['company']['description'] = description[:1000]
                else:
                    # Current description is missing or garbage, use new one
                    self.extracted_data['company']['description'] = description[:1000]

            # Look for incorporation/founding info
            page_text = soup.get_text()

            # ENHANCED: Extract ticker if not found on homepage
            # Many companies (North Peak Resources) show ticker info on about/corporate pages
            if not self.extracted_data['company'].get('ticker_symbol'):
                self._extract_ticker_from_page(soup, page_text, "about page")

            # Founded/Incorporated year
            year_patterns = [
                r'(?:founded|incorporated|established|formed)\s+(?:in\s+)?(\d{4})',
                r'since\s+(\d{4})',
            ]
            for pattern in year_patterns:
                match = re.search(pattern, page_text, re.IGNORECASE)
                if match:
                    year = int(match.group(1))
                    if 1900 < year < 2030:
                        self.extracted_data['company']['incorporation_year'] = year
                        break

            # Jurisdiction
            jurisdiction_patterns = [
                r'(?:incorporated|registered)\s+(?:in|under)\s+(?:the\s+)?(?:laws\s+of\s+)?([A-Za-z\s]+?)(?:\.|,|\s+and)',
                r'(?:British Columbia|Ontario|Quebec|Alberta|Nevada|Delaware|Colorado)',
            ]
            for pattern in jurisdiction_patterns:
                match = re.search(pattern, page_text, re.IGNORECASE)
                if match:
                    jurisdiction = match.group(1) if match.lastindex else match.group(0)
                    self.extracted_data['company']['jurisdiction'] = jurisdiction.strip()
                    break

            # ENHANCED: Extract PDFs from about/corporate pages
            # Some companies (North Peak) have presentations on their investor/corporate page
            # which may be scraped as "about page" due to URL matching
            for link in soup.find_all('a', href=True):
                href = link.get('href', '')
                if '.pdf' in href.lower():
                    doc = self._classify_document(link, url)
                    if doc:
                        # Avoid duplicates
                        existing_urls = [d.get('source_url') for d in self.extracted_data['documents']]
                        if doc.get('source_url') not in existing_urls:
                            self.extracted_data['documents'].append(doc)

            logger.info(f"[OK] About page scraped: {url}")

        except Exception as e:
            self.errors.append(f"About page error ({url}): {str(e)}")

    async def _scrape_team_page(self, crawler, config, url: str):
        """Scrape team/management page for people info."""
        if url in self.visited_urls:
            return

        try:
            result = await crawler.arun(url=url, config=config)
            if not result.success:
                return

            self.visited_urls.add(url)
            soup = BeautifulSoup(result.html, 'html.parser')

            # Find team member containers
            member_selectors = [
                '.team-member', '.member', '.person', '.executive',
                '.director', '.management-member', '[class*="team-member"]',
                '[class*="executive"]', '[class*="director"]', '.bio-card'
            ]

            members_found = []

            for selector in member_selectors:
                members = soup.select(selector)
                if members:
                    for member in members:
                        person = self._extract_person_from_element(member, url)
                        if person and person.get('full_name'):
                            members_found.append(person)
                    break

            # If no structured members found, try header-based patterns (h3 name, h4 title)
            if not members_found:
                # Strategy 2: Look for h3/h4 pairs (common pattern: h3=name, h4=title, p=bio)
                headers = soup.find_all('h3')
                for h3 in headers:
                    name = h3.get_text(strip=True)
                    # Skip section headers
                    if not name or len(name) > 80 or len(name) < 4:
                        continue
                    # Skip if it looks like a section title (all caps, ends with common section words)
                    name_lower = name.lower()
                    if any(x in name_lower for x in ['management', 'team', 'directors', 'officers', 'advisory', 'corporate']):
                        continue

                    # Look for title in next h4 sibling
                    title = None
                    next_elem = h3.find_next_sibling()
                    if next_elem and next_elem.name == 'h4':
                        title = next_elem.get_text(strip=True)

                    # Look for bio in following paragraph
                    bio = None
                    for sibling in h3.find_next_siblings(['p'])[:2]:
                        text = sibling.get_text(strip=True)
                        if text and len(text) > 50:
                            bio = text[:1500]
                            break

                    if name and (title or bio):
                        members_found.append({
                            'full_name': name,
                            'title': title or '',
                            'biography': bio or '',
                            'source_url': url,
                            'extracted_at': datetime.utcnow().isoformat(),
                        })

            # If still no members, try text pattern extraction
            if not members_found:
                members_found = self._extract_people_from_text(soup, url)

            # Determine role type based on page URL
            url_lower = url.lower()
            role_type = 'executive'
            if 'board' in url_lower or 'director' in url_lower:
                role_type = 'board_director'
            elif 'technical' in url_lower or 'advisor' in url_lower:
                role_type = 'technical_team'

            for person in members_found:
                if not person.get('role_type'):
                    person['role_type'] = role_type
                self.extracted_data['people'].append(person)

            logger.info(f"[OK] Team page scraped: {len(members_found)} people found")

        except Exception as e:
            self.errors.append(f"Team page error ({url}): {str(e)}")

    def _extract_person_from_element(self, element, source_url: str) -> Optional[Dict]:
        """Extract person info from a team member element."""
        person = {
            'source_url': source_url,
            'extracted_at': datetime.utcnow().isoformat(),
        }

        # Name
        name_selectors = ['h2', 'h3', 'h4', '.name', '.title', '[class*="name"]']
        for selector in name_selectors:
            name_elem = element.select_one(selector)
            if name_elem:
                name = name_elem.get_text(strip=True)
                if name and len(name) < 100 and not self._is_title(name):
                    person['full_name'] = name
                    break

        # Title/Position
        title_selectors = ['.position', '.title', '.role', '[class*="position"]', '[class*="title"]', 'p']
        for selector in title_selectors:
            title_elem = element.select_one(selector)
            if title_elem:
                title = title_elem.get_text(strip=True)
                if title and self._is_title(title) and len(title) < 100:
                    person['title'] = title
                    break

        # Photo
        img = element.find('img')
        if img and img.get('src'):
            person['photo_url'] = urljoin(source_url, img['src'])

        # Bio (longer text)
        bio_selectors = ['.bio', '.biography', '.description', 'p']
        for selector in bio_selectors:
            bio_elems = element.select(selector)
            for bio_elem in bio_elems:
                bio = bio_elem.get_text(strip=True)
                if bio and len(bio) > 50 and bio != person.get('title'):
                    person['biography'] = bio[:1500]
                    break
            if person.get('biography'):
                break

        # LinkedIn
        linkedin = element.find('a', href=lambda x: x and 'linkedin.com' in x.lower())
        if linkedin:
            person['linkedin_url'] = linkedin['href']

        return person if person.get('full_name') else None

    def _extract_people_from_text(self, soup, source_url: str) -> List[Dict]:
        """Extract people from page text when structured elements aren't available."""
        people = []

        # Common executive titles
        title_patterns = [
            r'((?:Dr\.?\s+)?[A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,3})[,\s]+(?:the\s+)?(CEO|CFO|COO|President|Chairman|Director|VP|Vice President|Chief [A-Za-z]+ Officer)',
        ]

        page_text = soup.get_text()
        for pattern in title_patterns:
            matches = re.findall(pattern, page_text)
            for match in matches:
                name, title = match
                if len(name) < 60:
                    people.append({
                        'full_name': name.strip(),
                        'title': title.strip(),
                        'source_url': source_url,
                        'extracted_at': datetime.utcnow().isoformat(),
                    })

        return people

    def _is_title(self, text: str) -> bool:
        """Check if text looks like a job title."""
        title_keywords = [
            'ceo', 'cfo', 'coo', 'president', 'chairman', 'director',
            'vp', 'vice', 'chief', 'officer', 'manager', 'head',
            'executive', 'founder', 'partner', 'advisor', 'geologist',
            'engineer', 'counsel', 'secretary'
        ]
        text_lower = text.lower()
        return any(kw in text_lower for kw in title_keywords)

    _FLAGSHIP_LEAD = re.compile(r'^(?:our|the)?\s*flagship(s)?\b', re.IGNORECASE)
    # Only an explicit separator puts the name in the heading itself. The
    # first version took any text after 'flagship' as the name, so the common
    # "Flagship Gold Project" heading produced a project called "Gold Project"
    # and made it the flagship, and the real name in the next heading was never
    # read (review of the b127 fix, 2026-09-28). A hyphen or en dash counts
    # only with spaces round it, because "Silver-Gold" is a descriptor.
    _FLAGSHIP_SEPARATOR = re.compile(r'\s*[:|—]\s*|\s+[-–]\s+')
    _PROJECT_WORDS = frozenset({'project', 'property', 'asset', 'deposit', 'mine', 'operation'})
    _PROJECT_WORDS_PLURAL = frozenset({'projects', 'properties', 'assets', 'deposits', 'mines', 'operations'})
    # "Flagship Silver-Gold Project in Mexico": a trailing location is part of
    # the label, not a name.
    _LABEL_LOCATION_TAIL = re.compile(r'\s+(?:located\s+)?(?:in|at|near)\s+\S.*$', re.IGNORECASE)
    # Words that describe a project without naming it: every commodity word
    # score_commodity knows, element symbols, and stage/style adjectives.
    _PROJECT_DESCRIPTORS = frozenset(
        {part for key, words in _COMMODITY_WORDS.items()
         for part in re.split(r'[\s_\-]+', ' '.join([key] + words)) if part}
        | {
            'au', 'ag', 'cu', 'zn', 'pb', 'ni', 'co', 'li', 'mo', 'u', 'pgm', 'pge',
            'pgms', 'pges', 'moly', 'iron', 'ore', 'potash', 'phosphate', 'coal',
            'diamond', 'diamonds', 'helium', 'metal', 'metals', 'base', 'precious',
            'polymetallic', 'critical', 'battery', 'mineral', 'minerals', 'mining',
            'exploration', 'development', 'advanced', 'stage', 'core', 'key',
            'district', 'scale', 'high', 'grade', 'large', 'open', 'pit',
            'underground', 'producing', 'production', 'past', 'porphyry',
            'epithermal', 'vms', 'heap', 'leach', 'bulk', 'tonnage', 'new', 'main',
            'primary', 'principal', 'and', 'the', 'our', 'a',
        }
    )

    @classmethod
    def _label_words(cls, text: str) -> list:
        text = cls._LABEL_LOCATION_TAIL.sub('', text or '')
        return [w for w in re.split(r'[\s\-–—/&,+]+', text.lower()) if w]

    @classmethod
    def _is_generic_project_label(cls, name: str) -> bool:
        """True for a name made only of commodity/descriptor words and a
        generic project word -- 'Gold Project', 'Copper Asset' -- which
        describes a project without naming it."""
        return all(
            w in cls._PROJECT_DESCRIPTORS or w in cls._PROJECT_WORDS
            or w in cls._PROJECT_WORDS_PLURAL
            for w in cls._label_words(name)
        )

    @classmethod
    def _parse_flagship_heading(cls, text: str):
        """(plural, name) when the heading is a flagship label, else None.

        name is the text after an explicit separator ("Flagship Project:
        Golden Summit"), or '' when the heading is only a label ("Flagship
        Gold Project") and the name has to come from the next heading. A
        heading with other words and no separator ("Flagship Golden Summit
        Project") is not read: without a separator the name cannot be told
        from the label.
        """
        lead = cls._FLAGSHIP_LEAD.match((text or '').strip())
        if not lead:
            return None
        tail = text.strip()[lead.end():]
        sep = cls._FLAGSHIP_SEPARATOR.search(tail)
        label, name = (tail[:sep.start()], tail[sep.end():].strip()) if sep else (tail, '')
        plural = bool(lead.group(1))
        for word in cls._label_words(label):
            if word in cls._PROJECT_WORDS_PLURAL:
                plural = True
            elif word not in cls._PROJECT_WORDS and word not in cls._PROJECT_DESCRIPTORS:
                return None
        return plural, name

    def _find_homepage_flagship(self, soup) -> Optional[str]:
        """Name of the project a homepage presents as its flagship, or None.

        Two layouts: the name in the heading after a separator ("Flagship
        Project: Golden Summit"), or a label heading ("Flagship Project",
        "Flagship Gold Project") with the name in the next heading down. A
        plural heading ("Flagship Projects", Rio Silver's index) names no
        single flagship and yields None.
        """
        headings = soup.find_all(['h1', 'h2', 'h3', 'h4'])
        for i, header in enumerate(headings):
            parsed = self._parse_flagship_heading(header.get_text(' ', strip=True))
            if parsed is None:
                continue
            plural, rest = parsed
            if plural:
                return None
            if rest and not self._is_generic_project_label(rest):
                return rest if self._is_valid_project_name(rest) else None
            for following in headings[i + 1:i + 3]:
                text = following.get_text(' ', strip=True)
                if self._parse_flagship_heading(text) is not None:
                    break
                if self._is_generic_project_label(text):
                    continue
                if self._is_valid_project_name(text):
                    return text
            return None
        return None

    def _is_valid_project_name(self, name: str) -> bool:
        """
        Intelligently validate if a string is a valid project name.
        Returns False for narrative text, taglines, section headers, and generic terms.

        Good project names are typically:
        - Short (1-5 words, usually < 40 characters)
        - Proper nouns (place names, geographic features)
        - End with words like "Project", "Mine", "Property", "Deposit" (optional)

        Bad project names are:
        - Long narrative sentences
        - Taglines/slogans ("Picking Up Where Historic Miners Left Off")
        - Section headers ("Our Projects", "Maps & Sections")
        - Generic descriptive text
        """
        if not name or len(name) < 2:
            return False

        # Structural rejects shared with the savers and the verifier: drill
        # targets, zones, media. This stack passed "District Drill Targets"
        # and "Project 3D Animations" in the 2026-09-28 survey.
        if project_name_rejection_reason(name):
            return False

        name_lower = name.lower().strip()
        name_stripped = name.strip()

        # ===== SECTION HEADINGS AND BARE DESCRIPTORS =====
        # These reach here from project pages whose first usable heading is a
        # section title rather than a name. They were rejected only in
        # _post_process_data, so a page could "succeed" with one of them and
        # suppress the URL-slug fallback, then have it thrown away later --
        # which is how Scorpio Gold ended up with no projects at all.
        _SECTION_HEADINGS = (
            'drilling highlights', 'exploration highlights', 'highlights',
            'recent results', 'key results', 'latest results',
            'high-grade project', 'high grade project', 'flagship project',
            'flagship property', 'core project', 'main project',
            'current project', 'project highlights', 'property highlights',
        )
        if name_lower in _SECTION_HEADINGS:
            return False
        if name_lower.endswith(' highlights') or name_lower.startswith('highlights'):
            return False

        # ===== SECTION HEADINGS =====
        # A section heading with any modifier in front of it. The exact-match
        # list below catches "projects" and "our projects" but not "Flagship
        # Projects", which is what Rio Silver's index page uses -- so the index
        # heading was stored as a project for all of their properties.
        # The leading group includes section nouns so pairs like "project
        # portfolio" and "asset portfolio" are caught as well as "our projects".
        if re.fullmatch(
            r'(our|the|its|their|key|core|current|featured|flagship|active|'
            r'principal|main|primary|selected|other|additional|'
            r'project|property|asset|mineral|mining|exploration)?\s*'
            r'(projects?|properties|property|assets?|portfolio|holdings)',
            name_lower,
        ):
            return False

        # ===== LENGTH HEURISTICS =====
        # Real project names are short - typically 1-5 words
        word_count = len(name_stripped.split())
        if word_count > 8:  # More than 8 words is almost certainly narrative
            return False

        # Names over 60 chars are suspicious (unless they're project + location)
        if len(name_stripped) > 60 and word_count > 5:
            return False

        # ===== GENERIC/NAVIGATION TERMS =====
        invalid_exact_names = [
            'deposit', 'mine', 'project', 'property', 'claim', 'prospect',
            'the project', 'the deposit', 'the mine', 'our project', 'our projects',
            'projects', 'properties', 'operations', 'assets', 'home', 'about',
            'about us', 'contact', 'news', 'investors', 'team', 'management',
            'overview', 'gallery', 'maps', 'documents', 'introduction',
            'maps & sections', 'maps and sections', 'photo gallery', 'video gallery',
            # Business-model pages, not properties. "Prospect generator" is a
            # standard junior-mining term (Eagle Plains and Skyharbour both
            # publish one), so the page sits alongside the real project pages
            # and gets picked up as though it were one.
            'prospect generator', 'prospect generator model', 'business model',
            'project generation', 'joint ventures', 'partnerships', 'strategy',
            # In-page section headings on project pages. Scorpio Gold's
            # Manhattan District page carries no h1/h2 at all, so the extractor
            # falls through to whatever heading-like text it can find and
            # returned "Goals & Milestones" as the property name.
            'goals & milestones', 'goals and milestones', 'milestones',
            'investment highlights', 'why invest', 'key highlights',
            'goals', 'objectives', 'vision', 'mission', 'our approach',
            'downloads', 'resources', 'media', 'highlights', 'location map',
            # Technical/scientific section names (not actual projects)
            'alteration', 'metallurgy', 'mineralization', 'geological setting',
            'geology', 'geochemistry', 'geophysics', 'stratigraphy', 'structure',
            'technical reports', 'image gallery', 'photo gallery', 'maps & figures',
            'resource', 'resource estimate', 'mineral resource', 'reserves',
            'drilling', 'exploration', 'development', 'production', 'processing',
            'infrastructure', 'environment', 'permitting', 'social', 'sustainability',
            'history', 'project history', 'background', 'corporate', 'summary',
            # Regulatory/legal disclosure sections (not projects)
            'national instrument 43-101', 'ni 43-101', '43-101', 'ni43-101',
            'national instrument 43-101 disclosure', 'ni 43-101 disclosure',
            'qualified person', 'qualified persons', 'qp', 'qp statement',
            'cautionary statement', 'forward-looking statements', 'forward looking',
            'disclaimer', 'legal', 'terms of use', 'privacy policy',
            'technical disclosure', 'mineral resource disclosure',
        ]
        if name_lower in invalid_exact_names:
            return False

        # ===== NARRATIVE/TAGLINE DETECTION =====
        # Taglines often have certain patterns
        narrative_patterns = [
            # Starting with action verbs (tagline indicator)
            r'^(picking|unlocking|discovering|exploring|developing|building|creating|leading|driving)',
            # Starting with gerunds
            r'^(advancing|expanding|growing|transforming|delivering|pursuing)',
            # Promotional phrases
            r'where .* left off', r'the future of', r'premier', r'world-?class',
            r'next generation', r'cutting[- ]edge', r'industry[- ]leading',
            # Descriptive narrative
            r'^a\s+', r'^an\s+', r'^the\s+(?![\w]+\s+(?:project|mine|property|deposit))',
            # Question forms
            r'\?$',
            # Sentences (contains punctuation patterns typical of sentences)
            r'\.\s+[A-Z]',  # Period followed by capital letter (multiple sentences)
        ]
        for pattern in narrative_patterns:
            if re.search(pattern, name_lower):
                return False

        # ===== MEDIA/DOCUMENT CONTENT =====
        media_indicators = [
            'video presentation', 'technical presentation', 'corporate presentation',
            'investor presentation', 'press release', 'news release',
            'annual report', 'quarterly report', 'financial statement',
            'webinar', 'interview', 'pdf', 'download', 'view more', 'read more',
            'click here', 'learn more', 'see details',
        ]
        for indicator in media_indicators:
            if indicator in name_lower:
                return False

        # ===== STRUCTURAL INDICATORS OF BAD NAMES =====
        # Names with "unpatented mining claims" are descriptive text, not project names
        if 'unpatented' in name_lower or 'staked claims' in name_lower:
            return False

        # Names that are mostly lowercase words (proper nouns should be capitalized)
        words = name_stripped.split()
        if len(words) >= 3:
            lowercase_words = [w for w in words if w[0].islower() and w.lower() not in ['the', 'of', 'at', 'in', 'and', 'or', 'for', 'to', 'a', 'an']]
            if len(lowercase_words) >= len(words) * 0.6:  # More than 60% lowercase = likely narrative
                return False

        # ===== GEOCHEMISTRY/SAMPLE DATA (from onboard_company.py) =====
        geochemistry_patterns = [
            r'^\d+\s*[-–]\s*\d+',  # Number ranges like "1-50" or "100-200"
            r'^\d+[a-z]*\s*$',  # Just numbers with optional letter suffix
            r'sample\s*(id|no|number|#)',
            r'\b(au|ag|cu|pb|zn|ni|co)\s*[-–]\s*\d+',
            r'\bsed\s+(au|ag|cu|pb|zn)',
            r'\b(lake|stream|soil|rock)\s+sed\b',
        ]
        for pattern in geochemistry_patterns:
            if re.search(pattern, name_lower):
                return False

        # ===== YEAR-BASED PROGRAM NAMES =====
        # e.g., "2024 Drill Program", "2025 Exploration"
        year_program_pattern = r'^20\d{2}\s+(drill|drilling|exploration|sampling|field)\s*(program|campaign|season)?'
        if re.search(year_program_pattern, name_lower):
            return False

        # ===== POSITIVE INDICATORS (boost confidence) =====
        # Names ending with project-related words are more likely valid
        project_suffixes = ['project', 'mine', 'property', 'deposit', 'prospect', 'claims', 'trend', 'belt', 'district']
        has_project_suffix = any(name_lower.endswith(suffix) for suffix in project_suffixes)

        # Names that look like place names (capitalized proper nouns)
        looks_like_place_name = (
            len(words) >= 1 and
            len(words) <= 4 and
            words[0][0].isupper() and
            len(name_stripped) < 50
        )

        # If it has a project suffix or looks like a place name, it's probably valid
        if has_project_suffix or looks_like_place_name:
            return True

        # For names without clear positive indicators, be more conservative
        # Allow if short and doesn't have negative indicators
        if word_count <= 4 and len(name_stripped) < 40:
            return True

        return False

    async def _scrape_investor_page(self, crawler, config, url: str):
        """Scrape investor relations page for documents and financial info."""
        if url in self.visited_urls:
            return

        try:
            result = await crawler.arun(url=url, config=config)
            if not result.success:
                return

            self.visited_urls.add(url)
            soup = BeautifulSoup(result.html, 'html.parser')

            # Find all PDF links on this page
            for link in soup.find_all('a', href=True):
                href = link.get('href', '')
                if '.pdf' in href.lower():
                    doc = self._classify_document(link, url)
                    if doc:
                        self.extracted_data['documents'].append(doc)

            # Extract PDFs from iframe src (ProcessWire/Adnet sites use viewerjs)
            # Pattern: <iframe src="/viewerjs/#../path/to/file.pdf">
            # The relative path after # is relative to the viewer path, not the page URL
            for iframe in soup.find_all('iframe', src=True):
                src = iframe.get('src', '')
                if '.pdf' in src.lower():
                    # Extract PDF path - handle ViewerJS fragment paths correctly
                    if '#' in src:
                        # ViewerJS pattern: /viewerjs/#../site/assets/file.pdf
                        # The ../ is relative to /viewerjs/, not the current page
                        viewer_path = src.split('#')[0]  # e.g., /viewerjs/
                        pdf_path = src.split('#')[1]      # e.g., ../site/assets/file.pdf
                        viewer_url = urljoin(url, viewer_path)  # Full viewer URL
                        pdf_url = urljoin(viewer_url, pdf_path)  # Resolve relative path from viewer
                    else:
                        # pdf_path must be set here too: the filename below reads
                        # it, and without this a plain PDF iframe raised NameError
                        # (or reused the previous iframe's title)
                        pdf_path = src
                        pdf_url = urljoin(url, src)

                    # Skip duplicates
                    if any(d.get('source_url') == pdf_url for d in self.extracted_data['documents']):
                        continue

                    # Get title from filename
                    filename = pdf_path.split('/')[-1].replace('.pdf', '').replace('_', ' ').replace('-', ' ')
                    title = filename.title()

                    # Classify - iframes on investor pages are usually presentations
                    doc_type = 'presentation' if 'presentation' in pdf_url.lower() or 'corporate' in pdf_url.lower() else 'other'

                    self.extracted_data['documents'].append({
                        'source_url': pdf_url,
                        'title': title[:500],
                        'document_type': doc_type,
                        'extracted_at': datetime.utcnow().isoformat(),
                    })
                    logger.debug(f"[DOC] Found iframe PDF: {title[:50]}")

            # Find and follow sub-pages for presentations, fact sheets, and reports
            sub_page_keywords = [
                'presentation', 'corp-presentation', 'corporate-presentation',
                'fact-sheet', 'factsheet', 'fact_sheet', '1pager', 'one-pager',
                'reports', 'documents', 'filings', 'annual-report'
            ]
            for link in soup.find_all('a', href=True):
                href = link.get('href', '').lower()
                link_text = link.get_text(strip=True).lower()
                combined = href + ' ' + link_text

                # Check if this links to a sub-page with key documents
                if any(kw in combined for kw in sub_page_keywords):
                    full_url = urljoin(url, link.get('href', ''))
                    if full_url not in self.visited_urls and self.base_url in full_url:
                        await self._scrape_document_subpage(crawler, config, full_url)

            # Look for stock info
            page_text = soup.get_text()

            # ENHANCED: Extract ticker if not found on homepage
            # Many companies (like North Peak Resources) only show ticker info on investor pages
            if not self.extracted_data['company'].get('ticker_symbol'):
                self._extract_ticker_from_page(soup, page_text, "investor page")

            # Market cap
            market_cap_pattern = r'market\s+cap(?:italization)?[:\s]+\$?([\d,\.]+)\s*(million|billion|M(?![a-zA-Z])|B(?![a-zA-Z]))?'
            match = re.search(market_cap_pattern, page_text, re.IGNORECASE)
            if match:
                value = float(match.group(1).replace(',', ''))
                multiplier = match.group(2)
                if multiplier and multiplier.lower() in ['million', 'm']:
                    value *= 1_000_000
                elif multiplier and multiplier.lower() in ['billion', 'b']:
                    value *= 1_000_000_000
                self.extracted_data['company']['market_cap_usd'] = value

            # Shares outstanding
            shares_pattern = r'shares\s+outstanding[:\s]+([\d,\.]+)\s*(million|M(?![a-zA-Z]))?'
            match = re.search(shares_pattern, page_text, re.IGNORECASE)
            if match:
                value = float(match.group(1).replace(',', ''))
                if match.group(2):
                    value *= 1_000_000
                self.extracted_data['company']['shares_outstanding'] = int(value)

            logger.info(f"[OK] Investor page scraped: {len(self.extracted_data['documents'])} documents found")

        except Exception as e:
            self.errors.append(f"Investor page error ({url}): {str(e)}")

    async def _scrape_document_subpage(self, crawler, config, url: str):
        """Scrape a sub-page (like /presentations/ or /fact-sheet/) for documents."""
        if url in self.visited_urls:
            return

        try:
            # First, check if this URL serves a PDF directly using requests
            # Some sites serve PDFs from URLs like /1pager/ or /corp-presentation/
            try:
                # Redirects such as /presentation-link/ -> PDF are followed one
                # hop at a time, each through is_safe_url; the old check of
                # first and last URL only let an unsafe middle hop be dialled.
                # Runs in a thread so the event loop is not blocked.
                is_pdf, final_url = await asyncio.to_thread(_probe_pdf, url, 10)

                if is_pdf:
                    # This URL serves a PDF directly - add it as a document
                    # Use original URL for visited tracking, but final_url for the document
                    self.visited_urls.add(url)
                    self.visited_urls.add(final_url)  # Also mark final URL as visited

                    # Classify based on both original URL and final URL
                    combined_lower = (url + ' ' + final_url).lower()

                    # Determine document type from URL
                    doc_type = 'other'
                    if any(kw in combined_lower for kw in ['presentation', 'corp-presentation', 'corporate-presentation']):
                        doc_type = 'presentation'
                    elif any(kw in combined_lower for kw in ['fact', '1pager', 'one-pager']):
                        doc_type = 'fact_sheet'

                    # Extract title from final URL slug (the actual PDF filename)
                    path = urlparse(final_url).path.rstrip('/')
                    slug = path.split('/')[-1] if path else 'document'
                    # Remove .pdf extension if present
                    if slug.lower().endswith('.pdf'):
                        slug = slug[:-4]
                    title = slug.replace('-', ' ').replace('_', ' ').title()

                    doc = {
                        'source_url': final_url,  # Store actual PDF URL, not redirect URL
                        'title': title,
                        'document_type': doc_type,
                        'extracted_at': datetime.utcnow().isoformat(),
                    }
                    self.extracted_data['documents'].append(doc)
                    logger.info(f"[OK] Direct PDF detected at {final_url}: {title} ({doc_type})")
                    return
            except Exception as pdf_check_error:
                # PDF check failed, continue with regular scraping
                logger.debug(f"[DEBUG] PDF check failed for {url}: {pdf_check_error}")

            result = await crawler.arun(url=url, config=config)
            if not result.success:
                return

            self.visited_urls.add(url)
            soup = BeautifulSoup(result.html, 'html.parser')

            # Determine the page type from the URL to help with classification
            url_lower = url.lower()
            page_hint = None
            if 'presentation' in url_lower:
                page_hint = 'presentation'
            elif 'fact' in url_lower and 'sheet' in url_lower:
                page_hint = 'fact_sheet'
            elif '1pager' in url_lower or 'one-pager' in url_lower:
                page_hint = 'fact_sheet'

            # Find all PDF links
            docs_found = 0
            for link in soup.find_all('a', href=True):
                href = link.get('href', '')
                if '.pdf' in href.lower():
                    doc = self._classify_document(link, url)
                    if doc:
                        # If the page is specifically for presentations/fact sheets,
                        # override the classification if it was 'other'
                        if page_hint and doc.get('document_type') == 'other':
                            doc['document_type'] = page_hint
                        self.extracted_data['documents'].append(doc)
                        docs_found += 1

            # Extract PDFs from iframe src (ProcessWire/Adnet sites use viewerjs)
            # Pattern: <iframe src="/viewerjs/#../path/to/file.pdf">
            # The relative path after # is relative to the viewer path, not the page URL
            for iframe in soup.find_all('iframe', src=True):
                src = iframe.get('src', '')
                if '.pdf' in src.lower():
                    # Extract PDF path - handle ViewerJS fragment paths correctly
                    if '#' in src:
                        # ViewerJS pattern: /viewerjs/#../site/assets/file.pdf
                        # The ../ is relative to /viewerjs/, not the current page
                        viewer_path = src.split('#')[0]  # e.g., /viewerjs/
                        pdf_path = src.split('#')[1]      # e.g., ../site/assets/file.pdf
                        viewer_url = urljoin(url, viewer_path)  # Full viewer URL
                        pdf_url = urljoin(viewer_url, pdf_path)  # Resolve relative path from viewer
                    else:
                        # pdf_path must be set here too: the filename below reads
                        # it, and without this a plain PDF iframe raised NameError
                        # (or reused the previous iframe's title)
                        pdf_path = src
                        pdf_url = urljoin(url, src)

                    # Skip duplicates
                    if any(d.get('source_url') == pdf_url for d in self.extracted_data['documents']):
                        continue

                    # Get title from filename
                    filename = pdf_path.split('/')[-1].replace('.pdf', '').replace('_', ' ').replace('-', ' ')
                    title = filename.title()

                    # Use page_hint if available, otherwise classify based on URL/title
                    doc_type = page_hint if page_hint else 'presentation'
                    if not page_hint:
                        combined_lower = (pdf_url + ' ' + title).lower()
                        if 'presentation' in combined_lower or 'corporate' in combined_lower:
                            doc_type = 'presentation'

                    self.extracted_data['documents'].append({
                        'source_url': pdf_url,
                        'title': title[:500],
                        'document_type': doc_type,
                        'extracted_at': datetime.utcnow().isoformat(),
                    })
                    logger.debug(f"[DOC] Found iframe PDF on subpage: {title[:50]}")
                    docs_found += 1

            if docs_found > 0:
                logger.info(f"[OK] Document sub-page scraped ({url}): {docs_found} documents found")

        except Exception as e:
            self.errors.append(f"Document sub-page error ({url}): {str(e)}")

    def _classify_document(self, link, source_url: str, page_context: str = None) -> Optional[Dict]:
        """
        Classify a document link by type.

        Args:
            link: BeautifulSoup link element
            source_url: URL of the page where the link was found
            page_context: Optional context hint (e.g., "investor" for investor pages)
        """
        href = link.get('href', '')
        text = link.get_text(strip=True)
        combined = (text + ' ' + href).lower()

        doc = {
            'source_url': urljoin(source_url, href),
            'title': text or href.split('/')[-1],
            'extracted_at': datetime.utcnow().isoformat(),
        }

        # Classify document type
        if any(kw in combined for kw in ['ni 43-101', 'ni43-101', '43-101', 'technical report']):
            doc['document_type'] = 'ni43101'
        elif any(kw in combined for kw in ['preliminary economic assessment', 'pea report', 'pea study', ' pea ']):
            doc['document_type'] = 'pea'
        elif any(kw in combined for kw in ['presentation', 'corporate presentation', 'corpdeck', 'corp_deck', 'investor deck', 'investor_deck', 'company deck', 'company_deck']):
            doc['document_type'] = 'presentation'
        elif any(kw in combined for kw in ['fact sheet', 'factsheet', 'fact_sheet', 'investor fact']):
            doc['document_type'] = 'fact_sheet'
        elif any(kw in combined for kw in ['annual report', 'annual-report', 'annual_report']):
            doc['document_type'] = 'annual_report'
        elif any(kw in combined for kw in ['quarterly', 'q1 ', 'q2 ', 'q3 ', 'q4 ']):
            doc['document_type'] = 'quarterly_report'
        elif any(kw in combined for kw in ['financial', 'statement']):
            doc['document_type'] = 'financial_report'
        else:
            doc['document_type'] = filing_type_from_filename(combined)

        # ENHANCED: Detect presentations by month-year pattern in filename
        # Many companies name presentations like "NPR-December-2025.pdf" or "December 2025 Presentation"
        # This is common on investor pages where the link text might just be "Prospect Mountain - December 2025"
        if doc['document_type'] == 'other' and '.pdf' in href.lower():
            # Look for month-year patterns: "December-2025", "Dec-2025", "December 2025"
            month_year_pattern = r'(january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec)[\s\-_]*(20\d{2})'
            if re.search(month_year_pattern, combined, re.IGNORECASE):
                # PDFs with month-year naming on investor pages are typically presentations
                # unless they contain financial report indicators
                financial_indicators = ['financial', 'statement', 'quarterly', 'annual report', 'md&a', 'mda']
                if not any(fi in combined for fi in financial_indicators):
                    doc['document_type'] = 'presentation'
                    logger.debug(f"[DOC] Detected presentation by month-year pattern: {href}")

        # Extract year
        year_match = re.search(r'(20\d{2})', combined)
        if year_match:
            doc['year'] = int(year_match.group(1))

        return doc

    async def _scrape_projects_page(self, crawler, config, url: str):
        """Scrape projects/properties page."""
        if url in self.visited_urls:
            return

        try:
            result = await crawler.arun(url=url, config=config)
            if not result.success:
                return

            self.visited_urls.add(url)
            soup = BeautifulSoup(result.html, 'html.parser')
            projects_found = []

            # Invalid project names to skip (too generic or just keywords)
            invalid_names = [
                'deposit', 'mine', 'project', 'property', 'claim', 'prospect',
                'the project', 'the deposit', 'the mine', 'our project', 'our projects',
                'projects', 'properties', 'operations', 'assets', 'home', 'about',
                'about us', 'contact', 'news', 'investors', 'team', 'management',
                'overview', 'gallery', 'maps', 'documents', 'introduction'
            ]

            # Keywords that indicate media content, not actual projects
            media_keywords = [
                'video presentation', 'technical presentation', 'corporate presentation',
                'investor presentation', 'press release', 'news release', 'presentation',
                'annual report', 'quarterly report', 'financial statement',
                'technical video', 'webinar', 'interview', 'video', 'pdf', 'download'
            ]

            # Check if this is a specific project page (e.g., /projects/pino-de-plata/)
            # by looking at the URL structure and page content
            url_path = urlparse(url).path.rstrip('/')
            path_parts = [p for p in url_path.split('/') if p]

            # Classic structure: /projects/golden-summit/ (depth 2+, starts with projects)
            is_project_detail_page = (
                len(path_parts) >= 2 and
                path_parts[0] in ['projects', 'project', 'properties', 'property'] and
                path_parts[-1] not in ['projects', 'project', 'properties', 'property']
            )

            # Also detect root-level project pages (e.g., /philadelphia/, /silverton/)
            # These are common when navigation links directly to project pages
            # Check by looking for project-related content in h1/h2 headers
            if not is_project_detail_page and len(path_parts) == 1:
                # Single-segment URL - check if it looks like a project page
                slug = path_parts[0].lower()
                # Skip common non-project pages
                non_project_slugs = {
                    'home', 'about', 'about-us', 'contact', 'contact-us', 'news', 'press',
                    'investor', 'investors', 'team', 'management', 'leadership', 'board',
                    'governance', 'esg', 'sustainability', 'careers', 'subscribe', 'login',
                    'gallery', 'media', 'documents', 'reports', 'corporate', 'highlights',
                    'overview', 'history', 'events', 'calendar', 'mandates', 'shareholder',
                    'shareholders', 'presentations', 'factsheet', 'stock', 'stockinformation',
                    'inthemedia', 'faq', 'privacy', 'terms', 'legal', 'disclaimer',
                    # Section indexes, NOT individual projects. Without these the
                    # single-segment branch below treats a listing page as a detail
                    # page: riosilverinc.com/project/ has slug "project", its title
                    # contains "project" so the indicator check passes, and the
                    # page heading "Flagship Projects" was stored as the project
                    # name -- with location and commodity guessed from whatever the
                    # index page happened to mention.
                    'project', 'projects', 'property', 'properties',
                    'asset', 'assets', 'portfolio', 'operations', 'our-projects',
                    'our-properties', 'project-portfolio',
                }
                if slug not in non_project_slugs:
                    # Check if page has project indicators in title, h1, or h2
                    # Some sites use h2 for main title instead of h1
                    project_indicators = ['property', 'project', 'mine', 'deposit', 'claim',
                                        'exploration', 'mineral', 'prospect', 'gold', 'silver',
                                        'copper', 'zinc', 'nickel', 'lithium']

                    # Check page title first (most reliable indicator)
                    title = soup.find('title')
                    if title:
                        title_text = title.get_text(strip=True).lower()
                        if any(ind in title_text for ind in project_indicators):
                            is_project_detail_page = True

                    # Also check h1/h2 headers
                    if not is_project_detail_page:
                        for header in soup.find_all(['h1', 'h2'])[:3]:
                            header_text = header.get_text(strip=True).lower()
                            if any(ind in header_text for ind in project_indicators):
                                is_project_detail_page = True
                                break

            if is_project_detail_page:
                # This is a specific project page - extract project name from header or URL
                project_name = None
                description = None
                location = None

                # Strategy 1: Look for the main header (h1 or h2) that matches the URL slug
                url_slug = path_parts[-1].replace('-', ' ').replace('_', ' ').lower()
                for header in soup.find_all(['h1', 'h2']):
                    header_text = header.get_text(strip=True)
                    header_lower = header_text.lower().strip()

                    # Use intelligent validation
                    if not self._is_valid_project_name(header_text):
                        continue

                    # Check if header matches URL slug or is a reasonable project name
                    header_normalized = header_lower.replace('-', ' ').replace('_', ' ')
                    if url_slug in header_normalized or header_normalized in url_slug:
                        project_name = header_text
                        break
                    # Also accept if it's the first valid h1 or h2 on a project detail page
                    # (some sites use h2 for main content title)
                    if not project_name and header.name in ['h1', 'h2']:
                        project_name = header_text
                        break

                # Strategy 2: Try to extract project name from page title
                # e.g., "Sycamore Canyon Property – Arizona Gold & Silver" -> "Sycamore Canyon Property"
                # Prefer title if it has a more specific project indicator (Property, Project, Mine)
                title = soup.find('title')
                title_candidate = None
                if title:
                    title_text = title.get_text(strip=True)
                    # Split on common separators: |, –, -, :, —
                    separators = ['|', ' – ', ' - ', ' — ', ': ']
                    for sep in separators:
                        if sep in title_text:
                            parts = title_text.split(sep)
                            # First part is usually the project name
                            candidate = parts[0].strip()
                            if self._is_valid_project_name(candidate) and len(candidate) < 60:
                                title_candidate = candidate
                            break

                # Use title candidate if we don't have a name yet
                if not project_name and title_candidate:
                    project_name = title_candidate
                # Also prefer title candidate if it has more specific project indicators
                elif project_name and title_candidate:
                    title_lower = title_candidate.lower()
                    name_lower = project_name.lower()
                    project_terms = ['property', 'project', 'mine', 'deposit']
                    title_has_term = any(term in title_lower for term in project_terms)
                    name_has_term = any(term in name_lower for term in project_terms)
                    # If title has project term but current name doesn't, prefer title
                    if title_has_term and not name_has_term:
                        project_name = title_candidate

                # Strategy 3: If still no name, derive from URL slug
                if not project_name:
                    slug_name = path_parts[-1].replace('-', ' ').replace('_', ' ').title()
                    # Validate the slug-derived name too
                    if self._is_valid_project_name(slug_name):
                        project_name = slug_name

                # Extract description from page content
                # Look for introduction/overview section or first substantial paragraph
                intro_headers = soup.find_all(['h3', 'h4'], string=re.compile(r'introduction|overview|about', re.I))
                if intro_headers:
                    for para in intro_headers[0].find_next_siblings(['p'])[:3]:
                        para_text = para.get_text(strip=True)
                        if para_text and len(para_text) > 50:
                            description = para_text[:1000]
                            break

                if not description:
                    # Find first substantial paragraph after headers
                    # select_one, not find(): find() treats these as TAG names,
                    # so the class-based selectors could never match
                    main_content = soup.select_one('article, main, .content, .main-content, [class*="content"]')
                    search_area = main_content if main_content else soup
                    for para in search_area.find_all('p'):
                        para_text = para.get_text(strip=True)
                        if para_text and len(para_text) > 100:
                            description = para_text[:1000]
                            break

                # Location and commodity by weight of evidence, not list order.
                # The page heading is passed as emphasis because a project page
                # names its commodity and district up top, while the body often
                # mentions neighbouring deposits and other metals in passing.
                page_text = soup.get_text()
                emphasis = ' '.join(
                    h.get_text(strip=True) for h in soup.find_all(['title', 'h1', 'h2'])[:6]
                )
                location = score_location(page_text, emphasis) or location
                commodity = score_commodity(page_text, emphasis)

                # Project name has already been validated, just add it
                if project_name:
                    project = {
                        'name': project_name[:200],
                        'description': description,
                        'location': location,
                        'commodity': commodity,
                        'source_url': url
                    }
                    if not any(p.get('name', '').lower() == project['name'].lower() for p in projects_found):
                        projects_found.append(project)

            else:
                # This is a projects listing/index page - look for project links and containers

                # Strategy 1: Find project containers using CSS selectors
                project_selectors = [
                    '.project', '.property', '[class*="project"]',
                    '[class*="property"]', '.asset', 'article'
                ]

                for selector in project_selectors:
                    projects = soup.select(selector)
                    if projects:
                        for proj in projects:
                            project = self._extract_project_from_element(proj, url)
                            if project and project.get('name'):
                                # Use the new intelligent validation method
                                if self._is_valid_project_name(project['name']):
                                    projects_found.append(project)
                        break

                # Strategy 2: Look for links to project subpages
                # This catches navigation menus with project links
                for link in soup.find_all('a', href=True):
                    href = link.get('href', '')
                    href_lower = href.lower()
                    text = link.get_text(strip=True)

                    # Links that look like project pages
                    if any(kw in href_lower for kw in ['/project', '/property', '/asset', '/deposit', '/mine']):
                        if text and len(text) > 2 and len(text) < 100:
                            # Use the new intelligent validation method
                            if self._is_valid_project_name(text):
                                # Check URL depth - we only want top-level project pages
                                # e.g., /projects/golden-summit/ is good (depth 2)
                                # but /projects/golden-summit/alteration/ is a sub-section (depth 3)
                                full_url = urljoin(url, href)
                                parsed_href = urlparse(full_url)
                                href_path = parsed_href.path.rstrip('/')
                                href_parts = [p for p in href_path.split('/') if p]

                                # Only accept depth 2 (e.g., /projects/golden-summit)
                                # Skip depth 3+ (e.g., /projects/golden-summit/alteration)
                                if len(href_parts) > 2:
                                    # This is likely a sub-section page, skip it
                                    continue

                                # Avoid adding the current page or parent pages
                                if full_url.rstrip('/') != url.rstrip('/') and url.rstrip('/') in full_url:
                                    project = {
                                        'name': text[:200],
                                        'source_url': full_url
                                    }
                                    if not any(p.get('name', '').lower() == project['name'].lower() for p in projects_found):
                                        projects_found.append(project)

                # Strategy 3: If still no projects, look at headers with project keywords
                if not projects_found:
                    project_keywords = ['deposit', 'mine', 'project', 'property', 'claim', 'prospect']
                    for header in soup.find_all(['h1', 'h2', 'h3']):
                        header_text = header.get_text(strip=True)
                        header_lower = header_text.lower().strip()

                        # Use the new intelligent validation
                        if not self._is_valid_project_name(header_text):
                            continue

                        # Skip all-caps short headers (likely company name)
                        if header_text.isupper() and len(header_text.split()) <= 3:
                            continue

                        if any(kw in header_lower for kw in project_keywords):
                            description = ''
                            for sibling in header.find_next_siblings(['p', 'div'])[:3]:
                                sib_text = sibling.get_text(strip=True)
                                if sib_text and len(sib_text) > 20:
                                    description = sib_text[:500]
                                    break

                            # Scored like the homepage path; see the comment there.
                            location = score_location(header_text + ' ' + description, header_text)

                            project = {
                                'name': header_text[:200],
                                'description': description,
                                'location': location,
                                'source_url': url
                            }

                            if not any(p.get('name', '').lower() == project['name'].lower() for p in projects_found):
                                projects_found.append(project)

            # Nothing usable on the page. Fall back to the URL, which is the
            # company's own naming and beats an arbitrary heading.
            #
            # Scorpio Gold publishes at /manhattan-district/ and
            # /north-star-project/, and the first heading on each is "Drilling
            # Highlights" -- a section title. Storing that was wrong; storing
            # nothing left the company with no projects at all and out of the
            # sitemap.
            # Drop anything that will not survive validation later, so a
            # section heading cannot masquerade as a result.
            projects_found = [
                p for p in projects_found
                if self._is_valid_project_name(p.get('name', ''))
            ]

            # When the URL names a single project, it outranks every heading on
            # the page. Chasing section headings through a rejection list does
            # not converge: Scorpio Gold's /manhattan-district/ offered
            # "Drilling Highlights", and blocking that surfaced "District Drill
            # Targets" behind it.
            #
            # A path like /manhattan-district/ is the company stating the
            # project's name. A heading is whatever the page designer put
            # first. Only the URL is reliable here.
            slug = urlparse(url).path.rstrip('/').split('/')[-1]
            candidate = slug.replace('-', ' ').replace('_', ' ').strip()
            # Title-case only words that are not already mixed case, so an
            # acronym in a slug is not mangled.
            candidate = ' '.join(
                w if any(c.isupper() for c in w) else w.capitalize()
                for w in candidate.split()
            )
            # The slug must actually name a project. An earlier version also
            # accepted any two-word segment, which fired on
            # /operations/technical_report/ and /overview-why-peru -- both
            # rejected later, but a rule relying on a downstream filter to undo
            # it is the wrong rule.
            names_a_project = bool(candidate) and bool(
                re.search(
                    r'\b(project|property|deposit|mine|district|claim|prospect|'
                    r'zone|trend|belt|lake|creek|river|mountain|ridge|hill|'
                    r'valley|basin|peak|springs|canyon)\b',
                    candidate,
                    re.IGNORECASE,
                )
            )

            if names_a_project and self._is_valid_project_name(candidate):
                if not any(
                    p.get('name', '').lower() == candidate.lower()
                    for p in projects_found
                ):
                    logger.info(
                        f"[PROJECT-SLUG] {url} names a project; using "
                        f"{candidate!r} over the page headings"
                    )
                    # The URL identifies one project, so the headings on this
                    # page describe it rather than list others.
                    projects_found = [{
                        'name': candidate[:200],
                        'description': '',
                        'location': None,
                        'source_url': url,
                    }]

            # Add found projects
            self.extracted_data['projects'].extend(projects_found)

            logger.info(f"[OK] Projects page scraped: {len(projects_found)} projects found")

        except Exception as e:
            self.errors.append(f"Projects page error ({url}): {str(e)}")

    def _extract_project_from_element(self, element, source_url: str) -> Optional[Dict]:
        """
        Extract project info from element.
        Uses intelligent heuristics to find the actual project name vs taglines/descriptions.
        """
        project = {'source_url': source_url}

        # ===== NAME EXTRACTION (with intelligent validation) =====
        # Try multiple strategies to find the actual project name
        candidate_names = []

        # Strategy 1: Look for headers with project-specific classes first
        for selector in ['.project-name', '.property-name', '[class*="project-title"]',
                        '[class*="property-title"]', 'h2.name', 'h3.name']:
            name_elem = element.select_one(selector)
            if name_elem:
                text = name_elem.get_text(strip=True)
                if text and self._is_valid_project_name(text):
                    candidate_names.append((text, 3))  # High priority

        # Strategy 2: Check for links that might contain the project name
        # (often the actual name is in the link to the detail page)
        for link in element.select('a[href*="project"], a[href*="property"]'):
            text = link.get_text(strip=True)
            if text and self._is_valid_project_name(text):
                candidate_names.append((text, 2))  # Medium priority
                # Also capture the URL for later
                href = link.get('href', '')
                if href:
                    project['source_url'] = urljoin(source_url, href)

        # Strategy 3: Standard header extraction with validation
        for selector in ['h2', 'h3', 'h4', '.title', '.name']:
            name_elem = element.select_one(selector)
            if name_elem:
                text = name_elem.get_text(strip=True)
                if text and self._is_valid_project_name(text):
                    candidate_names.append((text, 1))  # Lower priority

        # Strategy 4: Derive from URL slug if we have a project detail link
        if project.get('source_url') and 'project' in project['source_url'].lower():
            url_path = urlparse(project['source_url']).path
            parts = [p for p in url_path.split('/') if p]
            if len(parts) >= 2:
                slug = parts[-1].replace('-', ' ').replace('_', ' ').title()
                if self._is_valid_project_name(slug):
                    candidate_names.append((slug, 0))  # Fallback priority

        # Select the best candidate (highest priority, then shortest)
        if candidate_names:
            # Sort by priority (desc) then length (asc) - prefer short, high-priority names
            candidate_names.sort(key=lambda x: (-x[1], len(x[0])))
            project['name'] = candidate_names[0][0]

        # ===== DESCRIPTION EXTRACTION =====
        # Find first substantial paragraph that's not just the project name
        desc_elem = element.select_one('p, .description, .excerpt, .summary')
        if desc_elem:
            desc_text = desc_elem.get_text(strip=True)
            # Make sure description is different from name and substantial
            if desc_text and len(desc_text) > 20 and desc_text != project.get('name'):
                project['description'] = desc_text[:500]

        # ===== LOCATION AND COMMODITY =====
        # Scored rather than first-match. On a listing card the text is short,
        # so evidence is often thin — leaving the field unset is correct there.
        # A wrong commodity is worse than a missing one: it puts the company on
        # the wrong commodity landing page.
        text = element.get_text()
        name_text = project.get('name') or ''
        loc = score_location(text, name_text)
        if loc:
            project['location'] = loc
        comm = score_commodity(text, name_text)
        if comm:
            project['commodity'] = comm

        return project if project.get('name') else None

    async def _scrape_news_page(self, crawler, config, url: str):
        """Scrape news/press releases page."""
        if url in self.visited_urls:
            return

        try:
            result = await crawler.arun(url=url, config=config)
            if not result.success:
                return

            self.visited_urls.add(url)
            soup = BeautifulSoup(result.html, 'html.parser')
            news_found = []

            # ============================================================
            # STRATEGY 0: WordPress REST API (Silver X Mining, Silvercorp, etc.)
            # Many mining sites use WordPress with REST API enabled
            # News is available via /wp-json/wp/v2/posts endpoint
            # This is MUCH more reliable than HTML scraping for WP sites
            # ============================================================
            try:
                import aiohttp
                from urllib.parse import urlparse
                parsed = urlparse(url)
                base_url = f"{parsed.scheme}://{parsed.netloc}"

                # ENHANCED: Check multiple WordPress REST API endpoints
                # Standard posts AND custom post types for press releases
                # Many mining company sites (North Peak, etc.) use custom post types
                wp_endpoints = [
                    f"{base_url}/wp-json/wp/v2/press-release?per_page=100",  # North Peak, etc.
                    f"{base_url}/wp-json/wp/v2/press-releases?per_page=100",  # Alternative naming
                    f"{base_url}/wp-json/wp/v2/news-release?per_page=100",
                    f"{base_url}/wp-json/wp/v2/news-releases?per_page=100",
                    f"{base_url}/wp-json/wp/v2/news?per_page=100",
                    f"{base_url}/wp-json/wp/v2/posts?per_page=100",  # Standard posts (last - often blog/media)
                ]

                wp_items_total = 0
                async with aiohttp.ClientSession() as session:
                    for wp_api_url in wp_endpoints:
                        # Stop checking more endpoints if we already found press releases
                        # (avoids mixing blog posts with press releases)
                        if wp_items_total >= 10:
                            break

                        try:
                            async with session.get(
                                wp_api_url,
                                headers={
                                    "Accept": "application/json",
                                    "User-Agent": "Mozilla/5.0 (compatible; GoldVenture/1.0)"
                                },
                                timeout=aiohttp.ClientTimeout(total=10)
                            ) as response:
                                if response.status != 200:
                                    continue
                                content_type = response.headers.get('Content-Type', '')
                                if 'application/json' not in content_type:
                                    continue
                                data = await _read_json_capped(response)  # 3 MB cap
                                if not isinstance(data, list) or len(data) == 0:
                                    continue
                                # Check if this looks like a valid WP posts response
                                first_post = data[0]
                                if 'title' not in first_post or 'link' not in first_post or 'date' not in first_post:
                                    continue

                                wp_items_found = 0
                                for post in data:
                                    try:
                                        # Extract title (may contain HTML entities)
                                        title_obj = post.get('title', {})
                                        title = title_obj.get('rendered', '') if isinstance(title_obj, dict) else str(title_obj)
                                        # Every entity, not the six that were hand-picked
                                        title = html.unescape(title).strip()

                                        if not title or len(title) < 15:
                                            continue

                                        # Filter out placeholder/Lorem ipsum content AND spam
                                        # Many WordPress sites have demo posts or compromised databases
                                        title_lower = title.lower()
                                        placeholder_indicators = [
                                            'lorem ipsum', 'dolor sit amet', 'consectetur adipiscing',
                                            'fusce aliquam', 'aliquam erat', 'quisque semper',
                                            'nulla sodales', 'maecenas sit amet', 'mauris at orci',
                                            'praesent tempus', 'nam turpis', 'aliquam bibendum',
                                            'dictum posuere', 'glavrida', 'ullamcorper mattis',
                                            'dignissim tellus', 'commodo tellus'
                                        ]
                                        # Spam keywords - some WordPress sites have compromised databases
                                        spam_keywords = [
                                            'casino', 'poker', 'gambling', 'slot', 'bitcoin',
                                            'freispiele', 'giros', 'spins', 'ruleta', 'tragamonedas',
                                            'spielautomat', 'jackpot slot', 'betting', 'sportsbook',
                                            'deposit bonus', 'free spins', 'no deposit'
                                        ]
                                        if any(indicator in title_lower for indicator in placeholder_indicators):
                                            logger.debug(f"Skipping placeholder WordPress post: {title[:50]}")
                                            continue
                                        if any(spam in title_lower for spam in spam_keywords):
                                            logger.debug(f"Skipping spam WordPress post: {title[:50]}")
                                            continue

                                        # Parse date from ISO format (2026-01-27T14:05:41)
                                        date_raw = post.get('date', '')
                                        date_str = None
                                        if date_raw and len(date_raw) >= 10:
                                            date_str = date_raw[:10]  # Extract YYYY-MM-DD

                                        news_url = post.get('link', '')
                                        if not news_url:
                                            continue

                                        news = {
                                            'title': title[:500],
                                            'publication_date': date_str,
                                            'source_url': news_url,
                                            'extracted_at': datetime.utcnow().isoformat(),
                                        }
                                        # Avoid duplicates
                                        if not any(n.get('source_url') == news_url for n in news_found):
                                            news_found.append(news)
                                            wp_items_found += 1
                                    except Exception as e:
                                        logger.debug(f"Skipping malformed WordPress post: {e}")
                                        continue

                                if wp_items_found > 0:
                                    logger.info(f"[WORDPRESS] Found {wp_items_found} news items from {wp_api_url}")
                                    wp_items_total += wp_items_found
                        except aiohttp.ClientError:
                            continue  # Endpoint doesn't exist or failed
                        except Exception as e:
                            logger.debug(f"WordPress endpoint check failed ({wp_api_url}): {e}")
                            continue

                if wp_items_total > 0:
                    logger.info(f"[WORDPRESS] Total: {wp_items_total} news items from REST API")
            except Exception as e:
                logger.debug(f"WordPress REST API check failed: {e}")

            # Strategy 1: Find news items using various selectors
            # Order matters - put specific semantic elements first, wildcards last
            news_selectors = [
                'article.post', 'article', '.post', '.entry', '.news-item', '.press-release',
                '.news-release', '[class*="news-item"]', '[class*="press-release"]',
                # Tectonic Metals / Blender pattern: div.news-listing > div.item
                '.news-listing .item',
                # Transition Metals / Joomla Gridbox pattern
                '.ba-blog-post'
            ]

            for selector in news_selectors:
                items = soup.select(selector)
                if items:
                    for item in items[:30]:  # Limit to 30 news items
                        news = self._extract_news_from_element(item, url)
                        if news and news.get('title') and len(news['title']) > 10:
                            news_found.append(news)
                    # Only break if we found meaningful news items
                    if len(news_found) >= 3:
                        break

            # Strategy 1.5: Simple heading+link pattern (Troy Minerals, many WordPress themes)
            # Pattern: <h2><a href="/news/article-title/">News Title</a></h2>
            # or: <h3><a href="/news/article-title/">News Title</a></h3>
            # These sites don't use article/post containers, just headings with links
            if not news_found or len(news_found) < 3:
                # Look for headings containing links to news articles
                for heading in soup.find_all(['h2', 'h3', 'h4']):
                    link = heading.find('a', href=True)
                    if not link:
                        continue

                    href = link.get('href', '')
                    title = link.get_text(strip=True)

                    # Skip if title too short or href doesn't look like news
                    if not title or len(title) < 20:
                        continue

                    # Check if the URL looks like a news article
                    href_lower = href.lower()
                    is_news_url = any(p in href_lower for p in [
                        '/news/', '/press/', '/release/', '/announcement/',
                        '/news-release', '/press-release', '/media/'
                    ])

                    if not is_news_url:
                        continue

                    # Skip navigation/menu items
                    skip_patterns = ['contact', 'about', 'team', 'investor', 'project', 'subscribe']
                    if any(p in title.lower() for p in skip_patterns):
                        continue

                    # Try to find a date near this heading (parent or sibling elements)
                    pub_date = None
                    parent = heading.parent
                    if parent:
                        parent_text = parent.get_text(strip=True)
                        # Look for date patterns
                        date_patterns = [
                            (r'(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),?\s+(\d{4})', 'long'),
                            (r'(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(\d{1,2}),?\s+(\d{4})', 'short'),
                        ]
                        month_map_long = {
                            'january': '01', 'february': '02', 'march': '03', 'april': '04',
                            'may': '05', 'june': '06', 'july': '07', 'august': '08',
                            'september': '09', 'october': '10', 'november': '11', 'december': '12'
                        }
                        month_map_short = {
                            'jan': '01', 'feb': '02', 'mar': '03', 'apr': '04',
                            'may': '05', 'jun': '06', 'jul': '07', 'aug': '08',
                            'sep': '09', 'oct': '10', 'nov': '11', 'dec': '12'
                        }
                        for pattern, fmt in date_patterns:
                            match = re.search(pattern, parent_text, re.IGNORECASE)
                            if match:
                                month_str = match.group(1).lower()
                                if fmt == 'long':
                                    month = month_map_long.get(month_str, '01')
                                else:
                                    month = month_map_short.get(month_str[:3], '01')
                                day = match.group(2).zfill(2)
                                year = match.group(3)
                                pub_date = f"{year}-{month}-{day}"
                                break

                    news = {
                        'title': title[:500],
                        'publication_date': pub_date,
                        'source_url': urljoin(url, href),
                        'extracted_at': datetime.utcnow().isoformat(),
                    }
                    # Avoid duplicates
                    if not any(n.get('source_url') == news['source_url'] for n in news_found):
                        news_found.append(news)

            # Strategy 2: Handle grid-based news layouts (like Silver Spruce's uk-grid)
            # Look for grids containing date + title + VIEW/PDF links
            if not news_found:
                grids = soup.find_all(class_=re.compile(r'uk-grid|news-row|news-grid'))
                for grid in grids[:50]:  # Limit to 50 grids
                    grid_text = grid.get_text(strip=True)

                    # Skip if no date-like pattern - check multiple formats
                    # Format 1: Month Day, Year (January 8, 2025)
                    date_pattern_long = r'(January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+\d{4}'
                    # Format 2: MM.DD.YY (12.17.25)
                    date_pattern_dot = r'\d{1,2}\.\d{1,2}\.\d{2}(?!\d)'
                    # Format 3: YYYY-MM-DD
                    date_pattern_iso = r'\d{4}-\d{2}-\d{2}'

                    date_match = re.search(date_pattern_long, grid_text, re.IGNORECASE)
                    date_match_dot = re.search(date_pattern_dot, grid_text)
                    date_match_iso = re.search(date_pattern_iso, grid_text)

                    if not date_match and not date_match_dot and not date_match_iso:
                        continue

                    # Skip if it contains navigation text
                    if any(x in grid_text.lower() for x in ['contact', 'subscribe', 'menu', 'navigation']):
                        continue

                    # Find the date using the matched pattern
                    pub_date = None
                    if date_match:
                        date_str = date_match.group(0)
                        try:
                            pub_date = datetime.strptime(date_str.replace(',', ''), '%B %d %Y').strftime('%Y-%m-%d')
                        except (ValueError, TypeError):
                            pass
                    elif date_match_dot:
                        # Parse MM.DD.YY format
                        date_str = date_match_dot.group(0)
                        parts = date_str.split('.')
                        if len(parts) == 3:
                            month, day, year_short = parts
                            year_int = int(year_short)
                            year = f"20{year_short}" if year_int <= 50 else f"19{year_short}"
                            pub_date = f"{year}-{month.zfill(2)}-{day.zfill(2)}"
                    elif date_match_iso:
                        pub_date = date_match_iso.group(0)

                    # Find title (usually the longest text that's not date/VIEW/PDF)
                    title = None
                    divs = grid.find_all('div', recursive=False)
                    for div in divs:
                        div_text = div.get_text(strip=True)
                        # Skip date divs, VIEW, PDF
                        if div_text.lower() in ['view', 'pdf', 'download'] or len(div_text) < 20:
                            continue
                        # Skip if text is just a date in any format
                        if re.match(date_pattern_long, div_text, re.IGNORECASE):
                            continue
                        if re.match(r'^\d{1,2}\.\d{1,2}\.\d{2,4}$', div_text):  # MM.DD.YY or MM.DD.YYYY
                            continue
                        if re.match(r'^\d{4}-\d{2}-\d{2}$', div_text):  # YYYY-MM-DD
                            continue
                        if len(div_text) > 20 and len(div_text) < 500:
                            title = div_text
                            break

                    # Find source URL (VIEW or PDF link)
                    source_url = None
                    for link in grid.find_all('a', href=True):
                        href = link.get('href', '')
                        link_text = link.get_text(strip=True).lower()
                        if link_text in ['view', 'pdf', 'read more', 'more']:
                            source_url = urljoin(url, href)
                            break

                    # An item with no link of its own is not stored under the
                    # listing page's URL: every such item on the page became one
                    # row the upsert overwrote in turn. (2026-10-24)
                    if title and source_url:
                        news = {
                            'title': title,
                            'publication_date': pub_date,
                            'source_url': source_url,
                        }
                        # Avoid duplicates
                        if not any(n.get('title', '').lower() == title.lower() for n in news_found):
                            news_found.append(news)

            # Strategy 3: Handle list-based news layouts with PDF links (like Silverco)
            # Look for <li> items containing date + title + PDF link
            if not news_found or len(news_found) < 3:
                list_items = soup.find_all('li')
                for li in list_items[:100]:  # Limit to 100 list items
                    li_text = li.get_text(strip=True)

                    # Skip if too short or no link
                    links = li.find_all('a', href=True)
                    if not links or len(li_text) < 20:
                        continue

                    # Look for MM/DD/YY date format at the start (like "01/06/26")
                    # (?!\d) stops a 4-digit year from being split: without it
                    # "01/06/2026" captured year "20" and stored 2020-01-06
                    date_match_slash = re.match(r'^(\d{1,2})/(\d{1,2})/(\d{2})(?!\d)\s*', li_text)

                    pub_date = None
                    title = None
                    source_url = None

                    if date_match_slash:
                        month = date_match_slash.group(1).zfill(2)
                        day = date_match_slash.group(2).zfill(2)
                        year_short = date_match_slash.group(3)
                        year_int = int(year_short)
                        year = f"20{year_short}" if year_int <= 50 else f"19{year_short}"
                        pub_date = f"{year}-{month}-{day}"

                        # Get the title - text after the date
                        remaining_text = li_text[date_match_slash.end():].strip()
                        # Title is usually before any PDF/link markers
                        title = remaining_text

                        # Find the PDF or news link
                        for link in links:
                            href = link.get('href', '')
                            link_text = link.get_text(strip=True)
                            # Prefer links to PDFs or resource files
                            if '.pdf' in href.lower() or '/_resources/' in href.lower():
                                source_url = urljoin(url, href)
                                # The link text is often the title
                                if len(link_text) > 20:
                                    title = link_text
                                break
                            # Or news release URLs
                            elif '/news' in href.lower() or '/release' in href.lower():
                                source_url = urljoin(url, href)
                                if len(link_text) > 20:
                                    title = link_text
                                break

                        # If no source URL found but we have a link, use first meaningful link
                        if not source_url and links:
                            for link in links:
                                href = link.get('href', '')
                                link_text = link.get_text(strip=True)
                                if href and not href.startswith('#') and len(link_text) > 10:
                                    source_url = urljoin(url, href)
                                    title = link_text
                                    break

                    if title and pub_date and source_url:  # no link = not stored under the page URL
                        # Clean up title - remove common suffixes
                        title = title.strip()
                        # Strip the actual matched suffix length — the old
                        # fixed -3/-4 slices cut "…View" to "…V" and
                        # "…Read More" to "…Read M"
                        for _sfx in ('.pdf', 'read more', 'view', 'pdf'):
                            if title.lower().endswith(_sfx):
                                title = title[:-len(_sfx)].strip()
                                break

                        news = {
                            'title': title[:500],
                            'publication_date': pub_date,
                            'source_url': source_url,
                            'extracted_at': datetime.utcnow().isoformat(),
                        }
                        # Avoid duplicates
                        if not any(n.get('title', '').lower() == title.lower() for n in news_found):
                            news_found.append(news)

            # Strategy 4: Handle flex-wrap div news layouts (Surge Copper, Freegold Ventures)
            # Pattern: div.flex.flex-wrap containing date div + title link
            # ALWAYS run this strategy - it extracts dates which generic link scan doesn't
            flex_rows = soup.find_all('div', class_=lambda c: c and 'flex' in c and 'flex-wrap' in c)
            for row in flex_rows[:100]:
                row_text = row.get_text(strip=True)

                # Look for "Month Day, Year" date format (e.g., "Nov 19, 2025")
                date_pattern = r'(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(\d{1,2}),?\s+(\d{4})'
                date_match = re.search(date_pattern, row_text, re.IGNORECASE)

                if not date_match:
                    continue

                # Parse the date
                month_map = {
                    'jan': '01', 'feb': '02', 'mar': '03', 'apr': '04',
                    'may': '05', 'jun': '06', 'jul': '07', 'aug': '08',
                    'sep': '09', 'oct': '10', 'nov': '11', 'dec': '12'
                }
                month = month_map.get(date_match.group(1).lower()[:3], '01')
                day = date_match.group(2).zfill(2)
                year = date_match.group(3)
                pub_date = f"{year}-{month}-{day}"

                # Find the news link in this row
                news_link = None
                title = None
                source_url = None

                for link in row.find_all('a', href=True):
                    href = link.get('href', '')
                    link_text = link.get_text(strip=True)
                    # Look for links to news articles (news, news-releases, press-releases, etc.)
                    if any(p in href.lower() for p in ['/news', '/press', '/release', '/announcement']) and len(link_text) > 20:
                        title = link_text
                        source_url = urljoin(url, href)
                        break

                if title and pub_date and source_url:  # no link = not stored under the page URL
                    news = {
                        'title': title[:500],
                        'publication_date': pub_date,
                        'source_url': source_url,
                        'extracted_at': datetime.utcnow().isoformat(),
                    }
                    # Avoid duplicates
                    if not any(n.get('title', '').lower() == title.lower() for n in news_found):
                        news_found.append(news)

            # Strategy 5: Elementor-based news pages (Tinka Resources)
            # Pattern: <h2 class="elementor-heading-title">January 23, 2026</h2>
            #          <h2 class="elementor-heading-title"><a href="PDF">Title</a></h2>
            # Date and title are in separate h2 elements with elementor-heading-title class
            elementor_headings = soup.find_all(['h2', 'h3'], class_=lambda c: c and 'elementor-heading-title' in c)
            i = 0
            while i < len(elementor_headings) - 1:
                heading = elementor_headings[i]
                heading_text = heading.get_text(strip=True)

                # Check if this heading contains a date (e.g., "January 23, 2026")
                date_pattern = r'(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),?\s+(\d{4})'
                date_match = re.match(date_pattern, heading_text, re.IGNORECASE)

                if date_match:
                    # Parse the date
                    month_map = {
                        'january': '01', 'february': '02', 'march': '03', 'april': '04',
                        'may': '05', 'june': '06', 'july': '07', 'august': '08',
                        'september': '09', 'october': '10', 'november': '11', 'december': '12'
                    }
                    month = month_map.get(date_match.group(1).lower(), '01')
                    day = date_match.group(2).zfill(2)
                    year = date_match.group(3)
                    pub_date = f"{year}-{month}-{day}"

                    # Look at next heading for title/link
                    next_heading = elementor_headings[i + 1]
                    title_link = next_heading.find('a', href=True)

                    if title_link:
                        title = title_link.get_text(strip=True)
                        href = title_link.get('href', '')

                        if title and len(title) > 15:
                            news = {
                                'title': title[:500],
                                'publication_date': pub_date,
                                'source_url': urljoin(url, href),
                                'extracted_at': datetime.utcnow().isoformat(),
                            }
                            if not any(n.get('title', '').lower() == title.lower() for n in news_found):
                                news_found.append(news)
                            i += 2  # Skip both date and title headings
                            continue

                i += 1

            # Strategy 6: Elementor inner-section based news layout (Omega Pacific, etc.)
            # Pattern: section.elementor-inner-section with columns containing:
            #   - Title text + Date text in one column
            #   - "Read More" button linking to newswire (newsfilecorp, globenewswire, etc.) in another
            elementor_sections = soup.find_all('section', class_=lambda c: c and 'elementor-inner-section' in c)
            for section in elementor_sections[:50]:  # Limit to 50 sections
                section_text = section.get_text(strip=True)

                # Look for news wire links in this section
                news_wire_patterns = ['newsfilecorp', 'globenewswire', 'accesswire', 'businesswire',
                                     'prnewswire', 'newswire.ca', 'cision.com']
                wire_link = None
                for link in section.find_all('a', href=True):
                    href = link.get('href', '').lower()
                    if any(wire in href for wire in news_wire_patterns):
                        wire_link = link.get('href')
                        break

                if not wire_link:
                    continue

                # Extract date from section text
                # Pattern: "Nov 24, 2025" or "November 24, 2025"
                date_pattern_short = r'(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(\d{1,2}),?\s+(\d{4})'
                date_pattern_long = r'(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),?\s+(\d{4})'

                pub_date = None
                month_map_short = {
                    'jan': '01', 'feb': '02', 'mar': '03', 'apr': '04',
                    'may': '05', 'jun': '06', 'jul': '07', 'aug': '08',
                    'sep': '09', 'oct': '10', 'nov': '11', 'dec': '12'
                }
                month_map_long = {
                    'january': '01', 'february': '02', 'march': '03', 'april': '04',
                    'may': '05', 'june': '06', 'july': '07', 'august': '08',
                    'september': '09', 'october': '10', 'november': '11', 'december': '12'
                }

                date_match = re.search(date_pattern_short, section_text, re.IGNORECASE)
                if date_match:
                    month = month_map_short.get(date_match.group(1).lower()[:3], '01')
                    day = date_match.group(2).zfill(2)
                    year = date_match.group(3)
                    pub_date = f"{year}-{month}-{day}"
                else:
                    date_match = re.search(date_pattern_long, section_text, re.IGNORECASE)
                    if date_match:
                        month = month_map_long.get(date_match.group(1).lower(), '01')
                        day = date_match.group(2).zfill(2)
                        year = date_match.group(3)
                        pub_date = f"{year}-{month}-{day}"

                # Extract title - find text-editor widgets or paragraphs
                title = None
                text_widgets = section.find_all('div', class_=lambda c: c and 'text-editor' in c)
                for widget in text_widgets:
                    widget_text = widget.get_text(strip=True)
                    # Skip if it's just a date or "Read More"
                    if len(widget_text) > 20 and not re.match(date_pattern_short, widget_text, re.IGNORECASE) and not re.match(date_pattern_long, widget_text, re.IGNORECASE):
                        if widget_text.lower() not in ['read more', 'view', 'pdf', 'download']:
                            title = widget_text
                            break

                # If no title found in text-editor, try paragraphs
                if not title:
                    for p in section.find_all('p'):
                        p_text = p.get_text(strip=True)
                        if len(p_text) > 20 and not re.match(date_pattern_short, p_text, re.IGNORECASE) and not re.match(date_pattern_long, p_text, re.IGNORECASE):
                            if p_text.lower() not in ['read more', 'view', 'pdf', 'download']:
                                title = p_text
                                break

                if title and (pub_date or wire_link):
                    news = {
                        'title': title[:500],
                        'publication_date': pub_date,
                        'source_url': wire_link,
                        'extracted_at': datetime.utcnow().isoformat(),
                    }
                    # Avoid duplicates
                    if not any(n.get('source_url') == wire_link for n in news_found):
                        news_found.append(news)

            # Strategy 7: WordPress div.post with month/day spans (Targa Exploration pattern)
            # Pattern: <div class="post">
            #            <p class="meta"><span class="month">January</span><span class="day">30</span></p>
            #            <h3>TITLE</h3>
            #            <a class="read-more" href="...">Read More</a>
            #          </div>
            # Note: Year is NOT in the date element, infer from current context
            posts = soup.find_all('div', class_='post')
            for post in posts[:50]:  # Limit to 50 posts
                # Find month and day spans
                month_span = post.find('span', class_='month')
                day_span = post.find('span', class_='day')

                if not month_span or not day_span:
                    continue

                month_text = month_span.get_text(strip=True).lower()
                day_text = day_span.get_text(strip=True)

                # Map month name to number
                month_map_full = {
                    'january': '01', 'february': '02', 'march': '03', 'april': '04',
                    'may': '05', 'june': '06', 'july': '07', 'august': '08',
                    'september': '09', 'october': '10', 'november': '11', 'december': '12'
                }
                month = month_map_full.get(month_text)
                if not month:
                    continue

                day = day_text.zfill(2)

                # Year is not in the markup, so infer it. Compare month AND
                # day: comparing month alone returns the current year for any
                # date later this month, which is in the future. Same defect
                # existed in website_crawler.parse_date_comprehensive and put
                # seven future-dated releases in the database.
                year = infer_year_for_month_day(int(month), int(day))
                pub_date = f"{year}-{month}-{day}"

                # Find title in h3
                title_elem = post.find('h3')
                if not title_elem:
                    continue
                title = title_elem.get_text(strip=True)
                if not title or len(title) < 15:
                    continue

                # Find the news URL - prefer "Read More" link to the article, not PDF
                source_url = None
                for link in post.find_all('a', class_='read-more'):
                    href = link.get('href', '')
                    link_text = link.get_text(strip=True).lower()
                    # Prefer article link over PDF
                    if 'pdf' not in link_text and '.pdf' not in href.lower():
                        source_url = href
                        break
                    elif not source_url:
                        # Use PDF as fallback
                        source_url = href

                if not source_url:
                    # Try any link in the post
                    link = post.find('a', href=True)
                    if link:
                        source_url = link.get('href')

                if title and source_url:
                    news = {
                        'title': title[:500],
                        'publication_date': pub_date,
                        'source_url': source_url if source_url.startswith('http') else urljoin(url, source_url),
                        'extracted_at': datetime.utcnow().isoformat(),
                    }
                    # Avoid duplicates
                    if not any(n.get('title', '').lower() == title.lower() for n in news_found):
                        news_found.append(news)

            # Find news links - look for links that appear to be news items
            # Common patterns: links with dates, links in list items, links with news-like URLs
            for link in soup.find_all('a', href=True):
                href = link.get('href', '')
                href_lower = href.lower()
                text = link.get_text(strip=True)

                # Skip navigation, form elements, and short text
                if not text or len(text) < 15 or len(text) > 300:
                    continue

                # Skip common non-news patterns
                skip_patterns = ['email', 'subscribe', 'sign up', 'contact', 'login',
                                'register', 'search', 'menu', 'home', 'about']
                if any(p in text.lower() for p in skip_patterns):
                    continue

                # Check if this looks like a news link
                is_news_link = False

                # Pattern 1: URL contains news-related paths
                if any(p in href_lower for p in ['/news', '/press', '/release', '/announcement', '/update']):
                    is_news_link = True

                # Pattern 2: Link text contains a date pattern (e.g., "October 3rd, 2025")
                date_text_pattern = r'(January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2}'
                if re.search(date_text_pattern, text, re.IGNORECASE):
                    is_news_link = True

                # Pattern 3: URL contains date pattern
                if re.search(r'20\d{2}[/-]\d{2}[/-]\d{2}', href):
                    is_news_link = True

                # Pattern 4: Parent element suggests news context
                parent = link.parent
                if parent and parent.name in ['li', 'p', 'div']:
                    parent_text = parent.get_text(strip=True)
                    if re.search(date_text_pattern, parent_text, re.IGNORECASE):
                        is_news_link = True

                if is_news_link:
                    # Get title - try parent element if link text is just a date
                    title = text
                    parent = link.parent
                    if parent and re.match(r'^(January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2}', text, re.IGNORECASE):
                        # Link text is just a date, get title from parent or sibling
                        parent_text = parent.get_text(strip=True)
                        # Remove the date portion to get the headline
                        title_match = re.sub(
                            r'(January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2}\w*,?\s*\d{4}\s*[—–-]*\s*',
                            '', parent_text, flags=re.IGNORECASE
                        ).strip()
                        if title_match and len(title_match) > 10:
                            title = title_match
                        else:
                            # Try next sibling
                            next_sib = link.next_sibling
                            if next_sib and hasattr(next_sib, 'strip'):
                                sib_text = next_sib.strip().lstrip('—–- ')
                                if sib_text and len(sib_text) > 10:
                                    title = sib_text

                    news = {
                        'title': title[:500],  # Truncate to max field length
                        'source_url': urljoin(url, href),
                        'extracted_at': datetime.utcnow().isoformat(),
                    }

                    # Extract date from URL or text
                    month_map = {
                        'january': '01', 'february': '02', 'march': '03', 'april': '04',
                        'may': '05', 'june': '06', 'july': '07', 'august': '08',
                        'september': '09', 'october': '10', 'november': '11', 'december': '12',
                        'jan': '01', 'feb': '02', 'mar': '03', 'apr': '04',
                        'jun': '06', 'jul': '07', 'aug': '08', 'sep': '09',
                        'oct': '10', 'nov': '11', 'dec': '12'
                    }

                    # Try ISO format first (2025-10-03)
                    date_match = re.search(r'(20\d{2})[/-](\d{2})[/-](\d{2})', href + text)
                    if date_match:
                        news['publication_date'] = f"{date_match.group(1)}-{date_match.group(2)}-{date_match.group(3)}"
                    else:
                        # Try text date format (October 3rd, 2025)
                        month_match = re.search(
                            r'(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})\w*,?\s*(20\d{2})',
                            text, re.IGNORECASE
                        )
                        if month_match:
                            month = month_map.get(month_match.group(1).lower(), '01')
                            day = month_match.group(2).zfill(2)
                            year = month_match.group(3)
                            news['publication_date'] = f"{year}-{month}-{day}"
                        else:
                            # Try abbreviated month with concatenated day/year (Jan262023 or Jan 262023)
                            # This pattern is used by Grizzly Discoveries
                            abbrev_match = re.search(
                                r'^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s*(\d{1,2})(\d{4})',
                                title, re.IGNORECASE
                            )
                            if abbrev_match:
                                month = month_map.get(abbrev_match.group(1).lower(), '01')
                                day = abbrev_match.group(2).zfill(2)
                                year = abbrev_match.group(3)
                                news['publication_date'] = f"{year}-{month}-{day}"
                                # Also clean up the title by removing the date prefix
                                title = title[abbrev_match.end():].strip()
                                news['title'] = title[:500] if title else news['title']

                    # Avoid duplicates
                    if not any(n.get('source_url') == news['source_url'] for n in news_found):
                        news_found.append(news)

            # Add found news to extracted data - allow more items per page since we want comprehensive coverage
            self.extracted_data['news'].extend(news_found[:100])  # Limit to 100 items per page

            logger.info(f"[OK] News page scraped: {len(news_found)} items found")

        except Exception as e:
            self.errors.append(f"News page error ({url}): {str(e)}")

    def _extract_news_from_element(self, element, source_url: str) -> Optional[Dict]:
        """Extract news item from element."""
        news = {'source_url': source_url, 'extracted_at': datetime.utcnow().isoformat()}

        def is_date_only_title(text: str) -> bool:
            """Check if text is just a date (not a real title)."""
            if not text:
                return True
            text = text.strip()
            # Pattern for "Month Day, Year" format
            date_pattern = re.compile(
                r'^(January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+\d{4}$',
                re.IGNORECASE
            )
            if date_pattern.match(text):
                return True
            # Pattern for YYYY-MM-DD
            if re.match(r'^\d{4}-\d{2}-\d{2}$', text):
                return True
            # Pattern for MM/DD/YYYY
            if re.match(r'^\d{1,2}/\d{1,2}/\d{4}$', text):
                return True
            return False

        # Title - look for link first, then headers
        # Try multiple selectors in order of preference
        title_selectors = [
            'h2 a', 'h3 a', '.title a', '.entry-title a', 'a[class*="title"]',
            'h2', 'h3', 'h4', '.title', '.entry-title',
            '.elementor-heading-title',  # Elementor sites
            'a'
        ]

        title_elem = None
        title_text = None
        title_url = None

        for selector in title_selectors:
            elem = element.select_one(selector)
            if elem:
                text = elem.get_text(strip=True)
                # Skip date-only titles and try next selector
                if text and len(text) > 10 and not is_date_only_title(text):
                    title_elem = elem
                    title_text = text
                    if elem.name == 'a' and elem.get('href'):
                        title_url = urljoin(source_url, elem['href'])
                    break

        # If still no title, try finding the longest non-date text in links
        if not title_text:
            for link in element.select('a'):
                text = link.get_text(strip=True)
                if text and len(text) > 20 and not is_date_only_title(text):
                    # Skip "Continue Reading", "Read More", etc.
                    if text.lower() not in ['continue reading', 'read more', 'view', 'pdf', 'download']:
                        title_text = text
                        if link.get('href'):
                            title_url = urljoin(source_url, link['href'])
                        break

        if title_text:
            news['title'] = title_text
            if title_url:
                news['source_url'] = title_url

        # Date - try multiple strategies
        pub_date = None

        # Strategy 1: Look for time element with datetime attribute
        time_elem = element.select_one('time[datetime]')
        if time_elem and time_elem.get('datetime'):
            datetime_attr = time_elem.get('datetime')
            # Handle ISO format: 2025-12-18T00:00:00 or 2025-12-18
            date_match = re.search(r'(\d{4})-(\d{2})-(\d{2})', datetime_attr)
            if date_match:
                pub_date = f"{date_match.group(1)}-{date_match.group(2)}-{date_match.group(3)}"

        # Strategy 2: Look for date elements by class
        if not pub_date:
            date_elem = element.select_one('.date, time, [class*="date"], .meta, .entry-date, span[class*="meta"]')
            if date_elem:
                date_text = date_elem.get_text(strip=True)
                pub_date = self._parse_date_text(date_text)

        # Strategy 3: Look for date in the entire element text
        if not pub_date:
            element_text = element.get_text(strip=True)
            pub_date = self._parse_date_text(element_text)

        if pub_date:
            news['publication_date'] = pub_date

        # IMPORTANT: Only return news items that have BOTH a title AND a date
        # News without dates are low quality and should be skipped
        if not news.get('title') or not news.get('publication_date'):
            return None

        # BLOCKLIST: Filter out third-party media coverage sites
        # These are NOT official press releases - they're external articles ABOUT the company
        # Company websites sometimes link to these in "In the News" sections
        # Host-anchored (website_crawler.MEDIA_COVERAGE_SITES): the substring
        # list this used to carry dropped every release from a company whose
        # own domain ends in mining.com. (2026-10-24)
        news_url = news.get('source_url', '')
        if is_media_coverage_url(news_url):
            logger.debug(f"Filtering out media coverage URL: {news_url}")
            return None

        return news

    def _parse_date_text(self, text: str) -> Optional[str]:
        """Parse date from text using various formats."""
        if not text:
            return None

        def _ymd(year: str, month: str, day: str) -> Optional[str]:
            # The numeric formats below took any two numbers as month and day;
            # a 13th month or a 32nd day went straight into the row. (2026-10-24)
            try:
                return datetime(int(year), int(month), int(day)).strftime('%Y-%m-%d')
            except ValueError:
                return None

        # Format 1: ISO format (2025-12-18)
        date_match = re.search(r'(\d{4})[/-](\d{2})[/-](\d{2})', text)
        if date_match:
            # Through _ymd like the other numeric shapes: "2026-13-45" in a
            # reference number matched here and skipped the range check
            # the slash/dot formats got. (review 2026-10-31)
            iso = _ymd(*date_match.groups())
            if iso:
                return iso

        # Format 1.5: XX/XX/YY or XX/XX/YYYY (01/06/26 or 01/06/2026). This
        # used to read every slashed date as month-first with no range check,
        # so 25/03/2026 became "2026-25-03". The crawler's parser decides
        # month/day from the values (and per crawl from the site's own
        # unambiguous dates) and rejects impossible ones. (2026-10-24)
        slash_date = re.search(r'\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b', text)
        if slash_date:
            first, second, year = slash_date.groups()
            if len(year) == 2:
                year = f"20{year}" if int(year) <= 50 else f"19{year}"
            parsed, _rest = parse_date_comprehensive(f"{first}/{second}/{year}")
            if parsed:
                return parsed

        # Format 2: Month Day, Year (December 18, 2025)
        month_map = {
            'january': '01', 'february': '02', 'march': '03', 'april': '04',
            'may': '05', 'june': '06', 'july': '07', 'august': '08',
            'september': '09', 'october': '10', 'november': '11', 'december': '12',
            'jan': '01', 'feb': '02', 'mar': '03', 'apr': '04',
            'jun': '06', 'jul': '07', 'aug': '08', 'sep': '09',
            'oct': '10', 'nov': '11', 'dec': '12'
        }

        month_pattern = r'(January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[.,]?\s+(\d{1,2})\w*[.,]?\s+(\d{4})'
        month_match = re.search(month_pattern, text, re.IGNORECASE)
        if month_match:
            month = month_map.get(month_match.group(1).lower(), '01')
            day = month_match.group(2).zfill(2)
            year = month_match.group(3)
            return f"{year}-{month}-{day}"

        # Format 3: Day Month Year (18 December 2025)
        day_first_pattern = r'(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[.,]?\s+(\d{4})'
        day_match = re.search(day_first_pattern, text, re.IGNORECASE)
        if day_match:
            day = day_match.group(1).zfill(2)
            month = month_map.get(day_match.group(2).lower(), '01')
            year = day_match.group(3)
            return f"{year}-{month}-{day}"

        # Format 4: Abbreviated month with concatenated day/year (Jan262023 or Jan 262023)
        # This pattern is used by Grizzly Discoveries
        abbrev_concat_pattern = r'(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s*(\d{1,2})(\d{4})'
        abbrev_match = re.search(abbrev_concat_pattern, text, re.IGNORECASE)
        if abbrev_match:
            month = month_map.get(abbrev_match.group(1).lower(), '01')
            day = abbrev_match.group(2).zfill(2)
            year = abbrev_match.group(3)
            return f"{year}-{month}-{day}"

        # Format 5: MM / DD / YYYY with spaces around slashes (11 / 19 / 2024)
        spaced_slash_pattern = r'(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(\d{4})'
        spaced_match = re.search(spaced_slash_pattern, text)
        if spaced_match:
            month = spaced_match.group(1).zfill(2)
            day = spaced_match.group(2).zfill(2)
            year = spaced_match.group(3)
            return _ymd(year, month, day)

        # Format 6: MM.DD.YY with dots and 2-digit year (12.17.25)
        # Used by Nobel Resources and some other sites
        dot_short_year_pattern = r'(\d{1,2})\.(\d{1,2})\.(\d{2})(?!\d)'
        dot_match = re.search(dot_short_year_pattern, text)
        if dot_match:
            month = dot_match.group(1).zfill(2)
            day = dot_match.group(2).zfill(2)
            year_short = dot_match.group(3)
            # Convert 2-digit year to 4-digit (assume 20xx for years 00-50, 19xx for 51-99)
            year_int = int(year_short)
            year = f"20{year_short}" if year_int <= 50 else f"19{year_short}"
            return _ymd(year, month, day)

        # Format 7: MM.DD.YYYY with dots and 4-digit year (12.17.2025)
        dot_full_year_pattern = r'(\d{1,2})\.(\d{1,2})\.(\d{4})'
        dot_full_match = re.search(dot_full_year_pattern, text)
        if dot_full_match:
            month = dot_full_match.group(1).zfill(2)
            day = dot_full_match.group(2).zfill(2)
            year = dot_full_match.group(3)
            return _ymd(year, month, day)

        return None

    async def _scrape_contact_page(self, crawler, config, url: str):
        """Scrape contact page for address and contact info."""
        if url in self.visited_urls:
            return

        try:
            result = await crawler.arun(url=url, config=config)
            if not result.success:
                return

            self.visited_urls.add(url)
            soup = BeautifulSoup(result.html, 'html.parser')
            # A separator between elements: with none, a label or a phone
            # number beside the address was read as part of it (2026-12-11).
            page_text = soup.get_text(' ')

            # Extract emails from mailto links (more reliable)
            mailto_links = soup.find_all('a', href=lambda x: x and 'mailto:' in x.lower())
            for link in mailto_links:
                href = link.get('href', '')
                email = clean_email(re.sub(r'(?i)^mailto:', '', href.strip()).split('?')[0])
                if not email:
                    continue
                email_lower = email.lower()
                if 'info@' in email_lower or 'contact@' in email_lower:
                    self.extracted_data['contacts']['general_email'] = email
                elif 'ir@' in email_lower or 'investor' in email_lower:
                    self.extracted_data['contacts']['ir_email'] = email
                elif 'media@' in email_lower or 'press@' in email_lower:
                    self.extracted_data['contacts']['media_email'] = email
                elif not self.extracted_data['contacts'].get('general_email'):
                    # Use the first email found as general contact
                    self.extracted_data['contacts']['general_email'] = email

            # Also try regex extraction for emails in text
            if not self.extracted_data['contacts'].get('general_email'):
                emails = [clean_email(m) for m in _EMAIL_IN_TEXT.findall(page_text)]
                for email in emails:
                    if not email:
                        continue
                    email_lower = email.lower()
                    # Skip generic web emails
                    if any(x in email_lower for x in ['example.com', 'test.com', 'wix.com', 'wordpress']):
                        continue
                    if 'info@' in email_lower or 'contact@' in email_lower:
                        self.extracted_data['contacts']['general_email'] = email
                    elif 'ir@' in email_lower or 'investor' in email_lower:
                        self.extracted_data['contacts']['ir_email'] = email
                    elif not self.extracted_data['contacts'].get('general_email'):
                        self.extracted_data['contacts']['general_email'] = email

            # Extract phone numbers from tel: links first
            tel_links = soup.find_all('a', href=lambda x: x and 'tel:' in x.lower())
            for link in tel_links:
                href = link.get('href', '')
                phone = href.replace('tel:', '').strip()
                if phone:
                    self.extracted_data['contacts']['phone'] = phone
                    break

            # Fallback: regex for phone numbers
            if not self.extracted_data['contacts'].get('phone'):
                # Look for "Tel:" or "Phone:" followed by number
                phone_match = re.search(r'(?:Tel|Phone|Call)[:\s]+([+\d\s\-\(\)]{10,20})', page_text, re.IGNORECASE)
                if phone_match:
                    self.extracted_data['contacts']['phone'] = phone_match.group(1).strip()
                else:
                    phones = re.findall(r'[\+]?[\d\s\-\(\)]{10,20}', page_text)
                    for phone in phones:
                        # Filter out numbers that are too short or have weird patterns
                        clean = re.sub(r'[\s\-\(\)]', '', phone)
                        if len(clean) >= 10 and len(clean) <= 15:
                            self.extracted_data['contacts']['phone'] = phone.strip()
                            break

            # Extract address
            address_selectors = ['.address', '[class*="address"]', 'address']
            for selector in address_selectors:
                addr_elem = soup.select_one(selector)
                if addr_elem:
                    self.extracted_data['contacts']['address'] = addr_elem.get_text(strip=True)
                    break

            # Extract social media
            self._extract_social_media(soup)

            logger.info(f"[OK] Contact page scraped")

        except Exception as e:
            self.errors.append(f"Contact page error ({url}): {str(e)}")

    def _extract_social_media(self, soup):
        """Extract social media links from page."""
        social_patterns = {
            'linkedin': 'linkedin.com',
            'twitter': 'twitter.com',
            'facebook': 'facebook.com',
            'youtube': 'youtube.com',
        }

        for platform, domain in social_patterns.items():
            link = soup.find('a', href=lambda x: x and domain in x.lower())
            if link:
                self.extracted_data['social_media'][platform] = link['href']

    async def _extract_homepage_documents(self, soup):
        """
        Extract direct document links from homepage (presentations, fact sheets).

        Many mining company homepages have prominent "CORPORATE PRESENTATION" or
        "FACT SHEET" buttons that link directly to PDFs. This captures those documents
        that might otherwise be missed if they're not in a dedicated /investors/ section.
        """
        # Keywords that indicate document links worth checking
        doc_keywords = [
            'presentation', 'corporate presentation', 'investor presentation',
            'fact sheet', 'factsheet', 'one-pager', '1-pager',
            'corporate deck', 'investor deck', 'company deck'
        ]

        # Find all links that might be documents
        for link in soup.find_all('a', href=True):
            href = link.get('href', '').strip()
            text = link.get_text(strip=True)
            combined = (href + ' ' + text).lower()

            # Skip if already visited
            full_url = urljoin(self.base_url, href)
            if full_url in self.visited_urls:
                continue

            # Check if this looks like a document link
            is_potential_doc = False
            doc_type = 'other'

            # Direct PDF link
            if '.pdf' in href.lower():
                is_potential_doc = True
                if any(kw in combined for kw in ['presentation', 'deck']):
                    doc_type = 'presentation'
                elif any(kw in combined for kw in ['fact', 'sheet', '1pager', 'one-pager']):
                    doc_type = 'fact_sheet'

            # URL or text contains document keywords (might redirect to PDF)
            elif any(kw in combined for kw in doc_keywords):
                is_potential_doc = True
                if any(kw in combined for kw in ['presentation', 'deck']):
                    doc_type = 'presentation'
                elif any(kw in combined for kw in ['fact', 'sheet', '1pager', 'one-pager']):
                    doc_type = 'fact_sheet'

            if not is_potential_doc:
                continue

            # For non-PDF URLs, check if they serve a PDF
            if '.pdf' not in href.lower():
                try:
                    # Every redirect hop through is_safe_url, ten bytes read,
                    # off the event loop (_probe_pdf).
                    is_pdf, final_url = await asyncio.to_thread(_probe_pdf, full_url, 10)
                    if not is_pdf:
                        continue
                    full_url = final_url
                except Exception as e:
                    continue

            # Add the document
            self.visited_urls.add(full_url)

            # Generate title from link text or URL
            title = text if text and len(text) > 3 else None
            if not title:
                path = urlparse(full_url).path.rstrip('/')
                slug = path.split('/')[-1].replace('.pdf', '').replace('-', ' ').replace('_', ' ')
                title = slug.title() if slug else 'Corporate Document'

            # Extract year from URL or title
            year = None
            year_match = re.search(r'(20\d{2})', full_url + ' ' + (title or ''))
            if year_match:
                year = int(year_match.group(1))

            doc = {
                'source_url': full_url,
                'title': title,
                'document_type': doc_type,
                'extracted_at': datetime.utcnow().isoformat(),
            }
            if year:
                doc['year'] = year

            self.extracted_data['documents'].append(doc)
            logger.debug(f"[HOMEPAGE-DOC] Found {doc_type}: {title} -> {full_url}")

    def _is_internal_link(self, href: str) -> bool:
        """Check if link is internal: same host as the site, after resolving
        the href against it. The old prefix test took '//evil.example/..' as
        internal (it starts with '/') and then fetched it. (2026-10-24)"""
        if not href:
            return False
        href = href.strip()
        if href.startswith('#') or href.lower().startswith(('javascript:', 'mailto:', 'tel:')):
            return False
        try:
            resolved = urlparse(urljoin(self.base_url, href))
        except ValueError:
            return False
        if resolved.scheme not in ('http', 'https'):
            return False
        return _same_host(resolved.netloc, self.domain)

    def _post_process_data(self):
        """Clean up and deduplicate extracted data."""
        # Remove internal nav links and dropdown project URLs
        self.extracted_data.pop('_nav_links', None)
        self.extracted_data.pop('_nav_dropdown_projects', None)

        # Deduplicate people by name
        seen_names = set()
        unique_people = []
        for person in self.extracted_data['people']:
            name = person.get('full_name', '').lower()
            if name and name not in seen_names:
                seen_names.add(name)
                unique_people.append(person)
        self.extracted_data['people'] = unique_people

        # Deduplicate documents by URL
        seen_urls = set()
        unique_docs = []
        for doc in self.extracted_data['documents']:
            url = doc.get('source_url', '')
            if url and url not in seen_urls:
                seen_urls.add(url)
                unique_docs.append(doc)
        self.extracted_data['documents'] = unique_docs

        # Deduplicate news by normalized URL and clean titles
        seen_urls = set()
        unique_news = []

        # Month abbreviation map for date parsing
        month_abbr_map = {
            'jan': '01', 'feb': '02', 'mar': '03', 'apr': '04',
            'may': '05', 'jun': '06', 'jul': '07', 'aug': '08',
            'sep': '09', 'oct': '10', 'nov': '11', 'dec': '12'
        }

        # Items scraped from list layouts without per-item links all carry the
        # LISTING page as source_url; deduping those by URL alone kept only the
        # first and silently discarded the rest. Qualify shared URLs by title.
        url_counts = {}
        for news in self.extracted_data['news']:
            u = news.get('source_url', '').replace('www.', '').rstrip('/').lower()
            url_counts[u] = url_counts.get(u, 0) + 1

        for news in self.extracted_data['news']:
            url = news.get('source_url', '')

            # Skip year-archive URLs (e.g., /news-2024, /news-2025)
            if re.search(r'/news-20\d{2}/?$', url):
                continue

            # Normalize URL for deduplication (remove www., trailing slash, lowercase)
            normalized_url = url.replace('www.', '').rstrip('/').lower()

            if url_counts.get(normalized_url, 0) > 1:
                dedup_key = (normalized_url, news.get('title', '').strip().lower())
            else:
                dedup_key = normalized_url

            if dedup_key in seen_urls:
                continue
            seen_urls.add(dedup_key)

            # Clean date prefix from title (e.g., "26Nov" -> "")
            title = news.get('title', '')
            prefix_match = re.match(r'^(\d{1,2})(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)', title, re.IGNORECASE)
            if prefix_match:
                day = prefix_match.group(1).zfill(2)
                month_abbr = prefix_match.group(2).lower()
                month = month_abbr_map.get(month_abbr)

                # Remove prefix from title
                title = re.sub(r'^\d{1,2}(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)', '', title, flags=re.IGNORECASE).strip()
                news['title'] = title

                # Extract date if not already set
                if not news.get('publication_date') and month:
                    year_match = re.search(r'(20\d{2})', url)
                    year = year_match.group(1) if year_match else str(datetime.utcnow().year)
                    news['publication_date'] = f"{year}-{month}-{day}"

            if title and len(title) > 10:
                unique_news.append(news)

        self.extracted_data['news'] = unique_news

        # Merge and deduplicate projects by name
        # When we have multiple entries for the same project (from listing + detail pages),
        # merge them keeping the most detailed information
        merged_projects = {}
        for project in self.extracted_data['projects']:
            # Tidy before anything else: an ownership note like "(30%
            # interest)" carried a '%' into the assay filter below and dropped
            # "Pickle Crow" outright; "TahuehuetoMine" needs its space back
            # before it can merge with "Tahuehueto Mine".
            name, trailing_location = tidy_project_name(project.get('name', '') or '')
            if not name:
                continue
            project = dict(project, name=name)
            if trailing_location and not project.get('location'):
                project['location'] = trailing_location

            name_key = name.lower().replace('-', ' ').replace('_', ' ')

            if name_key in merged_projects:
                # Merge: keep existing data but add new fields if they're missing
                existing = merged_projects[name_key]
                for key, value in project.items():
                    if value and not existing.get(key):
                        existing[key] = value
                    # For description, keep the longer one
                    elif key == 'description' and value:
                        if len(value) > len(existing.get(key, '')):
                            existing[key] = value
            else:
                merged_projects[name_key] = project.copy()

        # Now filter the merged projects
        seen_project_names = set()
        unique_projects = []

        # Invalid patterns for project names
        invalid_patterns = [
            'what makes', 'why', 'how', 'learn more', 'read more', 'click here',
            'view', 'explore', 'discover', 'see our', 'about the',
            # News/update patterns (these indicate news headlines, not project names)
            'update', 'q1 ', 'q2 ', 'q3 ', 'q4 ', 'quarter', 'results',
            'announces', 'reports', 'reported', 'closes', 'completes',
            'intersects', 'intercepts', 'drills', 'returns', 'confirms',
            'discovers', 'identifies', 'receives', 'commences', 'begins',
            'expands', 'extends', 'increases', 'produces', 'achieves',
            # Assay result patterns (e.g., "72.5 gpt Gold")
            ' gpt ', ' g/t ', ' oz/t ', ' ppm ', ' ppb ',
            # Tagline patterns
            'developing', 'advancing', 'building', 'creating', 'delivering',
            'two high-grade', 'district scale', 'historic mining',
            # Navigation/UI elements that get scraped as projects
            'projects map', 'project map', 'property map', 'map of', 'location map',
            'site map', 'interactive map', 'overview map',
            # Resource table headers that aren't projects
            'mineral resource', 'mineral reserve', 'resource estimate',
            'inferred resource', 'indicated resource', 'measured resource',
            'total resources', 'resource table', 'resource summary',
            # Section headings that sit above the real content on a project
            # page. 'drills' was listed but not 'drilling', so Scorpio Gold's
            # "Drilling Highlights" heading was stored as its only project.
            'drilling', 'highlights', 'exploration highlights',
            'recent results', 'key results', 'summary of', 'overview of',
            # Bare descriptors with no name attached. Pirate Gold offered
            # "High-Grade Project", which names nothing.
            'high-grade project', 'high grade project', 'flagship project',
            'flagship property', 'core project', 'main project',
            'our project', 'the project', 'current project',
            # Job titles -- these arrive when a team bio page gets scraped as
            # though it were a project page.
            'director', 'president', 'chairman', 'chairwoman', 'chief executive',
            'chief financial', 'chief operating', 'chief geologist', 'vice president',
            'officer', 'advisor', 'adviser', 'consultant', 'secretary', 'treasurer',
            # Generic navigation items
            'all projects', 'our projects', 'view projects', 'see projects',
            'all properties', 'our properties', 'back to', 'return to',
            # Date/time patterns that indicate news items
            'january', 'february', 'march', 'april', 'may', 'june',
            'july', 'august', 'september', 'october', 'november', 'december',
            # Page section names that aren't projects
            'geology and mineralization', 'geology', 'mineralization',
            'photo gallery', 'gallery', 'photos', 'images', 'media',
            'technical reports', 'technical report', 'reports',
            'news releases', 'press releases', 'news', 'press',
            'investor relations', 'investors', 'corporate',
            'about us', 'about', 'overview', 'history', 'team', 'management',
            'contact us', 'contact', 'subscribe', 'sign up',
            'home', 'welcome', 'introduction',
        ]

        # Match patterns as whole words, not substrings: 'view' used to delete
        # "Lakeview Project", 'may' deleted "Mayo District", 'august' deleted
        # "Augusta Gold". Boundaries are alphanumeric-aware so 'g/t' still hits.
        invalid_patterns_re = re.compile(
            r'(?<![a-z0-9])(?:'
            + '|'.join(re.escape(p.strip()) for p in invalid_patterns)
            + r')(?![a-z0-9])'
        )

        # Exact match invalid names (location-only names, generic terms)
        invalid_exact_names = [
            # Locations without project context
            'canada', 'usa', 'united states', 'mexico', 'peru', 'chile', 'australia',
            'nunavut', 'ontario', 'quebec', 'british columbia', 'alberta', 'saskatchewan',
            'manitoba', 'yukon', 'northwest territories', 'newfoundland', 'nova scotia',
            'nevada', 'alaska', 'arizona', 'california', 'colorado', 'idaho', 'montana',
            'oregon', 'utah', 'washington', 'wyoming', 'virginia', 'west virginia',
            # Location patterns like "Nunavut, Canada" or "Virginia, USA"
            'nunavut, canada', 'virginia, usa', 'nevada, usa', 'ontario, canada',
            'quebec, canada', 'british columbia, canada', 'yukon, canada',
            # Generic section names
            'overview', 'summary', 'details', 'information', 'data',
            # Short navigation words, listed because the length floor below
            # is now 3: at 5 it also dropped real names like "Zymo".
            'menu', 'logo', 'blog', 'maps', 'more', 'next', 'prev', 'back',
            'top', 'faq', 'esg', 'home', 'news', 'team', 'about', 'media',
        ]

        # A team member's name is not a project. "David Tafel" reached the
        # projects list from a card whose markup looked like a project card.
        people_names = [
            p.get('full_name', '') for p in self.extracted_data.get('people', [])
            if p.get('full_name')
        ]
        company_name = self.extracted_data.get('company', {}).get('name', '')

        for project in merged_projects.values():
            name = project.get('name', '').strip()
            name_lower = name.lower()

            # Skip if name is empty or too short
            if not name or len(name) < 3:
                continue

            if project_name_rejection_reason(name, company_name=company_name, people=people_names):
                continue

            # Skip if name is too long (likely a tagline or description)
            if len(name) > 80:
                continue

            # Skip if name matches invalid patterns (questions, CTAs, news titles, taglines)
            if invalid_patterns_re.search(name_lower):
                continue

            # Skip if name exactly matches invalid names (locations, generic terms)
            if name_lower in invalid_exact_names:
                continue

            # Skip if name looks like "Location, Country" pattern (e.g., "Nunavut, Canada")
            if re.match(r'^[A-Za-z\s]+,\s*[A-Za-z\s]+$', name) and len(name) < 30:
                # Check if it's just a location without "project", "property", "mine" etc.
                if not any(kw in name_lower for kw in ['project', 'property', 'mine', 'deposit', 'claim']):
                    continue

            # Skip if name looks like concatenated text (contains "&" followed by uppercase)
            if re.search(r'&[A-Z]', name):
                continue

            # Skip if name looks like a news title (company name followed by colon)
            if re.match(r'^[A-Z][a-z]+\s+(Silver|Gold|Mining|Resources|Corp).*:', name):
                continue

            # Skip if name looks like geochemistry/assay data labels
            # e.g., "Epworth Ag ppm", "Epworth Au ppb", "Epworth Cu pct", "Lake Sed Au Ag"
            geochemistry_patterns = [
                r'\b(ppm|ppb|ppt|g/t|oz/t|pct|%)\b',  # Unit suffixes
                r'\b(au|ag|cu|pb|zn|ni|co|pt|pd|li|u|mo|w|sn|fe|mn|as|sb|bi|cd|hg)\s+(ppm|ppb|ppt|g/t|%|pct)\b',  # Element + unit
                r'\bsed\s+(au|ag|cu|pb|zn)',  # Sediment samples like "Lake Sed Au Ag"
                r'\b(lake|stream|soil|rock)\s+sed\b',  # Sediment sample types
            ]
            if any(re.search(pattern, name_lower) for pattern in geochemistry_patterns):
                continue

            # Skip if already seen (case-insensitive, normalized)
            # Also normalize "The X Project" to "X Project"
            normalized_name = name_lower.replace('-', ' ').replace('_', ' ')
            normalized_name = re.sub(r'^the\s+', '', normalized_name)

            # Remove common suffixes for better deduplication
            # e.g., "True North Complex" and "True North Gold Project" should be considered duplicates
            # Also handles "Ixtaca Gold-Silver Deposit" vs "Ixtaca Gold-Silver Project" vs "Ixtaca Project"
            base_name = normalized_name
            # Order matters - remove longer/more specific suffixes first
            for suffix in [
                # Compound commodity + type suffixes (most specific first)
                ' gold silver deposit', ' gold silver project', ' gold silver property',
                ' gold silver mine', ' gold-silver deposit', ' gold-silver project',
                ' gold-silver property', ' gold-silver mine',
                # Single commodity + type suffixes
                ' gold project', ' gold mine', ' gold deposit', ' gold property',
                ' silver project', ' silver mine', ' silver deposit', ' silver property',
                ' copper project', ' copper mine', ' copper deposit', ' copper property',
                ' zinc project', ' zinc mine', ' zinc deposit', ' zinc property',
                # Generic type suffixes
                ' project', ' property', ' mine', ' deposit', ' complex',
                ' exploration', ' mill', ' tailings', ' underground',
                # Commodity-only suffixes (in case name is like "Ixtaca Gold-Silver")
                ' gold silver', ' gold-silver', ' gold', ' silver', ' copper', ' zinc',
            ]:
                if base_name.endswith(suffix):
                    base_name = base_name[:-len(suffix)]
                    break  # Only remove one suffix to preserve meaningful parts
            base_name = base_name.strip()

            # Check if this base name is already seen (to avoid duplicates like "True North Complex" and "True North Gold Project")
            if normalized_name in seen_project_names or base_name in seen_project_names:
                continue

            # Check if any existing project has a similar base name (fuzzy matching)
            # Be careful: only match if the base names are very similar in length
            # to avoid "philadelphia" matching "72.5 gpt gold reported on the philadelphia"
            is_duplicate = False
            for existing_base in seen_project_names:
                # If one base name contains the other, they might be duplicates
                # e.g., "ixtaca" matches "ixtaca gold silver"
                if base_name and len(base_name) > 4:
                    # Exact match is always a duplicate
                    if base_name == existing_base:
                        is_duplicate = True
                        break
                    # Containment check - but only if lengths are similar (within 2x)
                    # This prevents "philadelphia" matching "72.5 gpt ... philadelphia"
                    if len(existing_base) > 4:
                        len_ratio = max(len(base_name), len(existing_base)) / min(len(base_name), len(existing_base))
                        if len_ratio < 2.5:  # Only check containment if lengths are similar
                            if base_name in existing_base or existing_base in base_name:
                                is_duplicate = True
                                break

            if is_duplicate:
                continue

            seen_project_names.add(normalized_name)
            seen_project_names.add(base_name)  # Also track the base name
            unique_projects.append(project)

        self.extracted_data['projects'] = unique_projects

        # Merge contacts into company
        contacts = self.extracted_data.get('contacts', {})
        if contacts.get('ir_email'):
            self.extracted_data['company']['ir_contact_email'] = contacts['ir_email']
        if contacts.get('general_email'):
            self.extracted_data['company']['general_email'] = contacts['general_email']
        if contacts.get('media_email'):
            self.extracted_data['company']['media_email'] = contacts['media_email']
        if contacts.get('phone'):
            self.extracted_data['company']['general_phone'] = contacts['phone']
        if contacts.get('address'):
            self.extracted_data['company']['street_address'] = contacts['address']

        # Merge social media into company
        social = self.extracted_data.get('social_media', {})
        for platform, url in social.items():
            self.extracted_data['company'][f'{platform}_url'] = url


async def scrape_company_website(url: str, sections: List[str] = None) -> Dict[str, Any]:
    """
    Convenience function to scrape a company website.

    Args:
        url: Company website URL
        sections: Sections to scrape (default: all)

    Returns:
        Dictionary with extracted data
    """
    scraper = CompanyDataScraper()
    return await scraper.scrape_company(url, sections=sections)


# For testing
if __name__ == "__main__":
    async def test():
        result = await scrape_company_website("https://www.1911gold.com")
        logger.debug("\n" + "=" * 60)
        logger.debug("EXTRACTED DATA")
        logger.debug("=" * 60)

        company = result['data']['company']
        logger.debug(f"\nCompany: {company.get('name')}")
        logger.debug(f"Ticker: {company.get('ticker_symbol')} ({company.get('exchange')})")
        logger.debug(f"Description: {company.get('description', '')[:200]}...")

        logger.debug(f"\nPeople found: {len(result['data']['people'])}")
        for p in result['data']['people'][:5]:
            logger.debug(f"  - {p.get('full_name')}: {p.get('title')}")

        logger.debug(f"\nDocuments found: {len(result['data']['documents'])}")
        for d in result['data']['documents'][:5]:
            logger.debug(f"  - [{d.get('document_type')}] {d.get('title')}")

        logger.debug(f"\nNews items: {len(result['data']['news'])}")

        if result['errors']:
            logger.debug(f"\nErrors: {len(result['errors'])}")
            for e in result['errors']:
                logger.debug(f"  - {e}")

    asyncio.run(test())
