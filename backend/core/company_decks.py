"""
A company's corporate presentations and fact sheets (2026-11-30).

Asked for "the highlights of the latest corporate presentation" of 1911 Gold,
Socrates said the platform could not open PDFs. The deck was on file
(Document 3288, 20 chunks), but no tool listed presentations and his prompt
said they were not stored; and it was August's deck, the site's having been
replaced on October 7. Presentations were processed once, from the link the
onboarding scrape found (the links were last touched in January and February
2026 for nearly every company; the median deck on file was 301 days old), and
the nightly discovery dropped every presentation and fact sheet it found.

This module is the one place that decides:

  * which of a site's PDF links is the company's current deck or fact sheet
    (`deck_type`, `rank_candidates`), from the nightly discovery's own crawl,
    or from a plain read of the home page and the investor pages it links
    (`find_deck_links`, for `manage.py refresh_company_decks`);
  * whether the file found is already on file (`assess`). Its SHA-256 is kept
    on its CompanyDocument row, so a deck put up again at the same address
    is noticed and an unchanged one costs nothing. A deck processed before
    the hash existed is compared by the date on its cover, and when either
    date is missing, by the age of the copy on file (`STALE_DAYS`);
  * what is written (`apply`): the CompanyDocument row, which is the profile
    header's link (an editor's link carries a publication_date and still
    wins), and a GPU job for a new or changed file. The Document already on
    file is kept, so Socrates sees each deck with its date, newest first.

PDF text for Socrates' company_web_read comes from here too (`pdf_pages`):
the text layer through pypdf, page by page, which is not the Docling run the
"never process documents on CPU" rule is about.
"""

import hashlib
import io
import logging
import re
import time
from datetime import date
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote, urljoin, urlsplit

from django.utils import timezone

logger = logging.getLogger(__name__)

# Document.document_type codes of a company's own decks. The GPU worker
# stores a fact sheet as 'fact_sheet'; 'factsheet' is the model's choice.
DECK_DOCUMENT_TYPES = ('presentation', 'fact_sheet', 'factsheet')
# CompanyDocument and DocumentProcessingJob types this module handles.
DECK_TYPES = ('presentation', 'fact_sheet')

# Pages of a PDF read for its text. A deck runs 20 to 60 slides.
PDF_MAX_PAGES = 80
# A copy on file older than this, where the file in hand cannot be compared
# with it by date, is taken to be out of date and processed again.
STALE_DAYS = 90
# Two dates within this many days are the same deck: a cover gives a month
# ("October 2026", read as the 1st), the copy on file may carry a day.
SAME_DECK_DAYS = 31
# The plain finder: pages read on a site, and the pause between them.
FINDER_MAX_PAGES = 8
FINDER_PAUSE_S = 1.0
# Candidates of one type fetched before giving up (a dead link, a page
# that is not a PDF).
CANDIDATES_TRIED = 3
# GPU seconds a job takes: medians of the completed jobs on 2026-11-30
# (394 presentations, 108 fact sheets), and the droplet's price.
GPU_SECONDS = {'presentation': 46, 'fact_sheet': 9}
GPU_DOLLARS_PER_HOUR = 1.57

# The usual addresses of a deck page, read after the pages the home page links.
CONVENTIONAL_PATHS = (
    '/investors/presentations/', '/investors/presentation/', '/presentations/',
    '/presentation/', '/investors/corporate-presentation/', '/corporate-presentation/',
    '/investors/', '/investor-relations/',
)

_FACT_SHEET = re.compile(r'\bfact ?sheets?\b')
# "Corpdeck" is one word on Aston Bay's link (2026-11-30).
_PRESENTATION = re.compile(r'\bpresentations?\b|\b(?:corp|corporate|investor|company)?decks?\b')
# Words that make a PDF something else whatever else it says.
_NOT_A_DECK = re.compile(
    # No \b before 43: "NI43 101" (SLR's Galway MRE, taken for a deck 2026-11-30).
    r'(?<!\d)43 ?101(?!\d)|\btechnical report\b|\bmre\b|\bnews release\b|\bpress release\b'
    r'|\bfinancial statements?\b|\bmd ?& ?a\b|\bcircular\b|\bproxy\b'
    r'|\bannual report\b|\bannual information form\b|\baif\b|\besg\b|\bsustainability report\b'
    # Firefox Gold's presentations page lists its statements as "Financials"
    # (20180630_FireFox_Gold_Corp_FS_SEDAR.pdf).
    r'|\bfinancials?\b|\bfs\b|\bmda\b')
_CORPORATE = re.compile(r'\b(?:corporate|corp|investor|company)\b')
# A page worth reading for deck links: its link text or address.
_INVESTOR_PAGE = re.compile(
    r'\bpresentations?\b|\binvestors?\b|\bfact ?sheets?\b|\bshareholders?\b|\bresources\b'
    r'|\bdownloads?\b|\bmedia\b|\bdocuments\b|\bir\b')
_PAGE_SUFFIXES = ('.jpg', '.jpeg', '.png', '.gif', '.svg', '.webp', '.css', '.js', '.zip',
                  '.mp4', '.mp3', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx')


class NotAPdf(Exception):
    """The address answered, with something other than a PDF."""


def _words(*parts) -> str:
    """Lower-case words of link texts and addresses ('Corp-Presentation_2026'
    -> 'corp presentation 2026'); '&' kept for MD&A."""
    joined = ' '.join(unquote(p or '') for p in parts).lower()
    return ' '.join(t for t in re.split(r'[^a-z0-9&]+', joined) if t)


def deck_type(text: str, url: str = '') -> Optional[str]:
    """'presentation', 'fact_sheet' or None, from a link's words and path."""
    words = _words(text, urlsplit(url or '').path)
    if _NOT_A_DECK.search(words):
        return None
    if _FACT_SHEET.search(words) or 'factsheet' in words:
        return 'fact_sheet'
    if _PRESENTATION.search(words):
        return 'presentation'
    return None


# Jev on a candidate whose own words name no deck (2026-12-08, the Jev
# audit's document-kind item): a PDF on a page read as a deck page is taken
# as a deck unless _NOT_A_DECK, and the discovery's crawl types links on its
# own. Of the 980 decks and fact sheets on file, Jev's content reading (the
# calibrated tech_doc_decisions question) put 10 surely elsewhere; 84 of the
# decks had come in through such words, 75 real and 9 not. Asked about the
# link alone (words and file name), Jev read 7 of the 9 as something else at
# 0.98-1.00 (a privacy policy, purchase-order terms, notices of meeting, an
# Appendix 5B, a release, an MRE) and no real deck above 0.94 (55 North's
# "2025 09 fff cp", Solstice's "technical update level plans"), hence 0.95
# (JEV['DECK_LINK_REFUSE']). c:/tmp/decisions/jev_audit_2026_12_08/
# deck_content_replay.py and deck_link_replay.py.
LINK_KINDS = {
    'deck': "A corporate, investor or conference presentation (slide deck) or a fact sheet.",
    'news_release': "A news or press release, including one about a presentation or a conference.",
    'filing_or_meeting_paper': ("Financial statements, an MD&A, a quarterly or cash flow report, an offering "
                                "document, a notice of meeting, a circular, a form of proxy or another "
                                "regulatory filing."),
    'technical_report': "A technical report, resource estimate or economic study.",
    'map_or_figure': "A map, figure, drill plan or section.",
    'other': "Anything else: a policy, terms and conditions, a form, a newsletter.",
}
LINK_INSTRUCTIONS = ("On a company's presentations or investor page, a PDF is linked with the words "
                     "`link_text`; the file is `filename`. What is the linked document?")


def jev_refuses_link(company, title: str, url: str) -> str:
    """'' to take the candidate, or why not: Jev reads a link whose own words
    name no deck as something else at JEV['DECK_LINK_REFUSE'] or more. Never
    raises; Jev unavailable takes the candidate, as before."""
    if deck_type(title or '', url):
        return ''
    try:
        from django.conf import settings
        from typesafe_sdk import Choice

        from core import jev
        if not jev.is_enabled() or jev.breaker_open():
            return ''
        response = jev.ask({'company': jev.company_label(company), 'link_text': title or '',
                            'filename': unquote(urlsplit(url).path.rsplit('/', 1)[-1])},
                           {'kind': Choice(instructions=LINK_INSTRUCTIONS, criteria=dict(LINK_KINDS))},
                           purpose='deck_link')
        answer = response.answers['kind'] if response is not None else None
        if answer is None:
            return ''
        kind, confidence = str(answer.choice), float(answer.confidence)
        if kind != 'deck' and confidence >= float(getattr(settings, 'JEV', {}).get('DECK_LINK_REFUSE', 0.95)):
            return f'Jev reads the link as {kind.replace("_", " ")} at {confidence:.2f}'
    except Exception:  # noqa: BLE001 - the candidate is taken as before
        logger.debug('[DECKS] Jev link check failed for %s', url, exc_info=True)
    return ''


def _year(words: str) -> int:
    """The newest year the words name, counted only from last year on: an
    older year marks an old file, which must not outrank a current deck whose
    name gives no year (E3 Lithium's "Investor Day 2023", 2026-11-30)."""
    years = [int(y) for y in re.findall(r'(?<!\d)(20\d{2})(?!\d)', words)]
    newest = max(years) if years else 0
    return newest if newest >= timezone.localdate().year - 1 else 0


def rank_candidates(candidates: List[Dict]) -> List[Dict]:
    """Best first: the newest recent year the words or the address name (an
    upload folder's year counts), then a corporate or investor deck before
    an event's, then the order the site lists them in, which puts the
    current deck first on the sites read."""
    def key(c):
        words = _words(c.get('title'), urlsplit(c.get('url') or '').path)
        return (_year(words), 1 if _CORPORATE.search(words) else 0, -int(c.get('position') or 0))
    return sorted(candidates, key=key, reverse=True)


_YEAR_MONTH = re.compile(r'(?<![\d/])(20\d{2})[-_ .](0[1-9]|1[0-2])(?![-_ .]?\d)')


def name_date(title: str, url: str = '') -> Optional[date]:
    """The date a deck's link text or file name gives ("October 2026",
    2026-11-12-FWZ-Corporate-Presentation.pdf, WLF-Nov24-2026), or None. The
    latest of the readings: a name may also carry an older reference."""
    from core.document_dates import parse_date_from_text
    path = unquote(urlsplit(url or '').path)
    file_name = path.rsplit('/', 1)[-1]
    today = timezone.localdate()
    found = [parse_date_from_text(t) for t in (title or '', path, path.replace('_', ' '))]
    found = [d for d in found if d and d <= today]
    if found:
        return max(found)
    # A year and a month with no day: GT's "2026_09_GT_Corporate_Presentation"
    # (2026-11-30). Only when the name gives no fuller date ("26Feb2025-12-pm"
    # is February 26 at noon, not December), in the title and the file name
    # only, never across a '/': an upload folder's /2026/11/ is when the
    # file went up.
    for text in (title or '', file_name):
        for m in _YEAR_MONTH.finditer(text):
            try:
                found.append(date(int(m.group(1)), int(m.group(2)), 1))
            except ValueError:
                continue
    found = [d for d in found if d <= today]
    return max(found) if found else None


def deck_date(title: str, url: str, texts: List[str]) -> Optional[date]:
    """When a deck is from: the date its link text or file name gives, else
    the first date of its opening `texts` (cover_date).

    The name first: the first date on the opening pages is often one in the
    cautionary text (Fireweed's 2026-11-12 deck read 2017-05-09, Salazar's
    "Q3 2026" deck 2021-10-26; dry run of 2026-11-30). The latest date there
    was tried the same day and is worse: a deck lists milestones that were
    ahead of it when it was written and are past now (Forte's deck of
    2025-11-04 read 2026-06-30)."""
    return name_date(title, url) or cover_date(texts)


def document_deck_date(doc) -> Optional[date]:
    """The date a processed deck's title or address gives, or None:
    backfill_document_dates dates a deck by it and otherwise reads the
    document's opening text, as for any document."""
    return name_date(doc.title or '', doc.file_url or '')


def identity(url: str) -> str:
    """The address a deck is known by: cache-buster parameters dropped (as
    report_hunter.canonical_document_url), the host without 'www.', the path
    unquoted. 1911 Gold's ...corporate-presentation.pdf?v=123005 and ?v=083102
    are one address."""
    from mcp_servers.report_hunter import canonical_document_url
    p = urlsplit(canonical_document_url(url or ''))
    host = (p.hostname or '').lower()
    if host.startswith('www.'):
        host = host[4:]
    return f'{host}{unquote(p.path)}' + (f'?{p.query}' if p.query else '')


# ---------------------------------------------------------------- PDF text

def pdf_pages(data: bytes, max_pages: int = PDF_MAX_PAGES) -> Tuple[List[str], int]:
    """(text of each page up to max_pages, the PDF's page count). The text
    layer only: a deck of slide images gives empty pages. ([], 0) for
    anything pypdf cannot open, a file cut off by a size cap included."""
    if not data or b'%PDF-' not in data[:1024]:
        return [], 0
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        total = len(reader.pages)
        texts = []
        for page in reader.pages[:max_pages]:
            try:
                texts.append(re.sub(r'[ \t]+', ' ', page.extract_text() or '').strip())
            except Exception:  # noqa: BLE001 - one bad page is not the deck
                texts.append('')
        return texts, total
    except Exception as exc:  # noqa: BLE001
        logger.info('[DECKS] pypdf could not read a PDF: %s', str(exc)[:120])
        return [], 0


def pages_text(texts: List[str]) -> str:
    """The pages joined, each under a '[Page N]' line so a slide can be cited."""
    return '\n\n'.join(f'[Page {i}]\n{t}' for i, t in enumerate(texts, 1) if t)


def cover_date(texts: List[str]) -> Optional[date]:
    """The date a deck's first two pages give ("October 2026", "November 7,
    2026"), or None. A month alone is read as its first day."""
    from core.document_dates import parse_date_from_body
    parsed, _how = parse_date_from_body('\n'.join(texts[:2]))
    return parsed


def fetch_pdf(url: str, proxy_url: str = '', fetch: Optional[Callable] = None) -> Tuple[str, bytes]:
    """(final URL, bytes) of a PDF, SSRF-checked and capped at 25 MB (a cut
    file still hashes; its text may not read). Raises NotAPdf, or the
    fetch's own errors."""
    from core.financing_extraction import PDF_MAX_BYTES, fetch_page, is_pdf_payload
    final_url, content_type, body = (fetch or fetch_page)(url, pdf_max_bytes=PDF_MAX_BYTES,
                                                          proxy_url=proxy_url)
    if not is_pdf_payload(content_type, body):
        raise NotAPdf(f'{content_type or "no content type"}, {len(body or b"")} bytes')
    return final_url, body


# ------------------------------------------------------------ on file

def newest_first(documents) -> List:
    """Documents newest first: by their date, else the day they were processed."""
    return sorted(documents, key=lambda d: (d.document_date or d.created_at.date(), d.created_at),
                  reverse=True)


def stored_copies(company_id: int, url: str, documents=None) -> List:
    """The company's processed decks and fact sheets at this address, newest first."""
    from core.models import Document
    if documents is None:
        documents = Document.objects.filter(company_id=company_id, document_type__in=DECK_DOCUMENT_TYPES)
    target = identity(url)
    return newest_first([d for d in documents if identity(d.file_url) == target])


def current_links(company) -> Dict[str, object]:
    """{type: CompanyDocument} the profile header shows for each deck type:
    the same order as CompanyListSerializer._latest_doc."""
    from django.db.models import F
    out = {}
    for doc_type in DECK_TYPES:
        row = company.scraped_documents.filter(document_type=doc_type).order_by(
            '-is_latest', F('publication_date').desc(nulls_last=True),
            F('year').desc(nulls_last=True), '-created_at').first()
        if row is not None:
            out[doc_type] = row
    return out


# ------------------------------------------------------------- the finder

def find_deck_links(company, fetch: Optional[Callable] = None, pause: float = FINDER_PAUSE_S,
                    max_pages: int = FINDER_MAX_PAGES,
                    start_pages: Optional[List[str]] = None) -> Tuple[List[Dict], List[str]]:
    """Deck and fact-sheet PDFs linked from the company's home page, the
    pages on its site the home page links as presentations or investor
    pages, and the usual addresses, read plainly (no browser): (candidates,
    pages read). A candidate: url, title, type, source_page, position.

    `start_pages` are read first: a deck link on file that is a page, not a
    PDF. A PDF on a page that is itself a deck page (its address or the
    link that led to it says presentation or fact sheet) is taken as that
    page's kind when its own words say nothing: Aston Bay's presentations
    page names its deck "Aston Bay Corpdeck_Jan2026_reduced"."""
    from bs4 import BeautifulSoup

    from core.financing_extraction import fetch_page
    from mcp_servers.egress_proxy import proxy_url_for

    fetch = fetch or fetch_page
    site = (company.website or '').strip()
    if not site:
        return [], []
    if '://' not in site:
        site = 'https://' + site
    root = urlsplit(site)
    host = (root.hostname or '').lower()
    if not host:
        return [], []
    bare = host[4:] if host.startswith('www.') else host
    hosts = {bare, 'www.' + bare}
    base = f'{root.scheme or "https"}://{host}'
    proxy = proxy_url_for(company, 'deck finder')

    page_kind: Dict[str, str] = {}      # identity of a page -> the deck kind its link or address says
    starts = [p for p in (start_pages or []) if (urlsplit(p).hostname or '').lower() in hosts]
    for p in starts:
        page_kind[identity(p).rstrip('/')] = deck_type('', p) or 'presentation'
    queue = starts + [base + '/']
    extra = [base + p for p in CONVENTIONAL_PATHS]
    seen_pages = set()
    read: List[str] = []
    candidates: List[Dict] = []
    seen_files = set()
    attempts = 0
    while (queue or extra) and len(read) < max_pages and attempts < max_pages + 6:
        page = queue.pop(0) if queue else extra.pop(0)
        key = identity(page).rstrip('/')
        if key in seen_pages:
            continue
        seen_pages.add(key)
        attempts += 1
        if attempts > 1 and pause:
            time.sleep(pause)
        try:
            final_url, content_type, body = fetch(page, proxy_url=proxy)
        except Exception as exc:  # noqa: BLE001 - a dead page is not the site
            logger.debug('[DECKS] %s: %s', page, exc)
            continue
        if (urlsplit(final_url).hostname or '').lower() not in hosts:
            continue
        if b'%PDF-' in (body or b'')[:1024] or 'pdf' in (content_type or ''):
            # A page link that answers with the file itself.
            kind, ident = page_kind.get(key) or deck_type('', final_url), identity(final_url)
            if kind and ident not in seen_files:
                seen_files.add(ident)
                candidates.append({'url': final_url, 'title': unquote(urlsplit(final_url).path.rsplit('/', 1)[-1]),
                                   'type': kind, 'source_page': page, 'position': len(candidates)})
            continue
        if 'html' not in (content_type or 'html'):
            continue
        seen_pages.add(identity(final_url).rstrip('/'))
        read.append(final_url)
        this_kind = (page_kind.get(key) or page_kind.get(identity(final_url).rstrip('/'))
                     or deck_type('', final_url))
        soup = BeautifulSoup(body, 'html.parser')
        deck_pages, investor_pages = [], []
        for a in soup.find_all('a', href=True):
            href = urljoin(final_url, a['href'].strip())
            p = urlsplit(href)
            if p.scheme not in ('http', 'https'):
                continue
            text = a.get_text(' ', strip=True) or a.get('title') or a.get('aria-label') or ''
            kind = deck_type(text, href)
            if '.pdf' in href.lower():
                ident = identity(href)
                if not kind and this_kind and not _NOT_A_DECK.search(_words(text, p.path)):
                    kind = this_kind
                if kind and ident not in seen_files:
                    seen_files.add(ident)
                    candidates.append({'url': p._replace(fragment='').geturl(),
                                       'title': (text or unquote(p.path.rsplit('/', 1)[-1]))[:300],
                                       'type': kind, 'source_page': final_url,
                                       'position': len(candidates)})
                continue
            if (p.hostname or '').lower() not in hosts or p.path.lower().endswith(_PAGE_SUFFIXES):
                continue
            target = p._replace(fragment='').geturl()
            if kind:
                deck_pages.append(target)
                page_kind.setdefault(identity(target).rstrip('/'), kind)
            elif _INVESTOR_PAGE.search(_words(text, p.path)):
                investor_pages.append(target)
        # A page the links call a presentation is read before an investor page.
        for target in deck_pages + investor_pages:
            if identity(target).rstrip('/') not in seen_pages and target not in queue:
                queue.append(target)
    return candidates, read


# ---------------------------------------------------------- the decision

def assess(company, doc_type: str, url: str, title: str, body: bytes, source_page: str = '') -> Dict:
    """What to do with a deck in hand. Reads the database, writes nothing.

    action: 'new' (not on file), 'changed' (on file at that address, another
    file now), 'unchanged', 'queued_already' (a job is waiting), or
    'cancelled_before' (a person cancelled this address's job). The first
    two queue a GPU job when applied; every action records the hash."""
    from core.models import CompanyDocument, DocumentProcessingJob
    from mcp_servers.report_hunter import canonical_document_url

    sha = hashlib.sha256(body).hexdigest()
    texts, _total = pdf_pages(body, max_pages=2)
    cover = cover_date(texts)
    dated = deck_date(title, url, texts)
    ident = identity(url)
    rows = list(CompanyDocument.objects.filter(company=company, document_type__in=DECK_TYPES))
    at_address = next((r for r in rows if identity(r.source_url) == ident), None)
    copies = stored_copies(company.id, url)
    newest = copies[0] if copies else None
    out = {
        'company_id': company.id, 'company': company.name, 'type': doc_type, 'url': url,
        'title': (title or '')[:300], 'source_page': source_page, 'sha256': sha, 'bytes': len(body),
        'cover_date': cover.isoformat() if cover else None,
        'deck_date': dated.isoformat() if dated else None,
        'stored_document_id': newest.id if newest else None,
        'stored_date': newest.document_date.isoformat() if newest and newest.document_date else None,
        'stored_on': newest.created_at.date().isoformat() if newest else None,
    }

    forms = {url, canonical_document_url(url)} | {d.file_url for d in copies}
    last_job = DocumentProcessingJob.objects.filter(url__in=forms).order_by('-created_at').first()
    if last_job is not None and last_job.status in ('pending', 'processing'):
        return {**out, 'action': 'queued_already', 'reason': f'job {last_job.id} is {last_job.status}'}

    # The hash is recorded when a job is queued, so a file whose job failed
    # is not queued again on every visit; a changed file is.
    same_file = next((r for r in rows if r.content_sha256 == sha), None)
    if same_file is not None:
        reason = f'the file recorded on row {same_file.id}'
        if newest is None and last_job is not None:
            reason += f'; its job {last_job.id} is {last_job.status}'
        return {**out, 'action': 'unchanged', 'reason': reason}

    if last_job is not None and last_job.status == 'cancelled' and newest is None:
        return {**out, 'action': 'cancelled_before',
                'reason': f'job {last_job.id} was cancelled: {(last_job.error_message or "no reason")[:120]}'}

    if newest is None:
        return {**out, 'action': 'new', 'reason': 'no copy on file at this address'}

    if at_address is not None and at_address.content_sha256:
        return {**out, 'action': 'changed', 'reason': 'another file than the one recorded at this address'}

    # On file from before the hash existed: by the dates, else by its age.
    stored = newest.document_date
    if dated and stored:
        if (dated - stored).days > SAME_DECK_DAYS:
            return {**out, 'action': 'changed', 'reason': f'deck dated {dated}, after the copy on file ({stored})'}
        return {**out, 'action': 'unchanged', 'reason': f'deck dated {dated}, copy on file {stored}'}
    age = (timezone.now() - newest.created_at).days
    if age > STALE_DAYS:
        return {**out, 'action': 'changed',
                'reason': f'copy on file processed {age} days ago and the dates do not compare'}
    return {**out, 'action': 'unchanged', 'reason': f'copy on file processed {age} days ago'}


QUEUING_ACTIONS = ('new', 'changed')


def apply(company, decision: Dict) -> Optional[int]:
    """Write a decision: the CompanyDocument row with the file's hash, and a
    GPU job for a new or changed file. Returns the job's id, or None."""
    from django.db import transaction

    from core.models import CompanyDocument, DocumentProcessingJob

    doc_type, url = decision['type'], decision['url']
    ident = identity(url)
    when = decision.get('deck_date') or decision.get('cover_date')
    dated = date.fromisoformat(when) if when else None
    queue = decision['action'] in QUEUING_ACTIONS
    now = timezone.now()
    with transaction.atomic():
        row = next((r for r in CompanyDocument.objects.select_for_update().filter(
            company=company, document_type=doc_type) if identity(r.source_url) == ident), None)
        if row is not None:
            row.content_sha256 = decision['sha256']
            row.checked_at = now
            row.file_size_bytes = decision.get('bytes')
            row.file_format = 'pdf'
            fields = ['content_sha256', 'checked_at', 'file_size_bytes', 'file_format', 'updated_at']
            if queue:
                # The header orders undated rows by year: a replaced file
                # is this year's (or its cover's) deck.
                row.year = dated.year if dated else timezone.localdate().year
                fields.append('year')
            row.save(update_fields=fields)
        elif len(url) <= 200:   # CompanyDocument.source_url is a 200-character URLField
            CompanyDocument.objects.create(
                company=company, document_type=doc_type, source_url=url,
                title=(decision.get('title') or f'{company.name} {doc_type.replace("_", " ")}')[:500],
                year=dated.year if dated else timezone.localdate().year,
                is_latest=True, content_sha256=decision['sha256'], checked_at=now,
                file_size_bytes=decision.get('bytes'), file_format='pdf', extracted_at=now,
            )
        if not queue:
            return None
        # A plan applied later, or two runs at once: one job per file.
        if DocumentProcessingJob.objects.filter(url=url[:500], status__in=('pending', 'processing')).exists():
            return None
        job = DocumentProcessingJob.objects.create(
            url=url[:500], document_type=doc_type, company_name=company.name, status='pending')
    logger.info('[DECKS] %s: %s %s queued as job %s (%s)', company.name, decision['action'],
                doc_type, job.id, url)
    return job.id


def decide(company, candidates: List[Dict], fetch: Optional[Callable] = None,
           types=DECK_TYPES) -> Tuple[List[Dict], List[str]]:
    """For each deck type, the best candidate that answers with a PDF, and
    what to do with it: (decisions, notes on the candidates that failed)."""
    from mcp_servers.egress_proxy import proxy_url_for

    decisions, notes = [], []
    proxy = None
    oldest_year = timezone.localdate().year - 1
    for doc_type in types:
        usable = []
        for cand in candidates:
            if cand.get('type') != doc_type:
                continue
            # A file its own name dates before last year is no current deck
            # (Firefox Gold's 2018 MD&A, Lode Gold's 2024 mine list on their
            # presentations pages, 2026-11-30); a job's address holds 500.
            named = name_date(cand.get('title') or '', cand['url'])
            if named and named.year < oldest_year:
                notes.append(f"{doc_type} {cand['url']}: named {named}, too old for a current deck")
            elif len(cand['url']) > 500:
                notes.append(f"{doc_type} {cand['url'][:120]}...: address over 500 characters")
            else:
                usable.append(cand)
        ranked = rank_candidates(usable)
        tried = 0
        for cand in ranked:
            if tried >= CANDIDATES_TRIED:
                break
            refused = jev_refuses_link(company, cand.get('title') or '', cand['url'])
            if refused:
                notes.append(f"{doc_type} {cand['url']}: {refused}")
                continue
            tried += 1
            if proxy is None:
                proxy = proxy_url_for(company, 'deck fetch')
            try:
                final_url, body = fetch_pdf(cand['url'], proxy_url=proxy, fetch=fetch)
            except Exception as exc:  # noqa: BLE001 - try the next candidate
                notes.append(f"{doc_type} {cand['url']}: {type(exc).__name__}: {str(exc)[:100]}")
                continue
            # The address as found: a CDN may serve a cached older file
            # without its cache-buster, so the job fetches what was hashed.
            decisions.append(assess(company, doc_type, cand['url'], cand.get('title', ''), body,
                                    cand.get('source_page', '')))
            break
    return decisions, notes


def refresh_company(company, fetch: Optional[Callable] = None, pause: float = FINDER_PAUSE_S,
                    types=DECK_TYPES) -> Dict:
    """The plain finder's candidates, the header's links where the site gave
    none of a type, and a decision per type. Writes nothing. A header link
    that is a page (Aston Bay's is its presentations page) is read first by
    the finder, not fetched as a PDF."""
    links = current_links(company)
    page_links = [row.source_url for row in links.values()
                  if row.source_url and '.pdf' not in row.source_url.lower()]
    candidates, pages = find_deck_links(company, fetch=fetch, pause=pause, start_pages=page_links)
    found_types = {c['type'] for c in candidates}
    for doc_type, row in links.items():
        if doc_type not in found_types and row.source_url and row.source_url not in page_links:
            candidates.append({'url': row.source_url, 'title': row.title, 'type': doc_type,
                               'source_page': 'the link on file', 'position': len(candidates)})
    decisions, notes = decide(company, candidates, fetch=fetch, types=types)
    return {'company_id': company.id, 'company': company.name, 'pages_read': pages,
            'candidates': len(candidates), 'decisions': decisions, 'notes': notes}


def refresh_from_crawl(company, documents: List[Dict], apply_changes: bool,
                       fetch: Optional[Callable] = None) -> List[Dict]:
    """The nightly discovery's decks and fact sheets (crawl_company_website
    dicts: url, title, link_text, source_page, document_type), newest first
    as the discovery sorted them: a decision per type, applied unless
    `apply_changes` is false. Each decision carries the job id it queued."""
    candidates = []
    for doc in documents:
        doc_type = doc.get('document_type')
        title = doc.get('title') or doc.get('link_text') or ''
        if doc_type not in DECK_TYPES or not doc.get('url'):
            continue
        if _NOT_A_DECK.search(_words(title, doc.get('link_text'), urlsplit(doc['url']).path)):
            continue
        candidates.append({'url': doc['url'], 'title': title, 'type': doc_type,
                           'source_page': doc.get('source_page') or '', 'position': len(candidates)})
    decisions, notes = decide(company, candidates, fetch=fetch)
    for note in notes:
        logger.info('[DECKS] %s: not read: %s', company.name, note)
    for decision in decisions:
        decision['job_id'] = apply(company, decision) if apply_changes else None
        logger.info('[DECKS] %s: %s %s%s: %s (%s)', company.name, decision['type'], decision['action'],
                    f" -> job {decision['job_id']}" if decision.get('job_id') else '',
                    decision['reason'], decision['url'])
    return decisions


def gpu_estimate(decisions: List[Dict]) -> Tuple[int, float]:
    """(GPU seconds, dollars) for the decisions that queue a job."""
    seconds = sum(GPU_SECONDS.get(d['type'], 46) for d in decisions if d['action'] in QUEUING_ACTIONS)
    return seconds, round(seconds / 3600 * GPU_DOLLARS_PER_HOUR, 2)
