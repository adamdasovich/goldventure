"""
Calendar-driven hunter for management information circulars.

The financial hunter (financial_hunter.py) visits a company at its next
filing deadline; this module visits it before its next shareholders' meeting.
A circular is posted three to six weeks before the meeting it is for: an
issuer using notice-and-access (NI 54-101) must post the meeting materials
on a website other than SEDAR+, which is why junior miners' own sites carry
them. Almost every company here holds one annual meeting a year, so once its
meeting day is known the circular's arrival is predictable to within a few
weeks; a special meeting (an arrangement, a consolidation) is announced by a
news release first, and core/tasks_circulars.py brings the visit forward when
one appears.

What this module does, per company:

  1. Find the page(s) where the meeting materials live: the page that last
     yielded circulars, then the financials page the financial hunt found
     (many sites keep "AGM materials" there), then homepage links that read
     as an AGM / shareholder-meeting / meeting-materials page, then a short
     list of conventional paths.
  2. Pull every PDF / download link with its row and heading
     (financial_hunter.extract_financial_candidates: the extraction is not
     specific to financial filings).
  3. Classify each link: is it the circular, as opposed to the notice of
     meeting alone, the form of proxy, the voting instruction form, the
     notice-and-access notification or the report of voting results that sit
     beside it; for which meeting year; annual, annual and special, or
     special.
  4. Decide when to come back: before next year's meeting, from the meeting
     day learned (schedule_next_visit).

The company website is the only source, as for the other hunts; SEDAR+ is
not fetched.
"""

import asyncio
import calendar
import logging
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, Iterable, List, Optional, Tuple
from urllib.parse import unquote, urljoin, urlparse

from bs4 import BeautifulSoup

from .financial_hunter import (
    _BARE_YEAR,
    _DOUBLED_SCHEME,
    _FRENCH_PATH,
    _SEDAR_HOSTS,
    _dates_in,
    _dominant_link_host,
    _ir_parent,
    _year_ok,
    extract_financial_candidates,
)
from .report_hunter import (
    _fetch,
    canonical_document_url,
    head_size_mb,
    is_safe_candidate_url,
    normalize_url,
)

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------
# Calendar
# --------------------------------------------------------------------------

# Visits around the expected meeting day E, in days from E. The circular is
# posted 21-45 days ahead (30 at least under notice-and-access); the visit
# after E catches a site that posts late, or a meeting that moved a week.
VISIT_OFFSETS_DAYS = (-45, -28, -14, 7)
# After E plus this many days with no circular, the cycle is a miss and the
# schedule rolls to next year's meeting.
GIVE_UP_AFTER_DAYS = 21
# Once the cycle's circular is found, the next cycle opens this long before
# next year's meeting (the first of VISIT_OFFSETS_DAYS).
NEXT_CYCLE_LEAD_DAYS = 45
# Every active company is visited at least this often regardless: a special
# meeting the news trigger missed, a site redesign.
ROUTINE_RECRAWL_DAYS = 180
NO_PAGE_RETRY_DAYS = 90
SEDAR_ONLY_RETRY_DAYS = 120
# Meeting day when nothing is known: most issuers here have a December
# year-end and meet within six months of it.
DEFAULT_MEETING_MONTH = 6
DEFAULT_MEETING_DAY = 15
YEAR_END_TO_MEETING_MONTHS = 6
# A circular counts for the cycle when its meeting is within this many days
# of the expected day (meetings drift by a few weeks year to year).
SAME_CYCLE_DAYS = 75
# A meeting date learned more than this long ago says little about this year.
LEARN_WINDOW_DAYS = 3 * 366

# A release naming a special meeting, an arrangement or a circular brings the
# visit forward: the next run, then these many days after the release, while
# the release is at most TRIGGER_WINDOW_DAYS old.
TRIGGER_FOLLOW_UP_DAYS = (1, 14, 28)
TRIGGER_WINDOW_DAYS = 35

# Circulars whose meeting fell within this many years are queued to the GPU;
# older ones are catalogued as archived. Two years: the summary compensation
# table of each circular covers two financial years (Form 51-102F6V, venture
# issuers) or three (Form 51-102F6), so two circulars give three to four
# years of pay.
BACKFILL_YEARS = 2

CATALOGUE_THRESHOLD = 45
QUEUE_THRESHOLD = 60

# A circular is 0.5-5 MB; one for an arrangement, with the fairness opinion
# and the plan attached, can run to 20 MB or more. Past this it is not worth
# GPU time without a look.
MAX_QUEUE_SIZE_MB = 60.0


def _on(year: int, month: int, day: int) -> date:
    """date(year, month, day), the day clamped to the month's length."""
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def _plus_year(d: date) -> date:
    return _on(d.year + 1, d.month, d.day)


def meeting_month_from_year_end(fye_month: int) -> int:
    """The month YEAR_END_TO_MEETING_MONTHS after a fiscal year-end month."""
    return (fye_month - 1 + YEAR_END_TO_MEETING_MONTHS) % 12 + 1


def expected_meeting(today: date, month: int, day: Optional[int]) -> date:
    """
    The meeting the current cycle waits for: the first meeting day on
    (month, day) that is not more than GIVE_UP_AFTER_DAYS in the past.
    """
    day = day or DEFAULT_MEETING_DAY
    for year in (today.year - 1, today.year, today.year + 1):
        e = _on(year, month, day)
        if e + timedelta(days=GIVE_UP_AFTER_DAYS) >= today:
            return e
    return _on(today.year + 1, month, day)


def learn_meeting_day(meeting_dates: Iterable[date], today: date) -> Tuple[Optional[int], Optional[int]]:
    """
    (month, day) of the most recent annual meeting within LEARN_WINDOW_DAYS.
    The most recent, not the most common: a company that moved its meeting
    from June to September keeps the new date.
    """
    recent = [d for d in meeting_dates if d and today - timedelta(days=LEARN_WINDOW_DAYS) <= d]
    if not recent:
        return None, None
    latest = max(recent)
    return latest.month, latest.day


def found_for_cycle(expected: date, meeting_dates: Iterable[date],
                    meeting_years_undated: Iterable[int] = ()) -> bool:
    """True when a circular on file is for the meeting the cycle waits for."""
    if any(d and abs((d - expected).days) <= SAME_CYCLE_DAYS for d in meeting_dates):
        return True
    return expected.year in set(y for y in meeting_years_undated if y)


def schedule_next_visit(today: date, expected: date, found: bool,
                        trigger_release_date: Optional[date] = None) -> date:
    """
    The day of the next visit.

    Found: the next cycle's first visit, NEXT_CYCLE_LEAD_DAYS before next
    year's meeting. Not found: the next of the VISIT_OFFSETS_DAYS around the
    expected meeting, or next year's cycle once they are spent. Never more
    than ROUTINE_RECRAWL_DAYS away, brought forward by a recent trigger
    release, and never today.
    """
    if found:
        nxt = _plus_year(expected) - timedelta(days=NEXT_CYCLE_LEAD_DAYS)
    else:
        nxt = None
        for off in VISIT_OFFSETS_DAYS:
            d = expected + timedelta(days=off)
            if d > today:
                nxt = d
                break
        if nxt is None:
            nxt = _plus_year(expected) - timedelta(days=NEXT_CYCLE_LEAD_DAYS)
    nxt = min(nxt, today + timedelta(days=ROUTINE_RECRAWL_DAYS))
    if trigger_release_date and today <= trigger_release_date + timedelta(days=TRIGGER_WINDOW_DAYS):
        for off in TRIGGER_FOLLOW_UP_DAYS:
            d = trigger_release_date + timedelta(days=off)
            if d > today:
                nxt = min(nxt, d)
                break
    return max(nxt, today + timedelta(days=1))


# --------------------------------------------------------------------------
# News: meeting results and triggers
# --------------------------------------------------------------------------

# A release reporting the annual meeting's outcome is dated the day of the
# meeting or the day after; its date teaches the meeting day. Only the
# ANNUAL meeting: a special meeting's vote on a transaction would set the
# annual meeting day to its date, so "Results of Shareholder Meeting" and
# "Shareholders Approve ..." are left out. Widened 2026-12-08 (the Jev
# audit's meeting item, meeting_regex_scan.py: ~35 of the annual results
# headlines since 2024 were missed): a year before AGM / AGSM ("Results of
# 2026 AGM"), "Annual and General" and a shareholders' word before "Meeting"
# ("Results of 2026 Annual General and Special Shareholders Meeting"), no
# "of" ("Results Annual General Shareholders Meeting"), "Results of Voting
# at", "AGSM Meeting Results", the company's name between "Voting Results
# from" and its annual meeting, all resolutions or matters approved or
# passed at it, directors elected at it, and "Reports on" it.
# Narrowed 2026-12-09 (the code review of that widening), each a headline
# about the meeting that is not its result: "Reports on Annual General
# Meeting Date and Record Date" (a date, record date, notice, materials or
# postponement after it), "Voting Results from Special Meeting and Notice of
# Annual General Meeting" (the company-name span may not cross a meeting,
# "special" or a notice), "Announces Year-End Results Annual Meeting Date"
# (without "of" / "from", nothing may follow the meeting but the headline's
# end, "held", "of shareholders", a date or a separator) and "Semi-Annual
# Meeting Results" ("annual" starts a word).
_YEAR_ = r'(?:(?:19|20)\d{2}\s+)?'
_ANNUAL_MEETING = (r'(?<![a-z-])(?<!semi\s)annual(?:\s+general)?(?:\s+(?:and|&)\s+(?:special|general))?\s+'
                   r"(?:general\s+)?(?:shareholders?['’]?\s+|stockholders?['’]?\s+)?meeting")
_THE = r'(?:the\s+|its\s+)?'
# Words after the meeting that make the headline its date, notice or papers.
_NOT_ITS_RESULT = r'(?![^,;:|]*?\b(?:date|record|notice|materials|postpone))'
_MONTH = (r'(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|'
          r'sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+\d')
# What may follow "Results <annual meeting>" with no "of" / "from" between.
_BARE_RESULTS_END = (r'(?=\s*$|\s*[,;:|&(]|\s+[-–—]\s|\s+held\b|\s+of\s+(?:the\s+)?(?:shareholders|stockholders)\b|'
                     r'\s+(?:on\s+)?' + _MONTH + ')')
AGM_RESULTS = re.compile(
    r'results?\s+(?:of|from)\s+(?:voting\s+at\s+)?' + _THE + _YEAR_ + _ANNUAL_MEETING + '|'
    r'results?\s+(?:voting\s+at\s+)?' + _THE + _YEAR_ + _ANNUAL_MEETING + _BARE_RESULTS_END + _NOT_ITS_RESULT + '|'
    + _ANNUAL_MEETING + r'\s+(?:voting\s+)?results|'
    r'(?<![a-z])(?:agm|agsm)\s+(?:meeting\s+)?(?:voting\s+)?results|'
    r'(?:voting\s+)?results\s+(?:of|from)\s+' + _THE + _YEAR_ + r'(?:agm|agsm)(?![a-z])|'
    r'voting\s+results\s+from\s+(?:(?!meeting|special|notice)[^,;:]){2,60}?\s' + _ANNUAL_MEETING + '|'
    r'(?:approves?|approved|pass(?:es|ed)?)\s+all\s+(?:matters|resolutions)\s+at\s+' + _THE + _YEAR_
    + r'(?:' + _ANNUAL_MEETING + r'|agm|agsm)(?![a-z])|'
    r'elects?\s+(?:\w+\s+)?directors\s+at\s+' + _THE + _YEAR_ + r'(?:' + _ANNUAL_MEETING + r'|agm|agsm)(?![a-z])|'
    r'reports?\s+on\s+' + _THE + _YEAR_ + _ANNUAL_MEETING + _NOT_ITS_RESULT,
    re.IGNORECASE,
)
# A release that says a circular is coming or out: a special meeting, an
# arrangement put to shareholders, the circular filed or mailed.
MEETING_TRIGGER = re.compile(
    r'special\s+(?:general\s+)?meeting|plan\s+of\s+arrangement|arrangement\s+agreement|'
    r'information\s+circular|proxy\s+circular|'
    r'notice\s+of\s+(?:(?:annual|special)\s+)?(?:general\s+)?meeting|'
    r'(?:files?|filing\s+of|mails?|mailing\s+of)\s+(?:of\s+)?(?:the\s+)?'
    r'(?:meeting\s+materials|(?:management\s+)?(?:information\s+)?circular)',
    re.IGNORECASE,
)


def is_agm_results(title: str) -> bool:
    return bool(AGM_RESULTS.search(title or ''))


def is_meeting_trigger(title: str) -> bool:
    return bool(MEETING_TRIGGER.search(title or ''))


# --------------------------------------------------------------------------
# Classification
# --------------------------------------------------------------------------

# The circular named. 'Circular' alone is a link's whole text in a row of
# AGM materials ("Notice | Circular | Proxy"); it scores below the full name.
_CIRCULAR_FULL = re.compile(
    r'(?:management\s+)?(?:information|proxy)\s+circular|management\s+circular|'
    r'proxy\s+statement|circulaire(?:\s+d[\'’]information|\s+de\s+sollicitation)?',
    re.IGNORECASE,
)
_CIRCULAR_BARE = re.compile(r'(?<![a-z])circulars?(?![a-z])', re.IGNORECASE)
# File names abbreviate: '2025-MIC.pdf', 'xyz_infocirc_2024.pdf'.
_FILENAME_CIRCULAR = re.compile(r'(?<![A-Za-z])MIC(?![a-z])|(?i:info[\s_.-]*circ)')

# The papers that sit beside the circular. Read in the link text and the
# file name only: a row of AGM materials names all of them, and the row is
# what every link in it shares.
_NEGATIVE = re.compile(
    r'form\s+of\s+proxy|proxy\s+(?:form|card)s?|(?<![a-z])proxy(?=\s*$)|'
    r'voting\s+instruction|(?<![a-z])vifs?(?![a-z])|'
    r'(?:request|return|reply)\s*(?:form|card)s?|supplemental\s+mail(?:ing)?|'
    # The notice-and-access notice, however it is named: Velocity's
    # 'vlc-2026-agm-notice_access.pdf' was read as the circular in the
    # 2026-11-29 dry run. A paper that names the circular as well never
    # reaches this pattern.
    r'notice[\s-]*(?:(?:and|&)[\s-]*)?access(?![a-z])|'
    r'(?:report\s+(?:of|on)\s+)?voting\s+results|scrutineer|minutes|'
    r'presentation|webcast|transcript|'
    r'financial\s+statements?|md\s*&\s*a|(?<![a-z])mda(?![a-z])|annual\s+report|'
    r'technical\s+report|43-?101|news\s+release|press\s+release|'
    r'(?:stock|share)\s+option\s+plan|omnibus|incentive\s+plan|'
    r'(?<![a-z])articles(?![a-z])|by-?laws?|charter|mandate|code\s+of',
    re.IGNORECASE,
)
# Negatives that hold even when the circular is named: "News release: X files
# its information circular" is a release, "Voting results" a report on one.
_HARD_NEGATIVE = re.compile(
    r'(?:report\s+(?:of|on)\s+)?voting\s+results|request\s+card|financial\s+statements?|'
    r'technical\s+report|43-?101|news\s+release|press\s+release',
    re.IGNORECASE,
)
# The notice of meeting alone is two pages; a link naming it and not the
# circular is not the circular. Combined PDFs name both.
_NOTICE_ONLY = re.compile(r'notice\s+of\s+(?:(?:the\s+)?(?:annual|special)\s+)?(?:general\s+)?meeting',
                          re.IGNORECASE)
# "proxy" anywhere in a file name that does not name the circular is the
# proxy (2026-12-02): Argentina Lithium links every AGM paper as "PDF" under
# a heading that names the circular, and 'amyq_sedar_proxy_english.pdf'
# passed _NEGATIVE, which wants "proxy" last. A file name that says "proxy
# circular" or "proxy statement" names the circular and never reaches this.
_FILE_PROXY = re.compile(r'(?<![a-z])proxy(?![a-z])', re.IGNORECASE)

# Link texts that say nothing about the document: the row or heading does.
_GENERIC_LINK = re.compile(
    r'^(?:download|view|pdf|english|en|here|click\s+here|read\s+more|link|open|document|'
    r'(?:download|view)\s+(?:pdf|document|file)|\(?pdf\)?|[\d\s.,/-]*|[a-z]{3,9}\.?\s+\d{1,2},?\s+\d{4})$',
    re.IGNORECASE,
)

_MEETING_WORDS = re.compile(
    r'(?<![a-z])agm(?![a-z])|(?<![a-z])agsm(?![a-z])|annual\s+(?:general\s+)?(?:and\s+special\s+)?meeting|'
    r'special\s+(?:general\s+)?meeting|shareholders?[\'’]?\s+meeting|meeting\s+materials|'
    r'notice[\s-]*(?:and|&)[\s-]*access',
    re.IGNORECASE,
)
_ANNUAL_SPECIAL = re.compile(
    r'annual\s+(?:general\s+)?(?:and|&)\s+special|(?<![a-z])agsm(?![a-z])|'
    r'annual\s+general\s+and\s+special|assembl[ée]e\s+(?:g[ée]n[ée]rale\s+)?annuelle\s+et\s+extraordinaire',
    re.IGNORECASE,
)
_SPECIAL = re.compile(
    r'special\s+(?:general\s+)?meeting|(?<![a-z])sgm(?![a-z])|plan\s+of\s+arrangement|'
    r'assembl[ée]e\s+(?:g[ée]n[ée]rale\s+)?extraordinaire',
    re.IGNORECASE,
)
_ANNUAL = re.compile(r'annual|(?<![a-z])agm(?![a-z])|annuelle', re.IGNORECASE)

_FRENCH_WORDS = re.compile(
    r'circulaire|assembl[ée]e|avis\s+de\s+convocation|procuration|actionnaires',
    re.IGNORECASE,
)
# A date in a link or a row is the meeting's when "meeting", "AGM" or "held"
# is beside it; otherwise it may be the circular's own date or the posting
# day, and only its year is taken.
_UPLOAD_MONTH = re.compile(r'/(?:wp-content/uploads|media|uploads)/((?:19|20)\d{2})/(0[1-9]|1[0-2])/')


def _filename(url: str) -> str:
    """The file name of a URL, decoded, its extension dropped."""
    path = unquote(urlparse(url or '').path or '')
    name = path.rsplit('/', 1)[-1]
    return re.sub(r'\.(?:pdf|docx?|html?)$', '', name, flags=re.IGNORECASE)


def _spaced(name: str) -> str:
    return re.sub(r'[_.+-]+', ' ', name or '')


def _meeting_year(link_text: str, filename: str, context: str, url: str,
                  today: Optional[date] = None) -> Tuple[Optional[int], Optional[date], List[str]]:
    """
    (meeting_year, meeting_date, reasons) from the link, file name, row and
    upload folder, in that order. A full date is taken as the meeting's when
    the text around it names the meeting; otherwise only its year counts.
    """
    today = today or date.today()
    reasons: List[str] = []
    # The file name is read as it is for dates ('2025-06-18', '20250618'
    # need their separators) and spaced out for words ('annual_meeting').
    for label, text, words in (('link', link_text, link_text),
                               ('filename', filename, _spaced(filename)),
                               ('context', context, context)):
        if not text:
            continue
        dates = [d for d in _dates_in(text) if d <= today + timedelta(days=200)]
        if dates:
            if _MEETING_WORDS.search(words) or re.search(r'(?<![a-z])held(?![a-z])', words, re.IGNORECASE):
                reasons.append(f'meeting date from {label}')
                return dates[0].year, dates[0], reasons
            reasons.append(f'year from a date in the {label}')
            return dates[0].year, None, reasons
        years = [int(y) for y in _BARE_YEAR.findall(text)
                 if _year_ok(int(y)) and int(y) <= today.year + 1]
        if years:
            reasons.append(f'year from the {label}')
            return max(years), None, reasons
    m = _UPLOAD_MONTH.search(url or '')
    if m:
        reasons.append('year from the upload folder')
        return int(m.group(1)), None, reasons
    return None, None, reasons


def _kind(*texts: str) -> str:
    """annual_special / special / annual / unknown, from the first text that says."""
    for text in texts:
        if not text:
            continue
        if _ANNUAL_SPECIAL.search(text):
            return 'annual_special'
        if _SPECIAL.search(text) and not _ANNUAL.search(text):
            return 'special'
        if _ANNUAL.search(text):
            return 'annual'
    return 'unknown'


def classify_circular_candidate(link_text: str, url: str, context: str = '',
                                on_meeting_page: bool = False,
                                today: Optional[date] = None) -> Dict:
    """
    Is this link a management information circular, and for which meeting?

    Returns {'is_circular', 'is_negative', 'score', 'score_reasons', 'kind',
    'meeting_year', 'meeting_date', 'is_french'}. A link is a circular when
    its text, its file name or (for a link text that says nothing) its row
    names one, and none of the papers beside a circular is what the link
    names.
    """
    link_text = (link_text or '').strip()
    filename = _filename(url)
    spaced_name = _spaced(filename)
    reasons: List[str] = []
    score = 0

    named_full = bool(_CIRCULAR_FULL.search(link_text))
    named_link = named_full or bool(_CIRCULAR_BARE.search(link_text))
    named_file = bool(_CIRCULAR_FULL.search(spaced_name) or _CIRCULAR_BARE.search(spaced_name)
                      or _FILENAME_CIRCULAR.search(filename))
    generic_link = not link_text or bool(_GENERIC_LINK.match(link_text))
    # The context is 'heading | row' (financial_hunter._context_for). For a
    # link whose text says nothing, the row speaks for it: a "Download" in a
    # row that reads "Form of Proxy" is the proxy, whatever the heading
    # above the list says. The heading counts only when the row names no
    # other paper.
    heading, _, row = (context or '').partition(' | ')
    if not row:
        heading, row = '', heading
    row_names = bool(_CIRCULAR_FULL.search(row) or _CIRCULAR_BARE.search(row))
    row_negative = not row_names and bool(_NEGATIVE.search(row) or _NOTICE_ONLY.search(row))
    heading_names = bool(_CIRCULAR_FULL.search(heading) or _CIRCULAR_BARE.search(heading))
    named_context = generic_link and (row_names or (heading_names and not row_negative))

    out = {'is_circular': False, 'is_negative': False, 'score': 0, 'score_reasons': reasons,
           'kind': 'unknown', 'meeting_year': None, 'meeting_date': None, 'is_french': False}

    if named_link and _HARD_NEGATIVE.search(link_text):
        reasons.append('link names a paper that is not the circular')
        out['is_negative'] = True
        return out
    if not named_link and _NEGATIVE.search(link_text):
        reasons.append('link names a paper beside the circular')
        out['is_negative'] = True
        return out
    if not named_link and not named_file and (_NEGATIVE.search(spaced_name) or _FILE_PROXY.search(spaced_name)):
        reasons.append('file name names a paper beside the circular')
        out['is_negative'] = True
        return out
    if generic_link and not named_file and row_negative:
        reasons.append('row names a paper beside the circular')
        out['is_negative'] = True
        return out
    if not (named_link or named_file or named_context):
        return out
    # The file name speaks for a link that says nothing: Argentina Lithium's
    # "PDF" to 'lit_2026_agsm_notice_of_meeting_final.pdf' (2026-12-02).
    if not named_link and not named_file and (
            _NOTICE_ONLY.search(link_text) or (generic_link and _NOTICE_ONLY.search(spaced_name))):
        reasons.append('notice of meeting alone')
        out['is_negative'] = True
        return out

    if named_full:
        score += 60
        reasons.append('link names the circular')
    elif named_link:
        score += 50
        reasons.append("link reads 'circular'")
    if named_file:
        if named_link:
            score += 10
            reasons.append('file name agrees')
        else:
            score += 45
            reasons.append('file name names the circular')
    if named_context and not (named_link or named_file):
        score += 40
        reasons.append('row or heading names the circular')

    if _MEETING_WORDS.search(f'{link_text} {spaced_name} {context or ""}'):
        score += 10
        reasons.append('meeting named')
    if '.pdf' in (url or '').lower():
        score += 5
        reasons.append('PDF')
    if on_meeting_page:
        score += 5
        reasons.append('on a meeting-materials page')

    year, meeting_date, year_reasons = _meeting_year(link_text, filename, context, url, today)
    reasons.extend(year_reasons)
    if year:
        score += 5

    out.update({
        'is_circular': True,
        'score': score,
        'kind': _kind(link_text, spaced_name, context),
        'meeting_year': year,
        'meeting_date': meeting_date,
        'is_french': bool(_FRENCH_PATH.search(url or '') or _FRENCH_WORDS.search(f'{link_text} {spaced_name}')),
    })
    return out


def is_circular_link(text: str, url: str, context: str = '') -> bool:
    """Cheap test used to count a page's circular links while crawling."""
    v = classify_circular_candidate(text, url, context)
    return v['is_circular'] and v['score'] >= CATALOGUE_THRESHOLD


def _has_english_twin(french: Dict, ranked: List[Dict]) -> bool:
    """A non-French circular for the same meeting year and kind."""
    for c in ranked:
        if c['is_french']:
            continue
        if c['meeting_year'] and c['meeting_year'] == french['meeting_year'] \
                and (c['kind'] == french['kind'] or 'unknown' in (c['kind'], french['kind'])):
            return True
    return False


def rank_circular_candidates(raw: List[Dict], today: Optional[date] = None) -> List[Dict]:
    """
    Classify, dedupe on canonical URL, SSRF-gate, drop the noise and French
    twins. A PDF linked twice (a "Download" button and a named link) keeps
    the reading that scored higher.
    """
    best: Dict[str, Dict] = {}
    for cand in raw:
        key = canonical_document_url(cand.get('url', ''))
        if not key or not is_safe_candidate_url(cand.get('url', '')):
            continue
        verdict = classify_circular_candidate(
            cand.get('text', ''), cand.get('url', ''), cand.get('context', ''),
            on_meeting_page=cand.get('on_meeting_page', False), today=today,
        )
        if not verdict['is_circular'] or verdict['score'] < CATALOGUE_THRESHOLD:
            continue
        if key in best and best[key]['score'] >= verdict['score']:
            continue
        merged = dict(cand)
        merged.update(verdict)
        merged['canonical_url'] = key
        best[key] = merged
    ranked = list(best.values())
    ranked = [c for c in ranked if not (c['is_french'] and _has_english_twin(c, ranked))]
    ranked.sort(key=lambda c: (c['meeting_year'] or 0, c['score']), reverse=True)
    return ranked


# --------------------------------------------------------------------------
# Crawling
# --------------------------------------------------------------------------

_MEETING_PAGE_STRONG = re.compile(
    r'(?<![a-z])agm(?![a-z])|(?<![a-z])agsm(?![a-z])|'
    r'annual[\s_-]+(?:general[\s_-]+)?(?:and[\s_-]+special[\s_-]+)?meeting|special[\s_-]+meeting|'
    r'shareholders?[\s_-]*(?:meetings?|information|documents)|meeting[\s_-]+materials|'
    r'(?<![a-z])circulars?(?![a-z])|(?<![a-z])proxy(?![a-z])|notice[\s_-]*(?:and|&)[\s_-]*access',
    re.IGNORECASE,
)
_MEETING_PAGE_WEAK = re.compile(
    r'filings|regulatory|disclosure|documents|governance|financials?(?![a-z])|'
    r'investors?(?![a-z])|investor[\s_-]+relations|(?<![a-z])ir(?![a-z])',
    re.IGNORECASE,
)

# Where circulars live on a junior's IR site.
_MEETING_PAGE_PATTERNS = [
    '/investors/agm/',
    '/investors/agm-materials/',
    '/investors/shareholder-meeting/',
    '/investors/shareholder-meetings/',
    '/investors/annual-general-meeting/',
    '/investors/meeting-materials/',
    '/investor-relations/agm/',
    '/investor-relations/shareholder-meeting/',
    '/agm/',
    '/shareholder-meeting/',
    '/investors/filings/',
    '/investors/regulatory-filings/',
]

_PAGE_TIMEOUT_MS = 25000
_MAX_PAGES_PER_COMPANY = 8
_PER_PAGE_DELAY_S = 1.0


def _discover_meeting_pages(home_html: str, base_url: str) -> Tuple[List[str], List[str]]:
    """
    (strong, weak) on-site links that read as a meeting-materials page.

    Strong: AGM, shareholder meeting, meeting materials, circular, proxy,
    notice-and-access. Weak: filings, documents, governance, financials,
    investors, read only while no strong page has yielded a circular.
    The same host rules as financial_hunter._discover_financial_pages.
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
        if not href or href.startswith(('#', 'mailto:', 'tel:', 'javascript:')):
            continue
        if href.lower().split('?')[0].endswith('.pdf'):
            continue
        text = (link.get_text(' ', strip=True) or '')
        blob = f'{href} {text}'
        is_strong = bool(_MEETING_PAGE_STRONG.search(blob))
        if not is_strong and not _MEETING_PAGE_WEAK.search(blob):
            continue
        try:
            full = urljoin(base_url, href)
        except Exception:
            continue
        link_host = (urlparse(full).hostname or '').lower().removeprefix('www.')
        if any(link_host == h or link_host.endswith('.' + h) for h in _SEDAR_HOSTS):
            continue
        own_site = bool(host) and (link_host == host or link_host.endswith('.' + host))
        if not own_site and not (_ir_parent(link_host) in site_hosts and is_safe_candidate_url(full)):
            continue
        (strong if is_strong else weak).append(full)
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
    circulars_url: str = ''
    external_filing_links: int = 0
    reached_site: bool = False


def _circular_hits(cands: List[Dict]) -> int:
    return sum(1 for c in cands if is_circular_link(c.get('text', ''), c.get('url', ''), c.get('context', '')))


async def gather_circular_candidates(website: str, known_url: str = '',
                                     extra_urls: Iterable[str] = ()) -> CrawlResult:
    """
    Fetch a company's meeting-materials page(s) and return every document link.

    Order: the page that last yielded circulars (one load on a routine
    visit), the extra pages given (the financials page), the homepage's
    strongly-named pages, then its weak ones and the conventional paths while
    no page has yielded a circular. A page with one circular link is a
    meeting page: circulars come one a year, not a page of them.
    """
    from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig

    result = CrawlResult()
    if not website:
        return result

    browser_config = BrowserConfig(headless=True, verbose=False)
    crawler_config = CrawlerRunConfig(cache_mode="bypass", page_timeout=_PAGE_TIMEOUT_MS)
    seen_pages = set()
    per_page_hits: Dict[str, int] = {}

    async def _visit(crawler, url: str) -> bool:
        key = normalize_url(url)
        if not url or key in seen_pages or result.pages_fetched >= _MAX_PAGES_PER_COMPANY:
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
        hits = _circular_hits(extracted['candidates'])
        per_page_hits[url] = hits
        on_meeting_page = hits > 0 and bool(_MEETING_PAGE_STRONG.search(url))
        for c in extracted['candidates']:
            c['on_meeting_page'] = on_meeting_page
        result.candidates.extend(extracted['candidates'])
        return hits > 0

    async with AsyncWebCrawler(config=browser_config) as crawler:
        if known_url and await _visit(crawler, known_url):
            result.circulars_url = known_url
            return result

        for page_url in extra_urls:
            if page_url and await _visit(crawler, page_url) and not result.circulars_url:
                result.circulars_url = page_url

        home_html = await _fetch(crawler, website, crawler_config)
        result.pages_fetched += 1
        seen_pages.add(normalize_url(website))
        if home_html:
            result.reached_site = True
            # Some sites link the circular from the homepage itself.
            extracted = extract_financial_candidates(home_html, website)
            result.external_filing_links += extracted['external_filing_links']
            result.candidates.extend(extracted['candidates'])
        strong, weak = _discover_meeting_pages(home_html, website) if home_html else ([], [])

        for page_url in strong:
            if result.pages_fetched >= _MAX_PAGES_PER_COMPANY:
                break
            if await _visit(crawler, page_url) and not result.circulars_url:
                result.circulars_url = page_url

        for page_url in weak:
            if result.circulars_url or result.pages_fetched >= _MAX_PAGES_PER_COMPANY:
                break
            if await _visit(crawler, page_url):
                result.circulars_url = page_url

        if not result.circulars_url:
            for pattern in _MEETING_PAGE_PATTERNS:
                if result.pages_fetched >= _MAX_PAGES_PER_COMPANY:
                    break
                page_url = urljoin(website.rstrip('/') + '/', pattern.lstrip('/'))
                if await _visit(crawler, page_url):
                    result.circulars_url = page_url
                    break

    if not result.circulars_url and per_page_hits:
        best = max(per_page_hits.items(), key=lambda kv: kv[1])
        if best[1] > 0:
            result.circulars_url = best[0]
    return result


# --------------------------------------------------------------------------
# Gate
# --------------------------------------------------------------------------

def check_circular_candidate(url: str) -> Tuple[bool, Optional[float], str]:
    """
    Pre-queue gate: SSRF-safe and not absurdly large. No size floor (a
    venture issuer's circular can be under 1 MB); an unreadable size does not
    refuse, the GPU worker enforces its own cap. Returns (ok, size_mb, reason).
    """
    if not is_safe_candidate_url(url):
        return False, None, 'unsafe URL (private host or blocked scheme)'
    size = head_size_mb(url)
    if size is None:
        return True, None, 'size unconfirmed (HEAD refused or redirected)'
    if size > MAX_QUEUE_SIZE_MB:
        return False, size, f'{size:.1f}MB exceeds the {MAX_QUEUE_SIZE_MB:.0f}MB ceiling'
    return True, size, f'{size:.2f}MB confirmed'
