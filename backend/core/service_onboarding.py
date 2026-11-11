"""
Onboard a service company or dealer from its website URL (superuser only).

One run = one ServiceOnboardingRun, a checklist of steps:

  check_url      SSRF check, reduce to the domain, stop if a firm has it
  read_site      the homepage plus up to six likely pages (about, services,
                 locations, accreditations, team, contact). Plain HTTP first;
                 a script-built or challenged site raises NeedsBrowser and the
                 task re-queues itself on `scrape` with a browser
  extract        one Claude call with structured output (the
                 management_extraction pattern); only what the page text
                 supports is kept (clean_extraction)
  save           attach to a seeded row of the same name, or create one;
                 offerings, offices, certificates; published as unclaimed or
                 held as a draft
  aliases        the names the mention extractor will look for
  mentions       12 months of stored releases and financings, for this firm
  releases       the firm's own news or blog posts, 24 months
                 (core/service_releases.py), queued on `scrape`
  dealer_checks  dealers only: the CIRO membership is left for an admin

An IR or stock-promotion firm is stopped at `save`: a paid listing for a
firm whose business is promoting issuers would sit on the wrong side of CSA
Staff Notice 51-356 (decision of 2026-11-09).
"""

from __future__ import annotations

import json
import logging
import re
import time
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .service_catalog import all_category_slugs, domain_of

logger = logging.getLogger(__name__)

EXTRACTION_MODEL = getattr(settings, 'SERVICE_EXTRACTION_MODEL', 'claude-sonnet-5-5')
PRICE_PER_MTOK = {'claude-sonnet-5-5': (2.0, 10.0)}
TOKENS_PER_CHAR = 0.27   # measured for the management reads, 2026-09-30
PROMPT_OVERHEAD_TOKENS = 1200
OUTPUT_TOKENS_ESTIMATE = 1500
MAX_TOKENS = 8000
API_TIMEOUT_S = 240
API_ATTEMPTS = 2

MAX_PAGES = 7            # the homepage and six more
MAX_PAGE_CHARS = 15_000
MAX_TOTAL_CHARS = 60_000
MIN_HOMEPAGE_CHARS = 500  # less than this from plain HTTP = a script-built site

STEPS = ['check_url', 'read_site', 'extract', 'save', 'aliases', 'mentions', 'releases', 'dealer_checks']

# Link text or path words that point at the pages worth reading, with a
# weight; the highest-scoring six are read.
_LINK_WORDS = [
    (re.compile(r'\b(about|company|who[- ]we[- ]are|overview|profile)\b', re.I), 3),
    (re.compile(r'\b(services?|capabilit\w*|solutions?|what[- ]we[- ]do|expertise)\b', re.I), 4),
    (re.compile(r'\b(laborator\w*|assay\w*|geochem\w*|metallurg\w*|drilling|geophysic\w*|'
                r'investment[- ]banking|capital[- ]markets|equity|underwrit\w*|research)\b', re.I), 3),
    (re.compile(r'\b(locations?|offices?|where[- ]we[- ]are|global[- ]network|contact)\b', re.I), 2),
    (re.compile(r'\b(accreditations?|certifications?|quality|iso|safety|hse)\b', re.I), 3),
    (re.compile(r'\b(team|leadership|people|management)\b', re.I), 1),
]
_SKIP_PATH = re.compile(
    r'\.(pdf|jpe?g|png|gif|zip|docx?|xlsx?|pptx?|mp4)$|/(news|blog|press|media|events?|careers?|jobs|'
    r'privacy|terms|cookies?|login|sign-?in|cart|shop)(/|$)|/20\d\d/\d\d/', re.I)
_LANG_PREFIX = re.compile(r'^/(fr|es|pt|de|zh|ja|ko|ru|it)(-[a-z]{2})?(/|$)', re.I)


class StepStop(Exception):
    """An expected end of a run: unsafe URL, a domain already on file, a
    promotion firm. Not an error to retry."""


class NeedsBrowser(Exception):
    """Plain HTTP got nothing usable; read the site again with a browser."""


class OnboardingError(Exception):
    pass


@dataclass
class SitePage:
    url: str
    text: str


# ---------------------------------------------------------------------------
# check_url
# ---------------------------------------------------------------------------

def normalise_url(url: str) -> str:
    url = (url or '').strip()
    if url and '://' not in url:
        url = 'https://' + url
    return url


def check_url(url: str, target_id: Optional[int] = None) -> Tuple[str, str]:
    """(normalised url, domain), or StepStop. ``target_id`` is the firm the
    run fills in, which may already hold the domain."""
    from .models.services import ServiceProvider
    from .security_utils import is_safe_url

    url = normalise_url(url)
    if not url:
        raise StepStop('No URL given')
    ok, reason = is_safe_url(url)
    if not ok:
        raise StepStop(f'Refusing {url}: {reason}')
    domain = domain_of(url)
    if not domain:
        raise StepStop(f'No host in {url}')
    existing = ServiceProvider.objects.filter(domain=domain, is_deleted=False).exclude(pk=target_id).first()
    if existing is not None:
        raise StepStop(f'{existing.name} (id {existing.id}) already has {domain}')
    return url, domain


# ---------------------------------------------------------------------------
# read_site
# ---------------------------------------------------------------------------

def _same_site(url: str, domain: str) -> bool:
    return domain_of(url) == domain


def candidate_links(html: str, base_url: str, domain: str, limit: int = MAX_PAGES - 1) -> List[str]:
    """The site's own pages most likely to describe the firm, best first."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or '', 'html.parser')
    scored: Dict[str, int] = {}
    home_path = urlparse(base_url).path.rstrip('/') or '/'
    for a in soup.find_all('a', href=True):
        href = a['href'].strip()
        if not href or href.startswith(('#', 'mailto:', 'tel:', 'javascript:')):
            continue
        url = urljoin(base_url, href).split('#')[0]
        parsed = urlparse(url)
        if parsed.scheme not in ('http', 'https') or not _same_site(url, domain):
            continue
        path = parsed.path.rstrip('/') or '/'
        if path == home_path or _SKIP_PATH.search(path) or _LANG_PREFIX.match(path):
            continue
        label = f"{a.get_text(' ', strip=True)} {path.replace('-', ' ').replace('/', ' ')}"
        score = sum(w for rx, w in _LINK_WORDS if rx.search(label))
        if score:
            key = f'{parsed.scheme}://{parsed.netloc}{path}'
            scored[key] = max(scored.get(key, 0), score)
    ranked = sorted(scored.items(), key=lambda kv: (-kv[1], len(kv[0])))
    return [u for u, _ in ranked[:limit]]


def _render(html: str, url: str) -> str:
    from mcp_servers.management_scraper import render_page
    return (render_page(html, url).text or '')[:MAX_PAGE_CHARS]


def _looks_unusable(html: str) -> bool:
    from mcp_servers.management_scraper import _unusable, parse_html
    soup = parse_html(html)
    return soup is None or bool(_unusable(soup))


def read_site_plain(url: str, domain: str) -> List[SitePage]:
    from mcp_servers.management_scraper import _fetch_plain

    home = _fetch_plain(url)
    if not home or not home[0] or _looks_unusable(home[0]):
        raise NeedsBrowser('The homepage did not load over plain HTTP')
    html, served = home
    text = _render(html, served)
    if len(text) < MIN_HOMEPAGE_CHARS:
        raise NeedsBrowser(f'The homepage gave {len(text)} characters over plain HTTP')
    pages = [SitePage(served, text)]
    for link in candidate_links(html, served, domain):
        got = _fetch_plain(link)
        if got and got[0] and not _looks_unusable(got[0]):
            page_text = _render(got[0], got[1])
            if page_text:
                pages.append(SitePage(got[1], page_text))
        time.sleep(0.5)
    return _within_budget(pages)


def read_site_browser(url: str, domain: str) -> List[SitePage]:
    import asyncio
    return asyncio.run(_read_site_browser(url, domain))


async def _read_site_browser(url: str, domain: str) -> List[SitePage]:
    from crawl4ai import AsyncWebCrawler, BrowserConfig
    from mcp_servers.management_scraper import _fetch_page, _run_configs

    config, patient = _run_configs('')
    pages: List[SitePage] = []
    async with AsyncWebCrawler(config=BrowserConfig(headless=True, verbose=False)) as crawler:
        home = await _fetch_page(crawler, url, config)
        if home and home[0] and _looks_unusable(home[0]):
            home = await _fetch_page(crawler, url, patient)
        if not home or not home[0] or _looks_unusable(home[0]):
            raise OnboardingError('The homepage did not load in the browser either')
        html, served = home
        pages.append(SitePage(served, _render(html, served)))
        for link in candidate_links(html, served, domain):
            got = await _fetch_page(crawler, link, config)
            if got and got[0] and not _looks_unusable(got[0]):
                page_text = _render(got[0], got[1])
                if page_text:
                    pages.append(SitePage(got[1], page_text))
    return _within_budget(pages)


def _within_budget(pages: List[SitePage]) -> List[SitePage]:
    out, total = [], 0
    for p in pages:
        if total >= MAX_TOTAL_CHARS:
            break
        text = p.text[:MAX_TOTAL_CHARS - total]
        out.append(SitePage(p.url, text))
        total += len(text)
    return out


# ---------------------------------------------------------------------------
# extract
# ---------------------------------------------------------------------------

def _commodity_keys() -> List[str]:
    from .models import Project
    return [k for k, _ in Project.COMMODITY_TYPES]


def output_schema() -> Dict:
    s = {'type': 'string'}
    b = {'type': 'boolean'}
    i = {'type': 'integer'}
    office = {'type': 'object', 'additionalProperties': False,
              'required': ['name', 'city', 'region', 'country', 'address', 'phone', 'email', 'is_head_office'],
              'properties': {'name': s, 'city': s, 'region': s, 'country': s, 'address': s, 'phone': s,
                             'email': s, 'is_head_office': b}}
    cert = {'type': 'object', 'additionalProperties': False,
            'required': ['standard', 'scope', 'number', 'issued_by', 'valid_until'],
            'properties': {'standard': s, 'scope': s, 'number': s, 'issued_by': s, 'valid_until': s}}
    offering = {'type': 'object', 'additionalProperties': False,
                'required': ['name', 'category', 'description'],
                'properties': {'name': s, 'category': {'type': 'string', 'enum': all_category_slugs() + ['']},
                               'description': s}}
    props = {
        'name': s, 'legal_name': s,
        'kind': {'type': 'string', 'enum': ['service', 'dealer']},
        'is_mining_sector': b,
        'is_promoter': b,
        'tagline': s, 'description': s,
        'categories': {'type': 'array', 'items': {'type': 'string', 'enum': all_category_slugs()}},
        'offerings': {'type': 'array', 'items': offering},
        'commodities': {'type': 'array', 'items': {'type': 'string', 'enum': _commodity_keys()}},
        'service_regions': {'type': 'array', 'items': s},
        'serves_worldwide': b,
        'offices': {'type': 'array', 'items': office},
        'certifications': {'type': 'array', 'items': cert},
        'general_email': s, 'phone': s, 'linkedin_url': s, 'logo_url': s,
        'founded_year': i, 'employee_band': {'type': 'string', 'enum': ['', '1-10', '11-50', '51-200',
                                                                         '201-1000', '1001-10000', '10000+']},
        'listed_ticker': s, 'listed_exchange': s, 'qp_count': i,
        'ciro_member': b, 'registration_note': s, 'offers_retail_accounts': b,
    }
    return {'type': 'object', 'additionalProperties': False, 'required': list(props), 'properties': props}


SYSTEM_PROMPT = """You read pages from the website of a firm that sells services to mining and exploration companies, or of an investment dealer, and describe the firm for a directory.

- Use only what the pages state. Never infer a certificate, an office, a number or a membership the pages do not give; use "" for text, 0 for a number, false or [] when they do not say.
- name: the firm's usual name as the site writes it. legal_name: the full legal name if given, else "".
- kind: "dealer" for an investment dealer or broker (underwriting, agency, brokerage, equity research), else "service".
- is_mining_sector: true when the firm serves mining or mineral exploration (alone or among other sectors).
- is_promoter: true when the firm's business is investor relations, investor awareness, stock promotion or paid market commentary.
- tagline: the site's own slogan or one-line description, copied. description: the site's own description of the firm, copied word for word, up to about 100 words, ending at the end of a sentence. Never write or summarize one.
- categories: every directory category that fits what the firm sells. The Laboratories categories (geochemical-assaying, metallurgical-testing, sample-preparation) only for a firm that runs its own laboratory, not one that designs or manages test work; legal-financial only for a law, audit or accounting firm, never for a dealer or an engineer's financial analysis. offerings: the services the site lists, each with its category ("" if none fits) and the site's own short description.
- commodities: only commodities the site names as ones it works on.
- service_regions: where the firm says it works, as ISO 3166-2 codes for Canadian provinces and US states (CA-ON, US-NV) and ISO country codes elsewhere (PE, MX, AU). serves_worldwide: true only when the site says it works worldwide or globally.
- offices: the locations the site lists. region as ISO 3166-2 where it applies.
- certifications: accreditations and certificates the site states (for example ISO/IEC 17025, ISO 9001, ISO 14001, ISO 45001, COR), with scope, number, accrediting body and expiry (YYYY-MM-DD) only as written.
- general_email, phone, linkedin_url: as written on the pages. logo_url: the URL of the [image ...] marker that is the firm's own logo, else "".
- Dealers: ciro_member true only when the site says the firm is a CIRO (or IIROC) member; registration_note: the site's own words on its registration, else ""; offers_retail_accounts: true when it offers accounts to individual investors."""


def build_prompt(url: str, pages: List[SitePage]) -> str:
    parts = [f'Website: {url}', '', '<pages>']
    for n, p in enumerate(pages, 1):
        parts += [f'=== Page {n}: {p.url} ===', p.text]
    parts.append('</pages>')
    return '\n'.join(parts)


def estimate_cost_usd(pages: List[SitePage]) -> float:
    chars = sum(len(p.text) for p in pages)
    price_in, price_out = PRICE_PER_MTOK['claude-sonnet-5-5']
    tokens_in = chars * TOKENS_PER_CHAR + PROMPT_OVERHEAD_TOKENS
    return round(tokens_in * price_in / 1e6 + OUTPUT_TOKENS_ESTIMATE * price_out / 1e6, 4)


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    price_in, price_out = PRICE_PER_MTOK.get(model, PRICE_PER_MTOK['claude-sonnet-5-5'])
    return round(input_tokens * price_in / 1e6 + output_tokens * price_out / 1e6, 4)


def call_claude(url: str, pages: List[SitePage]) -> Tuple[Dict, Dict]:
    """(raw answer, usage). Raises OnboardingError."""
    import anthropic
    from claude_integration import billing
    from .claude_validator import get_claude_client

    client = get_claude_client()
    if client is None:
        raise OnboardingError('ANTHROPIC_API_KEY is not configured')
    # Our own retries: the SDK's swallow Celery's soft time limit (see
    # management_extraction.call_claude).
    client = client.with_options(max_retries=0)
    response = None
    for attempt in range(API_ATTEMPTS):
        try:
            response = client.beta.messages.create(
                model=EXTRACTION_MODEL,
                max_tokens=MAX_TOKENS,
                system=SYSTEM_PROMPT,
                messages=[{'role': 'user', 'content': build_prompt(url, pages)}],
                betas=['server-side-fallback-2026-07-01'],
                extra_body={'fallbacks': 'default',
                            'output_config': {'effort': 'low',
                                              'format': {'type': 'json_schema', 'schema': output_schema()}}},
                timeout=API_TIMEOUT_S,
            )
            break
        except anthropic.APIError as exc:
            if billing.notice('service_onboarding', exc):
                raise OnboardingError('The Anthropic account is out of credit') from exc
            status = getattr(exc, 'status_code', None)
            retryable = isinstance(exc, anthropic.APIConnectionError) or status in (408, 409, 429) or (
                isinstance(status, int) and status >= 500)
            if not retryable or attempt + 1 >= API_ATTEMPTS:
                raise OnboardingError(f'Claude API error {status or type(exc).__name__}') from exc
            time.sleep(8)
    usage = {'model': getattr(response, 'model', EXTRACTION_MODEL) or EXTRACTION_MODEL,
             'input_tokens': getattr(response.usage, 'input_tokens', 0) or 0,
             'output_tokens': getattr(response.usage, 'output_tokens', 0) or 0}
    if response.stop_reason == 'refusal':
        raise OnboardingError('Claude declined to read these pages')
    if response.stop_reason == 'max_tokens':
        raise OnboardingError('The answer was cut off at max_tokens')
    text = ''.join(getattr(b, 'text', '') for b in response.content if getattr(b, 'type', '') == 'text')
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise OnboardingError('Unreadable answer') from exc
    if not isinstance(data, dict):
        raise OnboardingError('The answer is not an object')
    return data, usage


def _fold(s: str) -> str:
    s = unicodedata.normalize('NFKD', s or '')
    s = ''.join(c for c in s if not unicodedata.combining(c))
    return re.sub(r'[^a-z0-9]+', ' ', s.lower()).strip()


def clean_extraction(data: Dict, pages: List[SitePage]) -> Tuple[Dict, List[str]]:
    """Keep only what the pages support. Returns (clean data, notes on what
    was dropped). Pure: takes the pages, touches no database."""
    corpus = '\n'.join(p.text for p in pages)
    folded = _fold(corpus)
    padded = f' {folded} '
    lower = corpus.lower()
    notes: List[str] = []

    def on_page(value: str) -> bool:
        # Whole words: "COR" must not be found inside "corporate".
        v = _fold(value)
        return bool(v) and f' {v} ' in padded

    def text_field(key: str, max_len: int, check: bool = True) -> str:
        v = str(data.get(key) or '').strip()[:max_len]
        if v and check and not on_page(v):
            notes.append(f'{key} not on the pages: dropped')
            return ''
        return v

    out: Dict = {}
    out['name'] = str(data.get('name') or '').strip()[:200]
    if out['name'] and not on_page(out['name']):
        notes.append('the name is not on the pages as written: check it')
    out['legal_name'] = text_field('legal_name', 200)
    out['kind'] = data.get('kind') if data.get('kind') in ('service', 'dealer') else 'service'
    out['is_mining_sector'] = bool(data.get('is_mining_sector'))
    out['is_promoter'] = bool(data.get('is_promoter'))
    out['tagline'] = text_field('tagline', 120)
    desc = str(data.get('description') or '').strip()[:2000]
    # Copied, not written: its opening must be on the page.
    if desc and _fold(desc[:80]) not in folded:
        notes.append('description not copied from the pages: dropped')
        desc = ''
    out['description'] = desc
    valid_cats = set(all_category_slugs())
    out['categories'] = [c for c in dict.fromkeys(data.get('categories') or []) if c in valid_cats]
    offerings = []
    for o in (data.get('offerings') or [])[:40]:
        name = str((o or {}).get('name') or '').strip()[:160]
        if not name:
            continue
        cat = (o or {}).get('category') or ''
        offerings.append({'name': name, 'category': cat if cat in valid_cats else '',
                          'description': str(o.get('description') or '').strip()[:500]})
    out['offerings'] = offerings
    keys = set(_commodity_keys())
    out['commodities'] = [c for c in dict.fromkeys(data.get('commodities') or []) if c in keys]
    out['service_regions'] = [str(r).strip().upper()[:10] for r in dict.fromkeys(data.get('service_regions') or [])
                              if re.fullmatch(r'[A-Za-z]{2}(-[A-Za-z0-9]{1,3})?', str(r).strip())][:80]
    out['serves_worldwide'] = bool(data.get('serves_worldwide'))
    offices = []
    for o in (data.get('offices') or [])[:60]:
        o = o or {}
        city = str(o.get('city') or '').strip()[:100]
        if city and not on_page(city):
            notes.append(f'office city {city!r} not on the pages: dropped')
            continue
        if not (city or o.get('address')):
            continue
        region = str(o.get('region') or '').strip().upper()[:10]
        offices.append({'name': str(o.get('name') or '')[:160], 'city': city,
                        'region': region if re.fullmatch(r'[A-Z]{2}(-[A-Z0-9]{1,3})?', region) else '',
                        'country': str(o.get('country') or '')[:100],
                        'address': str(o.get('address') or '')[:300],
                        'phone': str(o.get('phone') or '')[:40],
                        'email': _email_on_page(o.get('email'), lower),
                        'is_head_office': bool(o.get('is_head_office'))})
    out['offices'] = offices
    certs = []
    for c in (data.get('certifications') or [])[:30]:
        c = c or {}
        standard = str(c.get('standard') or '').strip()[:80]
        digits = re.sub(r'\D', '', standard)
        if not standard or not ((digits and digits in re.sub(r'\D', ' ', corpus)) or on_page(standard)):
            if standard:
                notes.append(f'certificate {standard!r} not on the pages: dropped')
            continue
        valid = str(c.get('valid_until') or '').strip()
        certs.append({'standard': standard, 'scope': str(c.get('scope') or '')[:300],
                      'number': str(c.get('number') or '')[:80], 'issued_by': str(c.get('issued_by') or '')[:160],
                      'valid_until': valid if re.fullmatch(r'\d{4}-\d{2}-\d{2}', valid) else ''})
    out['certifications'] = certs
    out['general_email'] = _email_on_page(data.get('general_email'), lower)
    phone = str(data.get('phone') or '').strip()[:40]
    out['phone'] = phone if phone and re.sub(r'\D', '', phone) in re.sub(r'\D', '', corpus) else ''
    out['linkedin_url'] = _url_on_page(data.get('linkedin_url'), corpus, r'linkedin\.com/')
    out['logo_url'] = _url_on_page(data.get('logo_url'), corpus)
    year = data.get('founded_year') or 0
    out['founded_year'] = year if isinstance(year, int) and 1800 <= year <= timezone.now().year and str(year) in corpus else None
    band = data.get('employee_band') or ''
    out['employee_band'] = band if band in ('1-10', '11-50', '51-200', '201-1000', '1001-10000', '10000+') else ''
    out['listed_ticker'] = text_field('listed_ticker', 20)
    out['listed_exchange'] = str(data.get('listed_exchange') or '')[:40] if out['listed_ticker'] else ''
    qp = data.get('qp_count') or 0
    out['qp_count'] = qp if isinstance(qp, int) and 0 < qp < 10000 else None
    out['ciro_member'] = bool(data.get('ciro_member')) and ('ciro' in lower or 'iiroc' in lower)
    out['registration_note'] = text_field('registration_note', 300)
    out['offers_retail_accounts'] = bool(data.get('offers_retail_accounts'))
    return out, notes


def _email_on_page(value, lower_corpus: str) -> str:
    v = str(value or '').strip().lower()[:254]
    return v if v and re.fullmatch(r'[^@\s]+@[^@\s]+\.[a-z]{2,}', v) and v in lower_corpus else ''


def _url_on_page(value, corpus: str, must: str = '') -> str:
    v = str(value or '').strip()[:500]
    if not v.startswith(('http://', 'https://')) or v not in corpus:
        return ''
    if must and not re.search(must, v, re.I):
        return ''
    return v


# ---------------------------------------------------------------------------
# save and aliases
# ---------------------------------------------------------------------------

_LEGAL_SUFFIX = re.compile(
    r'[,\s]+(inc|ltd|limited|corp|corporation|llc|lp|ulc|plc|co|company|s\.?a\.?|gmbh|pty)\.?$', re.I)


def strip_legal_suffix(name: str) -> str:
    prev = None
    name = (name or '').strip()
    while prev != name:
        prev = name
        name = _LEGAL_SUFFIX.sub('', name).strip()
    return name


def aliases_for(name: str, legal_name: str = '') -> List[Tuple[str, bool]]:
    """The names to match in release text: the name, the legal name and
    both without "Inc." / "Ltd.". A short all-capital name (ALS, SGS) is
    case-sensitive. A single word that is not an acronym needs five letters:
    shorter ones match ordinary prose. A single ordinary word ("Hatch")
    still can, which is why every mention needs a role cue and the admin
    can delete an alias."""
    out: Dict[str, bool] = {}
    for n in (name, legal_name, strip_legal_suffix(name), strip_legal_suffix(legal_name)):
        n = re.sub(r'\s+', ' ', (n or '').strip())
        if len(n) < 2:
            continue
        acronym = bool(re.fullmatch(r'[A-Z0-9&.]{2,8}', n))
        if ' ' not in n and not acronym and len(n) < 5:
            continue
        out.setdefault(n, acronym)
    return list(out.items())


def find_seeded_match(name: str, legal_name: str = ''):
    """A provider with no website yet (a seed row) whose name or alias is
    this firm's name: onboarding fills it in rather than duplicating it."""
    from .models.services import ServiceProvider, ServiceProviderAlias

    names = {n.lower() for n in (name, legal_name, strip_legal_suffix(name), strip_legal_suffix(legal_name)) if n}
    if not names:
        return None
    by_name = [p for p in ServiceProvider.objects.filter(domain='', is_deleted=False)
               if p.name.lower() in names or strip_legal_suffix(p.name).lower() in names]
    if by_name:
        return by_name[0]
    alias = (ServiceProviderAlias.objects.select_related('provider')
             .filter(provider__domain='', provider__is_deleted=False, alias__in=[n for n in
                     (name, legal_name, strip_legal_suffix(name), strip_legal_suffix(legal_name)) if n])
             .first())
    return alias.provider if alias else None


def save_provider(clean: Dict, url: str, kind: str, publish: bool, target=None):
    """Create the provider, or fill in the seeded row of the same name, or
    ``target`` when the run was started for a named firm (the site's own
    name often differs from the seed's: "Activation Laboratories" for
    Actlabs). Returns (provider, created)."""
    from .models.services import (ServiceCategory, ServiceCertification, ServiceOffering, ServiceOffice,
                                  ServiceProvider)

    if clean.get('is_promoter'):
        raise StepStop('An IR or stock-promotion firm: left out of the directory')
    if not clean.get('name'):
        raise StepStop('The pages gave no firm name')
    kind = kind if kind in ('service', 'dealer') else clean.get('kind') or 'service'

    with transaction.atomic():
        provider = target or find_seeded_match(clean['name'], clean.get('legal_name', ''))
        created = provider is None
        if created:
            provider = ServiceProvider(name=clean['name'], kind=kind, source='url_onboarding')
        provider.website = url
        provider.status = 'unclaimed' if publish else 'draft'
        # Fill what is empty; a seeded row's own name and kind stay.
        for field in ('legal_name', 'tagline', 'description', 'hq_city', 'hq_region', 'hq_country',
                      'listed_ticker', 'listed_exchange', 'general_email', 'phone', 'linkedin_url',
                      'logo_url', 'employee_band', 'registration_note'):
            if clean.get(field) and not getattr(provider, field, ''):
                setattr(provider, field, clean[field])
        for field in ('founded_year', 'qp_count'):
            if clean.get(field) and getattr(provider, field) is None:
                setattr(provider, field, clean[field])
        if not provider.commodities:
            provider.commodities = clean.get('commodities') or []
        if not provider.service_regions:
            provider.service_regions = clean.get('service_regions') or []
        provider.serves_worldwide = provider.serves_worldwide or bool(clean.get('serves_worldwide'))
        if kind == 'dealer':
            provider.ciro_member = bool(clean.get('ciro_member'))  # unconfirmed until registration_checked_at
            provider.offers_retail_accounts = bool(clean.get('offers_retail_accounts'))
        head = next((o for o in clean.get('offices') or [] if o.get('is_head_office')), None)
        if head and not provider.hq_city:
            provider.hq_city, provider.hq_region, provider.hq_country = head['city'], head['region'], head['country']
        provider.save()

        # Only categories of the firm's own kind: onboarding put three
        # dealers under "Legal, audit and accounting" (2026-11-10).
        from .service_catalog import kind_of_category
        cats = [c for c in ServiceCategory.objects.filter(slug__in=clean.get('categories') or [])
                if kind_of_category(c.slug) == provider.kind]
        if cats:
            provider.categories.add(*cats)
        by_slug = {c.slug: c for c in ServiceCategory.objects.all()}
        if not provider.offerings.exists():
            ServiceOffering.objects.bulk_create([
                ServiceOffering(provider=provider, category=by_slug.get(o['category']), name=o['name'],
                                description=o['description'], sort_order=n)
                for n, o in enumerate(clean.get('offerings') or [])])
        if not provider.offices.exists():
            ServiceOffice.objects.bulk_create([ServiceOffice(provider=provider, **o)
                                               for o in clean.get('offices') or []])
        if not provider.certifications.exists():
            ServiceCertification.objects.bulk_create([
                ServiceCertification(provider=provider, standard=c['standard'], scope=c['scope'], number=c['number'],
                                     issued_by=c['issued_by'], valid_until=c['valid_until'] or None)
                for c in clean.get('certifications') or []])
    return provider, created


def save_aliases(provider, clean: Dict) -> List[str]:
    from .models.services import ServiceProviderAlias

    added = []
    for alias, cs in aliases_for(provider.name, provider.legal_name or clean.get('legal_name', '')):
        _, made = ServiceProviderAlias.objects.get_or_create(provider=provider, alias=alias,
                                                             defaults={'case_sensitive': cs})
        if made:
            added.append(alias)
    return added


# ---------------------------------------------------------------------------
# the run
# ---------------------------------------------------------------------------

def run_onboarding(run, browser: bool = False) -> str:
    """Drive one run through its steps. Returns 'done', 'stopped', 'failed'
    or 'needs_browser' (the caller re-queues on `scrape`). Resumable: a step
    already done is skipped, except that the site is read again whenever
    the extraction has not been saved yet (pages are not stored)."""
    from . import service_mentions

    if run.status in ('done', 'stopped'):
        return run.status
    run.status = 'running'
    run.save(update_fields=['status'])
    try:
        if not run.step_done('check_url'):
            url, domain = check_url(run.url, target_id=run.provider_id)
            run.url = url
            run.save(update_fields=['url'])
            run.mark('check_url', 'done', domain)
        domain = domain_of(run.url)

        if not run.step_done('extract'):
            try:
                pages = read_site_browser(run.url, domain) if browser else read_site_plain(run.url, domain)
            except NeedsBrowser as nb:
                run.mark('read_site', 'running', f'{nb}; queued for the browser')
                return 'needs_browser'
            run.pages_read = [p.url for p in pages]
            run.used_browser = browser
            run.save(update_fields=['pages_read', 'used_browser'])
            run.mark('read_site', 'done', f'{len(pages)} pages, {sum(len(p.text) for p in pages):,} characters'
                                          + (' (browser)' if browser else ''))
            raw, usage = call_claude(run.url, pages)
            clean, notes = clean_extraction(raw, pages)
            run.input_tokens += usage['input_tokens']
            run.output_tokens += usage['output_tokens']
            run.cost_usd = Decimal(str(cost_usd(usage['model'], run.input_tokens, run.output_tokens)))
            run.extracted = {'raw': raw, 'clean': clean, 'notes': notes}
            run.save(update_fields=['input_tokens', 'output_tokens', 'cost_usd', 'extracted'])
            summary = f"{clean.get('name') or '?'}: {len(clean.get('offerings') or [])} offerings, " \
                      f"{len(clean.get('offices') or [])} offices, {len(clean.get('certifications') or [])} certificates"
            if not clean.get('is_mining_sector'):
                summary += '; the site does not say it serves mining: check'
            if notes:
                summary += f'; {len(notes)} items dropped as unsupported'
            run.mark('extract', 'done', summary)
        clean = (run.extracted or {}).get('clean') or {}

        if not run.step_done('save'):
            provider, created = save_provider(clean, run.url, run.kind, run.publish, target=run.provider)
            run.provider = provider
            run.save(update_fields=['provider'])
            run.mark('save', 'done', ('created ' if created else 'filled in the seeded row ') +
                     f'{provider.name} (id {provider.id}), {provider.get_status_display().lower()}')
        provider = run.provider

        if not run.step_done('aliases'):
            added = save_aliases(provider, clean)
            run.mark('aliases', 'done', ', '.join(added) if added else 'none new')

        if not run.step_done('mentions'):
            s = service_mentions.extract(days=365, provider_ids=[provider.id], apply=True)
            run.mark('mentions', 'done', f"{s['found']} mentions in {s['releases']:,} releases "
                                         f"and {s['financings']} financings ({s['created']} new)")

        if not run.step_done('releases'):
            # The firm's own posts: queued, not read here, so the interactive
            # worker never starts the crawler's browser.
            from .tasks_services import crawl_service_releases_task
            crawl_service_releases_task.apply_async(args=[provider.id], kwargs={'months': 24}, queue='scrape')
            run.mark('releases', 'done', 'its own posts, 24 months: queued on the scrape worker')

        if not run.step_done('dealer_checks'):
            if provider.kind == 'dealer':
                said = 'the site says CIRO member' if provider.ciro_member else 'the site does not state CIRO membership'
                run.mark('dealer_checks', 'done', f'{said}; an admin confirms it before it is shown')
            else:
                run.mark('dealer_checks', 'skipped', 'not a dealer')
    except StepStop as stop:
        step = next((s for s in STEPS if not run.step_done(s)), 'check_url')
        run.mark(step, 'stopped', str(stop))
        return 'stopped'
    except Exception as exc:  # noqa: BLE001 - recorded on the run, then re-raised by the task if it wants
        step = next((s for s in STEPS if not run.step_done(s)), 'check_url')
        logger.exception(f'[SERVICES] onboarding run {run.id} failed at {step}')
        run.mark(step, 'failed', f'{type(exc).__name__}: {exc}')
        return 'failed'

    run.status = 'done'
    run.finished_at = timezone.now()
    run.save(update_fields=['status', 'finished_at'])
    return 'done'
