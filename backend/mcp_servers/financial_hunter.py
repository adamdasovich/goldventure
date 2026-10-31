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
from urllib.parse import unquote, urljoin, urlparse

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
    r'(?<![a-z])financials(?![a-z])|'
    r'[ée]tats\s+financiers',
    re.IGNORECASE,
)
# The curly apostrophe is what WordPress emits: Prismo's "2023 Q2 Management’s
# Discussion and Analysis" (#1070) fell through to the row and was catalogued
# as statements. 'md_a' in a filename normalises to 'md a' (Scottie #1501).
_KIND_MDA = re.compile(
    r"md\s*&\s*a|md&amp;a|(?<![a-z])mda(?![a-z])|(?<![a-z])md\s*and\s*a(?![a-z])|"
    r"(?<![a-z])md[\s_]+a(?![a-z])|"
    r"management(?:['’‘`]|\s)?s?\s+discussion|rapport\s+de\s+gestion",
    re.IGNORECASE,
)
# Filenames glue the abbreviation to its neighbours: Tinka's 'TKMDASep30-2025',
# Freegold's 'fvlmarch_31_2026mdafinal', Erdene's 'FSMDA'. Read only in the
# filename, where 'MDA' in capitals or 'mda' after a digit means nothing else.
_FILENAME_MDA = re.compile(r'MDA|(?i:(?<![a-z])mda)')
_FILENAME_FS = re.compile(r'(?<![A-Z])FS(?![a-z])')
# 'annual report' but not 'annual reporting': QZM's "Adopts Semi Annual
# Reporting" news release (#1426) was catalogued and processed as an annual
# report.
_KIND_ANNUAL_REPORT = re.compile(r'annual\s+reports?(?![a-z])(?!\s+on\s+form)', re.IGNORECASE)
_KIND_AIF = re.compile(
    r'annual\s+information\s+form|(?<![a-z])aif(?![a-z])', re.IGNORECASE,
)
# US annual forms. A 20-F carries the annual statements and MD&A that the
# same issuer also posts as separate filings; a 40-F wraps the AIF, statements
# and MD&A as exhibits. 28 rows on 2026-09-28, two of them GPU-processed as
# duplicate annual statements (Almaden #270, Fury #3474). Catalogued as
# 'other_financial', which is not in QUEUE_KINDS, so never queued by itself.
_US_ANNUAL_FORM = re.compile(r'(?<![a-z0-9])(?:form\s*)?[24]0\s*-?\s*f(?![a-z0-9])', re.IGNORECASE)
# A US domestic filer's 10-Q and 10-K are its statements and MD&A in one
# document, and it posts nothing else: Perpetua's three 10-Qs (5313-5315)
# were catalogued as annual reports with a quarter. The 10-K is the annual
# equivalent; Perpetua's glossy 'Annual Report to Security Holders' (5311)
# wraps it and stays an annual_report.
_US_10Q = re.compile(r'(?<![a-z0-9])(?:form\s*)?10\s*-?\s*q(?![a-z0-9])', re.IGNORECASE)
_US_10K = re.compile(r'(?<![a-z0-9])(?:form\s*)?10\s*-?\s*k(?![a-z0-9])', re.IGNORECASE)
# 'YE' is the filename shorthand for year-end: Kenorland's 'Kenorland-2023-YE-FS',
# Troilus's 'FS-YE-2023', Apollo's 'MDA-YE-2025' were all catalogued as interims
# with no quarter (2026-09-29).
_ANNUAL_HINT = re.compile(
    r'(?<![a-z])(?:annuals?|audited|year[\s-]+ended|years?\s+ended|fiscal\s+year|'
    r'fy\s?\d{2,4}|twelve\s+months|12\s+months|year[\s-]+end|ye|yr[\s-]*end)(?![a-z])',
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
    r'(?<![a-z0-9])(?:nr|pr|rns)(?![a-z0-9])|'
    # Found on the financials pages themselves, 87 of the 297 rows whose
    # kind came from the row (2026-09-28): Equinox call transcripts, ESTMA
    # and PFIC statements, XBRL archives, notice-and-access and request
    # cards, an offering document, climate/tailings reports, an 8-K.
    r'transcript|webcast|(?:conference|earnings)\s+call|'
    r'(?<![a-z])estma|extractive\s+sector|(?<![a-z])pfic(?![a-z])|(?<![a-z])xbrl(?![a-z])|'
    r'(?<![a-z])(?:return|request|reply|ni|proxy|voting)\s*cards?(?![a-z])|'
    r'notice\s*(?:and|&)\s*access|offering\s+(?:document|memorandum)|'
    # Blue Lagoon's and Latin Metals' AGM 'Financial Statements Request
    # Form', Avino's glossy 'Annual Review' (2026-09-29).
    r'request\s+forms?|annual\s+review|'
    r'(?:company|corporate)\s+overview|climate|stewardship|tailings|'
    r'annual\s+(?:general\s+)?meeting|'
    r'(?<![a-z0-9])(?:form\s*)?8\s*-?\s*k(?![a-z0-9])',
    re.IGNORECASE,
)
# An ESTMA report (Extractive Sector Transparency Measures Act: payments to
# governments) sits on the financials page beside the annual report and is
# often titled one ('ESTMA Annual Report for the year ended December 31,
# 2023'). _NEGATIVE_HINT reads only the link text, and the filename only
# through its dates, so NevGold's '...ESTMA...2023.pdf' behind an 'Annual
# Report' row was catalogued as annual_report and queued to the GPU
# (2026-10-31). This one is read in the filename too, and in the row or
# heading the kind is taken from; it outranks every filing word beside it.
_ESTMA = re.compile(r'(?<![a-z])estma|extractive\s+sector', re.IGNORECASE)
# 'Results' alone is a results release (Orosur's 'Full-Year-2024-Results',
# #5134, processed as annual statements); beside a filing word it is not.
_RESULTS_RELEASE = re.compile(r'(?<![a-z])results?(?![a-z])', re.IGNORECASE)
_RELEASE_PATH = re.compile(r'/(?:news|press)[-_]?releases?/', re.IGNORECASE)

# French twins of English filings. The path or the row says so; the page
# heading does not, because on Wallbridge's page the nearest heading of every
# English link is the language switcher 'Français'. A month name counts only
# in the French date order ('31 mars 2026'): a bare 'Mars' is as likely a
# company name. A row that also names the filing in English is bilingual
# ('Q2 Financial Statements | États financiers'), not French.
_FRENCH_PATH = re.compile(r'/(?:fr|fr-ca|francais|french)/|[_-](?:fr|fra)\.pdf$', re.IGNORECASE)
_FRENCH_WORDS = re.compile(
    r'[ée]tats\s+financiers|rapport\s+de\s+gestion|rapport\s+(?:financier|annuel)|'
    r'(?<![0-9a-z])\d{1,2}(?:er)?\s+(?:janvier|f[ée]vrier|mars|avril|juin|juillet|ao[uû]t|septembre|octobre|'
    r'novembre|d[ée]cembre)(?![a-z])',
    re.IGNORECASE,
)
_ENGLISH_FILING = re.compile(
    r'financial\s+statements?|financials|discussion\s+(?:and|&)\s+analysis|md\s*&\s*a|'
    r'annual\s+(?:report|information\s+form)',
    re.IGNORECASE,
)

_SEDAR_HOSTS = ('sedarplus.ca', 'sedar.com', 'sec.gov', 'edgar-online.com',
                'asx.com.au', 'londonstockexchange.com')

_MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
_MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
_MONTHS['sept'] = 9
# French: 26 of the 42 rows with no readable date on 2026-09-28 were dated
# '31 mars 2026' and the like (Wallbridge's French column, Quebec issuers).
_MONTHS.update({
    'janv': 1, 'janvier': 1, 'fév': 2, 'fev': 2, 'févr': 2, 'fevr': 2, 'février': 2, 'fevrier': 2,
    'mars': 3, 'avr': 4, 'avril': 4, 'mai': 5, 'juin': 6, 'juil': 7, 'juillet': 7,
    'août': 8, 'aout': 8, 'septembre': 9, 'octobre': 10, 'novembre': 11,
    'déc': 12, 'décembre': 12, 'decembre': 12,
})

_MONTH_NAME = r'(jan(?:uary|vier|v)?|feb(?:ruary)?|f[ée]v(?:rier|r)?|mar(?:ch|s)?|apr(?:il)?|' \
              r'avr(?:il)?|may|mai|jun(?:e)?|juin|jul(?:y)?|juil(?:let)?|aug(?:ust)?|ao[uû]t|' \
              r'sep(?:t(?:ember|embre)?)?|oct(?:ober|obre)?|nov(?:ember|embre)?|d[ée]c(?:ember|embre)?)'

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
# "2025-September-30": Blue Lagoon's filenames, which fell back to the first
# date of the listing row and were all catalogued as December 31.
_DATE_YMD_NAME = re.compile(
    # Not when a year follows: in '2026 December 31, 2025' the 2026 is a label.
    rf'(?<!\d)((?:19|20)\d{{2}})[\s._-]*{_MONTH_NAME}[\s._-]*(\d{{1,2}})(?!\d)'
    rf'(?![\s,._-]*(?:19|20)\d{{2}})',
    re.IGNORECASE,
)
# "30-Jun-26"
_DATE_DMY_SHORT = re.compile(
    rf'(?<!\d)(\d{{1,2}})[\s._-]*{_MONTH_NAME}[\s._-]*(\d{{2}})(?!\d)', re.IGNORECASE,
)
# "09292021" — eight digits, month first (North American filenames) — and
# "12-31-2021" (P2 Gold's 'Annua-MDA-12-31-2021.pdf').
_DATE_MDY_DIGITS = re.compile(
    r'(?<!\d)(0[1-9]|1[0-2])[._-]?(0[1-9]|[12]\d|3[01])[._-]?((?:19|20)\d{2})(?!\d)')
# Dotted digits: month first at Apollo ('3.13.2025', '10.29.24') and on
# Aurania's '5.28.2018' (8225), day first at Orosur ('27.04.26', '29.1.25')
# and on Aurania's '31.12.19' (8224). Read only when one part is over 12 and
# so must be the day: '2.10.21' is either, and is left unread (the row goes
# to review) rather than guessed. Not after a 'v' ('v1.2.10' is a version)
# or inside a longer dotted number; the dot of '.pdf' may follow.
_DATE_DOTS = re.compile(r'(?<![\dvV])(?<!\d\.)(\d{1,2})\.(\d{1,2})\.((?:19|20)\d{2}|\d{2})(?!\d|\.\d)')

# Canadian interims are titled for the quarter AND the year to date — "three
# and six months ended June 30" is Q2 — so the number that names the period
# is the last one before "months ended".
# 'Month periods ended' too: Lahontan's MD&As say 'For the Three and Nine
# Month Periods Ended September 30, 2025', and a stray 'year ended' further
# down made them annual (2026-09-29).
_MONTHS_ENDED = re.compile(
    r'(?<![a-z])(?:(?:three|six|nine|twelve|3|6|9|12)[\s-]+and[\s-]+)?'
    r'(three|six|nine|twelve|3|6|9|12)[\s-]+months?(?:\s+(?:interim\s+)?periods?)?\s+end(?:ed|ing)',
    re.IGNORECASE,
)
_YEAR_ENDED = re.compile(r'(?<![a-z])years?[\s-]+end(?:ed|ing)?(?![a-z])', re.IGNORECASE)
# Quarter labels: with the year after, with the year before, spelled out,
# and bare ("Financial Statements Q2" under a "2025" heading — the common
# per-year table layout, where the year is read separately from the row).
# 'q-1' as well as 'q1': Regulus names its files '2016-q-1-financials.pdf', and
# all seven took the listing's first date instead (#5384-5390).
_QUARTER = re.compile(
    r'(?<![a-z0-9])q[\s._-]?(?P<qa>[1-4])[\s._-]*(?:fy)?[\s._-]*(?P<ya>(?:19|20)\d{2})(?!\d)|'
    r'(?<!\d)(?P<yb>(?:19|20)\d{2})[\s._-]*(?:fy)?[\s._-]*q[\s._-]?(?P<qb>[1-4])(?![0-9])|'
    r'(?<![a-z0-9])f(?:y)?(?P<yf>\d{2})[\s._-]*q(?P<qf>[1-4])(?![0-9])|'
    # '4th Quarter 2025' (Honey Badger's row headings), '1st_qtr' (CanAlaska).
    r'(?<![a-z])(?P<qw>first|second|third|fourth|1st|2nd|3rd|4th)[\s_-]+(?:quarter|qtr)'
    r'(?:\s+(?:of\s+)?(?:fiscal\s+)?(?P<yw>(?:19|20)\d{2}))?|'
    # Glued to the name before it and the year after: OceanaGold's
    # 'OceanaGoldQ42015MDA.pdf' (31 rows with no period), Apollo's
    # 'APGOQ32022MDA.pdf'.
    r'(?<!\d)q(?P<qg>[1-4])(?P<yg>(?:19|20)\d{2})(?!\d)|'
    # A two-digit year: K2's 'q2-18-k2-fs-aug29-18-1.pdf', Troilus's
    # 'FS-Q3-24-Apr-30-2024'. Not the month of a date that follows:
    # 'FS-Q1-11.29.2018' is Q1 posted November 29, not Q1 2011.
    r'(?<![a-z0-9])q[\s._-]?(?P<qs>[1-4])[._-](?!1[0-2][._-]\d{1,2}[._-]\d{2})(?P<ys>[12]\d)(?![0-9])|'
    # '1Q25' (Silver X's 'AGX-FS-1Q25.pdf').
    r'(?<![a-z0-9])(?P<qr>[1-4])q(?P<yr>[12]\d)(?![0-9])|'
    r'(?<![a-z])quarter[\s._-]*(?P<qn>[1-4])(?![0-9])|'
    r'(?<![a-z0-9])q[\s._-]?(?P<qc>[1-4])(?![0-9])|'
    # Glued to the kind before it: Silver X's 'SILVERX20240515FSQ1', 'MDAQ2'.
    r'(?<=[a-z])q(?P<qh>[1-4])(?![0-9a-z])',
    re.IGNORECASE,
)
# "for the period ended December 31, 2024": the phrase that names the period
# a row is about, as opposed to a posting date in the filename beside it.
_PERIOD_ENDED = re.compile(
    r'(?<![a-z])(?:period|quarter|years?|months?)[\s-]+end(?:ed|ing)', re.IGNORECASE,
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
    if g.get('qg'):
        return int(g['qg']), int(g['yg'])
    if g.get('qs'):
        return int(g['qs']), 2000 + int(g['ys'])
    if g.get('qr'):
        return int(g['qr']), 2000 + int(g['yr'])
    if g.get('qn'):
        return int(g['qn']), None
    if g.get('qc') or g.get('qh'):
        return int(g.get('qc') or g.get('qh')), None
    return None, None
# 'YE' with a year is a fiscal-year label too: 'MDA-YE-2025', K2's 'ye-18-k2-fs'.
_FISCAL_YEAR = re.compile(r'(?<![a-z0-9])(?:fy|fiscal|ye)[\s._-]*((?:19|20)?\d{2})(?!\d)', re.IGNORECASE)
_BARE_YEAR = re.compile(r'(?<![\d.])((?:19|20)\d{2})(?!\d|\.\d)')
_WORD_TO_INT = {'three': 3, 'six': 6, 'nine': 9, 'twelve': 12,
                'first': 1, 'second': 2, 'third': 3, 'fourth': 4,
                '1st': 1, '2nd': 2, '3rd': 3, '4th': 4}
# 'dated' names the day a document was signed, not its period: Orosur's
# 'Orosur-FS-YE-2024-final-dated-Sep-30-2024.pdf' was catalogued as a
# September 30 year-end for a May 31 issuer (#5089). An MD&A cover's
# 'This MD&A is dated April 30, 2026' is the same trap.
_DATED = re.compile(r'(?<![a-z])dated[\s._:-]+', re.IGNORECASE)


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
    return [d for _, d in _dates_with_pos(text)]


def _dates_with_pos(text: str):
    """(position, date) for every plausible date in the text, in order."""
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
    for m in _DATE_YMD_NAME.finditer(text):
        found.append((m.start(), _plausible(_safe_date(
            int(m.group(1)), _MONTHS.get(m.group(2).lower(), 0), int(m.group(3))))))
    for m in _DATE_DMY_SHORT.finditer(text):
        found.append((m.start(), _plausible(_safe_date(
            2000 + int(m.group(3)), _MONTHS.get(m.group(2).lower(), 0), int(m.group(1))))))
    for m in _DATE_MDY_DIGITS.finditer(text):
        found.append((m.start(), _plausible(_safe_date(
            int(m.group(3)), int(m.group(1)), int(m.group(2))))))
    for m in _DATE_DOTS.finditer(text):
        a, b, y = int(m.group(1)), int(m.group(2)), m.group(3)
        year = int(y) if len(y) == 4 else 2000 + int(y)
        if a > 12 >= b:
            d = _safe_date(year, b, a)
        elif b > 12 >= a:
            d = _safe_date(year, a, b)
        else:
            d = None
        found.append((m.start(), _plausible(d)))
    return [(p, d) for p, d in sorted(found, key=lambda t: t[0]) if d]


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


def last_year_end_before(day: date, fye_month: int) -> date:
    """The latest fiscal year-end at least MIN_DAYS_AFTER_PERIOD_END before `day`."""
    pe = month_end(day.year, fye_month)
    if (day - pe).days < MIN_DAYS_AFTER_PERIOD_END:
        pe = month_end(day.year - 1, fye_month)
    return pe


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


@dataclass(frozen=True)
class FiscalCalendar:
    """
    A company's year-end, with the one it had before if it changed.

    `changed_after` is the last period end filed under the previous
    year-end: a period on or before it reads on the previous calendar, a
    later one on the current. A filing dated only by its upload month reads
    on the previous calendar when that month falls within FILING_LAG_DAYS of
    the change, the time a last old-calendar filing takes to appear. With
    no change recorded, every date reads on the current year-end, as before.
    """
    month: Optional[int] = None
    day: Optional[int] = None
    previous_month: Optional[int] = None
    previous_day: Optional[int] = None
    changed_after: Optional[date] = None

    FILING_LAG_DAYS = 150

    @property
    def changed(self) -> bool:
        return bool(self.changed_after and self.previous_month)

    def before_change(self, d: Optional[date], posted: bool = False) -> bool:
        if not self.changed or d is None:
            return False
        limit = self.changed_after + timedelta(days=self.FILING_LAG_DAYS) if posted else self.changed_after
        return d <= limit

    def at(self, d: Optional[date], posted: bool = False) -> Tuple[Optional[int], Optional[int]]:
        """(month, day) in force for a period ending, or a file posted, on `d`."""
        if self.before_change(d, posted):
            return self.previous_month, self.previous_day
        return self.month, self.day

    def learnable(self, annual_dates):
        """The annual period ends a learner may read: only those after the change."""
        if not self.changed:
            return list(annual_dates)
        return [d for d in annual_dates if d and d > self.changed_after]


def parse_period_era(text: str, calendar: Optional['FiscalCalendar'], context: str = '',
                     annual: bool = False) -> Dict:
    """
    parse_period on whichever of the calendar's year-ends the text's own
    stated period end falls under. A period end read on the current
    year-end is the same date on the previous one; only its fiscal year and
    quarter differ, so one re-read settles it.
    """
    calendar = calendar or FiscalCalendar()
    p = parse_period(text, calendar.month, calendar.day, context=context, annual=annual)
    if p['period_end'] and not p['inferred'] and calendar.before_change(p['period_end']):
        p = parse_period(text, calendar.previous_month, calendar.previous_day, context=context, annual=annual)
    return p


def _period_signals(text: str) -> Dict:
    """What one string says about the period, before any combination."""
    sig = {'period_end': None, 'quarter': None, 'year_from_quarter': None,
           'fiscal_year_label': None, 'bare_year': None, 'posting_date': None,
           'distinct_quarters': 0, 'distinct_dates': 0, 'ended_date': None, 'reasons': []}
    if not text:
        return sig
    lowered = text.lower()

    found = _dates_with_pos(text)
    dated_at = {m.end() for m in _DATED.finditer(text)}
    dated = [d for p, d in found if p in dated_at]
    all_dates = [d for p, d in found if p not in dated_at]
    month_ends = [d for d in all_dates if _is_month_end(d)]
    period_end = month_ends[0] if month_ends else None
    sig['distinct_dates'] = len(set(month_ends))
    # The one date the text introduces as "period / year / months ended";
    # None when it names none, or several (a listing, or a comparative).
    ended = {parse_period_end(text[m.end():m.end() + 60]) for m in _PERIOD_ENDED.finditer(lowered)}
    ended.discard(None)
    sig['ended_date'] = ended.pop() if len(ended) == 1 else None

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
    sig['posting_date'] = next((d for d in all_dates if not _is_month_end(d)), None) or \
        next(iter(dated), None)
    return sig


def parse_period(text: str, fye_month: Optional[int] = None,
                 fye_day: Optional[int] = None, context: str = '',
                 annual: bool = False) -> Dict:
    """
    Read the period a filing covers out of link text and filename, filling
    what they leave out from the row/heading context.

    The link says what the document is; the row it sits in often says when
    ("2025" as a table heading over "Financial Statements Q2"). Each signal
    — month-end date, quarter, year — is taken from the link first and from
    the context only where the link is silent, then combined once.

    annual=True when the link reads as an annual filing ('YE', 'audited'):
    with no quarter anywhere, the quarter is 4, and a posting date points
    at the year-end before it rather than at the last quarter-end.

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
    # A row that names several quarters, or more than two period ends, is
    # the whole listing, not this link's row; its quarter label and its first
    # date are noise. Regulus's row runs 'Fourth Quarter Report - Sep 30, 2015
    # ... First Quarter Report - Dec 31, 2014', and all seven of its files
    # were dated Sep 30, 2015 (#5384-5390).
    if ctx['distinct_quarters'] > 1 or ctx['distinct_dates'] > 2:
        ctx['quarter'] = None
        ctx['year_from_quarter'] = None
        ctx['period_end'] = None
        ctx['ended_date'] = None
    # A month-end in the filename shortly after the period the row names is
    # the posting date: NorthIsle's 'Northisle_MDA_04302025.pdf' sits in
    # '4th Quarter Report for the period ended December 31, 2024' (#4815) and
    # was catalogued as a fiscal-2025 annual filing ending April 30.
    demote = False
    if own['period_end'] and ctx['ended_date'] and not own['ended_date']:
        lag = (own['period_end'] - ctx['ended_date']).days
        demote = MIN_DAYS_AFTER_PERIOD_END <= lag <= 200
    # Likewise a month-end the link's own quarter label rules out, when it is
    # not even a quarter-end of the company's year: Apollo's
    # 'FS-Q4-2023-Final-for-SEDAR-02.29.2024.pdf' (December year-end) was
    # posted on a month-end. Blackrock's '2022-02-28-2021-Q4-FS.pdf' names
    # its fiscal years by their first year, and February is its year-end:
    # that date stays.
    q, y = own['quarter'], own['year_from_quarter']
    if own['period_end'] and q and y and fye_month and not own['ended_date']:
        years = (y,) if q == 4 else (y - 1, y)
        demote = demote or (own['period_end'].year not in years
                            and fiscal_position(own['period_end'], fye_month)[1] is None)
        # A month-end a filing's lag after the period its label names, even
        # one that is a quarter-end: Talisker's 'tsk-q4-2025-fs-final-
        # mar31-26.pdf' is the 2025 annual posted March 31, 2026, and taught
        # a March year-end. A whole year later is Blackrock's start-year
        # naming, above, and stays.
        end_month = (fye_month - (4 - q) * 3 - 1) % 12 + 1
        labelled = month_end(y if end_month <= fye_month else y - 1, end_month)
        demote = demote or MIN_DAYS_AFTER_PERIOD_END <= (own['period_end'] - labelled).days <= 200
    if demote:
        own['posting_date'] = own['posting_date'] or own['period_end']
        own['period_end'] = None
        out['reasons'].append(f"{own['posting_date'].isoformat()} read as the posting date")
    # A year in the link that is far from the row's date wins: First Mining's
    # '2015yemda.pdf' sits in a row for the year ended Dec 31, 2024 (#3322).
    own_year = own['year_from_quarter'] or own['fiscal_year_label'] or own['bare_year']
    if own['period_end'] is None and own_year and ctx['period_end'] \
            and abs(ctx['period_end'].year - own_year) > 1:
        ctx['period_end'] = None
        ctx['year_from_quarter'] = None
        out['reasons'].append(f'row date ignored: the link says {own_year}')
    # A row's quarter belongs to the row's own date, not to a link dated
    # otherwise: Silver X lists every quarterly file under 'For the year
    # ended December 31, 2024', and the heading's Q4 made them all annual.
    if own['period_end'] and ctx['period_end'] and own['period_end'] != ctx['period_end']:
        ctx['quarter'] = None
        ctx['year_from_quarter'] = None
    # And a row's date belongs to the row's quarter, not to a link labelled
    # with another: 'AGX-FS-1Q25.pdf' under that same heading is not
    # December 31. A link that reads annual with no quarter of its own
    # ('25.09.30_SMPC_MDA' in a 'YE' row under a 'Q2' page heading) keeps
    # the year.
    if own['quarter'] and ctx['quarter'] and own['quarter'] != ctx['quarter']:
        ctx['period_end'] = None
        ctx['quarter'] = None
        ctx['year_from_quarter'] = None
    if annual and own['quarter'] is None and ctx['quarter'] in (1, 2, 3):
        ctx['quarter'] = None
        ctx['year_from_quarter'] = None
    period_end = pick('period_end')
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
        posted = own['posting_date']
        # A year the link states, as opposed to the year of its posting date.
        stated_year = fiscal_year or year_from_quarter or (
            own['bare_year'] if own['bare_year'] and not (posted and own['bare_year'] == posted.year)
            else None)
        if fiscal_year is None:
            fiscal_year = year_from_quarter
        if fiscal_year is None:
            fiscal_year = pick('bare_year')
            if fiscal_year:
                out['reasons'].append(f'year {fiscal_year}')
        if annual and quarter is None:
            if fye_month and posted and stated_year is None:
                # Honey Badger's 'TUF-2026-05-04-audited-annual-financial-
                # statements' is the December 2025 year, not the quarter
                # that closed before May 4 (#6427).
                pe = last_year_end_before(posted, fye_month)
                fiscal_year, quarter = fiscal_position(pe, fye_month)
                out['period_end'] = pe
                out['inferred'] = True
                out['reasons'].append(f'year-end inferred from posting date {posted.isoformat()}')
            else:
                quarter = 4
        if fiscal_year is None and quarter and posted and fye_month:
            # A quarter label and a posting date, no year: Aurania's
            # 'FS-Q1-V8-5.28.2018'. The fiscal year is the one the quarter
            # that closed before the posting belongs to.
            fiscal_year = fiscal_position(last_quarter_end_before(posted, fye_month), fye_month)[0]
            out['reasons'].append(f'fiscal year from posting date {posted.isoformat()}')
        # Derive the period end from a quarter label plus the year-end.
        if out['period_end'] is None and fiscal_year and quarter and fye_month:
            end_month = (fye_month - (4 - quarter) * 3 - 1) % 12 + 1
            end_year = fiscal_year if end_month <= fye_month else fiscal_year - 1
            out['period_end'] = month_end(end_year, end_month)
            out['inferred'] = True
            out['reasons'].append('period end inferred from quarter and year-end')
            if posted and (posted - out['period_end']).days < MIN_DAYS_AFTER_PERIOD_END:
                # A period that had not closed when the file was posted:
                # New Found's '20220330_NFG_FY2022_AIF.pdf' is the 2021 AIF.
                pe = (last_year_end_before if quarter == 4 else last_quarter_end_before)(posted, fye_month)
                fiscal_year, quarter = fiscal_position(pe, fye_month)
                out['period_end'] = pe
                out['reasons'].append(f'the label names a period after its posting date '
                                      f'{posted.isoformat()}; period end from the posting date')
        elif fye_month and posted and not quarter:
            # Files named by their posting date: the filing covers the last
            # fiscal quarter that closed before it was posted.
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


def _norm(text: str) -> str:
    return re.sub(r'[^a-z0-9&/]+', ' ', (text or '').lower())


# Date shapes found only in filenames, rewritten into ones _dates_in reads:
# a month glued to the word before it (Blackrock's 'FINANCIALSJAN312019',
# Tinka's 'TKMDAMar31'), a month and year with no day (Silver Tiger's
# 'Con_(Mar_2023)_Final_FS', Heliostar's 'FS_Dec_2025'), and a two-digit
# year (Silver Tiger's 'FS_Dec-31-23', K2's 'may29-18'). Filename only: in
# a row or on a cover a bare 'March 2026' is as often a posting month.
_MONTH_TOKEN = (r'(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|'
                r'sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)')
# After a capital ('FINANCIALSJAN312019', 'TKMDAMar31') any digit may follow.
# After a lowercase letter, a month is a date when a day and a year follow
# ('fvlmarch_31_2026', 'financialsDec302019') or when the word before it is a
# filing word ('mdaMarch2019', 'annualfinancialsOct2019'); otherwise
# 'Delmar2024' and 'Trojan2024' yield a March and a January (code review,
# 2026-09-30).
_KIND_WORD_BEHIND = r'(?:(?<=financials)|(?<=statements)|(?<=mda)|(?<=fs)|(?<=report)|(?<=annual))'
_GLUED_MONTH = re.compile(
    rf'(?<=[A-Z])(?=(?i:{_MONTH_TOKEN})[._-]?\d)|'
    rf'(?<=[a-z])(?=(?i:{_MONTH_TOKEN})[._-]?(?:0?[1-9]|[12]\d|3[01])[._-]*(?:19|20)\d\d(?!\d))|'
    rf'(?i:{_KIND_WORD_BEHIND})(?=(?i:{_MONTH_TOKEN})[._-]?(?:19|20)\d\d(?!\d))')
_MONTH_DAY_SHORT_YEAR = re.compile(
    rf'(?<![a-z])({_MONTH_TOKEN})[\s._-]*(\d{{1,2}})[\s._-]+(\d{{2}})(?![\da-z])', re.IGNORECASE)
_MONTH_YEAR = re.compile(
    rf'(?<![a-z0-9])({_MONTH_TOKEN})[\s._,()-]*((?:19|20)\d{{2}})(?!\d)', re.IGNORECASE)
_MONTH_DAY = re.compile(rf'(?<![a-z])({_MONTH_TOKEN})[\s._-]*(\d{{1,2}})(?!\d)', re.IGNORECASE)
# A year followed by a month with no day ('2025DecMDA', '2026-Dec') is NOT a
# date: the year is the fiscal year, so for any non-December year-end the
# month falls in the calendar year before (ATEX's '2025DecMDA' is December
# 2024). Tried and reverted 2026-09-30 after a replay moved 90 rows a year.
# WordPress (and its S3 offload) files uploads by posting month.
_UPLOAD_MONTH = re.compile(r'/(?:wp-content/uploads|media)/((?:19|20)\d{2})/(0[1-9]|1[0-2])/')
# A six-digit YYMMDD, on its own between separators: Strike Point's
# 'SKP_FS_211231_Q4', 'financials-180930'; with dots, South Pacific's
# '24.06.30_South-Pacific-Metals_FS'. Filename only, and only when it is a
# month-end: any other six digits are an id.
_DATE_YYMMDD = re.compile(r'(?<![\d.])([12]\d)[._-]?(0[1-9]|1[0-2])[._-]?(0[1-9]|[12]\d|3[01])(?!\d|\.\d)')


def _filename_dates(filename: str) -> str:
    def short_year(m):
        return f'{m.group(1)} {m.group(2)} 20{m.group(3)}'

    def month_year(m):
        month, year = _MONTHS[m.group(1).lower()], int(m.group(2))
        return f'{m.group(1)} {calendar.monthrange(year, month)[1]} {year}'

    def yymmdd(m):
        y, mo, d = 2000 + int(m.group(1)), int(m.group(2)), int(m.group(3))
        if _safe_date(y, mo, d) and d == calendar.monthrange(y, mo)[1]:
            return f'{y}-{mo:02d}-{d:02d}'
        return m.group(0)

    name = _GLUED_MONTH.sub(' ', filename)
    name = _MONTH_DAY_SHORT_YEAR.sub(short_year, name)
    name = _MONTH_YEAR.sub(month_year, name)
    return _DATE_YYMMDD.sub(yymmdd, name)


def _period_end_from_upload(filename: str, path: str) -> Optional[date]:
    """
    A month-end named without a year, dated by the upload folder: Tinka's
    'TKMDAJun30.pdf' under /wp-content/uploads/2026/08/ is June 30, 2026.
    The filing was posted after its period closed, so the month-end falls
    before the upload month, in its year or the one before.
    """
    up = _UPLOAD_MONTH.search(path or '')
    if not up:
        return None
    uy, um = int(up.group(1)), int(up.group(2))
    for m in _MONTH_DAY.finditer(filename):
        month, day = _MONTHS.get(m.group(1).lower()), int(m.group(2))
        if not month or day < 28:
            continue
        for y in (uy, uy - 1):
            pe = month_end(y, month)
            if (day == pe.day or (month == 2 and day == 28)) and pe < date(uy, um, 1):
                return pe
    return None


def classify_candidate(link_text: str, url: str, context: str = '',
                       fye_month: Optional[int] = None, fye_day: Optional[int] = None,
                       on_financials_page: bool = False,
                       calendar: Optional[FiscalCalendar] = None) -> Dict:
    """
    Decide what a linked document is and how sure we are.

    Two haystacks are read in priority order: the link text plus the URL's
    filename (what the document calls itself), and then the surrounding row
    or heading (what the page says about it). Kind comes from the first that
    answers; period from whichever is more specific.
    """
    path = urlparse(url or '').path
    # Fully decoded: '%2C' left in 'June%2030%2C%202025' hid the date.
    filename = unquote(path.rsplit('/', 1)[-1])
    dated_name = _filename_dates(filename)
    text = link_text or ''
    own = f'{text} {dated_name}'
    own_norm = _norm(own)
    ctx_norm = _norm(context or '')
    # The context is 'heading | row'. The row is about this link; the heading
    # may be about the whole page.
    heading, sep, row = (context or '').partition(' | ')
    if not sep:
        heading, row = '', context or ''
    reasons: List[str] = []
    score = 0

    def _hit(pattern, *hays):
        return any(pattern.search(h) for h in hays if h)

    def _kinds(raw: str, in_filename: bool = False) -> Tuple[bool, bool, bool, bool]:
        norm = _norm(raw)
        fs = _hit(_KIND_FS, raw, norm) or (in_filename and bool(_FILENAME_FS.search(raw)))
        mda = _hit(_KIND_MDA, raw, norm) or (in_filename and bool(_FILENAME_MDA.search(raw)))
        return fs, mda, _hit(_KIND_ANNUAL_REPORT, raw, norm), _hit(_KIND_AIF, raw, norm)

    fn_kinds, text_kinds = _kinds(filename, in_filename=True), _kinds(text)
    has_fs, has_mda, has_ar, has_aif = (a or b for a, b in zip(fn_kinds, text_kinds))
    us_form = _hit(_US_ANNUAL_FORM, own, own_norm)
    us_10q, us_10k = _hit(_US_10Q, own, own_norm), _hit(_US_10K, own, own_norm) and not has_ar
    if has_fs and has_mda:
        # Statements AND MD&A named between link and filename. The anchor's
        # own words decide when they name only one — Nuvau's 'Q3 – MD&A'
        # points at '...-FS-MDA-2025-Q3.pdf' — and its last segment when the
        # anchor repeats the row title: Corcel's 'Q3 Financial Statements &
        # MD&A – March 31, 2026 – Download MD&A'. Ten MD&As were catalogued
        # and processed as statements this way (2026-09-28). Not the
        # filename: Altius names every upload 'fs_<id>.pdf'.
        tail = re.split(r'\s[–—-]\s|\|', text)[-1]
        for fs, mda, _, _ in (_kinds(tail), text_kinds):
            if fs != mda:
                if fs and fn_kinds[0] and fn_kinds[1]:
                    # 'Financial Statements' -> 'Q3-2025-FS-and-MDA.pdf': the
                    # anchor names the lead part of a combined file. Only an
                    # anchor naming the MD&A alone overrides such a filename.
                    break
                has_fs, has_mda = fs, mda
                reasons.append(f"the link names only the {'statements' if fs else 'MD&A'}")
                break
    if has_fs != has_mda and fn_kinds[0] != fn_kinds[1] and (has_fs, has_mda) != fn_kinds[:2]:
        # The anchor names one kind, the filename the other. Targa's every
        # anchor reads 'Financials'; 'Targa-2026-MDA_FINAL.pdf' in a row
        # titled 'Management's Discussion and Analysis' is the MD&A. The
        # row decides, and only when it agrees with the filename.
        row_fs, row_mda, _, _ = _kinds(row)
        if (row_fs, row_mda) == fn_kinds[:2]:
            has_fs, has_mda = fn_kinds[:2]
            reasons.append(f"the filename and the row name the {'statements' if has_fs else 'MD&A'}")
    names_kind = has_fs or has_mda or has_ar or has_aif or us_form or us_10q or us_10k

    is_french = (bool(_FRENCH_PATH.search(path)) or _hit(_FRENCH_WORDS, own, own_norm)
                 or (_hit(_FRENCH_WORDS, row) and not _hit(_ENGLISH_FILING, row)))

    # The link's own words and its filename; the row or heading only when
    # the kind is read from it (a row listing the annual report AND the
    # ESTMA report keeps an 'Annual Report' link).
    is_estma = _hit(_ESTMA, own, filename)
    from_context = False
    if not names_kind:
        for part in (row, heading):
            part_kinds = _kinds(part)
            if any(part_kinds):
                has_fs, has_mda, has_ar, has_aif = part_kinds
                from_context = True
                is_estma = is_estma or _hit(_ESTMA, part)
                break

    is_negative = (is_estma or _hit(_NEGATIVE_HINT, own, own_norm) or bool(_RELEASE_PATH.search(path))
                   or (not names_kind and _hit(_RESULTS_RELEASE, own, own_norm)))
    if is_estma:
        reasons.append('ESTMA report (payments to governments), not a financial filing')
        score -= 60
    elif is_negative:
        reasons.append('reads as a technical/presentation/news/governance document')
        score -= 60

    annual_hint = _hit(_ANNUAL_HINT, own, own_norm) or (not _hit(_INTERIM_HINT, own, own_norm)
                                                           and _hit(_ANNUAL_HINT, context, ctx_norm))
    interim_hint = _hit(_INTERIM_HINT, own, own_norm) or (not annual_hint
                                                             and _hit(_INTERIM_HINT, context, ctx_norm))

    if calendar is not None:
        fye_month, fye_day = calendar.month, calendar.day

    def _read_period(m, d):
        p = parse_period(own, m, d, context=context, annual=annual_hint and not interim_hint)
        if p['fiscal_year'] is None:
            pe = _period_end_from_upload(dated_name, path)
            if pe:
                fy, q = fiscal_position(pe, m)
                p.update(period_end=pe, fiscal_year=fy, fiscal_quarter=q or p['fiscal_quarter'], inferred=True)
                p['reasons'].append(f'period end {pe.isoformat()} from the filename and its upload month')
        return p

    period = _read_period(fye_month, fye_day)
    if calendar is not None and calendar.changed:
        # Which of the company's two calendars this filing belongs to: its
        # stated period end, else the month it was uploaded.
        # A label ('Q3 2023') has no date of its own: the period it names on
        # the current calendar still says which side of the change it is on,
        # since a quarter of a year before the change is old-calendar
        # whichever way it is numbered (Tudor's 'TUD-Q3-2023-FS.pdf',
        # uploaded in 2025, is December 2022 on its March calendar).
        stated = period['period_end'] if period['period_end'] and not period['inferred'] else None
        labelled = period['period_end'] if period['inferred'] else None
        up = _UPLOAD_MONTH.search(path or '')
        uploaded = date(int(up.group(1)), int(up.group(2)), 1) if up else None
        if (stated and calendar.before_change(stated)) or (
                not stated and labelled and calendar.before_change(labelled)) or (
                not stated and not labelled and calendar.before_change(uploaded, posted=True)):
            fye_month, fye_day = calendar.previous_month, calendar.previous_day
            period = _read_period(fye_month, fye_day)
            period['reasons'].append(f'read on the year-end before {calendar.changed_after.isoformat()}')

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
    if us_form or us_10k:
        is_annual = True
        period['fiscal_quarter'] = 4
    if us_10q:
        is_annual = False
    if is_annual and quarter is None:
        period['fiscal_quarter'] = 4
    if (has_ar or has_aif) and not (has_fs or has_mda):
        # An annual report or AIF is annual whatever quarter its row names:
        # Tudor's 'TUD-AIF-12.31.2025' sits in a 'Third Quarter Report' row.
        is_annual, period['fiscal_quarter'] = True, 4

    includes_mda = False
    if has_aif and not (has_fs or has_mda or has_ar) and fye_month and period['period_end'] \
            and period['period_end'].month != fye_month:
        # An AIF is dated the day it is filed, months after its year-end:
        # Talisker's 'tsk-annual-information-form-mar31-26-final.pdf' is the
        # 2025 AIF.
        pe = last_year_end_before(period['period_end'], fye_month)
        period.update(period_end=pe, fiscal_year=fiscal_position(pe, fye_month)[0], fiscal_quarter=4,
                      inferred=True)
        period['reasons'].append('AIF dated after its year-end')

    if us_form:
        kind = 'other_financial'
        reasons.append('US annual form (20-F / 40-F): catalogued, not queued')
    elif us_10q or us_10k:
        kind = 'interim_fs' if us_10q else 'annual_fs'
        includes_mda = True
        reasons.append(f"US form {'10-Q' if us_10q else '10-K'}: statements and MD&A in one document")
    elif has_fs and has_mda:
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
        'is_french': is_french,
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

_DOUBLED_SCHEME = re.compile(r'^https?:/*(?=https?://)', re.IGNORECASE)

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
        # North Peak's page writes every link 'http://https://host/...'; the
        # host then parses as 'https' and the GPU worker refuses the download.
        href = _DOUBLED_SCHEME.sub('', href)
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

_IR_HOST = re.compile(r'(?:investors?|ir)\.[a-z0-9-]+(?:\.[a-z0-9-]+)+$')


def _ir_parent(link_host: str) -> str:
    """'gmin.gold' for 'investors.gmin.gold'; '' for a host that is not an IR host."""
    return link_host.split('.', 1)[1] if _IR_HOST.match(link_host) else ''


def _dominant_link_host(soup, base_url: str) -> str:
    """
    The host most of a homepage's links resolve to, an IR host counted as its
    parent. It is the site's own host unless the site redirects: G2's
    g2goldfields.com serves gmin.gold's page, 45 of whose links go to
    gmin.gold, 9 to investors.gmin.gold and 14 are relative (2026-09-28).
    """
    counts: Dict[str, int] = {}
    for link in soup.find_all('a', href=True):
        try:
            href = _DOUBLED_SCHEME.sub('', (link.get('href') or '').strip())
            h = (urlparse(urljoin(base_url, href)).hostname or '')
        except Exception:
            continue
        h = h.lower().removeprefix('www.')
        if h:
            h = _ir_parent(h) or h
            counts[h] = counts.get(h, 0) + 1
    return max(counts, key=counts.get) if counts else ''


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
    host = (urlparse(base_url).hostname or '').lower().removeprefix('www.')
    site_hosts = {h for h in (host, _dominant_link_host(soup, base_url)) if h}
    strong, weak = [], []
    for link in soup.find_all('a', href=True):
        href = _DOUBLED_SCHEME.sub('', (link.get('href') or '').strip())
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
        # The site's own host, a subdomain of it, or an investor-relations
        # host: g2goldfields.com now serves gmin.gold, whose statements are on
        # investors.gmin.gold (a Q4 platform site); dropped as off-site, the
        # company was 'no_page' after ten page loads. An IR host counts only
        # when its parent is the site's host or the one the page's links
        # mostly go to: a link to a partner's or parent's investors site would
        # otherwise have its filings catalogued, and its page stored as the
        # financials_url visited first, under this company. It must also pass
        # the SSRF gate the candidates pass.
        link_host = (urlparse(full).hostname or '').lower().removeprefix('www.')
        own_site = bool(host) and (link_host == host or link_host.endswith('.' + host))
        if not own_site and not (_ir_parent(link_host) in site_hosts and is_safe_candidate_url(full)):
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
                              fye_day: Optional[int] = None,
                              calendar: Optional[FiscalCalendar] = None) -> List[Dict]:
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
            calendar=calendar,
        )
        if verdict['kind'] is None or verdict['is_negative']:
            continue
        if verdict['score'] < CATALOGUE_THRESHOLD:
            continue
        merged = dict(cand)
        merged.update(verdict)
        merged['canonical_url'] = key
        ranked.append(merged)
    ranked = [c for c in ranked if not (c['is_french'] and _has_english_twin(c, ranked))]
    ranked.sort(key=lambda c: (c['score'], c['period_end'] or date.min), reverse=True)
    return ranked


def _has_english_twin(french: Dict, ranked: List[Dict]) -> bool:
    """
    True when a non-French candidate of the same kind covers the same period.
    Wallbridge posts every filing in both languages; its French MD&As were
    GPU-processed and indexed beside the English ones (#6182, #6186, #6190).
    A French-only filing, with no twin, is kept.
    """
    for c in ranked:
        if c['is_french'] or c['kind'] != french['kind']:
            continue
        if french['period_end'] and c['period_end'] == french['period_end']:
            return True
        if french['fiscal_quarter'] and (c['fiscal_year'], c['fiscal_quarter']) == \
                (french['fiscal_year'], french['fiscal_quarter']):
            return True
    return False


# --------------------------------------------------------------------------
# Calendar helpers
# --------------------------------------------------------------------------

# Only annual filings this close to the most recent one teach the year-end.
YEAR_END_WINDOW_DAYS = 3 * 366


def learn_fiscal_year_end(annual_period_ends: List[date]) -> Tuple[Optional[int], Optional[int]]:
    """
    Most common (month, day) among the recent annual statements found.

    Recent, because issuers change their year-end and the old one outnumbers
    the new for a decade: Altius moved from April 30 to December 31 and
    Gold Terra from January 31 to December 31, and both were learned as the
    old date from twenty years of archive (2026-09-28). Within the window a
    single misread date — a posting date taken for a period end — is still
    outvoted. Ties go to the most recent.
    """
    if not annual_period_ends:
        return None, None
    latest = max(annual_period_ends)
    counts: Dict[Tuple[int, int], Tuple[int, date]] = {}
    for d in annual_period_ends:
        if (latest - d).days > YEAR_END_WINDOW_DAYS:
            continue
        n, last = counts.get((d.month, d.day), (0, d))
        counts[(d.month, d.day)] = (n + 1, max(last, d))
    (month, day), _ = max(counts.items(), key=lambda kv: kv[1])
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
