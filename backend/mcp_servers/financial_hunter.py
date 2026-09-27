"""
Calendar-driven hunter for annual reports and quarterly financial statements.

The technical-report hunter (report_hunter.py) is target-directed: a news
release says a report exists, and the hunter looks for that one document. This
module is its counterpart for financial disclosure, which needs no
announcement to predict. Every reporting issuer files, on a fixed calendar:

  * annual audited financial statements plus annual MD&A, within 120 days of
    the fiscal year-end for a venture issuer (90 for non-venture);
  * interim (quarterly) financial statements plus interim MD&A for Q1-Q3,
    within 60 days of the quarter-end for a venture issuer (45 for non-venture).

Almost every junior on this platform is a venture issuer, so the longer
deadlines are used; a non-venture issuer's filing simply turns up early.

What this module does, per company:

  1. Find the page(s) on the company's website where the statements live —
     the last page that yielded documents first, then investor-relations
     pages whose link text mentions financials, then a short list of
     conventional paths.
  2. Pull every PDF / download-handler link off those pages together with
     the text around it. On these pages the period is frequently NOT in the
     link ("Financial Statements", "MD&A") but in the row or heading above
     it ("Q2 2026", "For the six months ended June 30, 2026"), so each
     candidate carries the enclosing row and the nearest preceding heading.
  3. Classify each candidate: what kind of document (statements, MD&A, glossy
     annual report, AIF), annual or interim, and which period it covers.
  4. Decide when to come back: the deadline for the next period's filing,
     with a backoff once that deadline has passed without a new document.

The company website is the only source searched. SEDAR+ is not fetched (see
docs/FINANCIAL_DOCUMENTS_PIPELINE.md for why); a page that links only to
SEDAR+ is recorded as such so it is not re-swept every night. Issuers here
are Canadian (TSX, TSX-V, CSE) reporting under NI 51-102 in Canadian dollars;
the vocabulary is the Canadian one — financial statements, MD&A, AIF.
"""

import asyncio
import calendar
import logging
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from .report_hunter import (
    _fetch,
    canonical_document_url,
    head_size_mb,
    is_safe_candidate_url,
    normalize_url,
)

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------
# Calendar (NI 51-102, venture-issuer deadlines)
# --------------------------------------------------------------------------

# Venture issuers (TSX-V, CSE) get 120 / 60 days; a TSX-listed issuer is a
# non-venture issuer with 90 / 45. Anything not on the TSX — including the
# few foreign listings — is scheduled on the venture calendar, where late is
# the safe error.
ANNUAL_FILING_DAYS = 120
INTERIM_FILING_DAYS = 60
NON_VENTURE_ANNUAL_FILING_DAYS = 90
NON_VENTURE_INTERIM_FILING_DAYS = 45


def is_venture_issuer(exchange: Optional[str]) -> bool:
    return (exchange or '').lower() != 'tsx'
# Filed on SEDAR+ on the deadline does not mean posted to the website the same
# day; the site is the only place searched.
FILING_GRACE_DAYS = 10

# Once the deadline plus grace has passed with nothing new, wait this long
# between visits, indexed by consecutive misses. After the last entry the
# company is marked exhausted for that period and rolls forward to the next.
MISS_BACKOFF_DAYS = [3, 7, 14, 21, 30, 45]
MAX_MISSES = len(MISS_BACKOFF_DAYS)

# Every active company is revisited at least this often regardless of the
# calendar: restated filings, late postings and site redesigns all happen.
ROUTINE_RECRAWL_DAYS = 90
# A site with no financials page is checked again after this long.
NO_PAGE_RETRY_DAYS = 60
# A SEDAR-only site is re-checked less often still.
SEDAR_ONLY_RETRY_DAYS = 120

# Statements whose period ended within this many years are queued to the GPU;
# older ones are catalogued as 'archived' and can be queued by hand.
BACKFILL_YEARS = 3

# Classification score at or above which a candidate is catalogued at all,
# and at which it may be queued.
CATALOGUE_THRESHOLD = 45
QUEUE_THRESHOLD = 60

# A quarterly statement is 0.2-3 MB; a glossy annual report can run 30 MB.
# Above this the file is almost certainly not a filing (or is a scan we
# should not spend GPU time on).
MAX_QUEUE_SIZE_MB = 80.0

# --------------------------------------------------------------------------
# Classification
# --------------------------------------------------------------------------

_KIND_FS = re.compile(
    r'financial\s+statements?|'
    r'consolidated\s+statements?|'
    r'(?<![a-z])(?:interim|annual|audited|unaudited)\s+(?:condensed\s+)?(?:consolidated\s+)?statements?|'
    r'(?<![a-z0-9])f\.?\s?/?s\.?(?![a-z0-9])|'
    r'(?<![a-z])fin(?:ancial)?[\s_-]*stmts?(?![a-z])|'
    r'(?<![a-z])financials(?![a-z])',
    re.IGNORECASE,
)
_KIND_MDA = re.compile(
    r"md\s*&\s*a|md&amp;a|(?<![a-z])mda(?![a-z])|(?<![a-z])md\s*and\s*a(?![a-z])|"
    r"management'?s?\s+discussion",
    re.IGNORECASE,
)
_KIND_ANNUAL_REPORT = re.compile(r'annual\s+report(?!\s+on\s+form)', re.IGNORECASE)
_KIND_AIF = re.compile(
    r'annual\s+information\s+form|(?<![a-z])aif(?![a-z])', re.IGNORECASE,
)
_ANNUAL_HINT = re.compile(
    r'(?<![a-z])(?:annual|audited|year[\s-]+ended|years?\s+ended|fiscal\s+year|'
    r'fy\s?\d{2,4}|twelve\s+months|12\s+months|year[\s-]+end)(?![a-z])',
    re.IGNORECASE,
)
_INTERIM_HINT = re.compile(
    r'(?<![a-z])(?:interim|quarterly|quarter|q[1-3](?![a-z0-9])|'
    r'(?:three|six|nine|3|6|9)[\s-]+months?|unaudited|condensed|'
    r'first\s+quarter|second\s+quarter|third\s+quarter)(?![a-z])',
    re.IGNORECASE,
)

# Anything that reads as a technical report, presentation, news release or
# corporate-governance document is not a financial filing, whatever else the
# text says. Symmetric to report_hunter._NEGATIVE_HINT.
_NEGATIVE_HINT = re.compile(
    r'ni\s*43-?101|43-101|technical\s+report|feasibility|preliminary\s+economic|'
    r'resource\s+estimate|presentation|fact\s*sheet|corporate\s+deck|'
    r'news\s+release|press\s+release|information\s+circular|(?<![a-z])proxy(?![a-z])|'
    r'notice\s+of\s+(?:annual|special|meeting)|(?<![a-z])agm(?![a-z])|'
    r'code\s+of\s+(?:conduct|ethics)|charter|whistleblower|'
    r'(?<![a-z])esg(?![a-z])|sustainability\s+report|'
    r'(?<![a-z0-9])nr(?![a-z0-9])',
    re.IGNORECASE,
)

_SEDAR_HOSTS = ('sedarplus.ca', 'sedar.com', 'sec.gov', 'edgar-online.com',
                'asx.com.au', 'londonstockexchange.com')

_MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
_MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
_MONTHS['sept'] = 9

_MONTH_NAME = r'(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|' \
              r'aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'

# "June 30, 2026", "June 30 2026", "Jun-30-2026", "Jun_30_2026"
_DATE_MDY = re.compile(
    rf'(?<![a-z]){_MONTH_NAME}[\s._-]*(\d{{1,2}})(?:st|nd|rd|th)?[\s,._-]*((?:19|20)\d{{2}})(?!\d)',
    re.IGNORECASE,
)
# "30 June 2026", "30-Jun-2026", "30th June, 2026"
_DATE_DMY = re.compile(
    rf'(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?[\s._-]*{_MONTH_NAME}[\s,._-]*((?:19|20)\d{{2}})(?!\d)',
    re.IGNORECASE,
)
# "2026-06-30", "2026_06_30", "2026.06.30", "20260630"
_DATE_ISO = re.compile(r'(?<!\d)((?:19|20)\d{2})[._-]?(0[1-9]|1[0-2])[._-]?(0[1-9]|[12]\d|3[01])(?!\d)')
# "30-Jun-26"
_DATE_DMY_SHORT = re.compile(
    rf'(?<!\d)(\d{{1,2}})[\s._-]*{_MONTH_NAME}[\s._-]*(\d{{2}})(?!\d)', re.IGNORECASE,
)
# "09292021" — eight digits, month first (North American filenames).
_DATE_MDY_DIGITS = re.compile(r'(?<!\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])((?:19|20)\d{2})(?!\d)')

# Canadian interims are titled for the quarter AND the year to date — "three
# and six months ended June 30" is Q2 — so the number that names the period
# is the last one before "months ended".
_MONTHS_ENDED = re.compile(
    r'(?<![a-z])(?:(?:three|six|nine|twelve|3|6|9|12)[\s-]+and[\s-]+)?'
    r'(three|six|nine|twelve|3|6|9|12)[\s-]+months?\s+end(?:ed|ing)',
    re.IGNORECASE,
)
_YEAR_ENDED = re.compile(r'(?<![a-z])years?[\s-]+end(?:ed|ing)?(?![a-z])', re.IGNORECASE)
# Quarter labels: with the year after, with the year before, spelled out,
# and bare ("Financial Statements Q2" under a "2025" heading — the common
# per-year table layout, where the year is read separately from the row).
_QUARTER = re.compile(
    r'(?<![a-z0-9])q(?P<qa>[1-4])[\s._-]*(?:fy)?[\s._-]*(?P<ya>(?:19|20)\d{2})(?!\d)|'
    r'(?<!\d)(?P<yb>(?:19|20)\d{2})[\s._-]*(?:fy)?[\s._-]*q(?P<qb>[1-4])(?![0-9])|'
    r'(?<![a-z0-9])f(?:y)?(?P<yf>\d{2})[\s._-]*q(?P<qf>[1-4])(?![0-9])|'
    r'(?<![a-z])(?P<qw>first|second|third|fourth)\s+quarter'
    r'(?:\s+(?:of\s+)?(?:fiscal\s+)?(?P<yw>(?:19|20)\d{2}))?|'
    r'(?<![a-z0-9])q(?P<qc>[1-4])(?![0-9])',
    re.IGNORECASE,
)


def _quarter_and_year(m) -> Tuple[Optional[int], Optional[int]]:
    g = m.groupdict()
    if g.get('qa'):
        return int(g['qa']), int(g['ya'])
    if g.get('qb'):
        return int(g['qb']), int(g['yb'])
    if g.get('qf'):
        return int(g['qf']), 2000 + int(g['yf'])
    if g.get('qw'):
        return _WORD_TO_INT.get(g['qw'].lower()), int(g['yw']) if g.get('yw') else None
    if g.get('qc'):
        return int(g['qc']), None
    return None, None
_FISCAL_YEAR = re.compile(r'(?<![a-z0-9])(?:fy|fiscal)[\s._-]*((?:19|20)?\d{2})(?!\d)', re.IGNORECASE)
_BARE_YEAR = re.compile(r'(?<![\d.])((?:19|20)\d{2})(?!\d|\.\d)')
_WORD_TO_INT = {'three': 3, 'six': 6, 'nine': 9, 'twelve': 12,
                'first': 1, 'second': 2, 'third': 3, 'fourth': 4}


def _safe_date(y: int, m: int, d: int) -> Optional[date]:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _year_ok(year: Optional[int]) -> bool:
    """
    A year a live filing could carry. Filenames carry other four-digit
    numbers that look like years: 1911 Gold's own '1911-FS-Q1-2021.pdf'
    read as Q1 of fiscal 1911 until this check sent the parser on to the
    next match.
    """
    return year is None or 1995 <= year <= date.today().year + 1


def _plausible(d: Optional[date]) -> Optional[date]:
    """Reject dates outside the range a live filing could carry."""
    if d and _year_ok(d.year):
        return d
    return None


def _is_month_end(d: date) -> bool:
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _dates_in(text: str):
    """Every plausible date in the text, in order of appearance."""
    found = []
    for m in _DATE_MDY.finditer(text):
        found.append((m.start(), _plausible(_safe_date(
            int(m.group(3)), _MONTHS.get(m.group(1).lower(), 0), int(m.group(2))))))
    for m in _DATE_DMY.finditer(text):
        found.append((m.start(), _plausible(_safe_date(
            int(m.group(3)), _MONTHS.get(m.group(2).lower(), 0), int(m.group(1))))))
    for m in _DATE_ISO.finditer(text):
        found.append((m.start(), _plausible(_safe_date(
            int(m.group(1)), int(m.group(2)), int(m.group(3))))))
    for m in _DATE_DMY_SHORT.finditer(text):
        found.append((m.start(), _plausible(_safe_date(
            2000 + int(m.group(3)), _MONTHS.get(m.group(2).lower(), 0), int(m.group(1))))))
    for m in _DATE_MDY_DIGITS.finditer(text):
        found.append((m.start(), _plausible(_safe_date(
            int(m.group(3)), int(m.group(1)), int(m.group(2))))))
    return [d for _, d in sorted(found, key=lambda t: t[0]) if d]


def parse_period_end(text: str) -> Optional[date]:
    """
    The first month-end date in the text, or None.

    Reporting periods end on a month-end (NI 51-102 practice), so a
    mid-month date in a row — the posting date, the date of the auditor's
    report, an AGM date — is not a period end. Its year still reaches
    parse_period through the bare-year fallback.
    """
    return next((d for d in _dates_in(text) if _is_month_end(d)), None)


def month_end(y: int, m: int) -> date:
    return date(y, m, calendar.monthrange(y, m)[1])


# A filing posted this soon after a quarter-end cannot be for that quarter.
# Fast filers do post interims within four weeks (Blackrock Silver's Q2 MD&A
# went up 28 days after August 31), so the floor is two weeks: enough to send
# an annual MD&A posted on April 5 back to December 31 rather than March 31.
MIN_DAYS_AFTER_PERIOD_END = 14


def last_quarter_end_before(day: date, fye_month: int) -> date:
    """The latest fiscal quarter-end at least MIN_DAYS_AFTER_PERIOD_END before `day`."""
    quarter_months = {(fye_month + 3 * k - 1) % 12 + 1 for k in range(4)}
    y, m = day.year, day.month
    for _ in range(14):
        candidate = month_end(y, m)
        if m in quarter_months and (day - candidate).days >= MIN_DAYS_AFTER_PERIOD_END:
            return candidate
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return month_end(day.year, fye_month)


def fiscal_position(period_end: date, fye_month: Optional[int]) -> Tuple[int, Optional[int]]:
    """
    (fiscal_year, quarter) for a period end, given the year-end month.

    The fiscal year is named for the calendar year its year-end falls in
    (a September 2026 year-end is FY2026; its Q1 ending December 2025 is
    also FY2026). With no year-end known, the calendar year is used and the
    quarter is left None.
    """
    if not fye_month:
        return period_end.year, None
    months_after = (period_end.month - fye_month) % 12
    quarter = 4 if months_after == 0 else (months_after // 3 if months_after % 3 == 0 else None)
    fiscal_year = period_end.year if period_end.month <= fye_month else period_end.year + 1
    return fiscal_year, quarter


def _period_signals(text: str) -> Dict:
    """What one string says about the period, before any combination."""
    sig = {'period_end': None, 'quarter': None, 'year_from_quarter': None,
           'fiscal_year_label': None, 'bare_year': None, 'posting_date': None,
           'distinct_quarters': 0, 'reasons': []}
    if not text:
        return sig
    lowered = text.lower()

    all_dates = _dates_in(text)
    period_end = next((d for d in all_dates if _is_month_end(d)), None)

    # "three and six months ended June 30, 2026" names the period; "compared
    # with the year ended December 31, 2025" further down is a comparative.
    # A phrase counts only when the date right after it is the period end
    # (or when it carries no date at all).
    def _phrase_applies(match) -> bool:
        after = parse_period_end(text[match.end():match.end() + 60])
        return after is None or period_end is None or after == period_end

    months_ended = None
    m = next((m for m in _MONTHS_ENDED.finditer(lowered) if _phrase_applies(m)), None)
    if m:
        token = m.group(1)
        months_ended = _WORD_TO_INT.get(token) or int(token)
        sig['reasons'].append(f'{months_ended} months ended')
    else:
        y = next((y for y in _YEAR_ENDED.finditer(lowered) if _phrase_applies(y)), None)
        if y:
            months_ended = 12
            sig['reasons'].append('year ended')
    if period_end:
        sig['period_end'] = period_end
        sig['reasons'].append(f'period end {period_end.isoformat()}')

    # First quarter label whose year is plausible; failing that, the first
    # label with its year discarded — '1911-FS-Q1-31Mar26' is still Q1.
    parsed = [_quarter_and_year(m) for m in _QUARTER.finditer(lowered)]
    parsed = [(q, y) for q, y in parsed if q]
    with_year = [(q, y) for q, y in parsed if y and _year_ok(y)]
    sig['distinct_quarters'] = len({q for q, _ in parsed})
    if with_year:
        sig['quarter'], sig['year_from_quarter'] = with_year[0]
    elif parsed:
        sig['quarter'] = parsed[0][0]
    if sig['quarter']:
        sig['reasons'].append(f"quarter label Q{sig['quarter']}")
    if months_ended:
        sig['quarter'] = 4 if months_ended == 12 else months_ended // 3

    for fm in _FISCAL_YEAR.finditer(lowered):
        y = int(fm.group(1))
        y = y if y > 100 else 2000 + y
        if _year_ok(y):
            sig['fiscal_year_label'] = y
            sig['reasons'].append(f'fiscal year label {y}')
            break

    sig['bare_year'] = next((int(m.group(1)) for m in _BARE_YEAR.finditer(lowered)
                             if _year_ok(int(m.group(1)))), None)
    # A full date that is not a month-end is when the file was posted or
    # signed ('mda20190928.pdf', 'Mar272020MDA.pdf'). Reuses the dates found
    # above for period_end rather than re-running all 5 date regexes.
    sig['posting_date'] = next((d for d in all_dates if not _is_month_end(d)), None)
    return sig


def parse_period(text: str, fye_month: Optional[int] = None,
                 fye_day: Optional[int] = None, context: str = '') -> Dict:
    """
    Read the period a filing covers out of link text and filename, filling
    what they leave out from the row/heading context.

    The link says what the document is; the row it sits in often says when
    ("2025" as a table heading over "Financial Statements Q2"). Each signal
    — month-end date, quarter, year — is taken from the link first and from
    the context only where the link is silent, then combined once.

    Returns {'period_end', 'fiscal_year', 'fiscal_quarter', 'inferred',
    'reasons'}. fiscal_quarter is 1-3 for interims and 4 for annual. Each
    field is None when neither text says.
    """
    out = {'period_end': None, 'fiscal_year': None, 'fiscal_quarter': None,
           'inferred': False, 'reasons': []}
    own = _period_signals(text)
    ctx = _period_signals(context) if context else _period_signals('')

    def pick(key):
        if own[key] is not None:
            return own[key]
        if ctx[key] is not None:
            if 'from context' not in out['reasons']:
                out['reasons'].append('from context')
            return ctx[key]
        return None

    out['reasons'].extend(own['reasons'])
    period_end = pick('period_end')
    # A row that names several quarters is the whole listing, not this
    # link's row; its quarter label is noise.
    if ctx['distinct_quarters'] > 1:
        ctx['quarter'] = None
        ctx['year_from_quarter'] = None
    quarter = pick('quarter')
    year_from_quarter = own['year_from_quarter'] if own['quarter'] else ctx['year_from_quarter']
    fiscal_year = pick('fiscal_year_label')
    if period_end:
        out['period_end'] = period_end

    if period_end:
        fy, q_from_date = fiscal_position(period_end, fye_month)
        if quarter is None and q_from_date is not None:
            quarter = q_from_date
        if fiscal_year is None:
            if fye_month:
                fiscal_year = fy
            elif quarter and quarter != 4:
                # Fiscal year-end month implied by "Q2 ending December 31" is
                # June; that year-end is in the next calendar year.
                implied_fye = (period_end.month + (4 - quarter) * 3 - 1) % 12 + 1
                fiscal_year = period_end.year + (1 if implied_fye < period_end.month else 0)
            else:
                fiscal_year = period_end.year
    else:
        if fiscal_year is None:
            fiscal_year = year_from_quarter
        if fiscal_year is None:
            fiscal_year = pick('bare_year')
            if fiscal_year:
                out['reasons'].append(f'year {fiscal_year}')
        # Derive the period end from a quarter label plus the year-end.
        if fiscal_year and quarter and fye_month:
            end_month = (fye_month - (4 - quarter) * 3 - 1) % 12 + 1
            end_year = fiscal_year if end_month <= fye_month else fiscal_year - 1
            out['period_end'] = month_end(end_year, end_month)
            out['inferred'] = True
            out['reasons'].append('period end inferred from quarter and year-end')
        elif fye_month and own['posting_date'] and not quarter:
            # Files named by their posting date: the filing covers the last
            # fiscal quarter that closed before it was posted.
            posted = own['posting_date']
            pe = last_quarter_end_before(posted, fye_month)
            fiscal_year, quarter = fiscal_position(pe, fye_month)
            out['period_end'] = pe
            out['inferred'] = True
            out['reasons'].append(f'period end inferred from posting date {posted.isoformat()}')

    out['fiscal_year'] = fiscal_year
    out['fiscal_quarter'] = quarter
    if ctx['reasons'] and 'from context' in out['reasons']:
        out['reasons'].extend(r for r in ctx['reasons'] if r not in out['reasons'])
    return out


def classify_candidate(link_text: str, url: str, context: str = '',
                       fye_month: Optional[int] = None, fye_day: Optional[int] = None,
                       on_financials_page: bool = False) -> Dict:
    """
    Decide what a linked document is and how sure we are.

    Two haystacks are read in priority order: the link text plus the URL's
    filename (what the document calls itself), and then the surrounding row
    or heading (what the page says about it). Kind comes from the first that
    answers; period from whichever is more specific.
    """
    filename = urlparse(url or '').path.rsplit('/', 1)[-1]
    own = f'{link_text or ""} {filename.replace("%20", " ")}'
    own_norm = re.sub(r'[^a-z0-9&/]+', ' ', own.lower())
    ctx_norm = re.sub(r'[^a-z0-9&/]+', ' ', (context or '').lower())
    reasons: List[str] = []
    score = 0

    def _hit(pattern, *hays):
        return any(pattern.search(h) for h in hays if h)

    is_negative = _hit(_NEGATIVE_HINT, own, own_norm)
    if is_negative:
        reasons.append('reads as a technical/presentation/news/governance document')
        score -= 60

    has_fs = _hit(_KIND_FS, own, own_norm)
    has_mda = _hit(_KIND_MDA, own, own_norm)
    has_ar = _hit(_KIND_ANNUAL_REPORT, own, own_norm)
    has_aif = _hit(_KIND_AIF, own, own_norm)
    from_context = False
    if not (has_fs or has_mda or has_ar or has_aif):
        has_fs = _hit(_KIND_FS, context, ctx_norm)
        has_mda = _hit(_KIND_MDA, context, ctx_norm)
        has_ar = _hit(_KIND_ANNUAL_REPORT, context, ctx_norm)
        has_aif = _hit(_KIND_AIF, context, ctx_norm)
        from_context = has_fs or has_mda or has_ar or has_aif

    annual_hint = _hit(_ANNUAL_HINT, own, own_norm) or (not _hit(_INTERIM_HINT, own, own_norm)
                                                           and _hit(_ANNUAL_HINT, context, ctx_norm))
    interim_hint = _hit(_INTERIM_HINT, own, own_norm) or (not annual_hint
                                                             and _hit(_INTERIM_HINT, context, ctx_norm))

    period = parse_period(own, fye_month, fye_day, context=context)

    quarter = period['fiscal_quarter']
    if quarter == 4:
        is_annual = True
    elif quarter in (1, 2, 3):
        is_annual = False
    elif annual_hint and not interim_hint:
        is_annual = True
    elif interim_hint:
        is_annual = False
    elif has_ar or has_aif:
        is_annual = True
    elif period['period_end'] and fye_month and period['period_end'].month == fye_month:
        is_annual = True
    else:
        # Unknown; the safer default for a bare "Financial Statements" link on
        # a page that lists quarters is interim.
        is_annual = False
    if is_annual and quarter is None:
        period['fiscal_quarter'] = 4

    includes_mda = False
    if has_fs and has_mda:
        kind = 'annual_fs' if is_annual else 'interim_fs'
        includes_mda = True
        reasons.append('statements and MD&A in one document')
    elif has_mda:
        kind = 'annual_mda' if is_annual else 'interim_mda'
    elif has_fs:
        kind = 'annual_fs' if is_annual else 'interim_fs'
    elif has_ar:
        kind = 'annual_report'
        is_annual = True
    elif has_aif:
        kind = 'aif'
        is_annual = True
    else:
        kind = None

    if kind:
        score += 40 if not from_context else 25
        reasons.append(f'kind {kind}' + (' (from row/heading)' if from_context else ''))
    if period['period_end']:
        score += 25
    elif period['fiscal_quarter'] or period['fiscal_year']:
        score += 15
    if period['reasons']:
        reasons.append('; '.join(period['reasons']))
    if on_financials_page:
        score += 15
        reasons.append('on a financials page')
    if '.pdf' in (url or '').lower():
        score += 5
    else:
        reasons.append('not a direct PDF link')

    return {
        'kind': kind,
        'is_annual': is_annual,
        'includes_mda': includes_mda,
        'is_negative': is_negative,
        'period_end': period['period_end'],
        'period_end_inferred': period['inferred'],
        'fiscal_year': period['fiscal_year'],
        'fiscal_quarter': period['fiscal_quarter'],
        'score': score,
        'score_reasons': reasons,
    }


# --------------------------------------------------------------------------
# Candidate extraction
# --------------------------------------------------------------------------

_DOWNLOAD_HREF = re.compile(
    r'/(?:download|getfile|get-file|document|documents|file|files|attachment|viewer|'
    r'wp-content/uploads)[/?=]|[?&](?:file|doc|document|id|attachment)=',
    re.IGNORECASE,
)
_ROW_TAGS = ('li', 'tr', 'td', 'p', 'div', 'article', 'section', 'dd', 'dt')
_HEADING_TAGS = ('h1', 'h2', 'h3', 'h4', 'h5', 'h6')
_FIN_PAGE_HINT = re.compile(
    r'financial|financials|md&a|mda|quarterly|annual[\s-]+report|filings|'
    r'regulatory|reports?(?![a-z])|statements?(?![a-z])',
    re.IGNORECASE,
)


def _clean(text: str, limit: int) -> str:
    return re.sub(r'\s+', ' ', text or '').strip()[:limit]


def _row_text_for(link) -> str:
    """The row or heading-adjacent text a link sits in, capped."""
    row_text = ''
    node = link
    for _ in range(3):
        node = node.parent
        if node is None or node.name in ('body', 'html', '[document]'):
            break
        if node.name in _ROW_TAGS:
            text = _clean(node.get_text(' ', strip=True), 400)
            # A row that is really the whole listing tells us nothing about
            # this particular link; stop before a container that large.
            if len(text) > 350:
                break
            row_text = text
            if node.name in ('li', 'tr', 'p', 'dd'):
                break
    return row_text


def _heading_map(soup) -> Dict[int, str]:
    """
    id(node) -> nearest preceding heading text, for every node on the page.

    One forward pass over the whole tree, so a page listing 40+ years of
    quarterlies costs one page-size walk total instead of one per link
    (`link.find_previous(...)` walks back to the document start on every
    call, which is O(page size) per candidate).
    """
    mapping: Dict[int, str] = {}
    current = ''
    for node in soup.descendants:
        name = getattr(node, 'name', None)
        if name in _HEADING_TAGS:
            current = _clean(node.get_text(' ', strip=True), 120)
        elif name is not None:
            mapping[id(node)] = current
    return mapping


def _context_for(link, heading_map: Optional[Dict[int, str]] = None) -> str:
    """Row text plus the nearest preceding heading, capped."""
    row_text = _row_text_for(link)
    heading_text = heading_map.get(id(link), '') if heading_map is not None else ''
    if heading_map is None:
        try:
            heading = link.find_previous(_HEADING_TAGS)
            if heading is not None:
                heading_text = _clean(heading.get_text(' ', strip=True), 120)
        except Exception:
            pass
    return _clean(f'{heading_text} | {row_text}', 500)


def extract_financial_candidates(html: str, base_url: str) -> Dict:
    """
    Pull document links off a page, each with its row/heading context.

    Returns {'candidates': [...], 'external_filing_links': n}. A candidate
    is {'url', 'text', 'context', 'source_page', 'is_pdf'}. Links to SEDAR+
    (or another filing system) are counted, not returned: this hunter does
    not fetch them, but
    the count tells the scheduler the page is a pointer rather than a
    catalogue.
    """
    out: List[Dict] = []
    external = 0
    try:
        soup = BeautifulSoup(html or '', 'html.parser')
    except Exception as e:
        logger.warning(f"[FIN-HUNT] Could not parse page {base_url}: {e}")
        return {'candidates': out, 'external_filing_links': external}

    heading_map = _heading_map(soup)
    seen = set()
    for link in soup.find_all('a', href=True):
        href = (link.get('href') or '').strip()
        if not href or href.startswith(('#', 'mailto:', 'tel:', 'javascript:')):
            continue
        try:
            full_url = urljoin(base_url, href)
        except Exception:
            continue
        if not full_url.lower().startswith(('http://', 'https://')):
            continue
        host = (urlparse(full_url).hostname or '').lower()
        if any(host == h or host.endswith('.' + h) for h in _SEDAR_HOSTS):
            external += 1
            continue

        text = _clean(link.get_text(' ', strip=True), 300)
        is_pdf = '.pdf' in href.lower()
        is_download = bool(_DOWNLOAD_HREF.search(href))
        if not (is_pdf or is_download):
            continue
        key = normalize_url(full_url)
        if key in seen:
            continue
        seen.add(key)
        out.append({
            'url': full_url,
            'text': text,
            'context': _context_for(link, heading_map),
            'source_page': base_url,
            'is_pdf': is_pdf,
        })
    return {'candidates': out, 'external_filing_links': external}


# --------------------------------------------------------------------------
# Crawling
# --------------------------------------------------------------------------

# Where financial filings live on a mining IR site, by hit rate.
_FIN_PAGE_PATTERNS = [
    '/investors/financials/',
    '/investors/financial-reports/',
    '/investors/financial-statements/',
    '/investors/financial-information/',
    '/investors/reports/',
    '/investors/filings/',
    '/investors/regulatory-filings/',
    '/investors/annual-reports/',
    '/investor-relations/financials/',
    '/investor-relations/financial-reports/',
    '/investor-relations/financial-statements/',
    '/investor-relations/reports/',
    '/financials/',
    '/financial-statements/',
    '/financial-reports/',
    '/financial-information/',
    '/reports-and-filings/',
    '/filings/',
]

_PAGE_TIMEOUT_MS = 25000
_MAX_PAGES_PER_COMPANY = 10
# Pause between page loads on one site. The crawl is sequential already; this
# keeps a company's own server from seeing a burst.
_PER_PAGE_DELAY_S = 1.0
# A page that yields this many financial-looking links is the catalogue.
_CATALOGUE_MIN_HITS = 3


def _discover_financial_pages(home_html: str, base_url: str) -> Tuple[List[str], List[str]]:
    """
    (strong, weak) on-site links that read as a financial-reports page.

    Strong: the text or path says financial / MD&A / quarterly / filings /
    annual report. Weak: it merely says 'report' or 'statement', which on an
    IR site also matches technical reports and news. The caller reads every
    strong page, and weak ones only when the strong ones held no catalogue.
    """
    try:
        soup = BeautifulSoup(home_html or '', 'html.parser')
    except Exception:
        return [], []
    host = urlparse(base_url).netloc.lower().removeprefix('www.')
    strong, weak = [], []
    for link in soup.find_all('a', href=True):
        href = (link.get('href') or '').strip()
        text = (link.get_text(' ', strip=True) or '').lower()
        if href.lower().endswith('.pdf'):
            continue
        blob = f'{href.lower()} {text}'
        if not _FIN_PAGE_HINT.search(blob):
            continue
        try:
            full = urljoin(base_url, href)
        except Exception:
            continue
        if urlparse(full).netloc.lower().removeprefix('www.') != host:
            continue
        if re.search(r'financial|md&a|mda|quarterly|filings|annual[\s-]+report', blob):
            strong.append(full)
        else:
            weak.append(full)
    seen = set()
    strong_out, weak_out = [], []
    for bucket, out in ((strong, strong_out), (weak, weak_out)):
        for u in bucket:
            key = normalize_url(u)
            if key not in seen:
                seen.add(key)
                out.append(u)
    return strong_out, weak_out


@dataclass
class CrawlResult:
    candidates: List[Dict] = field(default_factory=list)
    pages_fetched: int = 0
    financials_url: str = ''
    external_filing_links: int = 0
    reached_site: bool = False


async def gather_financial_candidates(website: str, known_url: str = '') -> CrawlResult:
    """
    Fetch a company's financial-reports page(s) and return every document link.

    Order: the page that last yielded documents (one fetch on a routine
    visit), then pages linked from the homepage that read as financial
    pages, then the conventional paths. Stops once a page has produced a
    catalogue's worth of links and every strongly-named page has been read,
    within the page budget.
    """
    from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig

    result = CrawlResult()
    if not website:
        return result

    browser_config = BrowserConfig(headless=True, verbose=False)
    crawler_config = CrawlerRunConfig(cache_mode="bypass", page_timeout=_PAGE_TIMEOUT_MS)
    seen_pages = set()
    per_page_hits: Dict[str, int] = {}

    def _financial_hits(cands: List[Dict]) -> int:
        n = 0
        for c in cands:
            blob = f"{c['text']} {c['url']} {c['context']}"
            if (_KIND_FS.search(blob) or _KIND_MDA.search(blob)
                    or _KIND_ANNUAL_REPORT.search(blob) or _KIND_AIF.search(blob)):
                n += 1
        return n

    async def _visit(crawler, url: str) -> bool:
        key = normalize_url(url)
        if key in seen_pages or result.pages_fetched >= _MAX_PAGES_PER_COMPANY:
            return False
        seen_pages.add(key)
        if result.pages_fetched:
            await asyncio.sleep(_PER_PAGE_DELAY_S)
        html = await _fetch(crawler, url, crawler_config)
        result.pages_fetched += 1
        if not html:
            return False
        result.reached_site = True
        extracted = extract_financial_candidates(html, url)
        result.external_filing_links += extracted['external_filing_links']
        hits = _financial_hits(extracted['candidates'])
        per_page_hits[url] = hits
        for c in extracted['candidates']:
            c['on_financials_page'] = hits >= _CATALOGUE_MIN_HITS
        result.candidates.extend(extracted['candidates'])
        return hits >= _CATALOGUE_MIN_HITS

    async with AsyncWebCrawler(config=browser_config) as crawler:
        if known_url:
            if await _visit(crawler, known_url):
                result.financials_url = known_url
                return result

        home_html = await _fetch(crawler, website, crawler_config)
        result.pages_fetched += 1
        if home_html:
            result.reached_site = True
        strong, weak = _discover_financial_pages(home_html, website) if home_html else ([], [])

        # Every strongly-named page (statements and MD&A sometimes live on
        # two of them); weak matches and the conventional paths only while
        # no page has produced a catalogue. Each visit is a Chromium load of
        # up to 25 s, so the difference is minutes per company.
        for page_url in strong:
            if result.pages_fetched >= _MAX_PAGES_PER_COMPANY:
                break
            if await _visit(crawler, page_url) and not result.financials_url:
                result.financials_url = page_url

        for page_url in weak:
            if result.financials_url or result.pages_fetched >= _MAX_PAGES_PER_COMPANY:
                break
            if await _visit(crawler, page_url):
                result.financials_url = page_url

        if not result.financials_url:
            for pattern in _FIN_PAGE_PATTERNS:
                if result.pages_fetched >= _MAX_PAGES_PER_COMPANY:
                    break
                page_url = urljoin(website.rstrip('/') + '/', pattern.lstrip('/'))
                if await _visit(crawler, page_url):
                    result.financials_url = page_url
                    break

    if not result.financials_url and per_page_hits:
        best = max(per_page_hits.items(), key=lambda kv: kv[1])
        if best[1] > 0:
            result.financials_url = best[0]
    return result


# --------------------------------------------------------------------------
# Gates
# --------------------------------------------------------------------------

def check_financial_candidate(url: str) -> Tuple[bool, Optional[float], str]:
    """
    Pre-queue gate: SSRF-safe, and not absurdly large.

    Unlike the technical-report gate there is no size floor — a quarterly
    statement is routinely under 1 MB — and an unreadable size does not
    refuse: it is noted, and the GPU worker enforces its own 500 MB cap.
    Returns (ok, size_mb, reason).
    """
    if not is_safe_candidate_url(url):
        return False, None, 'unsafe URL (private host or blocked scheme)'
    size = head_size_mb(url)
    if size is None:
        return True, None, 'size unconfirmed (HEAD refused or redirected)'
    if size > MAX_QUEUE_SIZE_MB:
        return False, size, f'{size:.1f}MB exceeds the {MAX_QUEUE_SIZE_MB:.0f}MB ceiling'
    return True, size, f'{size:.2f}MB confirmed'


def rank_financial_candidates(raw: List[Dict], fye_month: Optional[int] = None,
                              fye_day: Optional[int] = None) -> List[Dict]:
    """Classify, dedupe on canonical URL, SSRF-gate, and drop the noise."""
    ranked, seen = [], set()
    for cand in raw:
        key = canonical_document_url(cand.get('url', ''))
        if not key or key in seen:
            continue
        if not is_safe_candidate_url(cand.get('url', '')):
            continue
        seen.add(key)
        verdict = classify_candidate(
            cand.get('text', ''), cand.get('url', ''), cand.get('context', ''),
            fye_month, fye_day, on_financials_page=cand.get('on_financials_page', False),
        )
        if verdict['kind'] is None or verdict['is_negative']:
            continue
        if verdict['score'] < CATALOGUE_THRESHOLD:
            continue
        merged = dict(cand)
        merged.update(verdict)
        merged['canonical_url'] = key
        ranked.append(merged)
    ranked.sort(key=lambda c: (c['score'], c['period_end'] or date.min), reverse=True)
    return ranked


# --------------------------------------------------------------------------
# Calendar helpers
# --------------------------------------------------------------------------

def learn_fiscal_year_end(annual_period_ends: List[date]) -> Tuple[Optional[int], Optional[int]]:
    """Most common (month, day) among the annual statements found."""
    if not annual_period_ends:
        return None, None
    counts: Dict[Tuple[int, int], int] = {}
    for d in annual_period_ends:
        counts[(d.month, d.day)] = counts.get((d.month, d.day), 0) + 1
    (month, day), _ = max(counts.items(), key=lambda kv: (kv[1], kv[0]))
    return month, day


def next_period_end(latest: date, fye_month: Optional[int]) -> date:
    """The quarter-end that follows `latest`, aligned to the fiscal calendar."""
    m = latest.month + 3
    y = latest.year + (m - 1) // 12
    m = (m - 1) % 12 + 1
    return month_end(y, m)


def filing_deadline(period_end: date, fye_month: Optional[int], venture: bool = True) -> date:
    is_annual = bool(fye_month) and period_end.month == fye_month
    if venture:
        days = ANNUAL_FILING_DAYS if is_annual else INTERIM_FILING_DAYS
    else:
        days = NON_VENTURE_ANNUAL_FILING_DAYS if is_annual else NON_VENTURE_INTERIM_FILING_DAYS
    return period_end + timedelta(days=days + FILING_GRACE_DAYS)


def schedule_next_visit(now_date: date, latest_period_end: Optional[date],
                        fye_month: Optional[int], found_new: bool,
                        misses: int, venture: bool = True,
                        ) -> Tuple[date, Optional[date], Optional[date], int, bool]:
    """
    When to visit again.

    Returns (next_visit, awaiting_period_end, awaiting_deadline, misses,
    exhausted). The next visit is the deadline for the period after the
    latest one found; if that deadline has already passed, a backoff indexed
    by consecutive misses; and never later than the routine recrawl interval.
    """
    if latest_period_end is None:
        return now_date + timedelta(days=ROUTINE_RECRAWL_DAYS), None, None, 0, False

    awaiting = next_period_end(latest_period_end, fye_month)
    deadline = filing_deadline(awaiting, fye_month, venture)
    # Skip periods whose deadline is long past: a company we first catalogue
    # in 2026 with a latest FY2024 statement should wait for the *current*
    # quarter, not backoff over every quarter it never posted.
    while deadline < now_date - timedelta(days=MISS_BACKOFF_DAYS[-1]):
        awaiting = next_period_end(awaiting, fye_month)
        deadline = filing_deadline(awaiting, fye_month, venture)

    if found_new:
        misses = 0
    if deadline >= now_date:
        next_visit = deadline
        misses = 0 if found_new else misses
        exhausted = False
    else:
        if not found_new:
            misses += 1
        if misses > MAX_MISSES:
            # The full backoff ladder (up to the 45-day entry) has already
            # been used with nothing found; give up on this period and wait
            # for the next one. `misses >= MAX_MISSES` here would exhaust one
            # step early, on the miss that should still get the 45-day wait.
            awaiting = next_period_end(awaiting, fye_month)
            deadline = filing_deadline(awaiting, fye_month, venture)
            next_visit = deadline
            misses = 0
            exhausted = True
        else:
            index = min(misses - 1, MAX_MISSES - 1) if misses else 0
            next_visit = now_date + timedelta(days=MISS_BACKOFF_DAYS[index])
            exhausted = False

    latest_allowed = now_date + timedelta(days=ROUTINE_RECRAWL_DAYS)
    if next_visit > latest_allowed:
        next_visit = latest_allowed
    if next_visit <= now_date:
        next_visit = now_date + timedelta(days=1)
    return next_visit, awaiting, deadline, misses, exhausted
