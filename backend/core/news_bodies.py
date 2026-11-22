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
enqueue `fetch_release_body_task`), with a browser fallback for pages a
plain get cannot read, and the outcome is recorded on the row:

    body_status      '' not tried | stored | short | challenge | not_found |
                     duplicate | unsafe | error | rejected
    body_attempts    how many fetches were made
    body_checked_at  when the last one ran

`RETRYABLE` statuses are tried again (up to MAX_ATTEMPTS, by the nightly
`fetch_missing_release_bodies_task`); the others are final until an admin
asks for a retry. The summariser's own verdicts (BODY_REJECTED_MARKS: the
page is not the release) map to 'rejected'.
"""

from __future__ import annotations

import logging
from typing import List, Optional, Tuple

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
    ('rejected', 'Rejected by the summariser'),
]
BODY_STATUS_LABELS = dict(BODY_STATUS_CHOICES)

# Tried again automatically: an empty shell or a challenge page clears with
# a browser, an error may be transient.
RETRYABLE = ('', 'short', 'challenge', 'error')
# Final until an admin retries: the page is the wrong page or forbidden.
FINAL = ('not_found', 'duplicate', 'unsafe', 'rejected')
MAX_ATTEMPTS = 3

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


def _record(release, status: str, note: str = '', count_attempt: bool = True) -> None:
    """Write the outcome with a queryset update: no save() side effects, no
    race with the scrape that may be re-seeing the row.

    ``count_attempt`` False for the quick plain fetch a chat tool makes on
    the spot: on 2026-10-14 three of those inside one answer spent the whole
    MAX_ATTEMPTS budget on Discovery Silver's release and the browser task
    queued behind them skipped it as exhausted."""
    from core.models import NewsRelease
    from django.db.models import F
    fields = {'body_status': status, 'body_checked_at': timezone.now()}
    if count_attempt:
        fields['body_attempts'] = F('body_attempts') + 1
    NewsRelease.objects.filter(id=release.id).update(**fields)
    release.body_status = status
    if count_attempt:
        release.body_attempts = (release.body_attempts or 0) + 1
    if note:
        logger.info('[NEWS BODY] %s %s: %s (%s)', release.company_id, release.id, status, note[:400])


def _through(fn, url: str, proxy_url: str):
    """fn(url), with the company's egress proxy when it has one."""
    return fn(url, proxy_url=proxy_url) if proxy_url else fn(url)


def fetch_release_body(url: str, allow_browser: bool, proxy_url: str = '') -> Tuple[Optional[str], str]:
    """(text, note). A plain get first; when that is unusable and a browser is
    allowed, the browser. The note says what happened for the log.
    `proxy_url`: the company's egress proxy (egress_proxy.proxy_url_for);
    Solitario's and Tartisan's hosts refuse the droplet itself."""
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


def set_release_url(release, url: str) -> None:
    """Point a release at a new URL. A summariser verdict on the row
    (BODY_REJECTED_MARKS) judged the old URL's page, so it goes with the old
    URL and the new page gets its own reading. Until 2026-11-14 the verdict
    stayed, and fetch_and_store_body refused a repointed row for good: eight
    Aztec releases moved to their live /news/<slug> pages had to be cleared
    by hand (2026-11-08)."""
    from core.models import NewsRelease
    from core.news_summaries import BODY_REJECTED_MARKS
    fields = {'url': url}
    if release.summary_model in BODY_REJECTED_MARKS and url != release.url:
        fields['summary_model'] = ''
        release.summary_model = ''
    NewsRelease.objects.filter(id=release.id).update(**fields)
    release.url = url


def _clear_verdict(release) -> None:
    """A usable body is now stored: a verdict given to an earlier page no
    longer stands, and the summariser reads the row again."""
    from core.models import NewsRelease
    from core.news_summaries import BODY_REJECTED_MARKS
    if release.summary_model in BODY_REJECTED_MARKS:
        NewsRelease.objects.filter(id=release.id, summary_model__in=BODY_REJECTED_MARKS).update(summary_model='')
        release.summary_model = ''


def _try_alternates(release, processor, proxy_url: str = '') -> Tuple[Optional[str], Optional[str], str]:
    """(text, url, note) for the first alternate URL that serves the release,
    or (None, None, note) listing what was tried."""
    from core.financing_extraction import ExtractionError, fetch_release_text
    tried = []
    for alt in alternate_urls(release):
        try:
            text = _through(fetch_release_text, alt, proxy_url)
        except ExtractionError as exc:
            tried.append(f'{alt}: {str(exc)[:60]}')
            continue
        except Exception as exc:
            tried.append(f'{alt}: {type(exc).__name__}')
            continue
        if processor._body_rejection('news_release', release.id, release.company, release.title, text) is None:
            return text, alt, f'repaired url from {release.url}'
        tried.append(f'{alt}: unusable')
    return None, None, '; '.join(tried)


# A release page that is only a headline and a "Download" link to the PDF:
# Red Canyon's Wix pages hold 760 characters of menu, title and date, and
# the release is the PDF beside them. Every fetch ended 'short' and Socrates
# could not say what the drill results were (2026-11-22).
MAX_LINKED_PDFS = 3
LINKED_PDF_TITLE_MATCH = 0.7
_LINKED_PDF_HEAD_CHARS = 6000


def _same_site(host_a: str, host_b: str) -> bool:
    strip = lambda h: h.lower()[4:] if h.lower().startswith('www.') else h.lower()  # noqa: E731
    return bool(host_a) and strip(host_a) == strip(host_b)


def linked_pdf_urls(html, page_url: str) -> List[str]:
    """The PDFs a release page links on its own host, in page order, links
    in the page's navigation, header and footer left out."""
    from urllib.parse import urljoin, urlparse
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, 'html.parser')
    for tag in soup(['nav', 'header', 'footer']):
        tag.decompose()
    host = urlparse(page_url).netloc
    out: List[str] = []
    for a in soup.find_all('a', href=True):
        url = urljoin(page_url, a['href'].strip())
        p = urlparse(url)
        if p.scheme not in ('http', 'https') or not p.path.lower().endswith('.pdf'):
            continue
        if not _same_site(p.netloc, host):
            continue
        if url not in out:
            out.append(url)
    return out


def pdf_is_the_release(title: str, pdf_text: str) -> bool:
    """The PDF opens with the release's headline: at least
    LINKED_PDF_TITLE_MATCH of the title's words (4+ characters) are among the
    first words of the PDF. A title with fewer than four such words proves
    nothing either way and is refused."""
    import re
    from urllib.parse import unquote
    words = {w for w in re.findall(r'[a-z0-9]+', unquote(title or '').lower()) if len(w) >= 4}
    if len(words) < 4:
        return False
    head = set(re.findall(r'[a-z0-9]+', (pdf_text or '')[:_LINKED_PDF_HEAD_CHARS].lower()))
    return len(words & head) / len(words) >= LINKED_PDF_TITLE_MATCH


def _try_linked_pdf(release, processor, proxy_url: str = '') -> Tuple[Optional[str], str]:
    """(text, note) from the PDF the release's page links to, when the page
    itself holds no body; (None, why not) otherwise. The PDF must be on the
    page's own host, open with the release's headline and pass the same
    checks as any body."""
    from core.financing_extraction import (
        ExtractionError, fetch_page, fetch_release_text, is_binary_payload, is_pdf_payload,
    )
    try:
        final_url, content_type, body = _through(fetch_page, release.url, proxy_url)
    except ExtractionError as exc:
        return None, f'linked pdf: {str(exc)[:80]}'
    except Exception as exc:  # DNS, TLS, timeouts, 4xx
        return None, f'linked pdf: {type(exc).__name__}'
    if is_pdf_payload(content_type, body) or is_binary_payload(content_type, body):
        return None, ''
    candidates = linked_pdf_urls(body, final_url)
    if not candidates:
        return None, ''
    tried = []
    for pdf_url in candidates[:MAX_LINKED_PDFS]:
        try:
            text = _through(fetch_release_text, pdf_url, proxy_url)
        except ExtractionError as exc:
            tried.append(f'{pdf_url}: {str(exc)[:60]}')
            continue
        except Exception as exc:
            tried.append(f'{pdf_url}: {type(exc).__name__}')
            continue
        if not pdf_is_the_release(release.title, text):
            tried.append(f'{pdf_url}: not this headline')
            continue
        reason = processor._body_rejection('news_release', release.id, release.company, release.title, text)
        if reason is None:
            return text, f'pdf linked from the page: {pdf_url}'
        tried.append(f'{pdf_url}: {reason}')
    return None, 'linked pdf: ' + '; '.join(tried)


def fetch_and_store_body(release, allow_browser: bool = False, embed: bool = True,
                         count_attempt: bool = True, override_verdict: bool = False) -> str:
    """Fetch one release's body, store it, chunk and embed it. Returns the
    body_status written. Safe to call on a row that already has text: the
    text is replaced only by a usable fetch, and chunks are rebuilt.

    A summariser verdict (the page is not the release) refuses the row
    without a fetch, unless ``override_verdict``: an admin's retry of that
    one release on /admin/news-bodies. A usable body stored that way clears
    the verdict."""
    from core.news_summaries import BODY_REJECTED_MARKS
    from mcp_servers.news_content_processor import NewsContentProcessor

    if release.summary_model in BODY_REJECTED_MARKS and not override_verdict:
        _record(release, 'rejected', 'summariser marked the page as not the release', count_attempt)
        return 'rejected'
    if not release.url:
        _record(release, 'error', 'no url', count_attempt)
        return 'error'

    from mcp_servers.egress_proxy import proxy_url_for
    proxy_url = proxy_url_for(release.company, 'release body')
    text, note = fetch_release_body(release.url, allow_browser, proxy_url)
    if note.startswith('unsafe:'):
        _record(release, 'unsafe', note, count_attempt)
        return 'unsafe'

    processor = NewsContentProcessor()
    reason = processor._body_rejection('news_release', release.id, release.company, release.title, text)
    if reason == 'short':
        # The page may be a headline and a link to the release as a PDF.
        pdf_text, pdf_note = _try_linked_pdf(release, processor, proxy_url)
        if pdf_text is not None:
            text, note, reason, pdf_note = pdf_text, pdf_note, None, ''
    else:
        pdf_note = ''
    if reason:
        status = _REASON_TO_STATUS.get(reason, 'error')
        if status == 'short' and not (text or '').strip():
            # Nothing readable came back. The browser's verdict, when it
            # ran, is the more specific one; a plain transport failure is
            # retryable.
            lowered = note.lower()
            if 'not found' in lowered or '404 client error' in lowered:
                status = 'not_found'          # the site itself says the page is gone
            elif 'challenge' in lowered:
                status = 'challenge'
            elif note not in ('plain', 'browser'):
                status = 'error'
        if status == 'not_found':
            # The page is gone at this URL. Most such rows are the crawl's
            # own doing: a path-relative link resolved against the homepage
            # (/<slug> for /news/<slug>) or a bare host that now redirects
            # to www. Try the same slug where the site keeps its releases
            # before calling the release lost.
            alt_text, alt_url, alt_note = _try_alternates(release, processor, proxy_url)
            if alt_text is not None:
                set_release_url(release, alt_url)
                text, note, reason = alt_text, alt_note, None
            else:
                note = f'{note}; alternates: {alt_note}' if alt_note else note
        if reason:
            if pdf_note:
                note = f'{note}; {pdf_note}'
            _record(release, status, f'{reason}; {note}', count_attempt)
            return status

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
        # The text is the point; vectors can follow on the nightly embed run,
        # which reads stored text without a fetch.
        from core.models import NewsRelease
        NewsRelease.objects.filter(id=release.id).update(full_text=processor._sanitize_text(text))
    release.full_text = text
    _clear_verdict(release)
    _record(release, 'stored', f'{len(text)} chars via {note}' + ('' if stored_by_processor else ', not embedded'), count_attempt)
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
    from core.models import NewsRelease
    if url and url != release.url:
        set_release_url(release, url)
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
            count_attempt=False)
    return ''


def missing_body_queryset(days: int = 30, company_id: Optional[int] = None, include_final: bool = False):
    """Releases inside the window with no stored text that may still be
    fetched: not tried, or a retryable outcome under the attempt cap."""
    from datetime import timedelta
    from core.models import NewsRelease
    from django.db.models import Q
    qs = NewsRelease.objects.filter(
        release_date__gte=timezone.localtime().date() - timedelta(days=days),
        full_text='',
    ).exclude(url='')
    if company_id:
        qs = qs.filter(company_id=company_id)
    if not include_final:
        qs = qs.filter(body_status__in=RETRYABLE, body_attempts__lt=MAX_ATTEMPTS)
    return qs.select_related('company').order_by('-release_date', '-id')
