"""
Release bodies: fetch the text of a news release and store it on the row.

Until 2026-10-14 the scrapers stored a release's title, date and URL only.
The body was fetched by the 3 AM embedding task, at most 70 companies a
night with a plain HTTP get, so a release published today had no text
until the next night at best, and a JavaScript page or a bot-challenge
page never got any: last night's run touched 70 companies and stored 9
bodies. Releases under a day old had text 22% of the time, and 130 of the
270 companies with a release in the last 30 days had no text on any of
them. "What did X just announce" was the most-asked question and the one
Socrates could not answer.

Now a release gets its body the moment it is stored (the scrape paths
enqueue `fetch_release_body_task`), and the outcome is recorded on the row:

    body_status      '' not tried | stored | short | challenge | not_found |
                     duplicate | unsafe | error | reread | rejected
    body_source      where the stored (or last judged) text came from, one
                     of SOURCES, or 'pasted'
    body_attempts    how many fetches were made
    body_checked_at  when the last one ran

The sources, in order (2026-11-22; before that a plain get, then a browser,
and whatever came back at 400 characters was the body):

    page         a plain request for the stored URL (HTML, or the PDF it is)
    pdf          a PDF the page links that opens with the release's headline
    wp           the site's WordPress API, when the page is broken or thin
    browser      the page rendered in a headless browser
    browser_pdf  a PDF the rendered page links (fetched from inside the
                 browser session when the host refuses a plain request)

A text that reads like a release (`reads_like_release`) ends the walk. One
that does not is kept only when no later source gives a better one. That
day's survey of 994 releases without a body found 308 whose stored text
had been a menu, a ticker bar or a disclaimer: 400 characters of anything
passed, the summariser then said "not a release", the text was wiped and
the row never fetched again.

A summariser verdict (BODY_REJECTED_MARKS) now judges the source it read,
not the release: the row goes to 'reread', the sources after `body_source`
are tried, and only a text that reads like a release is stored. 'rejected'
means every source has been judged.

Retries: RETRYABLE outcomes daily up to MAX_ATTEMPTS, then weekly, then
monthly (`retry_due`); 'not_found' on the weekly and monthly steps only (a
site that moved its releases comes back at a new address, found by
`alternate_urls` and by the headline on the company's listing page).
"""

from __future__ import annotations

import logging
import re
import time
from datetime import timedelta
from typing import Iterator, List, Optional, Tuple

from celery.exceptions import SoftTimeLimitExceeded
from django.utils import timezone

logger = logging.getLogger(__name__)

BODY_STATUS_CHOICES = [
    ('', 'Not tried'),
    ('stored', 'Stored'),
    ('short', 'Too short or empty'),
    ('challenge', 'Bot challenge'),
    ('not_found', 'Not found'),
    ('duplicate', 'Template page'),
    ('unsafe', 'Unsafe URL'),
    ('error', 'Fetch error'),
    ('reread', 'Judged not the release; next source pending'),
    ('rejected', 'Not a release (every source judged)'),
]
BODY_STATUS_LABELS = dict(BODY_STATUS_CHOICES)

SOURCES = ('page', 'pdf', 'wp', 'browser', 'browser_pdf')
BROWSER_SOURCES = ('browser', 'browser_pdf')

# Tried again automatically: an empty shell or a challenge page clears with
# a browser, an error may be transient, a judged source has others after it.
RETRYABLE = ('', 'short', 'challenge', 'error', 'reread')
# Not part of the daily loop: the page is the wrong page or forbidden.
# 'not_found' is asked again on the slow steps (SLOW_RETRY).
FINAL = ('not_found', 'duplicate', 'unsafe', 'rejected')
SLOW_RETRY = ('not_found',)
MAX_ATTEMPTS = 3
# After the daily attempts: one a week up to WEEKLY_UNTIL attempts, one a
# month up to GIVE_UP_AT, then nothing. Until 2026-11-22 the third attempt
# was the last for good, and 2:15 AM looked 30 days back: Q-Gold's, Green
# Bridge's and Stallion's pages, given up in the summer, were read by the
# browser at the first try that day.
WEEKLY_UNTIL = 6
GIVE_UP_AT = 9
WEEKLY_GAP = timedelta(days=7)
MONTHLY_GAP = timedelta(days=30)

_REASON_TO_STATUS = {
    'short': 'short',
    'challenge page': 'challenge',
    'not-found page': 'not_found',
    'same body as a different release': 'duplicate',
}


def body_fetch_auto() -> bool:
    """NEWS_BODY_FETCH_AUTO=0 in the environment stops the scrape paths from
    enqueueing a fetch per new release (the command and admin page still
    work)."""
    import os
    return os.getenv('NEWS_BODY_FETCH_AUTO', '1').strip().lower() not in ('0', 'false', 'no', '')


def _record(release, status: str, note: str = '', count_attempt: bool = True,
            source: Optional[str] = None, counted: bool = False, keep_row: bool = False) -> None:
    """Write the outcome with a queryset update: no save() side effects, no
    race with the scrape that may be re-seeing the row.

    ``count_attempt`` False: the outcome is written but not counted as an
    attempt (a pasted body, repair_binary_bodies).

    ``keep_row``: a read that is not an attempt and leaves no trace unless
    it stores a body (fetch_and_store_body with count_attempt False): the
    quick plain fetch a chat tool makes on the spot (on 2026-10-14 three of
    those inside one answer spent the whole MAX_ATTEMPTS budget on Discovery
    Silver's release and the browser task queued behind them skipped it as
    exhausted), a task that read without its browser slot. Any other outcome
    leaves the row as it was: the weekly and monthly steps count from
    body_checked_at, and a chat read that stamped it put the next real retry
    back a week or a month each time (and wrote its own status over the one
    the schedule reads).

    ``counted``: the caller counted this attempt before the walk
    (`start_attempt`); the outcome is written without counting it again.

    ``source``: where a stored text came from (SOURCES / 'pasted'); None
    leaves the row's body_source as it is."""
    from core.models import NewsRelease
    from django.db.models import F
    if keep_row and status != 'stored':
        if note:
            logger.info('[NEWS BODY] %s %s: %s, not an attempt (%s)', release.company_id, release.id, status,
                        note[:400])
        return
    fields = {'body_status': status, 'body_checked_at': timezone.now()}
    if count_attempt and not counted:
        fields['body_attempts'] = F('body_attempts') + 1
    if source is not None:
        fields['body_source'] = source
        release.body_source = source
    NewsRelease.objects.filter(id=release.id).update(**fields)
    release.body_status = status
    if count_attempt and not counted:
        release.body_attempts = (release.body_attempts or 0) + 1
    if note:
        logger.info('[NEWS BODY] %s %s: %s (%s)', release.company_id, release.id, status, note[:400])


def start_attempt(release) -> None:
    """Count a fetch as an attempt before its walk, and stamp
    body_checked_at; the outcome is written after it with ``counted``.

    A browser read can run past the task's time limits (one rendered page
    with its bot-wall retries is up to ~370 s), and the broad excepts of
    the sources can swallow the soft limit. A walk the hard limit then kills
    wrote no outcome, so the row kept its attempt count and check date and
    the 2:15 sweep spent a browser slot on it every night."""
    from core.models import NewsRelease
    from django.db.models import F
    now = timezone.now()
    NewsRelease.objects.filter(id=release.id).update(body_attempts=F('body_attempts') + 1, body_checked_at=now)
    release.body_attempts = (release.body_attempts or 0) + 1
    release.body_checked_at = now


def record_out_of_time(release, count_attempt: bool = True, counted: bool = False) -> None:
    """The task's soft time limit ended the walk before an outcome. A read
    that was not an attempt (no browser slot) leaves no trace, as in
    fetch_and_store_body."""
    _record(release, 'error', 'out of time: the task soft time limit ended the walk', count_attempt,
            counted=counted, keep_row=not count_attempt)


def retry_due(status: str, attempts: int, checked_at, now=None) -> bool:
    """Whether a row without a body may be fetched now. See the constants."""
    attempts = attempts or 0
    if status in SLOW_RETRY:
        attempts = max(attempts, MAX_ATTEMPTS)
    elif status not in RETRYABLE:
        return False
    if attempts < MAX_ATTEMPTS:
        return True
    if attempts >= GIVE_UP_AT or checked_at is None:
        return False
    gap = WEEKLY_GAP if attempts < WEEKLY_UNTIL else MONTHLY_GAP
    return checked_at <= (now or timezone.now()) - gap


# ---------------------------------------------------------------------------
# is this text the release?
# ---------------------------------------------------------------------------

# What a Canadian issuer's release carries and a menu, a ticker bar, a
# cookie banner or a site disclaimer does not. Measured 2026-11-22 on 4,000
# summarised bodies and the 468 texts the summariser had refused: three of
# these in 600 characters or more held for 95.6% of the first and 5.6% of
# the second, and most of that 5.6% were site disclaimers ("forward-looking",
# "announce", "qualified person", none of the three that name the issuer).
_SIGNALS = {
    'company': re.compile(r'[\("“]\s*(?:or\s+)?(?:the\s+)?["“]?\s*(?:Company|Corporation|Issuer)\s*["”]', re.I),
    'ticker': re.compile(
        r'\(\s*(?:TSX|TSXV|TSX-V|TSX\.V|TSX VENTURE|CSE|NEO|NYSE|NASDAQ|OTC\w*|ASX|AIM|LSE|FSE|FRA|FRANKFURT|WKN)\b'
        r'[^)]{0,60}\)', re.I),
    # A bar after the date too: Frontier Lithium's "Press Release | Sudbury |
    # November 26, 2026 | TSX.V:FL" (2026-12-11; its 15 texts were the only
    # ones of 25,585 on file it turned into releases).
    'dateline': re.compile(
        r'(?:January|February|March|April|May|June|July|August|September|October|November|December)'
        r'\s+\d{1,2},\s+20\d\d\s*(?:[-–—:|]|/)', re.I),
    'announce': re.compile(
        r'\b(?:is|are) pleased to\b|\bannounce[sd]?\b|\btoday (?:reported|announced)\b|\breports? (?:that|results)\b', re.I),
    'fls': re.compile(r'forward[- ]looking (?:statements?|information)|cautionary (?:note|statement)', re.I),
    'qp': re.compile(r'qualified person|NI 43-101|National Instrument', re.I),
    'regulator': re.compile(
        r'neither the tsx|regulation services provider|accepts responsibility for the adequacy|'
        r'not for (?:distribution|dissemination)', re.I),
    'contact': re.compile(r'for (?:further|more|additional) information|on behalf of the board|investor relations', re.I),
}
_ISSUER_SIGNALS = ('company', 'ticker', 'dateline')
RELEASE_MIN_CHARS = 600
RELEASE_MIN_SIGNALS = 3


def release_signals(text: str) -> set:
    return {name for name, rx in _SIGNALS.items() if rx.search(text or '')}


def reads_like_release(text: str) -> bool:
    """The text is long enough, carries RELEASE_MIN_SIGNALS of a release's
    marks, and one of them names the issuer (its "(the “Company”)", its
    exchange symbol in brackets, or a dateline). A release in French, or a
    three-line notice, fails this and is still stored when nothing better
    is found: the test ranks sources, it does not refuse a body."""
    stripped = (text or '').strip()
    if len(stripped) < RELEASE_MIN_CHARS:
        return False
    found = release_signals(stripped)
    return len(found) >= RELEASE_MIN_SIGNALS and any(s in found for s in _ISSUER_SIGNALS)


def _norm(text: str) -> str:
    from urllib.parse import unquote
    return re.sub(r'[^a-z0-9]+', ' ', unquote(text or '').lower()).strip()


# ---------------------------------------------------------------------------
# sources
# ---------------------------------------------------------------------------

def _through(fn, url: str, proxy_url: str):
    """fn(url), with the company's egress proxy when it has one."""
    return fn(url, proxy_url=proxy_url) if proxy_url else fn(url)


def fetch_release_body(url: str, allow_browser: bool, proxy_url: str = '') -> Tuple[Optional[str], str]:
    """(text, note). A plain get first; when that is unusable and a browser is
    allowed, the browser. The note says what happened for the log.
    `proxy_url`: the company's egress proxy (egress_proxy.proxy_url_for);
    Solitario's and Tartisan's hosts refuse the droplet itself.

    The one-URL reader repair_binary_bodies uses. A release's own fetch is
    fetch_and_store_body, which walks every source."""
    from core.financing_extraction import (
        ExtractionError, fetch_release_text, fetch_release_text_browser, unusable,
    )
    text, note = None, ''
    try:
        text = _through(fetch_release_text, url, proxy_url)
    except ExtractionError as exc:
        note = str(exc)
        if 'Refusing' in note:
            return None, 'unsafe: ' + note
    except Exception as exc:  # DNS, TLS, timeouts
        note = f'{type(exc).__name__}: {exc}'
    if allow_browser and unusable(text):
        try:
            browser_text = _through(fetch_release_text_browser, url, proxy_url)
            if not unusable(browser_text):
                return browser_text, 'browser'
            note = (note + '; browser: unusable').strip('; ')
        except ExtractionError as exc:
            note = (note + f'; browser: {exc}').strip('; ')
        except Exception as exc:
            note = (note + f'; browser: {type(exc).__name__}: {exc}').strip('; ')
    return text, note or 'plain'


def _plain(url: str, proxy_url: str = '') -> dict:
    """One plain request: {'text', 'html', 'final_url', 'kind', 'status',
    'error'}. `html` is the page's bytes when it is HTML (for its links),
    `kind` 'html' / 'pdf' / 'binary' / '' when nothing came back, `status`
    the HTTP status when the server gave one."""
    import requests
    from core.financing_extraction import (
        PDF_MAX_BYTES, ExtractionError, fetch_page, html_to_text, is_binary_payload, is_pdf_payload,
    )
    out = {'text': None, 'html': None, 'final_url': url, 'kind': '', 'status': None, 'error': ''}
    try:
        final_url, content_type, body = fetch_page(url, pdf_max_bytes=PDF_MAX_BYTES, proxy_url=proxy_url)
    except ExtractionError as exc:
        out['error'] = str(exc)
        return out
    except requests.HTTPError as exc:
        out['status'] = getattr(getattr(exc, 'response', None), 'status_code', None)
        out['error'] = f'HTTPError: {exc}'
        return out
    except SoftTimeLimitExceeded:
        raise   # the task's, not the request's (see start_attempt)
    except Exception as exc:  # DNS, TLS, timeouts
        out['error'] = f'{type(exc).__name__}: {exc}'
        return out
    out['final_url'], out['status'] = final_url, 200
    if is_pdf_payload(content_type, body):
        from mcp_servers.news_content_processor import NewsContentProcessor
        out['kind'], out['text'] = 'pdf', NewsContentProcessor._extract_pdf_text(body, final_url) or ''
    elif is_binary_payload(content_type, body):
        out['kind'], out['text'] = 'binary', ''
    else:
        out['kind'], out['html'], out['text'] = 'html', body, html_to_text(body)
        # A Next.js page may keep the release in its data, not its markup:
        # Nicola's release pages give 2,169 characters of menu and ticker as
        # text and the whole release as an HTML block in the flight payload
        # (2026-11-24; 27 of its releases had no body). That block is the
        # page's text when it reads like a release and the markup does not.
        try:
            from mcp_servers.next_flight import article_html
            article = article_html(body)
            article_text = html_to_text(article) if article else ''
        except Exception:  # noqa: BLE001  (a malformed payload is no reason to lose the page)
            article_text = ''
        if article_text and reads_like_release(article_text) and not reads_like_release(out['text'] or ''):
            out['text'] = article_text
        # A QuoteMedia story page sends the site's menus and an empty widget
        # (Hercules, First Canadian Graphite, 2026-11-29): the release is
        # QuoteMedia's getStory.json (mcp_servers/quotemedia_news.py), taken
        # when it reads like a release and the markup does not.
        if not reads_like_release(out['text'] or ''):
            try:
                story_text = _quotemedia_story_text(body, final_url, proxy_url)
            except SoftTimeLimitExceeded:
                raise
            except Exception:  # noqa: BLE001  (the page's own text stands)
                story_text = ''
            if story_text and reads_like_release(story_text):
                out['text'] = story_text
    return out


_QMOD_TOKENS: dict = {}
QMOD_TOKEN_TTL_S = 600


def _quotemedia_story_text(html, page_url: str, proxy_url: str = '') -> str:
    """The release text of a QuoteMedia story page: a token for the story
    tool (kept ten minutes per webmaster id), then getStory.json. '' for a page
    that is not one."""
    import time
    from urllib.parse import urlparse

    import requests

    from core.financing_extraction import html_to_text
    from core.security_utils import check_url_safety
    from mcp_servers import quotemedia_news

    spec = quotemedia_news.story_spec(html, page_url)
    if not spec:
        return ''
    parsed = urlparse(page_url)
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
                             'Chrome/131.0.0.0 Safari/537.36',
               'Origin': f'{parsed.scheme}://{parsed.netloc}', 'Referer': page_url, 'Accept': 'application/json'}
    proxies = {'http': proxy_url, 'https': proxy_url} if proxy_url else None
    cached = _QMOD_TOKENS.get(spec['wmid'])
    token = cached[0] if cached and time.time() - cached[1] < QMOD_TOKEN_TTL_S else ''
    if not token:
        address = quotemedia_news.story_auth_url(spec)
        if not check_url_safety(address):
            return ''
        response = requests.post(address, data=b'', headers=headers, proxies=proxies, timeout=20)
        response.raise_for_status()
        token = quotemedia_news.token(response.json())
        if not token:
            return ''
        _QMOD_TOKENS[spec['wmid']] = (token, time.time())
    address = quotemedia_news.story_url(spec, token)
    if not check_url_safety(address):
        return ''
    response = requests.get(address, headers=headers, proxies=proxies, timeout=20)
    if response.status_code in (401, 403):
        _QMOD_TOKENS.pop(spec['wmid'], None)
        return ''
    response.raise_for_status()
    story = quotemedia_news.story_html(response.json())
    return html_to_text(story) if story else ''


def _is_pdf_url(url: str) -> bool:
    from urllib.parse import urlparse
    return urlparse(url or '').path.lower().endswith('.pdf')


# A release page that is only a headline and a "Download" link to the PDF:
# Red Canyon's Wix pages hold 760 characters of menu, title and date, and
# the release is the PDF beside them. Every fetch ended 'short' and Socrates
# could not say what the drill results were (2026-11-22).
MAX_LINKED_PDFS = 3
LINKED_PDF_TITLE_MATCH = 0.7
_LINKED_PDF_HEAD_CHARS = 6000
_ANCHOR_MIN_CHARS = 15
_ANCHOR_PREFIX_SHARE = 0.8
_HEADLINE_PROBE_CHARS = 90


def _same_site(host_a: str, host_b: str) -> bool:
    strip = lambda h: h.lower()[4:] if h.lower().startswith('www.') else h.lower()  # noqa: E731
    return bool(host_a) and strip(host_a) == strip(host_b)


def _anchor_is_headline(anchor: str, title: str) -> bool:
    """The link's own words are the release's headline (or the start of
    it): how a listing page names the PDF of each release."""
    a, t = _norm(anchor), _norm(title)
    if len(a) < _ANCHOR_MIN_CHARS or len(t) < _ANCHOR_MIN_CHARS:
        return False
    if a == t or (len(t) >= 25 and t in a):
        # The headline whole; a card that is one link holds it with the
        # date and the excerpt around it (goldgroupmining.com/news).
        return True
    # One may be the other cut short ("... Read more", a listing's 80
    # characters), but only just: two of Westhaven's releases share their
    # first 51 characters, and the shorter headline is not the longer one.
    short, long_ = sorted((a, t), key=len)
    return long_.startswith(short) and len(short) >= _ANCHOR_PREFIX_SHARE * len(long_)


# A headline a listing cut off: "NiCAN Announces Closing of Non-Brokered
# Private Placement for Gross Proceeds of $4..." (194 rows on 2026-12-03, Nord
# Precious Metals 75, Kuya 26, NiCan 25, Gunnison 18, Heliostar 15 ...).
_CUT_OFF = re.compile(r'\s*(?:\.\.\.|…)\s*$')
_HEADLINE_WORD = re.compile(r'[A-Za-z0-9$%]+')
# What opens a release under its headline: the dateline's date, the
# company's listing, the page's own labels. A headline line followed by
# anything else may go on over the next line ("... 45.5 Meters at 1.55% NiEq"
# then "at the Wine Project, Manitoba"), and is not taken.
_RELEASE_OPENING = re.compile(
    r'(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}'
    r'|\b\d{4}-\d{2}-\d{2}\b|\(\s*(?:TSX|CSE|ASX|NYSE|NASDAQ|OTC|NEO)|\bTSX-?V\b|\bpleased to\b'
    r'|^\s*(?:Published|View PDF|News Release|For Immediate Release)'
    r'|\bNOT\s+(?:INTENDED\s+)?FOR\s+(?:DISTRIBUTION|DISSEMINATION|RELEASE)|\bINTENDED\s+FOR\s+DISTRIBUTION'
    r'|^\s*[•●▪]|^\s*NR[\s-]?\d', re.I)


def is_cut_off(title: str) -> bool:
    return bool(title and _CUT_OFF.search(title))


def is_cut_off_form(title: str, of: str) -> bool:
    """`title` is `of` cut off by a listing: it ends with an ellipsis and
    `of` goes on from its words (the last of which may itself be cut)."""
    if not is_cut_off(title) or not of:
        return False
    stem, whole = _norm(_CUT_OFF.sub('', title)), _norm(of)
    return len(stem) >= _ANCHOR_MIN_CHARS and len(whole) > len(stem) and whole.startswith(stem)


def whole_headline(title: str, text: str) -> Optional[str]:
    """The whole headline a listing cut off, from the release's own text:
    the text's line that opens with the cut-off words and goes on past them,
    when what follows that line is the release's opening (a blank line, the
    dateline, the company's listing). None otherwise, and for a line in
    capitals under a headline that is not (Tartisan's PDF: the case is the
    listing's to keep)."""
    if not is_cut_off(title) or not text:
        return None
    # Kuya's listing runs a cut headline into its cut subtitle: "Kuya Silver
    # Reports Q2, 2026 Financial Results - Advances Bethania Mine Development
    # and Drilling Pro...Kuya Silver to hold a conference call webinar on...".
    # The headline is the part before the first ellipsis; the subtitle's words
    # opening the next line confirm the headline ended there.
    parts = [p.strip() for p in re.split(r'\s*(?:\.\.\.|…)\s*', title)]
    stem, subtitle = parts[0], (parts[1] if len(parts) > 2 else '')
    glued = _glued_to_next_line(stem, text)
    if glued:
        return glued
    words = _HEADLINE_WORD.findall(stem)
    if len(words) < 4:
        return None
    # The stem's words in order, anything between them; its last word may be
    # cut ('$4...', 'Manito...'), so it only has to start a word of the text.
    pattern = r'\W*'.join(re.escape(w) for w in words[:-1]) + r'\W*' + re.escape(words[-1])
    found = re.search(pattern, text[:6000], re.I)
    if not found:
        return None
    end = text.find('\n', found.end())
    if end == -1:
        return None
    line = ' '.join(text[found.start():end].split())
    if len(line) > 300 or len(_norm(line)) <= len(_norm(stem)) or is_cut_off(line):
        return None
    if line.isupper() and not stem.isupper():
        return None
    following = text[end + 1:end + 600]
    next_line = following.split('\n', 1)[0]
    subtitle_follows = bool(subtitle) and len(_norm(subtitle)) >= _ANCHOR_MIN_CHARS \
        and _norm(next_line).startswith(_norm(subtitle))
    if next_line.strip() and not _RELEASE_OPENING.search(next_line) and not subtitle_follows:
        return None
    if '- ' not in stem:
        # A PDF's line break inside a hyphenated word: "apatite- monazite".
        line = re.sub(r'(?<=\w)- (?=\w)', '-', line)
    lead = title[:len(title) - len(title.lstrip('"“\'‘(['))]
    if lead and not line.startswith(lead):
        line = lead + line
    return line[:500]


def _glued_to_next_line(stem: str, text: str) -> Optional[str]:
    """A whole headline run straight into its subtitle and then cut: Kuya's
    'Kuya Announces Closing of Brokered Private Placement for $25
    MillionCapital to be Specifically Allocated to...', whose text has the
    headline on one line and 'Capital to be Specifically Allocated to
    Enhancing ...' on the next. The headline is the line the stem opens with
    when the rest of the stem opens the following line."""
    lines = [' '.join(line.split()) for line in text[:6000].split('\n')]
    lines = [line for line in lines if line]
    for line, following in zip(lines, lines[1:]):
        if len(line) < 25 or not stem.startswith(line):
            continue
        rest = stem[len(line):].strip()
        if len(rest) >= 10 and following.startswith(rest):
            return line[:500]
    return None


def complete_cut_off_headline(release, text: str) -> bool:
    """Give a row whose headline a listing cut off the whole headline its
    text states (whole_headline), before the text is chunked, so the chunks
    carry it. Never raises."""
    try:
        whole = whole_headline(release.title, text)
        if not whole:
            return False
        from core.models import NewsRelease
        NewsRelease.objects.filter(id=release.id).update(title=whole)
        logger.info('[NEWS BODY] release %s: cut-off headline completed from its text: %r', release.id, whole[:120])
        release.title = whole
        return True
    except Exception as exc:  # noqa: BLE001 -- a headline is never worth failing a fetch over
        logger.warning('[NEWS BODY] headline completion failed for release %s: %s', getattr(release, 'id', None), exc)
        return False


def carries_headline(title: str, text: str) -> bool:
    """The text states the headline itself near its top: the test for a
    page found at another address. Looser tests took a different release
    with a like headline for this one (Westhaven, 2026-11-22). A title made
    from a URL slug ("100%25 Owned") fails it, and the row stays as it was."""
    t = _norm(title)[:_HEADLINE_PROBE_CHARS].strip()
    return len(t) >= _ANCHOR_MIN_CHARS and t in _norm((text or '')[:_LINKED_PDF_HEAD_CHARS * 2])


def linked_pdf_urls(html, page_url: str, title: str = '', named_only: bool = False) -> List[str]:
    """The PDFs a page links, links in its navigation, header and footer
    left out. A link whose words are the headline comes first (GR Silver's
    release URLs land on the listing, which names each PDF by its
    headline), then the page's own host in page order, then other hosts:
    Arras, Headwater and Pelangio keep the file on a CDN. Whatever host,
    the caller reads a PDF only as far as its opening and keeps it only
    when that is this release (`pdf_is_the_release`). `named_only`: the
    PDFs linked under the headline alone."""
    from urllib.parse import urljoin, urlparse
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, 'html.parser')
    for tag in soup(['nav', 'header', 'footer']):
        tag.decompose()
    host = urlparse(page_url).netloc
    named, own, other = [], [], []
    # A PDF the page shows in a viewer is the page's subject.
    for tag, attr in (('embed', 'src'), ('object', 'data'), ('iframe', 'src')):
        for el in soup.find_all(tag):
            url = urljoin(page_url, (el.get(attr) or '').strip())
            p = urlparse(url)
            if p.scheme in ('http', 'https') and p.path.lower().endswith('.pdf'):
                named.append(url)
    for a in soup.find_all('a', href=True):
        url = urljoin(page_url, a['href'].strip())
        p = urlparse(url)
        if p.scheme not in ('http', 'https') or not p.path.lower().endswith('.pdf'):
            continue
        anchor = a.get_text(' ')
        if title and _anchor_is_headline(anchor, title):
            named.append(url)
        elif _DECK_LINK.search(f"{anchor} {a.get('title') or ''} {a.get('aria-label') or ''}") \
                and not _PRESENTATION_TITLE.search(title or ''):
            # The link says what it is: Cerro de Pasco's release pages hold
            # no release, only 'View Presentation' and 'View Factsheet', and
            # the fact sheet's words (the company, its project, its metals)
            # passed pdf_is_the_release for every one of them (2026-12-03).
            continue
        elif _same_site(p.netloc, host):
            own.append(url)
        else:
            other.append(url)
    out: List[str] = []
    for url in named + ([] if named_only else own + other):
        if url not in out:
            out.append(url)
    return out


# A PDF that says in its opening that it is a presentation or a fact sheet,
# under a headline that does not name one and that the PDF does not state.
_PRESENTATION_OPENING_CHARS = 1500
_PRESENTATION_HEADLINE_PROBE = 25
_PRESENTATION_OPENING = re.compile(
    r'\b(?:corporate|investor|company)\s+presentation\b|\bthis\s+presentation\b|\bfact\s*sheet\b|'
    r'\bcompany\s+overview\s+capital\s+structure\b', re.I)
_PRESENTATION_TITLE = re.compile(r'presentation|fact\s*sheet|briefing|\bdeck\b|webinar|webcast|overview', re.I)
# A PDF link whose own words name a deck or a fact sheet (linked_pdf_urls).
_DECK_LINK = re.compile(r'\bpresentation\b|fact\s*sheet|\bdeck\b|investor kit|media kit', re.I)


def pdf_is_the_release(title: str, pdf_text: str) -> bool:
    """The PDF opens with the release's headline: at least
    LINKED_PDF_TITLE_MATCH of the title's words (4+ characters) are among the
    first words of the PDF. A title with fewer than four such words proves
    nothing either way and is refused, and so is a PDF that calls itself a
    presentation or a fact sheet under a headline that names neither and
    that its opening does not state."""
    from urllib.parse import unquote
    words = {w for w in re.findall(r'[a-z0-9]+', unquote(title or '').lower()) if len(w) >= 4}
    if len(words) < 4:
        return False
    head = set(re.findall(r'[a-z0-9]+', (pdf_text or '')[:_LINKED_PDF_HEAD_CHARS].lower()))
    if len(words & head) / len(words) < LINKED_PDF_TITLE_MATCH:
        return False
    # The words of a headline are also scattered over the first pages of the
    # company's presentation, which most release pages link beside the
    # release: "Latin Metals Reports AGM Results" (three years' rows), Cassiar
    # Gold's "Provides Corporate Update" and nine more held a deck or a fact
    # sheet as their text (2026-12-03, of 515 texts taken from a linked PDF).
    # A release that mentions its presentation states its own headline too
    # (NMG's "PRESS RELEASE For immediate release NMG Provides Commercial
    # Update ..."); a deck does not.
    opening = ' '.join((pdf_text or '')[:_PRESENTATION_OPENING_CHARS].split())
    if _PRESENTATION_OPENING.search(opening) and not _PRESENTATION_TITLE.search(title or ''):
        probe = _norm(title)[:_PRESENTATION_HEADLINE_PROBE].strip()
        return len(probe) >= _ANCHOR_MIN_CHARS and probe in _norm((pdf_text or '')[:_LINKED_PDF_HEAD_CHARS])
    return True


def _pdf_text(url: str, proxy_url: str, allow_browser: bool) -> Tuple[str, str]:
    """(text, how) of a PDF: a plain request, and when the host answers
    that with something else (SiteGround's captcha page, a 403) and a
    browser is allowed, a request from inside a browser session."""
    from core.financing_extraction import ExtractionError, fetch_bytes_browser, is_pdf_payload
    plain = _plain(url, proxy_url)
    if plain['kind'] == 'pdf':
        return plain['text'] or '', 'plain'
    if 'Refusing' in plain['error'] or not allow_browser:
        return '', plain['error'][:80] or f"not a pdf ({plain['kind'] or 'nothing'})"
    try:
        final_url, content_type, body = fetch_bytes_browser(url, proxy_url)
    except ExtractionError as exc:
        return '', str(exc)[:80]
    if not is_pdf_payload(content_type, body):
        return '', 'browser session got no pdf'
    from mcp_servers.news_content_processor import NewsContentProcessor
    return NewsContentProcessor._extract_pdf_text(body, final_url) or '', 'browser session'


# WordPress keeps a release's text, or the PDF attached to it, behind its
# REST API even when the theme's page is broken: every release page of
# globexmining.com answered 500 "There has been a critical error on this
# website" on 2026-11-22 (53 releases), and /wp-json/wp/v2/press-release
# ?slug=... plus /media?parent=<id> gave the PDF.
WP_MAX_TYPES = 3


def _wp_json(url: str, proxy_url: str):
    import json
    from core.financing_extraction import fetch_page
    _final, _ctype, body = fetch_page(url, proxy_url=proxy_url)
    return json.loads(body.decode('utf-8', 'replace'))


def _wordpress(url: str, title: str, proxy_url: str, allow_browser: bool) -> Tuple[Optional[str], str]:
    """(text, note) of the release at `url` from its site's WordPress API,
    or (None, why not)."""
    from urllib.parse import quote, urlparse
    from core.financing_extraction import html_to_text
    p = urlparse(url)
    segments = [s for s in p.path.split('/') if s]
    if not segments:
        return None, ''
    slug = segments[-1]
    api = f'{p.scheme}://{p.netloc}/wp-json/wp/v2'
    bases = []
    try:
        types = _wp_json(f'{api}/types', proxy_url)
        for name, spec in (types.items() if isinstance(types, dict) else []):
            base = (spec or {}).get('rest_base') or name
            if name in segments[:-1] or base in segments[:-1]:
                bases.append(base)
    except SoftTimeLimitExceeded:
        raise
    except Exception as exc:  # noqa: BLE001 - not WordPress, or the API is closed
        return None, f'wp: no api ({type(exc).__name__})'
    if 'posts' not in bases:
        bases.append('posts')
    tried = []
    for base in bases[:WP_MAX_TYPES]:
        try:
            items = _wp_json(f'{api}/{base}?slug={quote(slug)}&_fields=id,title,content', proxy_url)
        except SoftTimeLimitExceeded:
            raise
        except Exception as exc:  # noqa: BLE001
            tried.append(f'{base}: {type(exc).__name__}')
            continue
        if not isinstance(items, list) or not items:
            tried.append(f'{base}: no such slug')
            continue
        item = items[0]
        rendered = ((item.get('content') or {}).get('rendered') or '').strip()
        text = html_to_text(rendered) if rendered else ''
        if reads_like_release(text):
            headline = html_to_text((item.get('title') or {}).get('rendered') or '') or title
            return f'{headline}\n\n{text}', f'wordpress api: {base}'
        try:
            media = _wp_json(f"{api}/media?parent={int(item['id'])}&_fields=source_url,mime_type", proxy_url)
        except SoftTimeLimitExceeded:
            raise
        except Exception as exc:  # noqa: BLE001
            tried.append(f'{base}: media {type(exc).__name__}')
            continue
        pdfs = [m.get('source_url') for m in (media if isinstance(media, list) else [])
                if isinstance(m, dict) and 'pdf' in (m.get('mime_type') or '') and m.get('source_url')]
        for pdf_url in pdfs[:MAX_LINKED_PDFS]:
            pdf_text, how = _pdf_text(pdf_url, proxy_url, allow_browser)
            if pdf_is_the_release(title, pdf_text):
                return pdf_text, f'wordpress api: pdf attached to the post: {pdf_url}'
            tried.append(f'{pdf_url}: {"not this headline" if pdf_text else how}')
        if not pdfs:
            tried.append(f'{base}: no text, no pdf')
    return None, 'wp: ' + '; '.join(tried)


def _looks_wordpress(html) -> bool:
    if not html:
        return False
    head = html[:400_000]
    return (b'wp-json' in head or b'wp-content' in head) if isinstance(head, bytes) else \
        ('wp-json' in head or 'wp-content' in head)


class _Walk:
    """One walk over a URL's sources. `candidates()` yields (source, text,
    note) in SOURCES order and stops when the caller does; what failed on
    the way is in `notes`, and `unsafe` is set when the URL was refused."""

    def __init__(self, release, url: str, proxy_url: str, allow_browser: bool, sources, deadline: float):
        self.release, self.url, self.proxy_url = release, url, proxy_url
        self.allow_browser = allow_browser
        self.sources = tuple(sources)
        self.deadline = deadline
        self.notes: List[str] = []
        self.unsafe = ''
        self.browser_left_out = False   # a browser source was due and not allowed
        self.landed = ''                # where the last source that loaded ended up
        self.links: List[str] = []      # pages this one links under the headline
        self.read_something = False     # a source gave a text that passed the body checks
        self.verified = False           # the chosen text's source vouches for it (set by _walk)
        self._pdfs_tried: set = set()

    def _wants(self, source: str) -> bool:
        if time.monotonic() > self.deadline:
            self.notes.append(f'{source}: out of time')
            return False
        return source in self.sources

    def _pdfs(self, html, page_url: str, source: str, browser_ok: bool) -> Iterator[tuple]:
        title = self.release.title
        # An address that now ends on the site's home page: the PDFs that
        # page links are the company's (its deck, its fact sheet), not this
        # release's, unless one is linked under the headline. Cassiar's
        # 'Intersects Significant Gold Mineralization at Taurus Deposit'
        # redirects there, and the fact sheet's words, which name the
        # company, the deposit and gold, passed pdf_is_the_release
        # (2026-12-03).
        named_only = landed_on_root(self.url, page_url)
        fresh = [u for u in linked_pdf_urls(html, page_url, title, named_only=named_only)
                 if u not in self._pdfs_tried]
        if named_only and not fresh:
            self.notes.append(f'{source}: landed on the home page {page_url}: no PDF linked under the headline')
        for pdf_url in fresh[:MAX_LINKED_PDFS]:
            if time.monotonic() > self.deadline:
                return
            text, how = _pdf_text(pdf_url, self.proxy_url, browser_ok)
            if text or browser_ok:
                # One a plain request could not get is asked again from
                # inside the browser session (browser_pdf). Until 2026-11-23
                # every linked PDF was marked tried before its plain read,
                # so a walled one the page itself linked never was.
                self._pdfs_tried.add(pdf_url)
            if not text:
                self.notes.append(f'{source}: {pdf_url}: {how}')
            elif not pdf_is_the_release(title, text):
                self.notes.append(f'{source}: {pdf_url}: not this headline')
            else:
                yield source, text, f'pdf linked from the page ({how}): {pdf_url}', True

    def candidates(self) -> Iterator[tuple]:
        """(source, text, note, verified). `verified`: the text is a PDF
        that opens with the release's headline, or the site's own record of
        the post; it needs no further proof of being the release."""
        from core.financing_extraction import ExtractionError, fetch_release_page_browser, html_to_text
        plain = _plain(self.url, self.proxy_url)
        if 'Refusing' in plain['error']:
            self.unsafe = plain['error']
            return
        if plain['error']:
            self.notes.append(plain['error'])
        else:
            self.landed = plain['final_url']
            if plain['html'] is not None:
                self.links = headline_links(plain['html'], plain['final_url'], self.release.title, self.url,
                                            limit=MAX_HEADLINE_LINKS)
            if 'page' in self.sources:
                yield 'page', plain['text'] or '', 'plain', False

        if plain['html'] is not None and self._wants('pdf'):
            yield from self._pdfs(plain['html'], plain['final_url'], 'pdf', browser_ok=False)

        server_error = (plain['status'] or 0) >= 500
        if (server_error or _looks_wordpress(plain['html'])) and self._wants('wp'):
            text, note = _wordpress(self.url, self.release.title, self.proxy_url, self.allow_browser)
            if text:
                yield 'wp', text, note, True
            elif note:
                self.notes.append(note)

        if not any(s in self.sources for s in BROWSER_SOURCES):
            return
        if not self.allow_browser:
            # Nothing for a browser to add to a PDF that was read.
            self.browser_left_out = not (plain['kind'] == 'pdf' and plain['text'])
            return
        if time.monotonic() > self.deadline:
            self.notes.append('browser: out of time')
            return
        if _is_pdf_url(self.url):
            # The release is a PDF the host would not give a plain request.
            if plain['kind'] != 'pdf' and 'browser' in self.sources:
                text, how = _pdf_text(self.url, self.proxy_url, True)
                if text:
                    yield 'browser', text, f'pdf ({how})', False
                else:
                    self.notes.append(f'browser: {how}')
            return
        try:
            final_url, html = fetch_release_page_browser(self.url, self.proxy_url) if self.proxy_url \
                else fetch_release_page_browser(self.url)
        except ExtractionError as exc:
            self.notes.append(f'browser: {exc}')
            return
        except SoftTimeLimitExceeded:
            raise
        except Exception as exc:  # noqa: BLE001
            self.notes.append(f'browser: {type(exc).__name__}: {exc}')
            return
        self.landed = final_url
        self.links = self.links or headline_links(html, final_url, self.release.title, self.url,
                                                  limit=MAX_HEADLINE_LINKS)
        if 'browser' in self.sources:
            yield 'browser', html_to_text(html), 'browser', False
        if self._wants('browser_pdf'):
            yield from self._pdfs(html, final_url, 'browser_pdf', browser_ok=True)


# Wall-clock budget of one release's walk (the Celery task allows more).
WALK_BUDGET_S = 240
# A chat tool's on-the-spot read: the page and its PDF, nothing slower.
QUICK_BUDGET_S = 8
# One other address of a moved release (its page and its PDF).
MOVED_WALK_BUDGET_S = 40
QUICK_SOURCES = ('page', 'pdf')


# A release page that is the site's template with nothing in it: the
# headline, its date and the company's "About" paragraph. Adyton's rebuilt
# site keeps such a page for each release before April 2025, about 900
# characters, and 23 of them were stored as the releases' text on
# 2026-11-26. What stands between the headline and the About paragraph,
# dates and numbers left out, is the release; under this, there is none.
# Adyton's stub leaves "stay informed" (13 characters), one with its
# subscribe form left in about 75; a one-sentence option grant about 115.
STUB_MIN_OWN_CHARS = 80
_DATE_WORDS = frozenset((
    'january february march april may june july august september october november december '
    'jan feb mar apr jun jul aug sep sept oct nov dec st nd rd th').split())


def template_stub(title: str, company_name: str, text: str) -> bool:
    """The text states the headline, and after it, before an "About <the
    company>" paragraph, holds under STUB_MIN_OWN_CHARS characters that are
    not a date. An "About" before the headline (a menu link) is not the
    paragraph; a text without the headline or without the paragraph is
    never a stub by this test."""
    headline = _norm(title)[:_HEADLINE_PROBE_CHARS].strip()
    words = [w for w in _norm(company_name).split() if w != 'the']
    if len(headline) < _ANCHOR_MIN_CHARS or not words:
        return False
    body = _norm(text)
    at = body.find(headline)
    if at < 0:
        return False
    after = body[at + len(headline):]
    about = re.search(rf'\babout (?:the company|{re.escape(words[0])})\b', after)
    if not about:
        return False
    own = [w for w in after[:about.start()].split() if w not in _DATE_WORDS and not w.isdigit()]
    return len(' '.join(own)) < STUB_MIN_OWN_CHARS


# Lines of a release page that are the page's, not the release's.
# Their own phrases only: a release says "per share", "the consent of the
# Exchange" and "download" in sentences of its own (Legacy Gold's short
# R16146 was refused by a pattern that took 'share' alone).
_FURNITURE_LINE = re.compile(
    r'subscribe|newsletter|consent to receive|privacy policy|cookie|terms of use|all rights reserved|copyright|©'
    r'|sign up|e-?mail address|\bshare:|share this|download (?:the )?(?:pdf|presentation|fact ?sheet)'
    r'|view (?:presentation|fact ?sheet|pdf)|back to news|read more|i agree|i decline|preferences'
    # A consent banner printed after the release, not over it (GDPR Cookie
    # Compliance's settings panel; Complianz's purposes) and a sign-up box
    # (2026-12-04: Pelangio's four, Aston Bay's two, Rokmaster, Peruvian).
    r'|google analytics|technical storage or access|keep you posted', re.I)
# A line naming the release before or after this one ("Previous Post" then
# its headline): Headwater's empty pages end that way, and the neighbours'
# headlines read as sentences.
_NEIGHBOUR_LINK = re.compile(r'^[\s«‹<←]*(?:previous|next|older|newer)(?: (?:post|article|release|news|story))?[\s»›>→]*$',
                             re.I)
STUB_SENTENCE_WORDS = 10
STUB_LONG_LINE_WORDS = 60


def no_release_sentence(title: str, text: str) -> bool:
    """After its cookie banner the text holds no sentence of a release: every
    line of STUB_SENTENCE_WORDS words or more is page furniture (the
    newsletter's consent text, a privacy line) or the headline itself.
    Cerro de Pasco's release pages, rendered, are a banner, the headline,
    its date, 'View Presentation' and the newsletter box, and 25 were stored
    as texts that way (one summarised); Sunday Lake's, Heliostar's and
    Rua Gold's empty pages the same (2026-12-03). A line of
    STUB_LONG_LINE_WORDS words or more always counts as text, so a release
    stored on one line is never refused for naming cookies. The line after a
    "Previous Post" / "Next Post" line is another release's headline."""
    from core.financing_extraction import after_consent_banner
    body = after_consent_banner(text or '')
    if '\n' not in body.strip():
        return False
    headline = _norm(title)
    neighbour = False
    for line in body.split('\n'):
        if not line.strip():
            continue
        if _NEIGHBOUR_LINK.match(line):
            neighbour = True
            continue
        after_link, neighbour = neighbour, False
        words = line.split()
        if len(words) < STUB_SENTENCE_WORDS:
            continue
        if len(words) < STUB_LONG_LINE_WORDS and (after_link or _FURNITURE_LINE.search(line)):
            continue
        own = _norm(line)
        if headline and (own in headline or (headline in own and len(own) < len(headline) + 30)):
            continue
        return False
    return True


COPY_COMPARE_CHARS = 1500
COPY_MIN_CHARS = 600
# A headline another row must have for its presence in a text to mean
# anything ("Corporate Update" is in many), where in the text it must
# stand (a release opens with its headline; a half-year report mentions
# one on page nine), and how many rows near the dateline are looked at.
OTHER_HEADLINE_MIN_CHARS = 40
OTHER_HEADLINE_TOP_CHARS = 3000
OTHER_HEADLINE_CANDIDATES = 20


def _from_headline(title: str, text: str) -> str:
    """The text from its headline on, normalised: what two copies of one
    release share, whatever menu or news list their pages put above it."""
    body = _norm((text or '')[:_LINKED_PDF_HEAD_CHARS * 4])
    head = _norm(title)[:40].strip()
    at = body.find(head) if head else -1
    return body[max(at, 0):][:COPY_COMPARE_CHARS]


def another_releases_text(release, text: str) -> Optional[int]:
    """The id of the release this text belongs to, when that is not
    `release`: another row of the company under the same headline that
    already holds this text, and the text is datelined on that row's day and
    not on this one's (SAME_DAY_DAYS either way).

    Two ways such a row comes about (23 pairs on file on 2026-12-03, every
    one with its text and chunks twice): a site posts a release again weeks
    later and the daily crawl stores the copy under the posting day
    (NexGold's sixteen); or an address serves another release of the same
    name (Starcore's /news/2025/starcore-reports-q3-results/ gives the 2026
    release, Sun Peak's 2023 option grant the 2026 one). Either way the
    text is not this row's. Two rows of one day (a release's page and its
    PDF) share a text and are left alone, as is a text with no dateline.

    The other row may also carry another headline: a text that does not
    state this row's headline, and states the headline of a row dated on
    the text's dateline, is that row's."""
    from datetime import timedelta
    from core.models import NewsRelease
    if not release.company_id or not release.release_date or not (release.title or '').strip():
        return None
    stated = text_dateline(release.title, text)
    if stated is None or abs((stated - release.release_date).days) <= SAME_DAY_DAYS:
        return None
    mine = _from_headline(release.title, text)
    if len(mine) < COPY_MIN_CHARS:
        return None
    slack = timedelta(days=SAME_DAY_DAYS)
    others = (NewsRelease.objects
              .filter(company_id=release.company_id, title__iexact=release.title.strip(),
                      release_date__range=(stated - slack, stated + slack))
              .exclude(id=release.id).exclude(full_text='')
              .only('id', 'title', 'full_text').order_by('-id')[:3])
    for other in others:
        if _from_headline(other.title, other.full_text) == mine:
            return other.id
    # Under another headline: the text does not state this row's headline,
    # and states that of a row dated on the text's dateline. Greenheart's
    # seven addresses of 2024-25 serve its releases of 2026, Intrepid's
    # August rows hold July's releases, a PDF named by its file holds the
    # release filed under its headline a week earlier (2026-12-03: found by
    # scanning for texts that open with another row's headline).
    # Not for ASX documents: a form's own title ("Change of Director's
    # Interest Notice") is on every such form and its dates are not a
    # dateline (seven of the 21 rows the first replay named).
    if files_exchange_forms(release.company) or carries_headline(release.title, text):
        return None
    top = _norm((text or '')[:OTHER_HEADLINE_TOP_CHARS * 2])[:OTHER_HEADLINE_TOP_CHARS]
    near = (NewsRelease.objects
            .filter(company_id=release.company_id, release_date__range=(stated - slack, stated + slack))
            .exclude(id=release.id).only('id', 'title').order_by('-id')[:OTHER_HEADLINE_CANDIDATES])
    for other in near:
        theirs = _norm(other.title)[:_HEADLINE_PROBE_CHARS].strip()
        if len(theirs) >= OTHER_HEADLINE_MIN_CHARS and theirs in top:
            return other.id
    return None


def _weak_refusal(release, text: str) -> str:
    """Why a text that does not read like a release is not even worth
    keeping as a fallback, or ''. Westhaven's empty release pages rendered
    to their cookie banner, 475 characters, and that was the 'body'."""
    from core.financing_extraction import after_consent_banner
    from core.news_summaries import headline_mismatch
    from mcp_servers.news_content_processor import MIN_BODY_CHARS
    body = after_consent_banner((text or '').strip())
    if len(body) < MIN_BODY_CHARS:
        return 'only a cookie banner'
    company_name = release.company.name if release.company_id else ''
    if headline_mismatch(release.title, body, company_name):
        return 'weak, and not this headline'
    if template_stub(release.title, company_name, body):
        return "only the headline, its date and the company's About paragraph"
    if no_release_sentence(release.title, body):
        return 'only the headline, its date and the page around them'
    kind = jev_weak_text_kind(release, body)
    if kind:
        return f"Jev reads it as {kind.replace('_', ' ')}"
    return ''


# Jev's reading of a weak text (2026-12-08). A text that passes the body
# checks but does not read like a release was kept as the fallback whatever
# it was. Replayed over 450 such texts on file: at JEV['BODY_TEXT_REFUSE']
# (0.85) Jev read 22 as one of the kinds below, all right on reading (media
# pieces and op-eds stored as releases, webinar decks, three error pages in
# place of a real release's text, a listing); 309 it read as a release.
# Filings are never refused: an ASX quarterly or a statement is the
# announcement itself. Jev's "is this the headline's release" was not used:
# asked under the company's current name, it doubted releases written under
# a former one (Callinex's at Visionary). Strong texts are never asked.
WEAK_TEXT_KINDS = {
    'release': 'A press release or news release: an announcement by the company, with its dateline, its news, '
               'and usually an About section, a qualified person or cautionary statements.',
    'presentation_or_fact_sheet': 'The text of a slide presentation, deck or fact sheet.',
    'listing_or_home_page': "A list of headlines or links (a news listing, a website's home page), or a page's "
                            'menus and footer with no announcement in them.',
    'empty_template': 'A page with only a headline, a date and the site around them, and no announcement text.',
    'newsletter_or_article': 'A newsletter, blog post, interview, article or commentary, not an announcement '
                             'by the company.',
    'error_or_banner': 'An error, login or cookie page, or a bot check.',
    'filing_or_report': 'A regulatory filing, financial statements or a technical report.',
}
WEAK_TEXT_REFUSED = ('presentation_or_fact_sheet', 'listing_or_home_page', 'empty_template',
                     'newsletter_or_article', 'error_or_banner')


def jev_weak_text_kind(release, body: str) -> str:
    """The kind Jev reads a weak text as, when it is one that is not worth
    keeping (WEAK_TEXT_REFUSED) at the gate; '' otherwise or with no answer.
    Never raises."""
    from django.conf import settings
    try:
        from core import jev
        if not jev.is_enabled():
            return ''
        from typesafe_sdk import Choice
        state = {'company': (jev.company_label(release.company) if release.company_id else '') or 'the company',
                 'headline': release.title or '', 'text': (body or '')[:4000]}
        response = jev.ask(state, {'text_kind': Choice(
            instructions='What is `text`, the page found at the address of a press release titled `headline` '
                         'issued by `company`?', criteria=dict(WEAK_TEXT_KINDS))}, purpose='weak_text')
        if response is None:
            return ''
        answer = response.answers['text_kind']
        kind, confidence = str(answer.choice), float(answer.confidence)
    except Exception:  # noqa: BLE001 - a fetch must never fail on the classifier
        return ''
    cut = float(getattr(settings, 'JEV', {}).get('BODY_TEXT_REFUSE', 0.85))
    return kind if kind in WEAK_TEXT_REFUSED and confidence >= cut else ''


def _walk(release, url: str, processor, proxy_url: str, allow_browser: bool, sources, strong_only: bool,
          budget: float):
    """(chosen, walk, reasons): the first source whose text is the release
    (it reads like one, or the source vouches for it), else (unless
    `strong_only`) the longest text that passed the body checks and
    `_weak_refusal`. `chosen` is (source, text, note, strong) or None;
    `reasons` are the body checks' refusals."""
    walk = _Walk(release, url, proxy_url, allow_browser, sources, time.monotonic() + budget)
    weak, reasons = None, []
    for source, text, note, verified in walk.candidates():
        reason = processor._body_rejection('news_release', release.id, release.company, release.title, text)
        if not reason:
            other = another_releases_text(release, text)
            if other:
                # The address serves another release of this name, so
                # nothing else it gives is this row's either: the PDF that
                # page links is the same release in another layout, and
                # came back as Sun Peak's and Strikepoint's text on the
                # first repair (2026-12-03). The walk ends here.
                reasons.append('same body as a different release')
                walk.notes.append(f'{source}: the text of release {other}, datelined on its day')
                return None, walk, reasons
        if reason:
            reasons.append(reason)
            walk.notes.append(f'{source}: {reason}')
            continue
        walk.read_something = True
        if verified or reads_like_release(text):
            walk.verified = bool(verified)
            return (source, text, note, True), walk, reasons
        refusal = _weak_refusal(release, text)
        if refusal:
            reasons.append('short')
            walk.notes.append(f'{source}: {refusal}')
        elif weak is None or len(text) > len(weak[1]):
            weak = (source, text, note, False)
    return (None if strong_only else weak), walk, reasons


def landed_elsewhere(url: str, landed: str) -> bool:
    """The request for `url` ended on another page: the address it landed
    on no longer carries the release's own path segment (the longest one;
    Q4's URLs all end in default.aspx). discoverysilver.com's releases
    redirect to the home page of dsvmining.com, goldgroupmining.com's to
    its listing. A redirect that keeps the slug (a new host, a trailing
    slash, a language prefix) is the same page."""
    from urllib.parse import unquote, urlparse
    if not landed or landed == url:
        return False
    segments = [seg for seg in urlparse(url).path.split('/') if seg]
    if not segments:
        return False
    slug = unquote(max(segments, key=len)).lower()
    return slug not in unquote(urlparse(landed).path).lower()


def landed_on_root(url: str, landed: str) -> bool:
    """The request for `url`, a page with a path of its own, ended on
    the site's root."""
    from urllib.parse import urlparse
    return bool(landed_elsewhere(url, landed) and not urlparse(landed).path.strip('/'))


def landed_on_the_release(release, walk, text: str) -> bool:
    """The page a redirect ended on is this release's own page under
    another slug, not a page that lists it. `text` reads like a release,
    which a home page or a listing does too: its news list holds headlines
    with "Announces", the header the symbol in brackets, the footer
    "Investor Relations". Andina re-posted a release under a new posting
    stamp and the old address went to the home page, whose 6,500 characters
    were stored as the release's text (R31505, 2026-12-03).

    Not the release: the site's root; a page that links this headline to
    another page (it is a list of it, and `_moved` follows the link); a
    page that does not state the headline near its top."""
    from urllib.parse import urlparse
    if not urlparse(walk.landed or '').path.strip('/'):
        return False
    if walk.links:
        return False
    return carries_headline(release.title, text)


# Listing paths a theme serves releases under when the crawl stored the slug
# at the root (a path-relative href resolved against the homepage): Silverco,
# Canstar, Skyharbour and most of the 279 'not found' rows of April-October
# 2026 were /news/<slug> stored as /<slug>.
_LISTING_PREFIXES = ('/news/', '/news-releases/', '/press-releases/', '/investors/news/',
                     '/investors/news-releases/', '/media/news/', '/newsroom/')
MAX_ALTERNATES = 6


def alternate_urls(release) -> List[str]:
    """Other URLs the same release may live at, most likely first.

    (1) The company's cached news listing (last_working_news_url) with the
    stored URL's last path segment under it; (2) the common listing prefixes
    on the same host; (3) the www / bare-host twin of each. Only the stored
    URL's host (and its www twin) are tried: this repairs a mis-resolved
    link, it does not go looking on other sites.
    """
    from urllib.parse import urlparse, urlunparse
    url = (release.url or '').strip()
    if not url:
        return []
    p = urlparse(url)
    if p.scheme not in ('http', 'https') or not p.netloc:
        return []
    slug_only = p.path.rstrip('/').rsplit('/', 1)[-1]
    if not slug_only:
        return []
    hosts = [p.netloc]
    twin = p.netloc[4:] if p.netloc.lower().startswith('www.') else 'www.' + p.netloc
    hosts.append(twin)
    out: List[str] = []

    def add(u):
        if u != url and u not in out:
            out.append(u)

    listing = (getattr(release.company, 'last_working_news_url', '') or '').strip()
    if listing:
        lp = urlparse(listing)
        if lp.netloc and lp.netloc.lower().lstrip('www.') == p.netloc.lower().lstrip('www.'):
            base = lp.path if lp.path.endswith('/') else lp.path + '/'
            for h in hosts:
                add(urlunparse((p.scheme, h, base + slug_only, '', '', '')))
    for prefix in _LISTING_PREFIXES:
        if p.path.startswith(prefix):
            continue
        for h in hosts:
            add(urlunparse((p.scheme, h, prefix + slug_only, '', '', '')))
    add(urlunparse((p.scheme, twin, p.path, '', p.query, '')))
    return out[:MAX_ALTERNATES]


MAX_LISTING_MATCHES = 2
# Links read off a page before they are ordered by the day they state
# (`_by_day`); MAX_LISTING_MATCHES of them are then tried.
MAX_HEADLINE_LINKS = 8

# A page found by a link under the headline must be the release of the row's
# own day. A company uses a headline more than once ("Grizzly Announces
# Private Placement" five times since 2024, "Lahontan Mobilizes Drill Rig to
# Santa Fe" in 2023, 2024 and 2025), and the listing of a rebuilt site links
# them all under the same words: on 2026-11-22 and 23 the moved-page search
# put 19 older or newer rows onto another release's page and text (Grizzly
# 16337, dated 2026-02-27, onto the release of 2026-09-15; Lahontan 6204 of
# 2023 onto 2025's; Honey Badger's 2024 rows onto their 2023 namesakes).
# The page states a day in its address (`-2026-03-18-doc-89401`,
# `20260915060502`, `/2026/11/17/`) and in its dateline (the first full date
# past the headline that is not a date the release refers to: "announced on
# October 19, 2022", "(at December 31, 2025)"). Either one at the row's day
# will do, each being wrong at times: Gemdale's file of 2026-02-23 is named
# 2023-02-23, and a text's first date may be the one it refers to. A page
# that states only other days is another release. Of the 270 moves made by a
# link those two days, this refuses the 19 and one more: Oreterra 14395, the
# right page under a stored date that is the meeting day its old address
# named (the release is on file again as 23654).
MOVED_DAY_TOLERANCE_DAYS = 14
_ADDRESS_DATE = re.compile(r'(?<!\d)(20\d{2})([-_/]?)(\d{2})\2(\d{2})(?:\d{6})?(?!\d)')
_TEXT_DATES = None   # built on first use from core.document_dates.MONTH_RE
# A date the release points back to, not the day it is dated.
_REFERS_BACK = re.compile(r'(?:\b(?:at|on|of|dated|to|by)|[Ee]ffective)\s*\(?\s*$')


def address_date(url: str):
    """The day an address states, or None (none, or two that disagree)."""
    from datetime import date
    from urllib.parse import unquote, urlparse
    days = set()
    for m in _ADDRESS_DATE.finditer(unquote(urlparse(url or '').path)):
        try:
            days.add(date(int(m.group(1)), int(m.group(3)), int(m.group(4))))
        except ValueError:
            continue
    return days.pop() if len(days) == 1 else None


def text_dateline(title: str, text: str):
    """The first full date past the headline in a text's opening ("April
    11, 2025", "Nov. 3, 2022 /CNW/", "13 February 2025") that is not one
    the release refers back to, or None."""
    global _TEXT_DATES
    from datetime import date
    from core.document_dates import BACKWARD_LOOKING, HEAD_SCAN_CHARS, MONTH_RE, MONTHS
    if _TEXT_DATES is None:
        m = r'(?<![A-Za-z])(?P<m{n}>' + MONTH_RE + r')\.?'
        _TEXT_DATES = re.compile(
            m.format(n=1) + r'\s+(?P<d1>\d{1,2})(?:st|nd|rd|th)?,?\s+(?P<y1>(?:19|20)\d{2})(?!\d)|'
            r'(?<!\d)(?P<d2>\d{1,2})(?:st|nd|rd|th)?\s+' + m.format(n=2) + r',?\s+(?P<y2>(?:19|20)\d{2})(?!\d)',
            re.I)
    flat = ' '.join((text or '')[:_LINKED_PDF_HEAD_CHARS * 2].split())
    head = ' '.join((title or '').split())
    at = flat.lower().find(head.lower()) if head else -1
    opening = (flat[at + len(head):] if at >= 0 else flat)[:HEAD_SCAN_CHARS]
    for match in _TEXT_DATES.finditer(opening):
        before = opening[max(0, match.start() - 30):match.start()]
        if BACKWARD_LOOKING.search(before.rstrip()) or _REFERS_BACK.search(before):
            continue
        n = '1' if match.group('m1') else '2'
        try:
            return date(int(match.group('y' + n)), MONTHS[match.group('m' + n).lower()], int(match.group('d' + n)))
        except ValueError:
            continue
    return None


# A date set off as a dateline: a dash, a slash or a bar after it ("Toronto,
# Ontario, April 11, 2025 – Bold", "Nov. 3, 2022 /CNW/"), a wire's name
# ("MONTREAL, May 26, 2026 (GLOBE NEWSWIRE)", "October 7, 2025 - TheNewswire"),
# or brackets round it ("Ottawa, Ontario (February 27, 2026) –"). A bare "("
# after a date opens a definition ('news releases dated ... August 28, 2026
# (the "Transaction")') and does not count.
_SET_OFF_AFTER = re.compile(
    r'\s*(?:[-–—/|]|\(?\s*(?:the\s*newswire|newsfile|globe\s*newswire|/?\s*cnw\b|prnewswire|accesswire'
    r'|business\s*wire|marketwired))', re.I)
# Inside a wire's brackets: "Vancouver, British Columbia--(Newsfile Corp. -
# December 2, 2026) - Andina Copper".
_SET_OFF_BRACKET_OPEN = re.compile(r'\((?:\s*(?:newsfile\s+corp\.?|the\s*newswire)\s*[-–—]?)?\s*$', re.I)


def set_off_dateline(title: str, text: str, posted=None):
    """The release's dateline when the opening writes it as one, or None.

    Stricter than `text_dateline`, for changing a stored date rather than
    flagging it: the first full date past the headline (a date the release
    refers back to aside) must be set off as a dateline (`_SET_OFF_AFTER`, or
    in brackets). A first date equal to `posted` (the stored date: a site's
    posting stamp printed over the release, "July 21, 2026 View PDF",
    "Posted on March 6, 2026") lets the next date be read instead; any other
    first date that is not set off ends the search, so a date further down
    the text (a quarter end, a meeting day, an earlier release) is never
    taken for the dateline."""
    from datetime import date
    text_dateline('', '')   # builds _TEXT_DATES
    from core.document_dates import BACKWARD_LOOKING, HEAD_SCAN_CHARS, MONTHS
    flat = ' '.join((text or '')[:_LINKED_PDF_HEAD_CHARS * 2].split())
    head = ' '.join((title or '').split())
    at = flat.lower().find(head.lower()) if head else -1
    opening = (flat[at + len(head):] if at >= 0 else flat)[:HEAD_SCAN_CHARS]
    seen = 0
    for match in _TEXT_DATES.finditer(opening):
        before = opening[max(0, match.start() - 30):match.start()]
        if BACKWARD_LOOKING.search(before.rstrip()) or _REFERS_BACK.search(before):
            continue
        n = '1' if match.group('m1') else '2'
        try:
            day = date(int(match.group('y' + n)), MONTHS[match.group('m' + n).lower()], int(match.group('d' + n)))
        except ValueError:
            return None
        seen += 1
        bracketed = bool(_SET_OFF_BRACKET_OPEN.search(before)) and opening[match.end():].lstrip().startswith(')')
        if _SET_OFF_AFTER.match(opening, match.end()) or bracketed:
            return day
        if seen == 1 and posted is not None and day == posted:
            continue
        return None
    return None


# A row the crawl has just made carries its listing's date, and a listing
# dates a release by the day the site posted it: Andina Copper's addresses
# end in the posting time ('...-2026-02-17-030002' for a release datelined
# February 16), NexGold's site posted GlobeNewswire's release of March 25,
# 2026 on the 31st, Wolfden's of August 19 on the 25th (2026-12-03). A stored
# date is create-only, so the first stored text corrects it: when the row was
# made in the last DATELINE_FRESH_DAYS, dated by its listing (created within
# DATELINE_LISTING_DAYS of its date), and the text's set-off dateline is 1 to
# DATELINE_MAX_DAYS days earlier. ASX announcements keep Sydney's day (the
# store's rule for them, and a presentation's cover is dated the day before).
# Measured over the 26,060 texts on file that day: 80 rows made by a daily
# crawl were 1 to 7 days after such a dateline (57 by one day).
DATELINE_FRESH_DAYS = 7
DATELINE_LISTING_DAYS = 3
DATELINE_MAX_DAYS = 7
DATELINE_SKIP_EXCHANGES = ('asx',)


def files_exchange_forms(company) -> bool:
    """An issuer whose announcements are an exchange's as well as its own:
    stored as ASX-listed, or marked `Company.files_exchange_forms` (a
    dual-listed issuer stored under its Canadian exchange, an AIM issuer).
    Until 2026-12-03 the guards asked the exchange alone, and Mithril,
    Resouro, AuMEGA, Southern Cross and Orosur were not covered."""
    if company is None:
        return False
    return ((getattr(company, 'exchange', '') or '').lower() in DATELINE_SKIP_EXCHANGES
            or bool(getattr(company, 'files_exchange_forms', False)))


def dateline_correction(release, text: str, now=None):
    """The dateline to store in place of `release`'s listing date, or None
    (see the comment above)."""
    from django.utils import timezone
    if not release.release_date or not getattr(release, 'created_at', None):
        return None
    now = now or timezone.now()
    if (now - release.created_at).days >= DATELINE_FRESH_DAYS:
        return None
    made = timezone.localtime(release.created_at).date()
    if not 0 <= (made - release.release_date).days <= DATELINE_LISTING_DAYS:
        return None
    if files_exchange_forms(getattr(release, 'company', None)):
        return None
    day = set_off_dateline(release.title, text, posted=release.release_date)
    if day is None or not 1 <= (release.release_date - day).days <= DATELINE_MAX_DAYS:
        return None
    return day


def align_to_dateline(release, text: str) -> bool:
    """Move a fresh row's listing date to its dateline (dateline_correction),
    unless the company already has a release of that headline on that day.
    Called before the text is chunked, so the chunks carry the new date.
    Never raises."""
    try:
        day = dateline_correction(release, text)
        if day is None:
            return False
        from core.models import NewsRelease
        from core.models.news import news_title_key
        key = news_title_key(release.title)
        twins = NewsRelease.objects.filter(company_id=release.company_id, release_date=day).exclude(id=release.id)
        if any(news_title_key(t) == key for t in twins.values_list('title', flat=True)):
            logger.info('[DATELINE] release %s: dateline %s has the same headline on file, date kept at %s',
                        release.id, day, release.release_date)
            return False
        NewsRelease.objects.filter(id=release.id).update(release_date=day)
        logger.info('[DATELINE] release %s: listing date %s -> dateline %s', release.id, release.release_date, day)
        release.release_date = day
        return True
    except Exception as exc:  # noqa: BLE001 -- a date is never worth failing a fetch over
        logger.warning('[DATELINE] check failed for release %s: %s', getattr(release, 'id', None), exc)
        return False


# A page within this many days of the row's date is the row's (a listing's
# day and the dateline differ by a day or two); one further off but inside
# MOVED_DAY_TOLERANCE_DAYS is held while the other links are tried. Goldgroup
# revised one placement's terms on August 22 and again on August 28, 2025,
# under the same headline, and 8314 (the 22nd) had been moved onto the 28th.
SAME_DAY_DAYS = 3


def _near(day, stated) -> bool:
    return abs((stated - day).days) <= MOVED_DAY_TOLERANCE_DAYS


def _stated_days(release, url: str, text: str) -> list:
    return [(d, where) for d, where in ((address_date(url), 'its address'),
                                        (text_dateline(release.title, text), 'its dateline')) if d]


def day_gap(release, url: str, text: str) -> Optional[int]:
    """Days between the row's date and the nearest day the page states
    (its address's date, its dateline); None when either is missing."""
    day = getattr(release, 'release_date', None)
    stated = _stated_days(release, url, text)
    if not day or not stated:
        return None
    return min(abs((d - day).days) for d, _where in stated)


def dated_otherwise(release, url: str, text: str) -> str:
    """Why the page at `url` is the release of another day than this row's,
    or ''. Its address's date or its dateline at the row's day will do; a
    page that states no day at all is not refused on that account."""
    gap = day_gap(release, url, text)
    if gap is None or gap <= MOVED_DAY_TOLERANCE_DAYS:
        return ''
    return 'dated ' + ', '.join(f'{d} by {where}' for d, where in _stated_days(release, url, text))


def _by_day(release, urls) -> List[str]:
    """Links under the headline in the order to try them: those whose
    address states the row's day, then those that state none, then those
    that state another (a misnamed file may still be the row's: its dateline
    decides). Lahontan's listing names each release's day in its address."""
    day = getattr(release, 'release_date', None)
    same, unstated, other = [], [], []
    for url in urls:
        stated = address_date(url)
        if stated is None or not day:
            unstated.append(url)
        else:
            (same if _near(day, stated) else other).append(url)
    return same + unstated + other


def headline_links(html, page_url: str, title: str, stored_url: str, pdfs: bool = False,
                   limit: int = MAX_LISTING_MATCHES) -> List[str]:
    """Pages that `html` links under this headline, the stored URL left
    out; PDFs too with `pdfs` (on the release's own page those are the pdf
    source's business). West Point Gold's stored URLs are day archives
    (/2026/11/17/) that show an excerpt and link the post."""
    from urllib.parse import urljoin, urlparse
    from bs4 import BeautifulSoup
    out: List[str] = []
    stored = (stored_url or '').rstrip('/')
    for a in BeautifulSoup(html, 'html.parser').find_all('a', href=True):
        if not _anchor_is_headline(a.get_text(' '), title):
            continue
        url = urljoin(page_url, a['href'].strip()).split('#')[0]
        p = urlparse(url)
        if p.scheme in ('http', 'https') and (pdfs or not p.path.lower().endswith('.pdf')) \
                and url.rstrip('/') != stored and url.rstrip('/') != (page_url or '').rstrip('/') and url not in out:
            out.append(url)
    return out[:limit]


def listing_urls(release, proxy_url: str = '', allow_browser: bool = False) -> List[str]:
    """Where the company's news listing links this headline today, when
    that is not the stored URL. A rebuilt site keeps its releases and
    changes their addresses: 97 of the 205 releases answering 404 on
    2026-11-22 were on their company's listing under the same headline.
    The link may be the release's PDF (Gemdale's listing names each file)."""
    company = release.company
    # The address an admin set comes before the one a crawl last cached:
    # Westhaven's cached listing was its home page (2026-11-22).
    listing = (getattr(company, 'news_url', '') or getattr(company, 'last_working_news_url', '') or '').strip()
    if not listing:
        return []
    page = _plain(listing, proxy_url)
    html, base = page['html'], page['final_url']
    if html is None and allow_browser:
        from core.financing_extraction import fetch_release_page_browser
        try:
            base, html = fetch_release_page_browser(listing, proxy_url) if proxy_url \
                else fetch_release_page_browser(listing)
        except SoftTimeLimitExceeded:
            raise
        except Exception:  # noqa: BLE001 - the listing is a convenience
            html = None
    if not html:
        return []
    return headline_links(html, base, release.title, release.url, pdfs=True, limit=MAX_HEADLINE_LINKS)


def address_holder(release, url: str, vacating=()) -> Optional[int]:
    """The id of another row of the release's company stored at `url`
    exactly, or None. Two rows at one address are one release stored twice;
    see set_release_url. `vacating`: ids of rows the caller is moving off
    their addresses in the same operation (resync_company_releases swaps two
    flagged rows that hold each other's documents), which do not count."""
    from core.models import NewsRelease
    if not url or url == release.url:
        return None
    return (NewsRelease.objects.filter(company_id=release.company_id, url=url)
            .exclude(id=release.id).exclude(id__in=list(vacating)).values_list('id', flat=True).first())


def set_release_url(release, url: str, vacating=()) -> bool:
    """Point a release at a new URL. A summariser verdict on the row
    (BODY_REJECTED_MARKS) judged the old URL's page, so it goes with the old
    URL and the new page gets its own reading. Until 2026-11-14 the verdict
    stayed, and fetch_and_store_body refused a repointed row for good: eight
    Aztec releases moved to their live /news/<slug> pages had to be cleared
    by hand (2026-11-08).

    Returns False, and leaves the row where it is, when another row of the
    company already holds `url` (address_holder): that row is the release,
    and this one a second copy of it. Until 2026-12-03 the move was made
    anyway. That day seven addresses each held two rows of one company:
    Honey Badger's germanium release and its closing of April 2026, Highland
    Copper's Michigan grant, Red Metal's Farellon sampling, and three Scout
    PDFs a repair script had moved rows onto beside the PDF rows a history
    crawl made. The store matches an exact address first, so a move is the
    one path to such a pair; a row moved beside another is then refused its
    text as that row's ('same body as a different release') and sits there
    with none."""
    from core.models import NewsRelease
    from core.news_summaries import BODY_REJECTED_MARKS
    holder = address_holder(release, url, vacating)
    if holder:
        logger.info('[NEWS BODY] %s %s: not moved to %s, the address of release %s',
                    release.company_id, release.id, url, holder)
        return False
    fields = {'url': url}
    if release.summary_model in BODY_REJECTED_MARKS and url != release.url:
        fields['summary_model'] = ''
        release.summary_model = ''
    NewsRelease.objects.filter(id=release.id).update(**fields)
    release.url = url
    return True


def _clear_verdict(release) -> None:
    """A usable body is now stored: a verdict given to an earlier page no
    longer stands, and the summariser reads the row again."""
    from core.models import NewsRelease
    from core.news_summaries import BODY_REJECTED_MARKS, EDITOR_REJECTED_MARK
    marks = BODY_REJECTED_MARKS + (EDITOR_REJECTED_MARK,)   # a person's too: the admin retried or pasted
    if release.summary_model in marks:
        NewsRelease.objects.filter(id=release.id, summary_model__in=marks).update(summary_model='')
        release.summary_model = ''


def _moved(release, processor, proxy_url: str, allow_browser: bool, budget: float,
           guesses: bool, landed: str = '', links=(), strong_only: bool = False):
    """(chosen, url, note) from another address of the same release, or
    (None, None, what was tried).

    `strong_only`: only a text that reads like a release (or that its
    source vouches for) is taken, as on the stored address when the browser
    was left out; a weaker one waits for a read with the browser.

    In order: the stored path on the host the stored URL now redirects to;
    `links`, the pages the stored address itself links under the headline;
    with `guesses`, the alternates of a URL that answers 404 (plain
    requests only: they are guesses, six of them); the addresses the
    company's listing gives this headline. A text found by a link must
    state the headline (`carries_headline`) and be of the row's own day
    (`dated_otherwise`; the links are tried in `_by_day` order), one found
    by a guessed or swapped address must not contradict the headline (it
    keeps the stored slug, which is the release's own: Thunder Gold's rows
    carry the day each was posted, months after its dateline), and a
    candidate that itself lands on another page is no candidate."""
    from urllib.parse import urlparse, urlunparse
    from core.news_summaries import headline_mismatch
    tried: List[str] = []
    seen = {(release.url or '').rstrip('/')}
    started = time.monotonic()
    company_name = release.company.name if release.company_id else ''
    held: list = []   # a linked page a few days off the row's date, while a closer one may follow

    def attempt(url: str, how: str, evidence: bool, by_link: bool = False):
        if url.rstrip('/') in seen:
            return None
        seen.add(url.rstrip('/'))
        if time.monotonic() - started > budget:
            tried.append('out of time')
            return None
        chosen, walk, _reasons = _walk(
            release, url, processor, proxy_url,
            allow_browser and evidence, SOURCES if evidence else QUICK_SOURCES,
            strong_only=strong_only, budget=MOVED_WALK_BUDGET_S)
        if chosen and landed_elsewhere(url, walk.landed):
            tried.append(f'{url}: lands on another page')
        elif chosen and (carries_headline(release.title, chosen[1]) if by_link
                         else not headline_mismatch(release.title, chosen[1], company_name)):
            gap = day_gap(release, walk.landed or url, chosen[1]) if by_link else None
            if gap is None or gap <= SAME_DAY_DAYS:
                return chosen, url, f'{how} from {release.url}'
            if gap <= MOVED_DAY_TOLERANCE_DAYS:
                if not held:
                    held.append((chosen, url, f'{how} from {release.url}, {gap} days off'))
                tried.append(f'{url}: {gap} days off, held')
            else:
                tried.append(f'{url}: {dated_otherwise(release, walk.landed or url, chosen[1])}')
        else:
            if chosen:
                why = 'another headline'
            elif strong_only and walk.read_something:
                why = 'not like a release, browser not asked'
            else:
                why = walk.notes[-1][:60] if walk.notes else 'unusable'
            tried.append(f'{url}: {why}')
        return None

    stored, now = urlparse(release.url or ''), urlparse(landed or '')
    if now.netloc and stored.netloc and not _same_site(now.netloc, stored.netloc):
        swapped = urlunparse((now.scheme, now.netloc, stored.path, '', stored.query, ''))
        found = attempt(swapped, 'same path on the host it redirects to', True)
        if found:
            return found
    for url in _by_day(release, links)[:MAX_LISTING_MATCHES]:
        found = attempt(url, 'linked under the headline', True, by_link=True)
        if found:
            return found
    if guesses:
        for url in alternate_urls(release):
            found = attempt(url, 'repaired url', False)
            if found:
                return found
    for url in _by_day(release, listing_urls(release, proxy_url, allow_browser))[:MAX_LISTING_MATCHES]:
        found = attempt(url, 'found on the listing', True, by_link=True)
        if found:
            return found
    if held:
        return held[0]
    return None, None, '; '.join(tried)


def _judged_sources(release) -> tuple:
    """The sources a summariser verdict on this row has covered: the one
    its text came from and those before it. () for a verdict written before
    body_source existed: nobody knows what that text was (220 of them, in
    September 2026, judged a listing teaser the old pipeline had stored,
    never the release's page)."""
    source = getattr(release, 'body_source', '') or ''
    return SOURCES[:SOURCES.index(source) + 1] if source in SOURCES else ()


def sources_left(release) -> tuple:
    return tuple(s for s in SOURCES if s not in _judged_sources(release))


def _failure_status(reasons: List[str], notes: List[str], unsafe: str) -> str:
    """The row's outcome when no source gave a body. The most specific
    wins: a template page, then the site saying the address is gone, then a
    bot wall, then a transport failure; 'short' when pages loaded and held
    nothing."""
    if unsafe:
        return 'unsafe'
    if 'same body as a different release' in reasons:
        return 'duplicate'
    lowered = ' | '.join(notes).lower()
    if 'not-found page' in reasons or 'not found' in lowered or '404 client error' in lowered \
            or 'http 404' in lowered or '410 client error' in lowered:
        return 'not_found'
    if 'challenge page' in reasons or 'challenge' in lowered or 'captcha' in lowered or 'anti-bot' in lowered:
        return 'challenge'
    # A source that loaded and held too little is 'short' whatever else
    # failed beside it; nothing loading at all is an error.
    if 'short' in reasons:
        return 'short'
    return 'error' if notes else 'short'


def fetch_and_store_body(release, allow_browser: bool = False, embed: bool = True,
                         count_attempt: bool = True, override_verdict: bool = False,
                         quick: bool = False, counted: bool = False) -> str:
    """Fetch one release's body, store it, chunk and embed it. Returns the
    body_status written. Safe to call on a row that already has text: the
    text is replaced only by a usable fetch, and chunks are rebuilt.

    A summariser verdict on the row (the text it read is not the release)
    leaves the sources after `body_source`, and only a text that reads like
    a release is taken from them; with none left the row is 'rejected'
    without a fetch. ``override_verdict``: an admin's retry of that one
    release on /admin/news-bodies starts again from the page. A body stored
    either way clears the verdict.

    ``quick``: the page and its PDF only, inside QUICK_BUDGET_S, for a chat
    tool reading a release while the reader waits.

    ``counted``: the caller counted the attempt already (`start_attempt`).

    ``count_attempt`` False: not an attempt, and no trace on the row unless
    a body is stored (`_record`'s ``keep_row``)."""
    from core.news_summaries import BODY_REJECTED_MARKS, EDITOR_REJECTED_MARK
    from mcp_servers.news_content_processor import NewsContentProcessor

    if release.summary_model == EDITOR_REJECTED_MARK and not override_verdict:
        # A person took this row off the lists (reject_by_hand): nothing is
        # read and nothing on the row changes. Until 2026-12-03 such a row
        # carried the status alone, and a forced fetch (a company's retry on
        # the admin board, --include-final, a chat tool's quick read) read
        # its page again and put it back with whatever the page gave.
        return 'rejected'
    keep_row = not count_attempt
    marked = release.summary_model in BODY_REJECTED_MARKS and not override_verdict
    sources = sources_left(release) if marked else SOURCES
    if marked and not sources:
        _record(release, 'rejected', 'every source has been judged not the release', count_attempt,
                counted=counted, keep_row=keep_row)
        return 'rejected'
    if not release.url:
        _record(release, 'error', 'no url', count_attempt, counted=counted, keep_row=keep_row)
        return 'error'
    if quick:
        sources = tuple(s for s in sources if s in QUICK_SOURCES)

    from mcp_servers.egress_proxy import proxy_url_for
    proxy_url = proxy_url_for(release.company, 'release body')
    processor = NewsContentProcessor()
    budget = QUICK_BUDGET_S if quick else WALK_BUDGET_S
    chosen, walk, reasons = _walk(release, release.url, processor, proxy_url, allow_browser, sources,
                                  strong_only=marked, budget=budget)
    notes = list(walk.notes)
    status = _failure_status(reasons, notes, walk.unsafe)
    elsewhere = landed_elsewhere(release.url, walk.landed)
    if elsewhere and not (chosen and chosen[3]
                          and (walk.verified or landed_on_the_release(release, walk, chosen[1]))):
        # The address redirects to some other page (the home page, the
        # listing): whatever that page says, it is not this release. Kept:
        # a text its source vouches for (the PDF under the headline, the
        # site's own record of the post), and the release's own page under
        # another slug. Until 2026-12-03 any text that read like a release
        # was kept, a home page's among them.
        notes.append(f'redirects to {walk.landed}')
        chosen, status = None, 'not_found'

    if chosen is not None and not chosen[3] and (walk.browser_left_out or quick):
        # A text that does not read like a release, and the browser has not
        # been asked: it may be the page's menu with the release behind
        # JavaScript. Not stored; the row waits for a read with a browser.
        # (The backfill of 2026-11-22 queued 993 fetches on two browser
        # slots, and the ones that gave up waiting stored what a plain
        # request saw.)
        notes.append(f'{chosen[0]}: {len(chosen[1])} chars, not like a release; browser not asked')
        chosen, status = None, 'short'
    weak_with_link = chosen is not None and not chosen[3] and bool(walk.links)
    if (chosen is None and status in ('not_found', 'short', 'error') or weak_with_link) \
            and not quick and not walk.unsafe:
        # Nothing here that is the release. Most 'not found' rows are the
        # crawl's own doing (a path-relative link resolved against the
        # homepage: /<slug> for /news/<slug>) or a site rebuilt with new
        # addresses; an empty page at the stored address (Westhaven's) is
        # the same case. Look for the release where the site keeps it now.
        # Without the browser, only a text that reads like a release is
        # taken from another address either: a weak one found there was
        # stored and the row repointed, around the rule above.
        found = _moved(release, processor, proxy_url, allow_browser, budget / 2,
                       guesses=(chosen is None and status == 'not_found'),
                       landed=walk.landed if elsewhere else '', links=walk.links,
                       strong_only=walk.browser_left_out)
        if found[0] is not None and not set_release_url(release, found[1]):
            # Another row of the company is already at that address: it is
            # the release, and this row a copy of it, kept off its address.
            notes.append(f'elsewhere: {found[1]} is release {address_holder(release, found[1])}\'s address')
            chosen, status = None, 'duplicate'
        elif found[0] is not None:
            moved_chosen, new_url, moved_note = found
            marked = False   # the verdict went with the old address
            chosen = (moved_chosen[0], moved_chosen[1], f'{moved_chosen[2]}; {moved_note}', moved_chosen[3])
        elif found[2]:
            notes.append(f'elsewhere: {found[2]}')
    if chosen is None:
        waiting = walk.browser_left_out or quick
        if marked and walk.read_something and status in ('short', 'error'):
            # The sources were read and none of them is the release. With
            # a browser still to ask, the row waits for it. (A row whose
            # sources could not be read at all keeps that outcome: a 403 or
            # a bot wall says nothing about the release.)
            status = 'reread' if waiting else 'rejected'
        elif marked and waiting and status == 'short':
            status = 'reread'   # the sources left need the browser
        _record(release, status, '; '.join(notes) or 'nothing readable', count_attempt, counted=counted,
                keep_row=keep_row)
        return status

    source, text, note, strong = chosen
    if strong:
        # A row just made by a listing that dates releases by their posting
        # day takes its dateline, before the chunks are made with the date.
        align_to_dateline(release, text)
        # And a headline the listing cut off takes the text's whole one.
        complete_cut_off_headline(release, text)
    stored_by_processor = False
    if embed:
        try:
            # Stores full_text, rebuilds the chunks and the vectors.
            stored_by_processor = processor._process_news_item(
                'news_release', release.id, release.company, release.title,
                release.url, release.release_date, existing_text=text,
            ) > 0
        except Exception as exc:
            logger.warning('[NEWS BODY] embed failed for release %s: %s', release.id, exc)
    if not stored_by_processor:
        # The text is the point; vectors follow from the stored text, without
        # a fetch, on the nightly embed_stored_bodies_task.
        from core.models import NewsRelease
        NewsRelease.objects.filter(id=release.id).update(full_text=processor._sanitize_text(text))
    release.full_text = text
    _clear_verdict(release)
    _record(release, 'stored',
            f'{len(text)} chars via {note}' + ('' if strong else ', weak')
            + ('' if stored_by_processor else ', not embedded'),
            count_attempt, source=source, counted=counted)
    # A stored year that its dateline puts in another year is flagged for a
    # person (core/release_date_flags.py); never raises.
    from core.release_date_flags import check_release
    check_release(release, text)
    return 'stored'


def store_pasted_body(release, text: str, url: str = '') -> str:
    """Store a body a superuser pasted on /admin/news-bodies, chunk and
    embed it, and record the outcome as 'stored'. Returns the rejection
    reason when the text is not a release (short, a challenge page, the
    same body as another release), and nothing is written then.

    For the rows no fetch can reach: a feed's paraphrased headline the site
    does not carry, a release the site no longer lists, a Q4-hosted site
    that refuses the droplet. The admin reads the release in a browser and
    pastes it; the URL may be corrected at the same time.
    """
    from mcp_servers.news_content_processor import NewsContentProcessor
    processor = NewsContentProcessor()
    text = (text or '').strip()
    reason = processor._body_rejection('news_release', release.id, release.company, release.title, text)
    if reason:
        return reason
    # The same test a fetched text meets: a wire's page for another release
    # of the same name is pasted as easily as an address serves it.
    other = another_releases_text(release, text)
    if other:
        return f'the text of release {other}, datelined on its day'
    from core.models import NewsRelease
    holder = address_holder(release, url)
    if holder:
        return f'the address of release {holder}'
    if url and url != release.url:
        set_release_url(release, url)
    complete_cut_off_headline(release, text)
    stored = False
    try:
        stored = processor._process_news_item(
            'news_release', release.id, release.company, release.title,
            release.url, release.release_date, existing_text=text,
        ) > 0
    except Exception as exc:  # noqa: BLE001
        logger.warning('[NEWS BODY] embed failed for pasted release %s: %s', release.id, exc)
    if not stored:
        NewsRelease.objects.filter(id=release.id).update(full_text=processor._sanitize_text(text))
    release.full_text = text
    _clear_verdict(release)  # the admin read the release; the summariser should too
    _record(release, 'stored', f'{len(text)} chars pasted by an admin' + ('' if stored else ', not embedded'),
            count_attempt=False, source='pasted')
    return ''


def reject_by_hand(release) -> int:
    """A person's verdict that a stored row is not a release (a deck link, a
    newsletter, a paid media feature in the company's own news list): its
    text, summary and chunks go, `body_status` becomes 'rejected', which
    NewsRelease.shown_q keeps off every public list, the briefing, the
    alerts and Socrates' searches, and `summary_model` takes the editor's
    mark, which fetch_and_store_body does not read over. The row stays, so
    its address remains known to the crawl and is not stored again.
    Returns the number of chunks removed. The caller backs the row up first
    and drops the company's cached pages after
    (frontend_cache.revalidate_companies)."""
    from django.utils import timezone
    from core.models import NewsChunk, NewsRelease
    from core.news_summaries import EDITOR_REJECTED_MARK
    from mcp_servers.news_content_processor import NewsContentProcessor
    chunks = NewsChunk.objects.filter(news_release_id=release.id)
    removed = NewsContentProcessor()._delete_chunks(chunks) if chunks.exists() else 0
    now = timezone.now()
    NewsRelease.objects.filter(id=release.id).update(
        full_text='', summary='', summary_model=EDITOR_REJECTED_MARK, summary_generated_at=None,
        body_status='rejected', body_checked_at=now)
    release.full_text, release.summary, release.summary_model = '', '', EDITOR_REJECTED_MARK
    release.body_status, release.body_checked_at = 'rejected', now
    return removed


# Texts stored with no chunks (2026-11-30). Two paths store a body and leave
# the vectors to "the nightly embed run": the financing auto-fill
# (financing_extraction._store_full_text) and a fetch above whose embed
# failed. The nightly run (tasks.embed_recent_news_for_rag_task) reaches
# only releases dated in its last 30 days, and per company its newest 20, so
# a text that arrived later never got vectors: 81 releases that day, nearly
# all financings, Troilus's C$172.5M bought deal of November 2025 among them.
STORED_TEXT_EMBED_LIMIT = 200


def unembedded_with_text():
    """Releases with a stored body and no news chunks, newest first, less
    those the summariser judged not a release."""
    from django.db.models import Exists, OuterRef
    from core.models import NewsChunk, NewsRelease
    from core.news_summaries import BODY_REJECTED_MARKS
    return (NewsRelease.objects.exclude(full_text='')
            .exclude(summary_model__in=BODY_REJECTED_MARKS)
            .annotate(_has_chunks=Exists(NewsChunk.objects.filter(news_release_id=OuterRef('pk'))))
            .filter(_has_chunks=False)
            .select_related('company')
            .order_by('-release_date', '-id'))


def embed_stored_bodies(limit: int = STORED_TEXT_EMBED_LIMIT, processor=None) -> dict:
    """Chunk and embed, from the stored text, up to `limit` releases that
    have a body and no chunks. Nothing is fetched. A text the processor
    refuses (a template page, another release's body) is counted and left;
    it costs a few queries a night. Returns {'found', 'embedded', 'chunks',
    'refused', 'failed'}."""
    rows = list(unembedded_with_text()[:limit])
    out = {'found': len(rows), 'embedded': 0, 'chunks': 0, 'refused': 0, 'failed': 0}
    if not rows:
        return out
    if processor is None:
        from mcp_servers.news_content_processor import NewsContentProcessor
        processor = NewsContentProcessor()
    for release in rows:
        try:
            made = processor._process_news_item(
                'news_release', release.id, release.company, release.title,
                release.url, release.release_date, existing_text=release.full_text,
            )
        except SoftTimeLimitExceeded:
            raise
        except Exception as exc:  # noqa: BLE001
            out['failed'] += 1
            logger.warning('[NEWS BODY] embed of stored text failed for release %s: %s', release.id, exc)
            continue
        if made:
            out['embedded'] += 1
            out['chunks'] += made
        else:
            out['refused'] += 1
    return out


def on_verdict(release_id: int) -> str:
    """The summariser has just refused this release's stored text (and
    wiped it). Returns the body_status written: 'reread' with the next
    sources queued when any are left, 'rejected' when every one has been
    judged. Called by news_summaries.apply; never raises."""
    from core.models import NewsRelease
    try:
        release = NewsRelease.objects.filter(id=release_id).only('id', 'body_source').first()
        if release is None:
            return ''
        status = 'reread' if sources_left(release) else 'rejected'
        NewsRelease.objects.filter(id=release_id).update(body_status=status)
        if status == 'reread':
            from core.tasks_news_bodies import enqueue_body_fetch
            enqueue_body_fetch(release_id, countdown=60, force=True)
        return status
    except Exception as exc:  # noqa: BLE001 - the summaries must still be applied
        logger.warning('[NEWS BODY] could not queue a re-read of release %s: %s', release_id, exc)
        return ''


def has_body(release) -> bool:
    """The row holds a body, not the title-and-date stub the old pipeline
    left on some (Red Canyon's rows held 100-160 characters)."""
    from mcp_servers.news_content_processor import MIN_BODY_CHARS
    return len((release.full_text or '').strip()) >= MIN_BODY_CHARS


def missing_body_queryset(days: int = 30, company_id: Optional[int] = None, include_final: bool = False,
                          skip_days: int = 0):
    """Releases inside the window with no body (none, or a stub under
    MIN_BODY_CHARS) that may be fetched now: see `retry_due`.
    ``include_final`` takes every one of them, whatever its outcome.
    ``skip_days`` leaves out the newest days (a backfill of older years
    after the last year has had its own)."""
    from core.models import NewsRelease
    from django.db.models import Q
    from django.db.models.functions import Length
    from mcp_servers.news_content_processor import MIN_BODY_CHARS
    qs = (NewsRelease.objects.filter(release_date__gte=timezone.localtime().date() - timedelta(days=days))
          .annotate(_body_chars=Length('full_text')).filter(_body_chars__lt=MIN_BODY_CHARS)
          .exclude(url=''))
    if skip_days:
        qs = qs.filter(release_date__lt=timezone.localtime().date() - timedelta(days=skip_days))
    if company_id:
        qs = qs.filter(company_id=company_id)
    if not include_final:
        now = timezone.now()
        slow = Q(body_status__in=SLOW_RETRY) | Q(body_status__in=RETRYABLE, body_attempts__gte=MAX_ATTEMPTS)
        qs = qs.filter(
            Q(body_status__in=RETRYABLE, body_attempts__lt=MAX_ATTEMPTS)
            | (slow & Q(body_attempts__lt=WEEKLY_UNTIL, body_checked_at__lte=now - WEEKLY_GAP))
            | (slow & Q(body_attempts__gte=WEEKLY_UNTIL, body_attempts__lt=GIVE_UP_AT,
                        body_checked_at__lte=now - MONTHLY_GAP))
        )
    return qs.select_related('company').order_by('-release_date', '-id')
