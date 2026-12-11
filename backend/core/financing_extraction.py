"""Read a financing's terms out of a news release with Claude.

The review forms pre-fill from the result; the reviewer confirms. Every
number Claude reports is checked here (structure amounts against the total,
counts against amount / price) and anything that does not add up is listed
in `warnings` so the reviewer looks at that field first.

Text comes from NewsRelease.full_text when the crawler stored it, otherwise
the release URL is fetched (SSRF-checked) and reduced to its text. The
result is cached on the flag (NewsReleaseFlag.extracted_terms).
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Optional

import requests
from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.utils import timezone

from .models import Financing, FinancingStructure, NewsReleaseFlag

logger = logging.getLogger(__name__)

# A press release is a few thousand tokens; the schema below is rigid and
# the numbers must be right, so this is Opus-tier work at a few cents each.
# Opus 5.5 since the 2026-10-22 cost review: same tier as Opus 5 at $4/$20
# per MTok instead of $5/$25. It rejects a forced tool_choice (400), so the
# call below steers with the prompt line and the strict schema instead.
EXTRACTION_MODEL = getattr(settings, 'FINANCING_EXTRACTION_MODEL', 'claude-opus-5-5')
# The output ceiling, thinking included (see _call_claude).
EXTRACTION_MAX_TOKENS = 16000
MAX_TEXT_CHARS = 40_000
FETCH_TIMEOUT = 20
FETCH_MAX_BYTES = 3_000_000
MIN_STORED_TEXT = 500

STAGES = ('announcement', 'upsize', 'tranche_closing', 'final_closing', 'other')

FINANCING_TYPE_VALUES = [k for k, _ in Financing.FINANCING_TYPES]
STRUCTURE_KIND_VALUES = [k for k, _ in FinancingStructure.KINDS]

_NUMBER_OR_NULL = {'type': ['number', 'null']}
_INT_OR_NULL = {'type': ['integer', 'null']}
# The API caps strict schemas at 16 nullable/union parameters; text and dates
# are therefore plain strings with '' meaning 'not stated' (normalise() maps
# '' to None), and only numbers stay nullable.
_STR_OR_EMPTY = {'type': 'string'}

EXTRACTION_TOOL = {
    'name': 'record_financing_terms',
    'description': (
        'Record the terms of the equity or debt financing described in a mining company news release. '
        'Report only what the release states; use null for anything it does not say.'
    ),
    'strict': True,
    'input_schema': {
        'type': 'object',
        'additionalProperties': False,
        'required': [
            'stage', 'financing_type', 'is_life', 'currency', 'total_amount',
            'structures', 'announced_date', 'closing_date', 'lead_agent',
            'use_of_proceeds', 'upsize_previous_amount', 'tranche', 'confidence', 'notes',
        ],
        'properties': {
            'stage': {
                'type': 'string',
                'enum': list(STAGES),
                'description': (
                    'announcement: the round is first announced. '
                    'upsize: an already-announced round is increased (or decreased/amended). '
                    'tranche_closing: a first/second/interim tranche closed and MORE tranches are still to come. '
                    'final_closing: the round is fully closed (including a "second and final tranche", '
                    '"final tranche", or a single closing). '
                    'other: not a financing, or a warrant exercise / debt drawdown that fits none of these.'
                ),
            },
            'financing_type': {'type': 'string', 'enum': FINANCING_TYPE_VALUES},
            'is_life': {
                'type': 'boolean',
                'description': 'True if sold under the Listed Issuer Financing Exemption (LIFE, NI 45-106 s.5A).',
            },
            'currency': {'type': 'string', 'enum': ['CAD', 'USD', 'AUD', 'GBP', 'other']},
            'total_amount': {
                **_NUMBER_OR_NULL,
                'description': (
                    'Gross proceeds in the currency given, as a plain number (C$2.5 million -> 2500000). '
                    'For an announcement or upsize: the (new) size of the round. '
                    'For a final closing: the aggregate gross proceeds of the whole round. '
                    'For a tranche closing: the amount of THIS tranche.'
                ),
            },
            'structures': {
                'type': 'array',
                'description': (
                    'One entry per class of security sold, each with its own price. '
                    'wc_* = hard-dollar (non-flow-through, "working capital") securities; ft_* = flow-through; '
                    '*_units = a share plus warrant(s); *_s2 = a second flow-through series at a different price '
                    '(e.g. "charity flow-through" or "premium flow-through" next to ordinary flow-through); '
                    '*_s3 = a third flow-through series at yet another price (two charity flow-through classes, '
                    'e.g. a provincial and a national one, next to ordinary flow-through). '
                    'Amounts are gross proceeds of that class in the same currency.'
                ),
                'items': {
                    'type': 'object',
                    'additionalProperties': False,
                    'required': [
                        'kind', 'amount', 'price', 'securities_count', 'warrants_per_unit',
                        'warrant_strike_price', 'warrant_expiry_date', 'warrant_term_months',
                    ],
                    'properties': {
                        'kind': {'type': 'string', 'enum': STRUCTURE_KIND_VALUES},
                        'amount': _NUMBER_OR_NULL,
                        'price': {**_NUMBER_OR_NULL, 'description': 'Price per share or per unit.'},
                        'securities_count': {**_INT_OR_NULL, 'description': 'Number of shares or units of this class.'},
                        'warrants_per_unit': {
                            **_NUMBER_OR_NULL,
                            'description': 'Units only: 0.5 for one-half warrant per unit, 1 for a full warrant.',
                        },
                        'warrant_strike_price': {**_NUMBER_OR_NULL, 'description': 'Units only: warrant exercise price.'},
                        'warrant_expiry_date': {**_STR_OR_EMPTY, 'description': 'Units only, YYYY-MM-DD if a date is given, else empty string.'},
                        'warrant_term_months': {
                            **_INT_OR_NULL,
                            'description': 'Units only: warrant term from closing in months, if given as a term ("24 months").',
                        },
                    },
                },
            },
            'announced_date': {**_STR_OR_EMPTY, 'description': 'YYYY-MM-DD, or empty string. The date of this release, or the original announcement date if the release names it.'},
            'closing_date': {**_STR_OR_EMPTY, 'description': 'YYYY-MM-DD, or empty string. Actual closing date for a closing; expected closing date for an announcement, if stated.'},
            'lead_agent': {**_STR_OR_EMPTY, 'description': 'Lead agent / underwriter / finder, if named; empty string for a non-brokered placement with no agent.'},
            'use_of_proceeds': {**_STR_OR_EMPTY, 'description': 'One or two sentences, as the release puts it; empty string if not stated.'},
            'upsize_previous_amount': {
                **_NUMBER_OR_NULL,
                'description': 'Stage upsize only: the size the round had before this release.',
            },
            'tranche': {
                'type': 'object',
                'additionalProperties': False,
                'required': ['number', 'is_final', 'amount_this_tranche', 'amount_to_date', 'more_to_come'],
                'properties': {
                    'number': {**_INT_OR_NULL, 'description': '1 for the first tranche, 2 for the second, ...'},
                    'is_final': {'type': 'boolean', 'description': 'True if the release says this tranche completes the round.'},
                    'amount_this_tranche': _NUMBER_OR_NULL,
                    'amount_to_date': {**_NUMBER_OR_NULL, 'description': 'Aggregate closed across all tranches so far, if stated.'},
                    'more_to_come': {'type': 'boolean', 'description': 'True if the release says further tranches are expected; false otherwise or if not stated.'},
                },
            },
            'confidence': {'type': 'number', 'description': '0 to 1: how completely and unambiguously the release states the terms recorded.'},
            'notes': {'type': 'string', 'description': 'Anything a reviewer should check: ambiguous figures, terms that changed, conditions.'},
        },
    },
}

SYSTEM_PROMPT = """You read Canadian junior mining company news releases and record the terms of the financing they describe, for a reviewer who will confirm every field before it is saved.

Record only what the release states. Do not infer a price, a warrant term or a date the text does not give; use null for a number and an empty string for text or a date. Amounts are gross proceeds as plain numbers in the release's currency. A round that sells hard-dollar and flow-through securities has one structure per class, each at its own price; "units" means a share plus warrant(s). A "non-brokered private placement" is financing_type private_placement with no lead agent unless a finder or agent is named; "bought deal" and "underwritten offering" are bought_deal. "LIFE" or "Listed Issuer Financing Exemption" sets is_life.

Stage is the one thing the reviewer relies on most. A release that closes a "first tranche" or "initial tranche" and expects more is tranche_closing. A release that closes the "final tranche", "second and final tranche", or simply "closes" or "completes" the offering with nothing further expected is final_closing. A release that "increases", "upsizes" or "amends" a round announced earlier is upsize, with the previous size in upsize_previous_amount when stated."""


class ExtractionError(RuntimeError):
    pass


# The model occasionally serialises the REST of its tool call into the
# string value it is currently writing, so `lead_agent` comes back as
#   Canaccord Genuity</parameter><parameter name="use_of_proceeds">Proceeds...
# and `use_of_proceeds` holds the next fragment. The API accepts it (every
# value is a valid string), so it reached the database and rendered on
# /closed-financings. Split on the marker and put each fragment back under
# the name it was labelled with.
# The closing tag arrives in several spellings, with spaces and stray
# characters inside it, so match any short closing tag followed by the
# next parameter's opening tag.
LEAKED_PARAM_RE = re.compile(
    r'<\s*/[^>]{0,40}>\s*<\s*parameter\s+name\s*=\s*"([a-z_]+)"\s*>',
    re.I,
)
# A closing tag with nothing after it is residue, not a value. These fields
# hold prose from a press release and never contain angle brackets.
STRAY_MARKUP_RE = re.compile(r'<\s*/?[^>]{0,60}>')
# Only these are restored from a fragment; a stray number or null is dropped
# rather than guessed at.
LEAKED_TEXT_FIELDS = ('lead_agent', 'use_of_proceeds', 'notes')


def repair_leaked_params(raw: dict) -> tuple[dict, list[str]]:
    """(repaired copy, names of fields that were rebuilt)."""
    out = dict(raw)
    repaired = []
    for key in list(out):
        value = out.get(key)
        if not isinstance(value, str) or not LEAKED_PARAM_RE.search(value):
            continue
        pieces = LEAKED_PARAM_RE.split(value)
        head, tail = pieces[0], pieces[1:]
        out[key] = head.strip()
        repaired.append(key)
        # tail alternates: name, fragment, name, fragment, ...
        for name, fragment in zip(tail[0::2], tail[1::2]):
            fragment = (fragment or '').strip()
            if name not in LEAKED_TEXT_FIELDS or fragment.lower() in ('', 'null'):
                continue
            existing = out.get(name)
            # Do not overwrite a value the model got right.
            if isinstance(existing, str) and existing.strip() and not LEAKED_PARAM_RE.search(existing):
                continue
            out[name] = fragment
            repaired.append(name)
    # A field left holding only the leaked remainder is not a value.
    for name in LEAKED_TEXT_FIELDS:
        value = out.get(name)
        if not isinstance(value, str):
            continue
        if LEAKED_PARAM_RE.search(value):
            value = LEAKED_PARAM_RE.split(value)[0]
            repaired.append(name)
        if STRAY_MARKUP_RE.search(value):
            value = STRAY_MARKUP_RE.sub(' ', value)
            repaired.append(name)
        cleaned = re.sub(r'\s+', ' ', value).strip()
        if cleaned != out.get(name):
            out[name] = cleaned
    return out, sorted(set(repaired))


# ---------------------------------------------------------------------------
# release text
# ---------------------------------------------------------------------------

FETCH_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'en-US,en;q=0.5',
}
MAX_REDIRECTS = 5
# A PDF release is read whole or not at all: a truncated file has no
# readable text layer. Same ceiling as NewsContentProcessor.MAX_PDF_BYTES.
PDF_MAX_BYTES = 25 * 1024 * 1024
# Payloads with no text for the HTML parser to find.
_BINARY_TYPE_PREFIXES = ('image/', 'audio/', 'video/', 'font/')
_BINARY_TYPES = ('application/octet-stream', 'application/zip', 'application/msword',
                 'application/vnd.ms-excel', 'application/vnd.ms-powerpoint')


def is_pdf_payload(content_type: str, body: bytes) -> bool:
    """The server says PDF, or the file opens like one (ISO 32000 allows a
    preamble before the header, hence the first 1,024 bytes)."""
    return 'pdf' in (content_type or '') or b'%PDF-' in (body or b'')[:1024]


def is_binary_payload(content_type: str, body: bytes) -> bool:
    ct = content_type or ''
    return (ct.startswith(_BINARY_TYPE_PREFIXES) or ct in _BINARY_TYPES
            or 'officedocument' in ct or (body or b'')[:4] == b'PK\x03\x04')


def fetch_release_text(url: str, proxy_url: str = '') -> str:
    """Fetch a release page and reduce it to readable text.

    HTML goes to BeautifulSoup as bytes so the charset comes from the
    document, not from requests' Latin-1 default for HTML without one.

    A PDF release is read through its text layer, by the reader the embed
    path uses (NewsContentProcessor._extract_pdf_text: pdfplumber, 40 pages).
    Until 2026-11-14 it went to the HTML parser too and came back as its raw
    bytes: the body backfill of 2026-10-14..17 stored 283 of them and chunked
    them into 138,176 byte vectors, 45% of the news collection. Other binary
    payloads (images, Office files, archives) have no text here and give ''.

    `proxy_url`: the company's egress proxy (egress_proxy.proxy_url_for), ''
    for the direct route.
    """
    final_url, content_type, body = fetch_page(url, pdf_max_bytes=PDF_MAX_BYTES, proxy_url=proxy_url)
    if is_pdf_payload(content_type, body):
        from mcp_servers.news_content_processor import NewsContentProcessor
        return NewsContentProcessor._extract_pdf_text(body, final_url) or ''
    if is_binary_payload(content_type, body):
        return ''
    return html_to_text(body)


def fetch_page(url: str, pdf_max_bytes: Optional[int] = None, proxy_url: str = ''):
    """(final URL, content type, body bytes) for `url`, SSRF-checked.

    Redirects are followed by hand so each hop passes the SSRF check
    (validate_redirect_url), the same way mcp_servers/news_content_processor
    fetches articles: a public URL that 302s to a private host must not be
    read. The body stops at FETCH_MAX_BYTES, or at `pdf_max_bytes` when the
    response is a PDF (by Content-Type or a .pdf path) and the caller can
    read one. Raises ExtractionError for a refused URL or redirect,
    requests' errors for the rest. Shared by the release-body fetch and
    Socrates' company_web_read (site_tools.py), which needs the final URL to
    keep a read on the company's own site and refuses PDFs itself.
    `proxy_url` (a company's egress proxy) carries every hop when given.
    """
    from urllib.parse import urljoin
    from mcp_servers.egress_proxy import requests_proxies
    from .security_utils import is_safe_url, validate_redirect_url

    ok, reason = is_safe_url(url)
    if not ok:
        raise ExtractionError(f'Refusing to fetch {url}: {reason}')

    proxies = requests_proxies(proxy_url)
    resp = None
    try:
        resp = requests.get(url, headers=FETCH_HEADERS, timeout=FETCH_TIMEOUT,
                            allow_redirects=False, stream=True, proxies=proxies)
        current = url
        hops = 0
        while resp.is_redirect and hops < MAX_REDIRECTS:
            location = resp.headers.get('Location')
            if not location:
                break
            location = urljoin(current, location)
            ok, reason = validate_redirect_url(current, location)
            if not ok:
                raise ExtractionError(f'Refusing redirect to {location}: {reason}')
            resp.close()
            resp = requests.get(location, headers=FETCH_HEADERS, timeout=FETCH_TIMEOUT,
                                allow_redirects=False, stream=True, proxies=proxies)
            current = location
            hops += 1
        resp.raise_for_status()
        content_type = (resp.headers.get('Content-Type') or '').split(';')[0].strip().lower()
        cap = FETCH_MAX_BYTES
        if pdf_max_bytes and ('pdf' in content_type or current.lower().split('?')[0].endswith('.pdf')):
            cap = pdf_max_bytes
        chunks, size = [], 0
        for chunk in resp.iter_content(65536):
            chunks.append(chunk)
            size += len(chunk)
            if size > cap:
                break
        return current, content_type, b''.join(chunks)
    finally:
        if resp is not None:
            resp.close()


FORM_IS_THE_PAGE = 0.5

# A line break stood between every two strings of a page (get_text('\n')),
# so a sentence set partly in bold broke into pieces: '("<strong>Gladiator
# </strong>" or the "<strong>Company</strong>")' came out '("\nGladiator\n"
# or the "\nCompany\n")' (1,057 stored texts, 2026-12-11), "U<sub>3</sub>O
# <sub>8</sub>" as "U\n3\nO\n8", and a claim split in three was no line of
# eight words for the card. Since 2026-12-11 two strings are joined, as a
# browser shows them, when only these tags stand between them and both are
# in one <p> or <li>. Not across <span> or <a> (a site's CSS may set them as
# blocks: 'Corporate' + 'July 28, 2026', 'Prev' + 'Previous') or <sup> (a
# footnote mark would glue to its word), and not where the next string opens
# with a capitalised word after a sentence's end, after a letter with no
# space, or after a bold run (a heading run into its paragraph: Mundoro's
# "Projects.<strong>Regional Setting</strong>The Timok"). Measured on 225
# pages fetched again: the defined terms whole in 553 of 569, every join
# left one a browser shows (subscripts, words a site split in its markup),
# 35 texts changed downstream (card quotes from whole sentences, 11 more
# intervals, Assay scores where an "About" heading now reads as one line).
_JOIN_TAGS = frozenset({'strong', 'b', 'em', 'i', 'u', 'sub'})
_CAPITAL_WORD = re.compile(r'\s*[A-Z][a-z]')


def _paragraph_of(node, stop):
    for parent in node.parents:
        if parent is stop or parent is None:
            return None
        if parent.name in ('p', 'li'):
            return parent
    return None


def _heading_meets_word(prev: str, nxt: str, left_inline: bool) -> bool:
    if not _CAPITAL_WORD.match(nxt):
        return False
    stripped = prev.rstrip()
    if not stripped:
        return False
    if stripped[-1] in '.!?:;':
        return True
    return stripped[-1].isalnum() and (stripped == prev or left_inline)


def _joins(prev, cur, main) -> bool:
    from bs4 import Tag

    block = _paragraph_of(cur, main)
    if block is None or block is not _paragraph_of(prev, main):
        return False
    entered = []
    for element in prev.next_elements:
        if element is cur:
            break
        if isinstance(element, Tag):
            entered.append(element.name)
    above_cur = {id(parent) for parent in cur.parents}
    left = []
    for parent in prev.parents:
        if id(parent) in above_cur:
            break
        left.append(parent.name)
    crossed = entered + left
    return (bool(crossed) and all(name in _JOIN_TAGS for name in crossed)
            and not _heading_meets_word(str(prev), str(cur), bool(left)))


def page_text(main) -> str:
    """main.get_text('\n'), but a sentence's inline markup joined (above)."""
    strings = list(main.strings)
    if not strings:
        return ''
    parts = [str(strings[0])]
    for prev, cur in zip(strings, strings[1:]):
        parts.append('' if _joins(prev, cur, main) else '\n')
        parts.append(str(cur))
    return ''.join(parts)


def html_to_text(html) -> str:
    """`html` may be bytes (preferred: bs4 reads the declared charset) or str."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, 'html.parser')
    for tag in soup(['script', 'style', 'noscript', 'nav', 'header', 'footer', 'iframe', 'svg']):
        tag.decompose()
    # A Mailchimp campaign page (mailchi.mp, *.campaign-archive.com) opens
    # with the archive's bar (Campaign URL, Subscribe, Past Issues, RSS,
    # Translate and some sixty language names) and the email's preheader
    # ("View this email in your browser"): about 1,200 characters before the
    # release in each of Frontier Lithium's 21 texts on file (2026-12-11),
    # which the Assay and the card read as its opening lines; and the inbox
    # preview text, hidden on the page ("with a syndicate of underwriters
    # co-led by ...", a headline's second half). Those two go only on such a
    # page: their names are the email template's, not the archive's.
    archive_bar = soup.find(id='awesomewrap')
    if archive_bar is not None:
        archive_bar.decompose()
        for tag in soup.find_all(id='templatePreheader') + soup.find_all(class_='mcnPreviewText'):
            if not getattr(tag, 'decomposed', False):
                tag.decompose()
    # A form is a search box or a sign-up, and goes. But an ASP.NET page is
    # one <form> around everything: Q4's sites (Discovery Silver, Harvest
    # Gold, Western Exploration; 65 releases on 2026-11-22) rendered to
    # 127 KB of HTML and came out as no text at all. A form that holds most
    # of the page's text is the page, and stays.
    page_chars = len(soup.get_text(strip=True))
    for form in soup.find_all('form'):
        if getattr(form, 'decomposed', False):
            continue
        if page_chars and len(form.get_text(strip=True)) > FORM_IS_THE_PAGE * page_chars:
            form.unwrap()
        else:
            form.decompose()
    # Prefer the <article>/<main> that holds the release: <body> also carries
    # sidebars and "recent news" lists, and those headlines would reach Claude
    # as if they belonged to this release. But the FIRST such container is
    # often an empty wrapper (Squarespace, some WordPress themes) with the
    # release in a later one or straight in <body> — that yielded zero
    # characters for Q-Gold and Stallion. So: the richest container, and
    # <body> only when none of them holds a release's worth of text.
    body = soup.body or soup
    containers = soup.find_all(['article', 'main'])
    best = max(containers, key=lambda el: len(el.get_text(strip=True)), default=None)
    main = body if best is None or len(best.get_text(strip=True)) < MIN_STORED_TEXT else best
    text = page_text(main)
    text = re.sub(r'[ \t\xa0]+', ' ', text)
    text = re.sub(r'\n\s*\n+', '\n\n', text)
    return text.strip()


# What a bot-challenge or "verifying your browser" page says instead of the
# release. Same list the onboarding verifier uses, plus the openresty one
# seen on boldventuresinc.com.
CHALLENGE_MARKERS = (
    'just a moment', 'checking your browser', 'request is being verified',
    'being verified', 'ddos protection', 'attention required', 'robot challenge',
    'checking the site connection', 'verify you are human', 'cf-chl',
    'challenge-platform',
    # SiteGround (stallionuranium.com): a captcha page served with HTTP 202
    'you might be a robot', 'complete the captcha', 'sgcaptcha',
    # newsfilecorp.com ("In order to continue, we need to verify that you're
    # not a robot": 17 stored bodies on 2026-09-28, 16 of them newsfile) and
    # Vimeo ("... (and not a spambot). Checking if the site connection is
    # secure"). Not the bare "in order to continue": 60 real releases say
    # it, if further down than the 400 characters read.
    'not a robot', 'not a spambot', 'site connection is secure',
    # Cloudflare's managed challenge as a browser renders it (fortunamining.com,
    # 2026-11-22): "Performing security verification ... verifies you are not
    # a bot. Verification successful. Waiting for <host> to respond"
    'performing security verification', 'you are not a bot',
)
# A rebuilt site answering an old URL with its own "not found" page, HTTP
# 200 (qgoldresources.com). Short, and says so at the top.
# Phrases only. A bare "404" (or "404 -") appears in street addresses and
# dollar amounts: "Suite 404 - 999 Canada Place" is not a missing page.
NOT_FOUND_RE = re.compile(
    r'(page not found|page (?:does not|doesn\'t) exist|not a current|'
    r'page you (?:are|were) looking for|error 404|404 (?:error|not found)|'
    # Aztec Minerals' dead content_id URLs: "ERROR: Content does not exist."
    r'content (?:does not|doesn\'t) exist)',
    re.I,
)
# A cookie-consent banner a browser render puts above the page's own text:
# TermsFeed's on aztecminerals.com ("We use cookies ... I agree / I decline /
# Change my preferences") is 450 characters, so the dead page's error sat
# past the 200 that looks_like_not_found reads.
_CONSENT_HEAD = re.compile(
    r'\b(?:we use cookies|uses? cookies|cookie (?:policy|settings|preferences|notice|consent)|'
    r'consent to (?:the use of )?cookies)\b', re.I)
_CONSENT_BUTTON = re.compile(
    r'^[ \t]*(?:i agree|i accept|i decline|accept(?: all)?(?: cookies)?|reject(?: all)?|decline(?: all)?|'
    r'got it|ok(?:ay)?|allow(?: all)?(?: cookies)?|deny|change my preferences|'
    r'manage (?:preferences|cookies|options|settings)|cookie settings|customi[sz]e)[ \t]*$', re.I | re.M)
CONSENT_WINDOW = 1500
# An error line of its own is the template's message, not a release's
# sentence; a dead page can still be long (Aztec's sidebar widgets: 2,362
# characters around "ERROR: Content does not exist.").
NOT_FOUND_LINE_MAX = 60


def after_consent_banner(text: str) -> str:
    """`text` without a cookie-consent banner at its top: when the opening
    speaks of cookies, everything up to the banner's last button line ("I
    agree", "Accept all", "Change my preferences") inside the first
    CONSENT_WINDOW characters goes. Text without one comes back as it was."""
    text = text or ''
    head = text[:CONSENT_WINDOW]
    if not _CONSENT_HEAD.search(head[:400]):
        return text
    last = None
    for last in _CONSENT_BUTTON.finditer(head):
        pass
    return text[last.end():].lstrip() if last else text
# Deliberately NOT in the list: 'please wait', 'enable cookies', 'security
# check', 'one moment'. A cookie banner or a loading placeholder at the top
# of a normal release page says those too, and a false positive throws away
# good text and sends the page through a 20 s browser round-trip.


def looks_like_challenge(text: str) -> bool:
    """A bot-challenge page is short and says so at the top; a release that
    mentions a marker in passing further down is not one."""
    head = (text or '')[:400].lower()
    return any(m in head for m in CHALLENGE_MARKERS) and len((text or '').strip()) < 2000


def looks_like_not_found(text: str) -> bool:
    """A soft 404: a page that opens, after any cookie banner, by saying the
    address is gone, and is either short or carries the message as a line of
    its own.

    Phrases only, never a bare "404": a two-paragraph release mentioning
    "Suite 404" or "$404,000" is not a missing page, and a phrase inside a
    sentence ("is not a current mineral resource") fails the line test. On
    2026-11-14 the line test found one more stored dead page among 11,715
    bodies: Tartisan's "Oops! Page Not Found" with 6,500 characters of
    advisors' bios after it (release 17327).
    """
    body = after_consent_banner((text or '').strip())
    m = NOT_FOUND_RE.search(body[:200])
    if not m:
        return False
    if len(body) < 1500:
        return True
    start = body.rfind('\n', 0, m.start()) + 1
    end = body.find('\n', m.end())
    return len(body[start:end if end != -1 else len(body)].strip()) <= NOT_FOUND_LINE_MAX


def unusable(text: str) -> bool:
    """Too short, a challenge page, a soft 404, or bytes wearing a str (a
    stored PDF body: the financing auto-fill read and kept those as release
    text until 2026-11-14)."""
    if len((text or '').strip()) < MIN_STORED_TEXT or looks_like_challenge(text) or looks_like_not_found(text):
        return True
    from mcp_servers.news_content_processor import NewsContentProcessor
    return NewsContentProcessor.looks_binary(text.strip())


def fetch_release_text_browser(url: str, proxy_url: str = '') -> str:
    """Fetch with a headless browser (crawl4ai / Playwright): for pages that
    are an empty JavaScript shell to a plain GET (Framer, Vercel, Next
    sites) and for bot-challenge pages, which clear after a wait.

    A browser per page: 5-15 s and a few hundred MB, so this runs on the
    Celery workers that already have browser slots (the extraction task),
    never inside a gunicorn request. Same SSRF check as the plain fetch;
    the browser follows redirects itself, so the final URL is checked too.
    """
    return html_to_text(fetch_release_page_browser(url, proxy_url)[1])


def fetch_release_page_browser(url: str, proxy_url: str = '') -> tuple:
    """(landing URL, rendered HTML) of `url` in a headless browser, after the
    checks fetch_release_text_browser documents. The HTML is what the body
    fetch reads for the release's PDF link when the page itself is thin."""
    import asyncio
    from .security_utils import is_safe_url

    ok, reason = is_safe_url(url)
    if not ok:
        raise ExtractionError(f'Refusing to fetch {url}: {reason}')

    try:
        crawl = asyncio.run(_browser_crawl(url, proxy_url) if proxy_url else _browser_crawl(url))
    except SoftTimeLimitExceeded:
        raise   # the Celery task's limit, not a browser failure
    except Exception as exc:  # crawl4ai raises a mix of its own and Playwright errors
        raise ExtractionError(f'Browser fetch failed: {exc}') from exc

    # The browser follows redirects itself. crawl4ai reports the landing
    # page in `redirected_url` (its `url` is what was asked for), so that is
    # the one to check before anything from it is stored or sent on.
    final_url = crawl['final_url'] or url
    if final_url != url:
        ok, reason = is_safe_url(final_url)
        if not ok:
            raise ExtractionError(f'Browser landed on {final_url}: {reason}')
    # A themed 404 or a 5xx renders as a full page; without this check it
    # would be saved as the release and never replaced.
    if not crawl['success']:
        raise ExtractionError(f'Browser fetch failed: {crawl["error"] or "no result"}')
    # crawl4ai reports the FIRST response's status even when the browser
    # followed a redirect (qgoldresources.com answers 301 to add a trailing
    # slash, then renders the release); a 3xx with a rendered page is fine.
    # Only an error status is refused.
    status = crawl['status_code']
    if status is not None and int(status) >= 400:
        raise ExtractionError(f'Browser fetch returned HTTP {status}')
    text = html_to_text(crawl['html'])
    if looks_like_challenge(text):
        raise ExtractionError('Bot challenge did not clear')
    if looks_like_not_found(text):
        raise ExtractionError('Page not found (the site answers the old address with its own 404 page)')
    return final_url, crawl['html']


# How crawl4ai words a page it took for a bot wall ("Blocked by anti-bot
# protection: Cloudflare JS challenge"); it reports those as failures.
_ANTIBOT_ERROR = re.compile(r'anti-?bot|challenge|captcha', re.I)
CHALLENGE_RETRIES = 2


def _crawl_was_challenged(packed: dict) -> bool:
    """The browser got a bot wall instead of the page: the rendered text
    says so, or crawl4ai did. A wall clears in the session that met it, so
    this is the case for asking again, not for giving up."""
    if looks_like_challenge(html_to_text(packed['html'])) if packed['html'] else False:
        return True
    return not packed['success'] and bool(_ANTIBOT_ERROR.search(packed['error'] or ''))


async def _browser_crawl(url: str, proxy_url: str = '') -> dict:
    """One crawl4ai session: html, landing url, status, success. Kept apart
    from the checks so tests can stand in for the browser.

    A bot wall is asked again in the same session, twice at most. Until
    2026-11-22 the second request was made only when crawl4ai called the
    first a success; its newer versions report a Cloudflare challenge as a
    failure, so the retry never ran and 86 releases at Fortuna, GR Silver
    and Cadillac ended 'error'. Measured that day: first request 403 and the
    challenge page, second request in the same session 200 and the release
    (Fortuna 65,357 characters, Cadillac 15,845)."""
    import asyncio
    from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig

    def _pack(result):
        return {
            'html': (result.html if result else '') or '',
            'final_url': (getattr(result, 'redirected_url', None) or getattr(result, 'url', None)) if result else None,
            'status_code': getattr(result, 'status_code', None) if result else None,
            'success': bool(getattr(result, 'success', False)) if result else False,
            'error': getattr(result, 'error_message', '') if result else 'no result',
        }

    from mcp_servers.egress_proxy import crawl4ai_proxy_config
    proxy = crawl4ai_proxy_config(proxy_url)
    browser_config = (BrowserConfig(headless=True, verbose=False, proxy_config=proxy) if proxy
                      else BrowserConfig(headless=True, verbose=False))
    async with AsyncWebCrawler(config=browser_config) as crawler:
        result = await crawler.arun(url=url, config=CrawlerRunConfig(
            cache_mode='bypass', delay_before_return_html=5.0,
            page_timeout=60000, wait_until='domcontentloaded',
        ))
        packed = _pack(result)
        for attempt in range(CHALLENGE_RETRIES):
            if not _crawl_was_challenged(packed):
                break
            # The wall clears a few seconds after it is shown, and the
            # cookie it sets is this session's. The second ask is a plain
            # one; the last waits for the network to settle.
            await asyncio.sleep(4 if attempt == 0 else 8)
            result = await crawler.arun(url=url, config=CrawlerRunConfig(
                cache_mode='bypass', delay_before_return_html=5.0 if attempt == 0 else 12.0,
                page_timeout=60000 if attempt == 0 else 120000,
                wait_until='domcontentloaded' if attempt == 0 else 'networkidle',
            ))
            packed = _pack(result)
        if packed['success'] and not _crawl_was_challenged(packed) \
                and len(html_to_text(packed['html'])) < MIN_STORED_TEXT:
            # A page that fills itself in after load, read too early: Green
            # Bridge's gave 8,271 characters on one read and under 400 on
            # the next (2026-11-22). Once more, when the network is quiet.
            result = await crawler.arun(url=url, config=CrawlerRunConfig(
                cache_mode='bypass', delay_before_return_html=8.0,
                page_timeout=90000, wait_until='networkidle',
            ))
            later = _pack(result)
            if later['success'] and len(later['html']) > len(packed['html']):
                packed = later
        return packed


# A file behind a bot wall (Mayfair's and SEGO's releases are PDFs on
# SiteGround, which answers a plain request 202 and a captcha page): a
# browser cannot render a PDF, but a request made from the browser session
# that cleared the wall carries its cookie.
BROWSER_DOWNLOAD_SETTLE_S = 6


def fetch_bytes_browser(url: str, proxy_url: str = '') -> tuple:
    """(final URL, content type, body bytes) of `url`, asked from a headless
    browser session that first opened the site's home page. Raises
    ExtractionError when the URL is refused, the wall did not clear or the
    file is over PDF_MAX_BYTES."""
    import asyncio
    from .security_utils import is_safe_url

    ok, reason = is_safe_url(url)
    if not ok:
        raise ExtractionError(f'Refusing to fetch {url}: {reason}')
    try:
        final_url, content_type, body = asyncio.run(_browser_download(url, proxy_url))
    except (ExtractionError, SoftTimeLimitExceeded):
        raise
    except Exception as exc:
        raise ExtractionError(f'Browser download failed: {exc}') from exc
    if final_url != url:
        ok, reason = is_safe_url(final_url)
        if not ok:
            raise ExtractionError(f'Browser download landed on {final_url}: {reason}')
    return final_url, content_type, body


# The file is asked for by the page itself (fetch, same origin), so the
# request is the browser's own: its cookies, its TLS and HTTP fingerprint.
# A request from Playwright's API context carried the cookie and was still
# answered 403 by Cloudflare (grsilvermining.com) and 202 by SiteGround
# (segoresources.com) on 2026-11-22.
_DOWNLOAD_JS = """
async ([url, max]) => {
  const r = await fetch(url, {credentials: 'include'});
  const type = r.headers.get('content-type') || '';
  const declared = +(r.headers.get('content-length') || 0);
  if (!r.ok || declared > max) return {status: r.status, type, size: declared, b64: '', url: r.url};
  const buf = new Uint8Array(await r.arrayBuffer());
  if (buf.length > max) return {status: r.status, type, size: buf.length, b64: '', url: r.url};
  let s = '';
  for (let i = 0; i < buf.length; i += 0x8000) s += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
  return {status: r.status, type, size: buf.length, b64: btoa(s), url: r.url};
}
"""
BROWSER_DOWNLOAD_TRIES = 2


def _downloaded(got) -> bool:
    return bool(got) and got.get('status') == 200 and bool(got.get('b64')) and 'html' not in (got.get('type') or '')


async def _browser_download(url: str, proxy_url: str = '') -> tuple:
    import asyncio
    import base64
    from urllib.parse import urlparse
    from playwright.async_api import async_playwright

    parts = urlparse(url)
    home = f'{parts.scheme}://{parts.netloc}/'
    launch = {'headless': True}
    if proxy_url:
        p = urlparse(proxy_url)
        launch['proxy'] = {'server': f'{p.scheme}://{p.hostname}:{p.port}',
                           'username': p.username or '', 'password': p.password or ''}
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(**launch)
        try:
            got = None
            # The browser's own user agent first: SiteGround passes it and
            # answers 502 to a browser that claims another Chrome than it is
            # (segoresources.com, 2026-11-22). The Chrome one second, for a
            # wall that turns away anything calling itself headless.
            for user_agent in (None, FETCH_HEADERS['User-Agent']):
                context = await (browser.new_context(user_agent=user_agent) if user_agent
                                 else browser.new_context())
                page = await context.new_page()
                for _attempt in range(BROWSER_DOWNLOAD_TRIES):
                    # The home page, twice if need be: the wall is shown on
                    # the first load and gone on the next (see _browser_crawl).
                    try:
                        await page.goto(home, wait_until='domcontentloaded', timeout=45000)
                    except Exception:  # noqa: BLE001 - the cookie may be set all the same
                        pass
                    await asyncio.sleep(BROWSER_DOWNLOAD_SETTLE_S)
                    try:
                        if looks_like_challenge(html_to_text(await page.content())):
                            continue
                        # Same origin as the page asking: a site that sends
                        # its home page to the www host (or away from it)
                        # refuses a fetch for the other spelling.
                        here = urlparse(page.url)
                        ask = url
                        if here.netloc and here.netloc != parts.netloc and \
                                here.netloc.lower().replace('www.', '', 1) == parts.netloc.lower().replace('www.', '', 1):
                            ask = parts._replace(scheme=here.scheme, netloc=here.netloc).geturl()
                        got = await page.evaluate(_DOWNLOAD_JS, [ask, PDF_MAX_BYTES])
                    except Exception as exc:  # noqa: BLE001 - a navigation under way, a refused fetch
                        got = {'status': 0, 'type': '', 'size': 0, 'b64': '', 'url': url, 'error': str(exc)[:120]}
                        continue
                    if _downloaded(got):
                        break
                await context.close()
                if _downloaded(got):
                    break
            if not got:
                raise ExtractionError('Browser download: the bot wall did not clear')
            if got.get('size', 0) > PDF_MAX_BYTES:
                raise ExtractionError(f"Browser download is {got['size']} bytes, over the limit")
            if got.get('status') != 200 or not got.get('b64'):
                raise ExtractionError(f"Browser download returned HTTP {got.get('status')} {got.get('error', '')}".strip())
            content_type = (got.get('type') or '').split(';')[0].strip().lower()
            return got.get('url') or url, content_type, base64.b64decode(got['b64'])
        finally:
            await browser.close()


def _store_full_text(release, text: str) -> None:
    """Persist a fetched body so the Jev decision, the RAG embedding job
    and any re-extraction reuse it instead of fetching again.

    Replaces stored text that is empty, too short to be a release, a
    challenge page an earlier crawl saved, or bytes; a real stored body is
    kept, and an unusable one is never written."""
    if unusable(text):
        return
    existing = (release.full_text or '').strip()
    if existing and not unusable(existing):
        return
    release.full_text = text[:MAX_TEXT_CHARS]
    release.save(update_fields=['full_text'])


def release_text(flag: NewsReleaseFlag, allow_browser: bool = False) -> tuple[str, str]:
    """(text, source) for the flag's release; see release_text_for."""
    return release_text_for(flag.news_release, allow_browser=allow_browser)


def release_text_for(release, allow_browser: bool = False) -> tuple[str, str]:
    """(text, source) for a release.

    Stored full text first; else a plain fetch; else, when allowed, a
    headless browser for JavaScript shells and challenge pages; else the
    title and summary, which the caller marks as a title-only read.
    """
    stored = (release.full_text or '').strip()
    if not unusable(stored):
        return stored[:MAX_TEXT_CHARS], 'full_text'

    plain = ''
    if release.url:
        try:
            plain = fetch_release_text(release.url)
        except (requests.RequestException, ExtractionError) as exc:
            logger.warning('Could not fetch release %s (id %s): %s', release.url, release.id, exc)
        if not unusable(plain):
            _store_full_text(release, plain)
            return plain[:MAX_TEXT_CHARS], 'fetched'

    if allow_browser and release.url:
        try:
            rendered = fetch_release_text_browser(release.url)
            if not unusable(rendered):
                _store_full_text(release, rendered)
                return rendered[:MAX_TEXT_CHARS], 'browser'
        except ExtractionError as exc:
            logger.warning('Browser fetch failed for release %s (id %s): %s', release.url, release.id, exc)

    # Whatever is left: the title, the summary, and a stored body too short
    # to trust on its own (a two-line notice still names units and a price).
    short_stored = stored if stored and not looks_like_challenge(stored) and not looks_like_not_found(stored) else ''
    fallback = '\n\n'.join(p for p in (release.title, release.summary, short_stored) if p)
    if not fallback.strip():
        raise ExtractionError('No release text available')
    return fallback[:MAX_TEXT_CHARS], 'summary'


# ---------------------------------------------------------------------------
# the call
# ---------------------------------------------------------------------------

def _call_claude(text: str, title: str, company_name: str, release_date) -> tuple[dict, str]:
    """Ask Claude for the terms. Returns (raw tool input, model id used)."""
    import anthropic
    from .claude_validator import get_claude_client

    client = get_claude_client()
    if client is None:
        raise ExtractionError('ANTHROPIC_API_KEY is not configured')

    user_text = (
        f'Company: {company_name}\n'
        f'Release date: {release_date}\n'
        f'Title: {title}\n\n'
        f'<release>\n{text}\n</release>\n\n'
        'Record the financing terms with the record_financing_terms tool.'
    )
    try:
        response = client.messages.create(
            model=EXTRACTION_MODEL,
            # A ceiling, not a spend. Opus 5.5 always thinks and thinking
            # counts toward it: at 4,096 a long release could leave the tool
            # call cut part-way, and the partial input was used as if whole
            # (audit of 2026-11-23; none seen in the log since 2026-10-22).
            max_tokens=EXTRACTION_MAX_TOKENS,
            # Tools render before system, so this one marker caches the tool
            # definition and the system prompt together; both are the same on
            # every call. The release text follows it and is never cached.
            system=[{
                'type': 'text',
                'text': SYSTEM_PROMPT,
                'cache_control': {'type': 'ephemeral'},
            }],
            messages=[{'role': 'user', 'content': user_text}],
            tools=[EXTRACTION_TOOL],
            # Opus 5.5 returns 400 for tool_choice 'tool' / 'any'. 'auto' plus
            # the instruction in user_text and the strict schema give the
            # same call; the 'No tool call' guard below catches a prose
            # answer. Thinking cannot be switched off on this model and its
            # effort default is medium; set explicitly so a later default
            # change does not move the cost. output_config goes through
            # extra_body because the pinned SDK has no typed parameter.
            tool_choice={'type': 'auto', 'disable_parallel_tool_use': True},
            extra_body={'output_config': {'effort': 'medium'}},
        )
    except anthropic.RateLimitError as exc:
        raise ExtractionError('Claude rate limit; try again in a minute') from exc
    except anthropic.APIStatusError as exc:
        from claude_integration import billing
        if billing.notice('financing_extraction', exc):
            raise ExtractionError('The Anthropic account is out of credit') from exc
        raise ExtractionError(f'Claude API error {exc.status_code}: {exc.message}') from exc
    except anthropic.APIConnectionError as exc:
        raise ExtractionError('Could not reach the Claude API') from exc

    if response.stop_reason == 'refusal':
        raise ExtractionError('Claude declined to process this release')
    if response.stop_reason == 'max_tokens':
        # The tool call may be in the content but cut part-way: its input
        # would fill the form with half the terms.
        raise ExtractionError(f'The answer was cut off at max_tokens ({EXTRACTION_MAX_TOKENS})')
    for block in response.content:
        if block.type == 'tool_use' and block.name == EXTRACTION_TOOL['name']:
            # Always go through the parsed input, never the serialized string.
            raw, repaired = repair_leaked_params(dict(block.input))
            if repaired:
                logger.warning('Tool call leaked its own markup into %s; repaired', repaired)
            return raw, response.model
    raise ExtractionError(f'No tool call in the response (stop_reason={response.stop_reason})')


# ---------------------------------------------------------------------------
# normalisation and checks
# ---------------------------------------------------------------------------

def _num(value) -> Optional[Decimal]:
    if value is None or value == '':
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _iso(value) -> Optional[str]:
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:10], '%Y-%m-%d').date().isoformat()
    except ValueError:
        return None


def _money(d: Optional[Decimal]) -> Optional[str]:
    return None if d is None else f'{d:.2f}'


def _add_months(d: date, months: int) -> date:
    """Calendar months forward, day clamped to the target month's length."""
    import calendar
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    return d.replace(year=year, month=month, day=min(d.day, calendar.monthrange(year, month)[1]))


def normalise(raw: dict, release_date: Optional[date] = None) -> dict:
    """Turn Claude's tool input into the shape the wizard pre-fills from,
    with derived counts and a `warnings` list for whatever does not add up."""
    warnings = []
    stage = raw.get('stage') if raw.get('stage') in STAGES else 'other'
    financing_type = raw.get('financing_type') if raw.get('financing_type') in FINANCING_TYPE_VALUES else 'private_placement'
    is_equity = financing_type in Financing.EQUITY_TYPES
    total = _num(raw.get('total_amount'))
    closing_date = _iso(raw.get('closing_date'))
    announced_date = _iso(raw.get('announced_date')) or (release_date.isoformat() if release_date else None)

    structures = []
    seen = set()
    for s in raw.get('structures') or []:
        kind = s.get('kind')
        if kind not in STRUCTURE_KIND_VALUES or kind in seen:
            continue
        seen.add(kind)
        amount = _num(s.get('amount'))
        price = _num(s.get('price'))
        if price is not None and price <= 0:
            # "0" is how the model sometimes says "not stated"; it is never a price.
            price = None
        count = s.get('securities_count')
        count = int(count) if isinstance(count, (int, float)) and count > 0 else None
        if count is None and amount and price:
            count = int(amount / price)
        elif amount is None and count and price:
            amount = (Decimal(count) * price).quantize(Decimal('0.01'))
        elif amount and count and price:
            implied = Decimal(count) * price
            if abs(implied - amount) > max(Decimal('1'), amount * Decimal('0.01')):
                warnings.append(f'{kind}: {count:,} x {price} = {implied:,.2f}, release says {amount:,.2f}')
        is_units = kind in FinancingStructure.UNIT_KINDS
        expiry = _iso(s.get('warrant_expiry_date'))
        months = s.get('warrant_term_months')
        if is_units and expiry is None and isinstance(months, int) and months > 0:
            # "24 months from closing": count from the closing date when the
            # release gives one, else from the release date.
            base = closing_date or announced_date
            if base:
                expiry = _add_months(datetime.strptime(base, '%Y-%m-%d').date(), months).isoformat()
        # Units always carry warrants, and both the ratio and the exercise
        # price are terms of the security: never defaulted, only reported.
        ratio = _num(s.get('warrants_per_unit')) if is_units else None
        if is_units and not ratio:
            ratio = None
            warnings.append(f'{kind}: warrants per unit not stated')
        if is_units and not _num(s.get('warrant_strike_price')):
            warnings.append(f'{kind}: warrant exercise price not stated')
        if price is None:
            warnings.append(f'{kind}: price not stated')
        structures.append({
            'kind': kind,
            'amount': _money(amount),
            'price': f'{price}' if price is not None else None,
            'securities_count': count,
            'warrants_per_unit': f'{ratio}' if ratio else None,
            'warrant_strike_price': f'{_num(s.get("warrant_strike_price"))}' if is_units and _num(s.get('warrant_strike_price')) else None,
            'warrant_expiry_date': expiry if is_units else None,
        })

    if is_equity and not structures:
        warnings.append('no offering structure identified')
    if structures and total is not None:
        known = [ _num(s['amount']) for s in structures ]
        if all(k is not None for k in known):
            s_total = sum(known)
            if abs(s_total - total) > max(Decimal('1'), total * Decimal('0.005')):
                if stage == 'tranche_closing':
                    pass  # structures may describe the whole round, the total this tranche
                else:
                    warnings.append(f'structures add to {s_total:,.2f}, release total is {total:,.2f}')
        elif len(structures) == 1 and known[0] is None:
            structures[0]['amount'] = _money(total)
            if structures[0]['securities_count'] is None and structures[0]['price']:
                structures[0]['securities_count'] = int(total / Decimal(structures[0]['price']))

    tranche_raw = raw.get('tranche') or {}
    tranche = {
        'number': tranche_raw.get('number') if isinstance(tranche_raw.get('number'), int) else None,
        'is_final': bool(tranche_raw.get('is_final')),
        'amount_this_tranche': _money(_num(tranche_raw.get('amount_this_tranche'))),
        'amount_to_date': _money(_num(tranche_raw.get('amount_to_date'))),
        'more_to_come': tranche_raw.get('more_to_come'),
    }
    if stage == 'tranche_closing' and tranche['amount_this_tranche'] is None:
        tranche['amount_this_tranche'] = _money(total)
    if stage == 'tranche_closing' and tranche['is_final']:
        # The model contradicted itself; a final tranche is a final closing.
        stage = 'final_closing'

    confidence = raw.get('confidence')
    try:
        confidence = max(0.0, min(1.0, float(confidence)))
    except (TypeError, ValueError):
        confidence = 0.0

    return {
        'stage': stage,
        'financing_type': financing_type,
        'is_life': bool(raw.get('is_life')) and is_equity,
        'currency': raw.get('currency') or 'CAD',
        'total_amount': _money(total),
        'structures': structures,
        'announced_date': announced_date,
        'closing_date': closing_date,
        'lead_agent': (raw.get('lead_agent') or '')[:200],
        'use_of_proceeds': (raw.get('use_of_proceeds') or '')[:2000],
        'upsize_previous_amount': _money(_num(raw.get('upsize_previous_amount'))),
        'tranche': tranche,
        'confidence': confidence,
        'notes': (raw.get('notes') or '')[:2000],
        'warnings': warnings,
    }


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------

def _finish(raw: dict, release, source: str, model: str, extracted_at: str) -> dict:
    """Normalised terms plus the provenance the wizard and the queue show."""
    terms = normalise(raw, release.release_date)
    if source == 'summary':
        # The page could not be read (a Cloudflare challenge, a dead link,
        # a newsletter behind a wall): the model saw the title and summary
        # only, so every figure here is a guess at best.
        terms['warnings'].insert(0, 'release text unavailable; read from the title/summary only')
        terms['confidence'] = min(terms['confidence'], 0.3)
    terms['source'] = source
    terms['model'] = model
    terms['extracted_at'] = extracted_at
    # Keep Claude's own answer beside the normalised one, for calibration
    # and so a normaliser fix can be replayed without another call.
    terms['raw'] = raw
    return terms


def renormalise_flag(flag: NewsReleaseFlag) -> Optional[dict]:
    """Re-run normalise() over the cached raw answer. No API call. Returns
    the new terms, or None if the flag has no cached raw answer."""
    cached = flag.extracted_terms or {}
    raw = cached.get('raw')
    if not raw:
        return None
    terms = _finish(raw, flag.news_release, cached.get('source') or 'full_text',
                    cached.get('model') or flag.extraction_model, cached.get('extracted_at') or '')
    flag.extracted_terms = terms
    flag.save(update_fields=['extracted_terms'])
    return terms


def extract_release(release, allow_browser: bool = False) -> dict:
    """Read a release's terms. Saves nothing; the caller decides what the
    result is for (a flag's cache, or a check before flagging at all)."""
    text, source = release_text_for(release, allow_browser=allow_browser)
    raw, model = _call_claude(text, release.title or '', release.company.name, release.release_date)
    return _finish(raw, release, source, model, timezone.now().isoformat())


def extract_for_flag(flag: NewsReleaseFlag, refresh: bool = False,
                     allow_browser: bool = False) -> tuple[dict, bool]:
    """(terms, cached). Runs Claude unless the flag already carries terms.

    `allow_browser` lets release_text fall back to a headless browser; only
    the Celery task and the management command pass it (never a request).
    """
    if flag.extracted_terms and not refresh:
        return flag.extracted_terms, True

    release = flag.news_release
    terms = extract_release(release, allow_browser=allow_browser)
    model = terms['model']

    flag.extracted_terms = terms
    flag.extracted_at = timezone.now()
    flag.extraction_model = model[:60]
    flag.save(update_fields=['extracted_terms', 'extracted_at', 'extraction_model'])
    logger.info('Extracted financing terms for flag %s (%s, stage=%s, confidence=%.2f, source=%s)',
                flag.id, release.company.name, terms['stage'], terms['confidence'], terms.get('source'))
    return terms, False
