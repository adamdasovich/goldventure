"""
Website Crawler for Mining Company Documents
Uses Crawl4AI to discover PDFs and technical reports on company websites

Updated: Comprehensive date parsing, external news wire support, title cleaning
"""

import asyncio
import contextvars
import hashlib
import html
import ipaddress
import json
import logging
import socket
from collections import Counter, deque, namedtuple
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlparse, urlunparse
from typing import List, Dict, Set, Optional, Tuple
import re
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import aiohttp
from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig
from bs4 import BeautifulSoup, CData, Comment, NavigableString
from core.security_utils import check_url_safety as is_safe_url
# ID_PARAM_WORDS (the query-param tokens that identify an article) lives with
# extract_url_slug so the slug and the URL normaliser agree on them.
from core.api_utils import extract_url_slug, is_script_slug, ID_PARAM_WORDS
from mcp_servers.egress_proxy import aiohttp_proxy, crawl4ai_proxy_config
from mcp_servers import (asx_announcements, duda_collection, irm_newsroom, irtools_rns, next_flight, q4_press_releases,
                         quotemedia_news, webapi_news)

try:
    # RSS comes from third-party servers; the stdlib parser expands entities
    # and a billion-laughs document is a few KB. (2026-10-24)
    from defusedxml import ElementTree as SafeET
except ImportError:  # pragma: no cover - defusedxml is in requirements
    SafeET = None

logger = logging.getLogger(__name__)

# Structured-source bodies (WordPress REST, Strapi, BrighterIR, RSS) are read
# through aiohttp with no size limit until 2026-10-24; a hostile or broken
# endpoint could hand back gigabytes. 3 MB holds any real feed.
_AIOHTTP_BODY_CAP = 3 * 1024 * 1024


async def _read_body_capped(response, limit: int = _AIOHTTP_BODY_CAP) -> bytes:
    """The response body, or ValueError once it passes `limit` bytes."""
    chunks, size = [], 0
    async for chunk in response.content.iter_chunked(65536):
        size += len(chunk)
        if size > limit:
            raise ValueError(f"body over {limit} bytes from {response.url}")
        chunks.append(chunk)
    return b''.join(chunks)


async def _read_json_capped(response):
    return json.loads(await _read_body_capped(response))


async def _read_text_capped(response) -> str:
    body = await _read_body_capped(response)
    return body.decode(response.charset or 'utf-8', errors='replace')


def _safe_urljoin(base: str, href: str) -> Optional[str]:
    """urljoin that answers None for an href urllib refuses (a bracketed
    IPv6 host it cannot parse raises ValueError). One such href used to end
    the whole strategy for the page via the per-pattern handler. (2026-10-24)"""
    try:
        return urljoin(base, href)
    except ValueError:
        logger.debug("Skipping unparseable href %r on %s", href, base)
        return None

# Fix Windows console encoding for Unicode characters
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')


# ============================================================================
# DATE PARSING - Comprehensive date extraction from multiple formats
# ============================================================================

MONTH_MAP = {
    'jan': '01', 'january': '01', 'feb': '02', 'february': '02',
    'mar': '03', 'march': '03', 'apr': '04', 'april': '04',
    'may': '05', 'jun': '06', 'june': '06', 'jul': '07', 'july': '07',
    'aug': '08', 'august': '08', 'sep': '09', 'sept': '09', 'september': '09',
    'oct': '10', 'october': '10', 'nov': '11', 'november': '11',
    'dec': '12', 'december': '12'
}

# Slack allowed on future dates: timezone skew plus the occasional release
# published under tomorrow's date. Anything beyond this is a parse error.
#
# Tightened from 7 to 2. A week of slack let a Targa release dated five days
# ahead survive the clamp on 2026-08-20, so a bad year inference reached the
# database twice. Juniors do not publish a week early; two days covers
# timezone skew and an overnight embargo, and nothing legitimate needs more.
FUTURE_DATE_SLACK_DAYS = 2


def infer_year_for_month_day(month: int, day: int, today=None) -> int:
    """Year for a month/day that was published without one.

    A site showing "21 Aug" means the most recent 21 August, which is last
    year's if this year's has not happened yet.

    Compare BOTH month and day. Comparing month alone — `year = current_year
    if month <= current_month else current_year - 1` — returns the current
    year for any date later this month, which is in the future. That produced
    seven future-dated releases, including a Kuya Silver item stored as
    2026-08-21 while it was still 2026-08-19.
    """
    today = today or datetime.now().date()
    if (month, day) > (today.month, today.day):
        return today.year - 1
    return today.year


# Not a date when another year follows at once: "...-in-Q4-2025-02-19-2026-
# 12-00-AM/default.aspx" is a headline's "Q4 2025" run into the timestamp Q4
# appends to keep a slug unique (02-19-2026 12:00 AM). Read as 2025-02-19,
# it moved Discovery's releases of 2026-02-19 and 2026-01-15 a year back
# (reconcile_year_with_url), out of a 12-month crawl (2026-12-01).
_URL_FULL_DATE_RE = re.compile(
    r'(?<!\d)(20\d{2})[/_-]?(0[1-9]|1[0-2])[/_-]?(0[1-9]|[12]\d|3[01])(?!\d)(?![/_-]20\d{2}(?!\d))'
)
_URL_NAMED_DATE_RE = re.compile(
    r'(?<![A-Za-z])(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[-_](\d{1,2})[-_](20\d{2})(?!\d)',
    re.IGNORECASE,
)


def reconcile_year_with_url(date_str: Optional[str], url: Optional[str]) -> Optional[str]:
    """Take the year from the URL when a listing showed only month and day.

    vrr.ca lists every release as "Sep 15" with no year, grouped under year
    headings the strategies never see. `infer_year_for_month_day` then makes
    every historical release whose month/day has just passed a current-year
    release, so each morning the 7 AM scrape "discovered" a 2017-2024 VR
    release dated today. 126 rows accumulated before anyone noticed.

    The URL carried the true date all along (`/news/20220915/...`). If the
    URL holds a full YYYYMMDD / YYYY-MM-DD date whose month and day equal the
    parsed date's, the URL's year wins. Month/day must match so a date
    elsewhere in the path (a year folder, an ID that happens to look like a
    date) cannot overwrite a correctly parsed one.
    """
    if not date_str or not url:
        return date_str
    m = _URL_FULL_DATE_RE.search(url)
    if m:
        url_year, url_month, url_day = m.groups()
    else:
        # Targa lists "November 10" and names its PDFs "...Nov-10-2025...".
        m = _URL_NAMED_DATE_RE.search(url)
        if not m:
            return date_str
        url_month = MONTH_MAP[m.group(1).lower()]
        url_day = m.group(2).zfill(2)
        url_year = m.group(3)
    if date_str[5:7] == url_month and date_str[8:10] == url_day and date_str[:4] != url_year:
        return f"{url_year}-{url_month}-{url_day}"
    return date_str


def reconcile_day_month_with_url(date_str: Optional[str], url: Optional[str]) -> Optional[str]:
    """Take the URL's date when the parsed one is it with day and month swapped.

    A numeric listing date like "01/08/2026" reads either way. Homeland
    Uranium's URLs end in the publication date ("...2026-01-08-010502") and
    five of its releases were stored with day and month swapped (2026-08-01),
    as was a Renegade Gold release whose URL ends 20251204. When the URL's
    full date is exactly the parsed date read the other way round, the URL
    is right.
    """
    if not date_str or not url:
        return date_str
    m = _URL_FULL_DATE_RE.search(url)
    if not m:
        return date_str
    url_year, url_month, url_day = m.groups()
    if (url_month != url_day and date_str[:4] == url_year
            and date_str[5:7] == url_day and date_str[8:10] == url_month):
        return f"{url_year}-{url_month}-{url_day}"
    return date_str


_LEAD_MONTH_DAY_RE = re.compile(
    r'^\s*(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?\s*[-–—:|]\s*(?=\S)',
    re.IGNORECASE,
)


def date_from_lead_and_url(title: Optional[str], url: Optional[str]) -> Optional[Tuple[str, str]]:
    """(date, headline) for an undated link whose text opens with a month and
    day and whose own file name carries that same day with its year.

    Inventus lists each release as one button, "October 22 -Inventus to
    showcase Pardo ...", to /s/IVS_PR_2026-10-22-Final.pdf: no year on the
    page, so all 31 came back undated and two were on file (2026-11-24).
    Both signs are wanted. A date in a file name alone may be a statement's
    period end or a meeting's day; a month and day alone have no year."""
    if not title or not url:
        return None
    lead = _LEAD_MONTH_DAY_RE.match(title)
    if not lead:
        return None
    try:
        name = unquote(urlparse(url).path).rstrip('/').rsplit('/', 1)[-1]
    except ValueError:
        return None
    m = _URL_FULL_DATE_RE.search(name)
    if m:
        year, month, day = m.groups()
    else:
        m = _URL_NAMED_DATE_RE.search(name)
        if not m:
            return None
        month, day, year = MONTH_MAP[m.group(1).lower()], m.group(2).zfill(2), m.group(3)
    if MONTH_MAP.get(lead.group(1).lower()) != month or lead.group(2).zfill(2) != day:
        return None
    found = reject_if_future(f'{year}-{month}-{day}')
    headline = title[lead.end():].strip()
    if not found or len(headline) < 15:
        return None
    return found, headline


_TITLE_DATE_RE = re.compile(
    r'\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2}),?\s+(20\d{2})\b',
    re.IGNORECASE,
)


def reconcile_year_with_title(date_str: Optional[str], title_date: Optional[str]) -> Optional[str]:
    """Take the year from a full date the site printed in the headline.

    Wolfden lists releases as "Sep 9" and puts the full date in the headline
    ("Wolfden Announces Grant of Options, Sep 9, 2025"). Once a release's
    month and day had passed in 2026, the inferred year made it a 2026
    release: eight 2025 releases, three of them financings, were re-dated
    into the current year and fell out of every date window a reviewer
    used. Same month and day, different year: the headline's year wins.
    """
    if not date_str or not title_date:
        return date_str
    if date_str[5:] == title_date[5:] and date_str[:4] != title_date[:4]:
        return title_date
    return date_str


# Numeric dates whose day and month could be either way round are resolved
# per crawl, from the site's own unambiguous dates. The parsers used to pick a
# fixed reading instead, and not the same one: dotted dates read month-first,
# slashed dates day-first. Each parse of an unambiguous numeric date adds to
# this counter ('mdy' / 'dmy'); crawl_news_releases sets it up per crawl.
_DATE_ORDER_EVIDENCE: contextvars.ContextVar = contextvars.ContextVar(
    '_DATE_ORDER_EVIDENCE', default=None
)


class AmbiguousDate(str):
    """A YYYY-MM-DD parsed from a numeric date that also reads the other way.

    `order` is the reading chosen ('mdy' or 'dmy'); `alternate` is the other
    one. Behaves as a plain string everywhere else.
    """

    def __new__(cls, value, order, alternate):
        obj = str.__new__(cls, value)
        obj.order = order
        obj.alternate = alternate
        return obj


def _note_date_order(order: str) -> None:
    evidence = _DATE_ORDER_EVIDENCE.get()
    if evidence is not None:
        evidence[order] += 1


def _ambiguous_numeric(chosen: str, first: int, second: int, year: str) -> str:
    """Wrap a reading of `first`/`second` that could be swapped, if it could."""
    if first == second:
        return chosen
    mdy = f"{year}-{first:02d}-{second:02d}"
    dmy = f"{year}-{second:02d}-{first:02d}"
    if chosen == mdy:
        return AmbiguousDate(chosen, 'mdy', dmy)
    if chosen == dmy:
        return AmbiguousDate(chosen, 'dmy', mdy)
    return chosen


# The window's first day, on an item _add_news_item kept although its date's
# first reading fell before it (the other reading is inside). Read and removed
# by drop_ambiguous_past_cutoff once the dates are settled.
AMBIGUOUS_CUTOFF_KEY = '_ambiguous_cutoff'


def drop_ambiguous_past_cutoff(items: List[Dict]) -> List[Dict]:
    """The items kept on an ambiguous date's other reading, once
    resolve_ambiguous_dates has settled it: kept when the date now falls
    inside the window, dropped when the site's order left the old reading."""
    kept = []
    for item in items:
        cutoff = item.pop(AMBIGUOUS_CUTOFF_KEY, None)
        if cutoff and (item.get('date') or '') < cutoff:
            continue
        kept.append(item)
    return kept


def resolve_ambiguous_dates(items: List[Dict], evidence) -> int:
    """Re-read ambiguous numeric dates in the order the site itself uses.

    One reading per crawl: whichever of month-first and day-first the site's
    unambiguous numeric dates (a component above 12) show more of. With no
    such evidence, or a tie, dates are left as parsed. A flip that would put
    a date in the future is not made. Returns the number of dates changed.
    """
    if not evidence:
        return 0
    mdy, dmy = evidence.get('mdy', 0), evidence.get('dmy', 0)
    if mdy == dmy:
        return 0
    site_order = 'mdy' if mdy > dmy else 'dmy'
    changed = 0
    for item in items:
        value = item.get('date')
        if isinstance(value, AmbiguousDate) and value.order != site_order:
            flipped = reject_if_future(value.alternate)
            if flipped:
                item['date'] = flipped
                item['year'] = flipped[:4]
                changed += 1
    return changed


def _short_dashed_date(a: str, b: str, c: str) -> Optional[str]:
    """'22-09-26' read as DD-MM-YY or as YY-MM-DD, for a dashed date whose
    first number is above 12 and whose year has two digits. Both shapes are
    in use and the digits alone do not say which; of the readings that are
    real dates and not in the future, the one nearest today is taken (a news
    list is recent: '22-09-26' is 22 September 2026 rather than 2022, and
    '26-11-05' is 5 November 2026 rather than 26 November 2005)."""
    today = datetime.now().date()
    best = None
    for year, month, day in ((c, b, a), (a, b, c)):
        candidate = reject_if_future(f"20{int(year):02d}-{int(month):02d}-{int(day):02d}")
        if candidate and (best is None or candidate > best):
            best = candidate
    return best


def reject_if_future(date_str: Optional[str]) -> Optional[str]:
    """Drop a parsed date that lands beyond today + FUTURE_DATE_SLACK_DAYS.

    A press release cannot meaningfully be in the future, and a future date
    sorts to the top of every news-driven tool and poisons sitemap lastmod.
    `parse_date_standalone` has always applied this; `parse_date_comprehensive`
    did not, which is how the bad rows reached the database.
    """
    if not date_str:
        return None
    try:
        d = datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        return None
    if d > datetime.now().date() + timedelta(days=FUTURE_DATE_SLACK_DAYS):
        return None
    if d.year < 1990:
        return None
    return date_str


def parse_date_comprehensive(text: str) -> Tuple[Optional[str], str]:
    """
    Extract date from text using all known patterns.
    Returns (date_str in YYYY-MM-DD, cleaned_text with date removed from start).
    Handles: MM.DD.YYYY, Month DD YYYY, DDMonTitle, YYYYMMDD, etc.

    Wraps the format-matching half with the same future-date clamp
    `parse_date_standalone` applies. This function had no clamp, so a
    mis-inferred year went straight into the database; the cleaned title is
    still returned when the date is rejected, since callers rely on it.
    """
    date_str, cleaned = _parse_date_comprehensive_raw(text)
    return reject_if_future(date_str), cleaned


def _parse_date_comprehensive_raw(text: str) -> Tuple[Optional[str], str]:
    """Format-matching half of `parse_date_comprehensive` — no validation."""
    if not text:
        return None, text

    text = text.strip()
    original_text = text
    date_str = None

    # Pattern 1: XX.XX.YYYY or XX.XX.YY - Could be MM.DD or DD.MM format
    # Determine format by checking which interpretation is valid
    match = re.match(r'^(\d{1,2})\.(\d{1,2})\.(20\d{2}|\d{2})\s*[-–]?\s*(.*)$', text)
    if match:
        first = match.group(1).zfill(2)
        second = match.group(2).zfill(2)
        year = match.group(3)
        if len(year) == 2:
            year = f"20{year}" if int(year) <= 50 else f"19{year}"
        first_int, second_int = int(first), int(second)

        # Try MM.DD.YYYY first (US format)
        if 1 <= first_int <= 12 and 1 <= second_int <= 31:
            date_str = f"{year}-{first}-{second}"
            # Ambiguous (both <= 12): prefer MM.DD unless that reading lands in
            # the future and the DD.MM reading doesn't — otherwise the wrapper's
            # reject_if_future nulls the date instead of flipping it
            # (mirrors parse_date_standalone's dot-date handling).
            if second_int <= 12:
                ddmm = f"{year}-{second}-{first}"
                today = datetime.now().date()
                try:
                    if (datetime.strptime(date_str, '%Y-%m-%d').date() > today
                            and datetime.strptime(ddmm, '%Y-%m-%d').date() <= today):
                        date_str = ddmm
                except ValueError:
                    pass
                date_str = _ambiguous_numeric(date_str, first_int, second_int, year)
            else:
                _note_date_order('mdy')
            text = match.group(4).strip() if match.group(4) else ''
            return date_str, text
        # If first > 12, it must be DD.MM.YYYY (European format)
        elif 1 <= second_int <= 12 and 1 <= first_int <= 31:
            _note_date_order('dmy')
            date_str = f"{year}-{second}-{first}"
            text = match.group(4).strip() if match.group(4) else ''
            return date_str, text

    # Pattern 2: Month DD, YYYY at start (January 5, 2026Lavras Gold...)
    match = re.match(
        r'^(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})(?:st|nd|rd|th)?,?\s*(20\d{2})\s*[-–]?\s*(.*)$',
        text, re.IGNORECASE
    )
    if match:
        month = MONTH_MAP.get(match.group(1).lower(), '01')
        day = match.group(2).zfill(2)
        year = match.group(3)
        date_str = f"{year}-{month}-{day}"
        text = match.group(4).strip() if match.group(4) else ''
        return date_str, text

    # Pattern 2b: Month or Mon. DD / YYYY at start, the year after a slash
    # (C3 Metals' links: "Nov. 09/ 2026 C3 Metals Geophysical Surveys ...").
    # Read undated until 2026-11-28, so no C3 release after January was stored.
    match = re.match(
        r'^(January|February|March|April|May|June|July|August|September|October|November|December|'
        r'Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)\.?\s+(\d{1,2})\s*/\s*(20\d{2})\b\s*[-–|:]?\s*(.*)$',
        text, re.IGNORECASE
    )
    if match:
        month = MONTH_MAP.get(match.group(1).lower()[:3], '01')
        day = match.group(2).zfill(2)
        year = match.group(3)
        date_str = f"{year}-{month}-{day}"
        text = match.group(4).strip() if match.group(4) else ''
        return date_str, text

    # Pattern 3: DDMonTitle - embedded date in title (Kuya Silver: "22DecKuya Silver...")
    match = re.match(r'^(\d{1,2})(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)([A-Z].*)', text)
    if match:
        day = match.group(1).zfill(2)
        month = MONTH_MAP.get(match.group(2).lower(), '01')
        remaining_title = match.group(3)
        year = infer_year_for_month_day(int(month), int(day))
        date_str = f"{year}-{month}-{day}"
        return date_str, remaining_title

    # Pattern 4: XX/XX/YY at start - could be MM/DD/YY or DD/MM/YY
    # Detect format by checking if first or second number > 12
    match = re.match(r'^(\d{1,2})/(\d{1,2})/(\d{2})\s+(.*)$', text)
    if match:
        first = match.group(1).zfill(2)
        second = match.group(2).zfill(2)
        year_short = match.group(3)
        year = f"20{year_short}" if int(year_short) <= 50 else f"19{year_short}"
        first_int, second_int = int(first), int(second)

        # If first > 12, it MUST be DD/MM/YY (e.g., 13/11/25 = Nov 13)
        if first_int > 12 and 1 <= second_int <= 12:
            _note_date_order('dmy')
            date_str = f"{year}-{second}-{first}"  # DD/MM -> YYYY-MM-DD
            text = match.group(4).strip()
            return date_str, text
        # If second > 12, it MUST be MM/DD/YY (e.g., 01/25/26 = Jan 25)
        elif second_int > 12 and 1 <= first_int <= 12:
            _note_date_order('mdy')
            date_str = f"{year}-{first}-{second}"  # MM/DD -> YYYY-MM-DD
            text = match.group(4).strip()
            return date_str, text
        # Both <= 12: ambiguous - try DD/MM first (more common internationally)
        # If that would be in the future, fall back to MM/DD
        elif 1 <= first_int <= 12 and 1 <= second_int <= 12:
            # Try DD/MM interpretation first
            dd_mm_date = f"{year}-{second}-{first}"  # DD/MM -> YYYY-MM-DD
            mm_dd_date = f"{year}-{first}-{second}"  # MM/DD -> YYYY-MM-DD

            # Check if DD/MM interpretation is in the future
            try:
                dd_mm_parsed = datetime.strptime(dd_mm_date, '%Y-%m-%d')
                mm_dd_parsed = datetime.strptime(mm_dd_date, '%Y-%m-%d')
                today = datetime.now()

                # If DD/MM is more than 7 days in future but MM/DD is not, use MM/DD
                if dd_mm_parsed > today + timedelta(days=7) and mm_dd_parsed <= today + timedelta(days=7):
                    date_str = mm_dd_date
                else:
                    # Default to DD/MM (European format, more common internationally)
                    date_str = dd_mm_date
            except ValueError:
                # If parsing fails, default to DD/MM
                date_str = dd_mm_date

            text = match.group(4).strip()
            # Either reading may be right; the crawl settles it from the
            # site's unambiguous dates (resolve_ambiguous_dates).
            return _ambiguous_numeric(date_str, first_int, second_int, year), text

    # Pattern 5: Abbreviated month (Jan 26 2023 or Jan262023 or Dec. 17, 2025)
    match = re.match(
        r'^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\.?\s*(\d{1,2})(?:st|nd|rd|th)?\s*,?\s*(20\d{2})\s*[-–]?\s*(.*)$',
        text, re.IGNORECASE
    )
    if match:
        month = MONTH_MAP.get(match.group(1).lower(), '01')
        day = match.group(2).zfill(2)
        year = match.group(3)
        date_str = f"{year}-{month}-{day}"
        text = match.group(4).strip() if match.group(4) else ''
        return date_str, text

    # Now try to find dates anywhere in text (don't modify text for these)

    # Pattern 6: YYYYMMDD (20261128)
    match = re.search(r'(20\d{2})(\d{2})(\d{2})', text)
    if match:
        year, month, day = match.group(1), match.group(2), match.group(3)
        if 1 <= int(month) <= 12 and 1 <= int(day) <= 31:
            date_str = f"{year}-{month}-{day}"
            return date_str, original_text

    # Pattern 7: YYYY-MM-DD or YYYY_MM_DD
    match = re.search(r'(20\d{2})[_-](\d{2})[_-](\d{2})', text)
    if match:
        year, month, day = match.group(1), match.group(2), match.group(3)
        if 1 <= int(month) <= 12 and 1 <= int(day) <= 31:
            date_str = f"{year}-{month}-{day}"
            return date_str, original_text

    # Pattern 8: Month DD, YYYY anywhere (including abbreviated with period like "Dec. 17, 2025")
    match = re.search(
        r'(January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s*(20\d{2})',
        text, re.IGNORECASE
    )
    if match:
        month_name = match.group(1).lower()[:3]
        month = MONTH_MAP.get(month_name, '01')
        day = match.group(2).zfill(2)
        year = match.group(3)
        date_str = f"{year}-{month}-{day}"
        return date_str, original_text

    # Pattern 9: XX/XX/YYYY anywhere - could be MM/DD or DD/MM format
    match = re.search(r'(\d{1,2})/(\d{1,2})/(20\d{2})', text)
    if match:
        first = match.group(1).zfill(2)
        second = match.group(2).zfill(2)
        year = match.group(3)
        first_int, second_int = int(first), int(second)

        # If first > 12, it MUST be DD/MM format
        if first_int > 12 and 1 <= second_int <= 12:
            _note_date_order('dmy')
            date_str = f"{year}-{second}-{first}"  # DD/MM -> YYYY-MM-DD
            return date_str, original_text
        # If second > 12, it MUST be MM/DD format
        elif second_int > 12 and 1 <= first_int <= 12:
            _note_date_order('mdy')
            date_str = f"{year}-{first}-{second}"  # MM/DD -> YYYY-MM-DD
            return date_str, original_text
        # Both <= 12: ambiguous - default to DD/MM (international standard)
        # Use future date check as sanity validation
        elif 1 <= first_int <= 12 and 1 <= second_int <= 12:
            dd_mm_date = f"{year}-{second}-{first}"  # DD/MM interpretation
            mm_dd_date = f"{year}-{first}-{second}"  # MM/DD interpretation
            try:
                dd_mm_parsed = datetime.strptime(dd_mm_date, "%Y-%m-%d")
                mm_dd_parsed = datetime.strptime(mm_dd_date, "%Y-%m-%d")
                now = datetime.now()
                future_threshold = now + timedelta(days=7)
                # If DD/MM is far in future but MM/DD is not, use MM/DD
                if dd_mm_parsed > future_threshold and mm_dd_parsed <= future_threshold:
                    date_str = mm_dd_date
                else:
                    date_str = dd_mm_date
            except (ValueError, TypeError):
                date_str = dd_mm_date
            # Settled per crawl by resolve_ambiguous_dates.
            return _ambiguous_numeric(date_str, first_int, second_int, year), original_text

    return None, original_text


def parse_date_standalone(text: str) -> Optional[str]:
    """
    Parse date from a string that contains ONLY a date (for dedicated date elements).

    Wraps the raw parser with a sanity clamp: a press release can never be
    meaningfully in the future, so anything past today+7d is rejected rather
    than stored. Future-dated rows sort to the top of every news-driven tool.
    """
    return reject_if_future(_parse_date_standalone_raw(text))


def _parse_date_standalone_raw(text: str) -> Optional[str]:
    """Format-matching half of `parse_date_standalone` — no validation."""
    if not text:
        return None
    text = text.strip()

    # Strip ordinal suffixes from day numbers (1st, 2nd, 3rd, 4th, 22nd, etc.)
    # e.g., "January 22nd, 2026" → "January 22, 2026"
    text = re.sub(r'(\d)(st|nd|rd|th)\b', r'\1', text)

    # "Sept" is September (Juggernaut's headings: "Sept 10,2026"); every
    # month pattern below knows "Sep" only.
    text = re.sub(r'^Sept(?=[.\s])', 'Sep', text, flags=re.IGNORECASE)

    # A comma after the month ("April, 16, 2024", "Feb, 26, 2024": six of
    # Omega Pacific's hand-typed rows, 2026-11-25) is a typing habit, not
    # another format.
    text = re.sub(r'^((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]{0,6})\.?,\s*(?=\d{1,2}\b)',
                  r'\1 ', text, flags=re.IGNORECASE)

    # YYYY-MM-DD - a bare ISO date (also with dots or slashes); year first
    # is never ambiguous.
    match = re.match(r'^(20\d{2})([.\-/])(\d{1,2})\2(\d{1,2})$', text)
    if match:
        year, _sep, month, day = match.groups()
        try:
            return datetime(int(year), int(month), int(day)).strftime('%Y-%m-%d')
        except ValueError:
            return None

    # XX.XX.YYYY - Dot-separated dates
    # Mining company websites are predominantly North American and use MM.DD.YYYY
    # Even with dots (e.g., Aztec Minerals uses 01.07.2026 for January 7th)
    # Prefer MM.DD.YYYY for ambiguous cases
    # Dashes are read the same way (Silver Dollar's Joomla list: "07-10-26").
    match = re.match(r'^(\d{1,2})([.\-])(\d{1,2})\2(20\d{2}|\d{2})$', text)
    if match:
        first, sep, second, year = match.groups()
        if sep == '-' and len(year) == 2 and int(first) > 12 and 1 <= int(second) <= 12:
            # Day-first or year-first: see _short_dashed_date.
            dashed = _short_dashed_date(first, second, year)
            if dashed and dashed.endswith(f"-{int(first):02d}"):
                _note_date_order('dmy')
            return dashed
        if len(year) == 2:
            year = f"20{year}"
        first_int, second_int = int(first), int(second)

        # If first > 12, it MUST be DD.MM.YYYY (e.g., 22.01.2026)
        if first_int > 12 and 1 <= second_int <= 12:
            _note_date_order('dmy')
            return f"{year}-{second.zfill(2)}-{first.zfill(2)}"
        # If second > 12, it MUST be MM.DD.YYYY (e.g., 01.22.2026)
        elif second_int > 12 and 1 <= first_int <= 12:
            _note_date_order('mdy')
            return f"{year}-{first.zfill(2)}-{second.zfill(2)}"
        # Ambiguous (both <= 12): prefer MM.DD.YYYY for North American mining sites,
        # unless that reading lands in the future and the DD.MM reading doesn't.
        # e.g. Troilus "11.06.2026" scraped in Aug 2026 is 11 June, not 6 November.
        # The crawl then settles it from the site's own dates.
        elif 1 <= first_int <= 12 and 1 <= second_int <= 31:
            mmdd = f"{year}-{first.zfill(2)}-{second.zfill(2)}"
            ddmm = f"{year}-{second.zfill(2)}-{first.zfill(2)}"
            today = datetime.now().date()
            chosen = mmdd
            try:
                if (datetime.strptime(mmdd, '%Y-%m-%d').date() > today
                        and datetime.strptime(ddmm, '%Y-%m-%d').date() <= today):
                    chosen = ddmm
            except ValueError:
                pass
            return _ambiguous_numeric(chosen, first_int, second_int, year)
        # Fallback to DD.MM.YYYY
        return f"{year}-{second.zfill(2)}-{first.zfill(2)}"

    # Month DD, YYYY (1911 Gold: December 17, 2025)
    match = re.match(
        r'^(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),?\s*(20\d{2})$',
        text, re.IGNORECASE
    )
    if match:
        month = MONTH_MAP.get(match.group(1).lower()[:3], '01')
        day = match.group(2).zfill(2)
        year = match.group(3)
        return f"{year}-{month}-{day}"

    # Month DD / YYYY (GoldMining: January 22 / 2026), also abbreviated with
    # a period (C3 Metals: Nov. 09/ 2026; 2026-11-28)
    match = re.match(
        r'^(January|February|March|April|May|June|July|August|September|October|November|December|'
        r'Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\.?\s+(\d{1,2})\s*/\s*(20\d{2})$',
        text, re.IGNORECASE
    )
    if match:
        month = MONTH_MAP.get(match.group(1).lower()[:3], '01')
        day = match.group(2).zfill(2)
        year = match.group(3)
        return f"{year}-{month}-{day}"

    # DD Month YYYY (Cantex: 28 JANUARY 2026)
    match = re.match(
        r'^(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(20\d{2})$',
        text, re.IGNORECASE
    )
    if match:
        day = match.group(1).zfill(2)
        month = MONTH_MAP.get(match.group(2).lower()[:3], '01')
        year = match.group(3)
        return f"{year}-{month}-{day}"

    # DD Mon, YYYY (Firefox Gold: 20 Jan, 2026)
    match = re.match(
        r'^(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec),?\s+(20\d{2})$',
        text, re.IGNORECASE
    )
    if match:
        day = match.group(1).zfill(2)
        month = MONTH_MAP.get(match.group(2).lower(), '01')
        year = match.group(3)
        return f"{year}-{month}-{day}"

    # Mon DD YYYY - no comma (Aston Bay: Nov 17 2025)
    match = re.match(
        r'^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(\d{1,2})\s+(20\d{2})$',
        text, re.IGNORECASE
    )
    if match:
        month = MONTH_MAP.get(match.group(1).lower(), '01')
        day = match.group(2).zfill(2)
        year = match.group(3)
        return f"{year}-{month}-{day}"

    # Mon DD, YYYY - with comma (55 North Mining: Jul 7, 2025)
    match = re.match(
        r'^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(\d{1,2}),\s*(20\d{2})$',
        text, re.IGNORECASE
    )
    if match:
        month = MONTH_MAP.get(match.group(1).lower(), '01')
        day = match.group(2).zfill(2)
        year = match.group(3)
        return f"{year}-{month}-{day}"

    # Mon. DD, YYYY - abbreviated month with period (Morien Resources: Dec. 17, 2025)
    match = re.match(
        r'^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\.\s*(\d{1,2}),?\s*(20\d{2})$',
        text, re.IGNORECASE
    )
    if match:
        month = MONTH_MAP.get(match.group(1).lower(), '01')
        day = match.group(2).zfill(2)
        year = match.group(3)
        return f"{year}-{month}-{day}"

    # XX/XX/YYYY or XX/XX/YY - could be MM/DD or DD/MM format
    # Detect format by checking if first or second number > 12
    match = re.match(r'^(\d{1,2})/(\d{1,2})/(20\d{2}|\d{2})$', text)
    if match:
        first, second, year = match.groups()
        if len(year) == 2:
            year = f"20{year}"
        first_int, second_int = int(first), int(second)

        # If first > 12, it MUST be DD/MM format (e.g., 13/11/25 = Nov 13)
        if first_int > 12 and 1 <= second_int <= 12:
            _note_date_order('dmy')
            return f"{year}-{second.zfill(2)}-{first.zfill(2)}"  # DD/MM -> YYYY-MM-DD
        # If second > 12, it MUST be MM/DD format (e.g., 01/25/26 = Jan 25)
        elif second_int > 12 and 1 <= first_int <= 12:
            _note_date_order('mdy')
            return f"{year}-{first.zfill(2)}-{second.zfill(2)}"  # MM/DD -> YYYY-MM-DD
        # Both <= 12: ambiguous - default to DD/MM (more common internationally)
        # But use future date check as sanity validation. The crawl then
        # settles it from the site's own dates (resolve_ambiguous_dates).
        elif 1 <= first_int <= 12 and 1 <= second_int <= 12:
            dd_mm_date = f"{year}-{second.zfill(2)}-{first.zfill(2)}"  # DD/MM interpretation
            mm_dd_date = f"{year}-{first.zfill(2)}-{second.zfill(2)}"  # MM/DD interpretation
            # Check if DD/MM interpretation is far in the future (>7 days)
            try:
                dd_mm_parsed = datetime.strptime(dd_mm_date, "%Y-%m-%d")
                mm_dd_parsed = datetime.strptime(mm_dd_date, "%Y-%m-%d")
                now = datetime.now()
                future_threshold = now + timedelta(days=7)

                # If DD/MM is far in future but MM/DD is not, use MM/DD
                if dd_mm_parsed > future_threshold and mm_dd_parsed <= future_threshold:
                    chosen = mm_dd_date
                else:
                    # Otherwise default to DD/MM (international standard)
                    chosen = dd_mm_date
            except (ValueError, TypeError):
                chosen = dd_mm_date  # Default to DD/MM on any error
            return _ambiguous_numeric(chosen, first_int, second_int, year)
        else:
            return f"{year}-{second.zfill(2)}-{first.zfill(2)}"  # Default DD/MM

    # Mon DD - NO YEAR (Freegold Ventures: "Jan 15", "Dec 19")
    # Infer year based on whether the date is in the future
    match = re.match(
        r'^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(\d{1,2})$',
        text, re.IGNORECASE
    )
    if match:
        month = MONTH_MAP.get(match.group(1).lower(), '01')
        day = match.group(2).zfill(2)
        # Determine year - if month/day is in the future, use last year
        current_year = datetime.now().year
        current_month = datetime.now().month
        current_day = datetime.now().day
        month_int = int(month)
        day_int = int(day)
        # If the date appears to be in the future, assume it's from last year
        if month_int > current_month or (month_int == current_month and day_int > current_day):
            year = current_year - 1
        else:
            year = current_year
        return f"{year}-{month}-{day}"

    return None


def _looks_like_path(title: str) -> bool:
    """A word of the title with three slashes or more: "/wp-content/uploads/
    2024/05/nr-final", not "g/t" three times over."""
    return any(word.count('/') > 2 for word in title.split())


def clean_news_title(title: str, url: str = '') -> str:
    """Clean up news title - remove dates, PDF artifacts, URL fragments."""
    if not title:
        return ''

    title = title.strip()

    # Decode URL-encoded characters
    title = title.replace('%20', ' ').replace('%2F', '/').replace('%27', "'").replace('%26', '&')

    # Remove DDMon prefix (Kuya Silver: "22DecKuya Silver...")
    match = re.match(r"^(\d{1,2})(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)(.+)$", title, re.IGNORECASE)
    if match:
        title = match.group(3).strip()

    # Remove leading date (parse_date_comprehensive handles most)
    _, title = parse_date_comprehensive(title)

    # Remove "DownloadPDF," prefix
    title = re.sub(r'^Download\s*PDF\s*,?\s*', '', title, flags=re.IGNORECASE)

    # If title starts with YYYYMMDD pattern, extract the meaningful part
    match = re.match(r'^20\d{6}\s+(.+)$', title)
    if match:
        remaining = match.group(1).replace('_', ' ').replace('  ', ' ').strip()
        if len(remaining) > 15:
            title = remaining

    # Remove trailing .pdf
    title = re.sub(r'\.pdf$', '', title, flags=re.IGNORECASE)

    # Remove nr_ or nr- prefixes
    title = re.sub(r'^nr[_-]\s*', '', title, flags=re.IGNORECASE)

    # Clean up underscores in title (often from filenames)
    if '_' in title and ' ' not in title:
        title = title.replace('_', ' ')

    # Clean whitespace
    title = re.sub(r'\s+', ' ', title).strip()

    # If title looks like a URL, extract filename. A path keeps its slashes
    # in one word; a headline's are spread over several. Counted over the
    # whole title until 2026-12-02, three grades ("5.61 g/t Au Over 41.15 m,
    # Including 12.94 g/t Au ... Within 2.86 g/t Au") read as a URL and the
    # headline became the title-cased slug, its decimals and slashes lost
    # (Tectonic #22628: "Intersects 561 Gt Au Over 4115 M ...").
    if title.startswith('http') or _looks_like_path(title):
        if url:
            filename = url.split('/')[-1].split('?')[0]
            if filename.endswith('.pdf'):
                filename = filename[:-4]
            filename = filename.replace('_', ' ').replace('-', ' ')
            filename = re.sub(r'^20\d{6}\s*', '', filename)
            filename = re.sub(r'\s+', ' ', filename).strip()
            if len(filename) > 15:
                title = filename.title()

    return title


_MONTH_NAMES = (
    r'(?:January|February|March|April|May|June|July|August|September|October|'
    r'November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)'
)
# "C$12MRead →", "200mRead More →", "DirectorREAD MORE", "NVRead more",
# "Latest News ReleaseArrow Right".
# The arrow may be doubled: Kuya's list glues "READ MORE >>" to each headline
# (three releases stored so on 2026-11-26). A bare ">" is an arrow too:
# Andina Copper's list ends each headline with one, glued or after a space
# ("... Non-Executive Director >", "... 0.76% Cu>"), and all 57 of its rows
# carried it on 2026-12-03. No other stored headline ended in ">".
_TRAILING_LINK_RE = re.compile(
    r'\s*(?:(?:read|learn|view)(?:\s*more)?\s*[→»›>]+|(?:read|learn|view)\s*more'
    r'|arrow\s*right|[→»›>]+)\s*$',
    re.IGNORECASE,
)
# A date closing the headline. Glued to it ("SamplingSeptember 10, 2026") it
# is always furniture. Set off by punctuation it is furniture only when it is
# the listing's own date (Wolfden's ", Sep 9, 2025" under "Sep 9"): otherwise
# it is the headline's event date, as in "Notice of Annual General Meeting to
# be Held Thursday, June 12, 2026" or "... Conference (September 18, 2026)".
# A date after a plain space is left alone: "Drill Program to Commence
# September 18, 2026" is headline. Pirate Gold repeats the year ("20262026").
_DATE_AT_END = (
    r'(' + _MONTH_NAMES + r')\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d{2})\)?(?:\s*20\d{2})?\s*$'
)
_GLUED_TRAILING_DATE_RE = re.compile(r'(?<=[^\s,–—|(-])' + _DATE_AT_END, re.IGNORECASE)
_SEPARATED_TRAILING_DATE_RE = re.compile(r'\s*[,–—|(-]\s*' + _DATE_AT_END, re.IGNORECASE)
# A weekday before the date makes it prose even on the listing's own day:
# "... Under Ticker OTMC on Monday, February 2, 2026" (14392) and "... Growth
# Conference on Wednesday, May 17, 2023" (2725) were listed on those dates.
_WEEKDAY_AT_END_RE = re.compile(r'\b(?:mon|tues|wednes|thurs|fri|satur|sun)day$', re.IGNORECASE)
# What is left of a headline that was never one: Westward's "News Release —
# August 6, 2026Read →". Its date goes whatever the listing says.
GENERIC_HEADLINE_RE = re.compile(
    r'^(?:(?:news|press|media)\s*releases?|news|announcements?|press)?$', re.IGNORECASE
)
# A category label glued to the headline, with the list position some themes
# print before it: "FinancingGolden Cariboo ...", "04ExplorationSeptember 1,
# 2026Scorpio Gold ...", "Drill ResultsGolden Cariboo ...". Case-sensitive:
# the glue is the only thing that tells a label from a headline's first word.
_LEADING_CATEGORY_RE = re.compile(
    r'^\d{0,2}(?:Financing|Exploration|Drill Results|Corporate|Company News|News Releases?|'
    r'Press Releases?|Operations|Development|Announcements?|Events?|Media|Milestone|Partnership|'
    r'News)(?=[A-Z0-9])'
)
# "Read: Lode Gold Closes $1.51 Million Upsized Private Placement": Lode
# Gold's list puts the link's label in front of each headline (the 2026-11-16
# resync would have stored 50 of them that way).
_LEADING_READ_RE = re.compile(r'^Read(?: more)?\s*[:\-–—]\s+(?=\S)', re.IGNORECASE)
_LEADING_DATE_RE = re.compile(
    r'^(?:(' + _MONTH_NAMES + r')\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d{2})'
    r'|(\d{1,2})\s+(' + _MONTH_NAMES + r')\.?,?\s+(20\d{2}))\s*[-–—:|]?\s*',
    re.IGNORECASE,
)
_GLUED_PRESS_RELEASE_RE = re.compile(r'(?<=\S)press\s*release\s*$', re.IGNORECASE)
# "Nov 12 Omai Gold Intersects ...": Omai's /news/ prints the listing's month
# and day, with no year, in front of the headline (2026-11-23: three releases
# stored a second time beside their PDF rows under those titles).
_LEADING_MONTH_DAY_RE = re.compile(
    r'^(' + _MONTH_NAMES + r')\.?\s+(\d{1,2})(?:st|nd|rd|th)?\s+(?=[A-Z])', re.IGNORECASE)


def _month_day_year(month: str, day: str, year: str) -> Optional[str]:
    month_num = MONTH_MAP.get(month.lower().rstrip('.')[:3])
    if not month_num:
        return None
    try:
        return datetime(int(year), int(month_num), int(day)).strftime('%Y-%m-%d')
    except ValueError:
        return None


# Class fragments a theme gives the badge it prints inside a list row's link:
# Scottie's <span class="n-chip static">Milestone</span> before the <h3>.
_CHIP_CLASS_RE = re.compile(r'chip|badge|pill|tag\b|label|category|kicker', re.IGNORECASE)
# Elements inside an anchor whose strings are not words a reader sees: a
# stylesheet, a script, a template, and an inline icon (its <style>, and the
# <title> / <desc> that name it for a screen reader).
_NOT_HEADLINE_TAGS = ('style', 'script', 'template', 'svg')


def link_headline(link) -> str:
    """The headline text of a list-row anchor.

    A theme that wraps the whole row in one <a> (Scottie Resources since
    2026-10: date span, category chip, <h3>) gives get_text() the chip glued
    to the headline ("MilestoneScottie Resources Announces..."), which stored
    eight twins of releases already on file under their old URLs on
    2026-10-16. Prefer a heading inside the anchor; failing that, the anchor's
    text with any chip / badge / tag span left out.

    Only the strings get_text() itself counts are taken: a comment, and the
    text of a <style> or <script>, are not the link's words. Copper Quest's
    "Download News Release" buttons hold an SVG icon with a <style> in it,
    and each PDF was stored as a second row of its release under
    ".cls-1 { fill: #fff; } .cls-2 { fill: #322d33; } Download News Release"
    (five rows, deleted 2026-12-03). Nothing inside an <svg> is taken.
    """
    heading = link.find(['h1', 'h2', 'h3', 'h4', 'h5'])
    if heading is not None:
        text = heading.get_text(' ', strip=True)
        if len(text) >= 15:
            return re.sub(r'\s+', ' ', text)
    parts = []
    for node in link.descendants:
        if isinstance(node, str):
            if type(node) not in (NavigableString, CData):
                continue                # a comment, a stylesheet, a script
            parent = node.parent
            skip = False
            while parent is not None and parent is not link:
                if getattr(parent, 'name', None) in _NOT_HEADLINE_TAGS:
                    skip = True
                    break
                classes = parent.get('class') if hasattr(parent, 'get') else None
                if classes and _CHIP_CLASS_RE.search(' '.join(classes)):
                    skip = True
                    break
                parent = parent.parent
            if not skip:
                parts.append(node)
    text = ''.join(parts)
    return re.sub(r'\s+', ' ', text).strip() or link.get_text(strip=True)


CARD_HEADLINE_MIN_CHARS = 25
CARD_SIDE_MAX_CHARS = 40
CARD_DEPTH = 3
_CARD_SKIP_TAGS = ('svg', 'img', 'picture', 'script', 'style')


def _card_parts(node):
    """(the node has words of its own, [(text, child), ...] of its child
    elements that hold text)."""
    own, blocks = False, []
    for child in node.children:
        if isinstance(child, str):
            own = own or bool(re.search(r'[A-Za-z0-9]', child))
            continue
        if getattr(child, 'name', None) in _CARD_SKIP_TAGS:
            continue
        text = re.sub(r'\s+', ' ', child.get_text(' ', strip=True)).strip()
        if text:
            blocks.append((text, child))
    return own, blocks


def _card_pick(node, depth=0):
    """The headline block of a card-shaped node, or None."""
    own, blocks = _card_parts(node)
    if own or not blocks or depth > CARD_DEPTH:
        return None                    # running text, or nothing to choose between
    if len(blocks) == 1:
        return _card_pick(blocks[0][1], depth + 1)       # a wrapper: the card may be inside it
    text, child = max(blocks, key=lambda b: len(b[0]))
    if len(text) < CARD_HEADLINE_MIN_CHARS or len(text) > 300:
        return None
    for other, other_child in blocks:
        if other_child is not child and (len(other) > CARD_SIDE_MAX_CHARS or len(other) * 2 > len(text)):
            return None                # a second long block: a headline and its excerpt
    inner_own, inner_blocks = _card_parts(child)
    if inner_own or len(inner_blocks) <= 1:
        return text                    # the block is the headline itself
    # The long block is built of blocks too (Strikepoint: the headline and
    # "Read the release" in one div): its own long block, or nothing.
    return _card_pick(child, depth + 1)


def card_headline(link) -> str:
    """The headline of an anchor built as a card with no heading tag: one
    long block beside short ones, or ''.

    Karus Mining's featured card (2026-12-03) is one <a> holding a label
    span ("Latest · December 2, 2026"), the headline in a <p> and a button
    span ("Read release"); link_headline joins all three, and the release
    was stored as "Latest · December 2, 2026Karus Hits ... ProjectRead
    release". Taken only when the anchor has no heading and no words of its
    own outside its children, and exactly one block is a headline's length
    while every other is a label's: at most CARD_SIDE_MAX_CHARS and under
    half the long one. A long block that is itself built of blocks is
    looked into the same way. A card with an excerpt beside its headline
    has two long blocks and is left to link_headline."""
    if link.find(['h1', 'h2', 'h3', 'h4', 'h5']) is not None:
        return ''
    return _card_pick(link) or ''


_NEWS_LINK_DATE_RE = re.compile(r'(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2},\s+\d{4}')


def _news_link_date(news_link) -> Optional[str]:
    """The date of one `.news-link` row (strategy 4f): the row's own text
    first, then its parent's, but the parent only when it holds no other
    `.news-link`. Cosa's rows put the date beside the row in a wrapper of
    its own; Golconda's home page puts three rows, each with its own date,
    in one `#news-items`, and the parent's first date (Nov 19) dated the Q2
    results of August 28 too (release 28926, stored 2026-11-26)."""
    m = _NEWS_LINK_DATE_RE.search(news_link.get_text(' '))
    if m is None:
        parent = news_link.parent
        if parent is None or len(parent.select('.news-link')) > 1:
            return None
        m = _NEWS_LINK_DATE_RE.search(parent.get_text(' '))
    return parse_date_standalone(m.group(0)) if m else None


def strip_title_furniture(title: str, listing_date=None) -> Tuple[str, Optional[str]]:
    """
    Remove link, date and category furniture that themes glue to a headline.

    Returns (headline, date) where date is the YYYY-MM-DD the furniture
    carried, or None. The date is not thrown away: Wolfden's listing shows
    only "Sep 9" and the headline's ", Sep 9, 2025" is the one place the year
    appears (see reconcile_year_with_title).

    `listing_date` (YYYY-MM-DD, or a date) is the date the item was listed
    under. A date set off from the headline by punctuation is removed only
    when it has the listing date's month and day and no weekday before it;
    any other is the event the headline announces (a meeting, a record date,
    a conference) and stays, and is not returned. With no listing date such a
    date always stays.

    Stored examples, all public headlines in the year to 2026-09-28: Westward
    Gold's "...Financing to C$12MRead →" (9 rows in 90 days), Golden
    Cariboo's "FinancingGolden Cariboo Resources Grants OptionsRead More →",
    Scorpio Gold's "09FinancingJuly 16, 2026Scorpio Gold ...", Pirate Gold's
    "...StructurePress ReleaseAugust 11, 20262026Read more".
    """
    if not title:
        return title or '', None
    listing = str(listing_date or '')[:10]
    text = title.strip()
    found_date = None
    for _ in range(4):  # furniture stacks: link, then date, then label
        before = text
        text = _TRAILING_LINK_RE.sub('', text).strip()
        m = _GLUED_TRAILING_DATE_RE.search(text)
        if m:
            found_date = found_date or _month_day_year(*m.group(1, 2, 3))
            text = text[:m.start()].rstrip(' ,–—|(-')
        else:
            m = _SEPARATED_TRAILING_DATE_RE.search(text)
            if m:
                head = text[:m.start()].rstrip(' ,–—|(-')
                trailing = _month_day_year(*m.group(1, 2, 3))
                if (trailing and len(listing) == 10 and trailing[5:] == listing[5:]
                        and not _WEEKDAY_AT_END_RE.search(head)):
                    found_date = found_date or trailing
                    text = head
                elif GENERIC_HEADLINE_RE.match(head.strip()):
                    text = head
        text = _GLUED_PRESS_RELEASE_RE.sub('', text).strip()
        if text == before:
            break
    read = _LEADING_READ_RE.match(text)
    if read and len(text) - read.end() >= 20:
        text = text[read.end():]
    label = _LEADING_CATEGORY_RE.match(text)
    if label:
        text = text[label.end():]
    m = _LEADING_DATE_RE.match(text)
    if m and len(text) - m.end() >= 20:
        if m.group(1):
            leading = _month_day_year(m.group(1), m.group(2), m.group(3))
        else:
            leading = _month_day_year(m.group(5), m.group(4), m.group(6))
        found_date = leading or found_date
        text = text[m.end():]
    elif len(listing) == 10:
        # A month and day with no year: only the listing's own date, as for
        # a separated trailing date; any other is a date the headline names.
        m = _LEADING_MONTH_DAY_RE.match(text)
        if m and len(text) - m.end() >= 20:
            leading = _month_day_year(m.group(1), m.group(2), listing[:4])
            if leading and leading[5:] == listing[5:]:
                text = text[m.end():]
    return text.strip(), found_date


# ============================================================================
# NEWS TITLE/URL VALIDATION
# ============================================================================

JUNK_TITLE_PATTERNS = [
    'skip to content', 'subscribe for updates', 'subscribe', 'menu',
    'navigation', 'search', 'close', 'home', 'contact', 'about us',
    'privacy policy', 'terms', 'cookie', 'accept', 'decline',
    'read more', 'learn more', 'click here', 'download', 'load more',
    'next page', 'previous', 'back', 'forward', 'share', 'print',
    'email', 'twitter', 'facebook', 'linkedin', 'instagram',
    'older entries', 'newer entries', 'corporate presentation',
    'investor presentation', 'fact sheet', 'news release +',
    'view all', 'see all', 'load more news', 'more news', 'all news',
    'pdf', 'view pdf', 'download pdf', 'view', 'more',
    # Link furniture long enough to clear the 20-char minimum. Founders Metals
    # renders a featured item as "Read the news release <date>", which was
    # stored verbatim as a headline.
    'read the news release', 'read the full release', 'read the release',
    'read full story', 'continue reading', 'view the news release',
    # Page names stored as headlines: DLP Resources (11883) and Avino
    # ("Latest News ReleaseArrow Right", 21423).
    'explore our media library', 'latest news release',
]

# Exchange listings strung together ("CSE:GXLD| OTC:GXLDF| FSE:B630", the
# thecse.com listing page stored as Hi-View release 16375).
_TICKER_STRING_RE = re.compile(r'^(?:[A-Z]{2,6}\s*:\s*[A-Z0-9.]{1,8}[\s|,/•-]*)+$')


# A company's own video post in its news list: "Video: Trinity Silver: High Potential
# Precious Metals Projects in Chile", "Video - CEO Clips: Copper Fox Metals Advances ...",
# "VIDEO – Sitka Gold: Unveiling ...". Not a release (the owner's rule of 2026-11-28/29 for
# media interviews). Four were on file and Trinity's list held four more on 2026-12-02; no
# stored headline had "video" anywhere else.
_VIDEO_TITLE_RE = re.compile(r'^\s*video\s*[:\-–—|]', re.IGNORECASE)


def is_video_title(title) -> bool:
    return bool(_VIDEO_TITLE_RE.match(title or ''))


def is_valid_news_title(title):
    """Reject navigation and link furniture, but not real headlines.

    Pattern matching is word-boundary aware. The previous version used a naive
    `startswith` and substring test, which rejected genuine headlines whenever
    a company name began with a junk word:

        "Homeland Reports up to 1,820 ppm U ..."   matched 'home'
        "Searchlight Begins Airborne Surveys ..."  matched 'search'
        "Annual Report to shareholders"            matched 'share'

    That was survivable while each strategy validated inline, but this is now
    the central gate in _add_news_item, so it would have permanently blocked
    every future release from those companies. 243 stored rows were affected.
    """
    if not title:
        return False
    title_clean = title.strip()
    title_lower = title_clean.lower()
    if len(title_clean) < 20:  # Reduced from 25 for better coverage
        return False
    for pattern in JUNK_TITLE_PATTERNS:
        if title_lower == pattern:
            return False
        # A single-word pattern is an ordinary English word that can legitimately
        # open a headline -- "More Antimony Intersections on the Bald Hill Main
        # Zone" is a real Globex release, not a "more" link. Those match only
        # exactly, or as a whole word inside a short title (below).
        if ' ' in pattern:
            # Multi-word furniture: prefix match on a word boundary.
            if re.match(re.escape(pattern) + r'(?![a-z0-9])', title_lower):
                return False
            # Long phrases also match as a plain prefix, because sites
            # concatenate without a space: "Read the news releaseAugust 18,
            # 2026" offers no boundary to find.
            if len(pattern) >= 12 and title_lower.startswith(pattern):
                return False
        # Short titles containing the pattern as a whole word.
        if len(title_clean) < 35 and re.search(
            r'(?<![a-z0-9])' + re.escape(pattern) + r'(?![a-z0-9])', title_lower
        ):
            return False
    if re.match(r'^(january|february|march|april|may|june|july|august|september|october|november|december)[\s,]+\d{1,2}[\s,]+\d{4}$', title_lower, re.IGNORECASE):
        return False
    if title_lower.startswith('day:'):
        return False
    if re.match(r'^\d{4}$', title_clean):
        return False
    if title_clean.startswith('http'):
        return False
    if _TICKER_STRING_RE.match(title_clean):
        return False
    return True


# Path segments that name a listing or section page rather than an article.
LISTING_PATH_SEGMENTS = {
    "news", "news-releases", "news-release", "newsroom", "news-media",
    "news-and-updates", "news-events", "news-and-media", "press", "press-release",
    "press-releases", "press-room", "pressroom", "media", "media-centre",
    "media-center", "investors", "investor-relations", "investor-centre",
    "investor-center", "investor", "about", "about-us", "updates",
    "announcements", "releases", "latest-news", "company-news", "en", "fr",
}

# Filenames that name the template, not the article. Q4-style IR platforms end
# real article URLs with these, so they must be stripped before judging a path.
GENERIC_PAGE_FILENAMES = {
    "default.aspx", "index.php", "index.html", "index.htm", "index.aspx",
    "default.htm", "default.html",
}


def _news_date(value) -> "datetime | None":
    """
    Parse a news item's stored date, or None.

    Dates reach this module as '%Y-%m-%d' strings, but not every extraction
    path guarantees that. The early-exit checks used to call strptime bare
    inside a generator, so one malformed date raised straight past them into
    the per-pattern `except Exception: continue` -- silently abandoning the
    rest of that pattern's processing rather than skipping one bad date.
    """
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.strptime(str(value), '%Y-%m-%d')
    except (ValueError, TypeError):
        return None


def is_valid_news_url(url):
    """Reject URLs that point at a listing/section page rather than an article.

    A listing URL stored as an article is doubly damaging: the page is not
    indexable, and because every listing variant a site exposes yields the same
    articles, URL-based dedup cannot tell they are the same. Nevada Lithium had
    one release stored eight times under eight different listing paths.

    Two rules that matter, both learned from the live data:

    * Strip a trailing generic filename before judging. Q4-style IR platforms
      end real article URLs with default.aspx, and 47 legitimate releases look
      like listings until that is removed.

    * An identifier in the query string makes a generic path specific. PHP
      sites serve articles as index.php?content_id=123; 91 valid releases
      depend on this.
    """
    if not url:
        return False

    parsed = urlparse(url.lower())
    path = parsed.path.rstrip('/')

    # A link a syndicated release carries inside its own text
    # (api.newsfilecorp.com/redirect/<id>). It goes wherever the sentence
    # pointed, a web site, a chart, an earlier release, and its words are
    # the sentence's: Athena's year page prints each release in full, and
    # "see Company press release dated July 2, 2026" was stored as a release
    # of that day (11 such rows at five companies by 2026-11-25).
    if parsed.netloc.endswith('newsfilecorp.com') and path.startswith('/redirect/'):
        return False
    # A Newsfile company page (/company/<id>/<name>) is the issuer's list of
    # releases, not one of them. Omega Pacific's site links its Aug 5, 2026
    # release's "Read More" button there, and the row was stored with the
    # list's excerpts as its text (repointed to /release/308086 on
    # 2026-11-28).
    if parsed.netloc.endswith('newsfilecorp.com') and path.startswith('/company/'):
        return False

    # qmodstoryid: a QuoteMedia story page on the company's site
    # (Hercules: /news-release?qmodStoryID=<newsid>, 2026-11-29)
    has_id_param = bool(
        re.search(r'\b(id|content_id|news_id|article|post|release|qmodstoryid|storyid)=', parsed.query or '')
    )

    segments = [s for s in path.split('/') if s]
    while segments and segments[-1] in GENERIC_PAGE_FILENAMES:
        segments.pop()

    if not segments:
        # Bare domain, or nothing but a generic filename.
        return has_id_param

    last = segments[-1]

    if last in LISTING_PATH_SEGMENTS and not has_id_param:
        return False

    # Archive indexes: /news/2026 and /2026/news. An id in the query still
    # makes the URL specific -- Aztec serves articles as
    # /news/2026/index.php?content_id=694, which is an article, not an index.
    if (
        len(segments) >= 2
        and not has_id_param
        and re.fullmatch(r'(19|20)\d{2}', last)
        and segments[-2] in LISTING_PATH_SEGMENTS
    ):
        return False

    return True


# BLOCKLIST: third-party media, video and social sites that write ABOUT
# companies. Not press releases. Companies link to them from "In the News"
# and investor pages; Highland Copper's investors page listed Crux Investor
# YouTube interviews next to its releases and 23 videos were stored as news
# by 2026-09-28, one of them flagged as a US$50M financing.
#
# These are registrable domains matched against the URL's HOSTNAME (exact or
# a subdomain), never as substrings: 'mining.com' as a substring matched
# troilusmining.com, fortunamining.com and 18 other tracked companies' own
# sites, and 'x.com' matched 6ix.com.
MEDIA_COVERAGE_SITES = [
    'mining.com', 'northernminer.com', 'kitco.com', 'proactiveinvestors.com',
    'smallcappower.com', 'resourceworld.com', 'miningweekly.com',
    'stockwatch.com', 'youtube.com', 'youtu.be', 'vimeo.com', 'twitter.com',
    'x.com', 'linkedin.com', 'facebook.com', 'instagram.com',
    'seekingalpha.com', 'fool.com', 'investingnews.com',
    'juniorminingnetwork.com', 'ceo.ca',
    # Media commentary/interview sites
    'caesarsreport.com', 'kereport.com', 'themarketmindset.ca',
    'cruxinvestor.com', 'resourcetalks.com',
    # Found stored as company releases in the year to 2026-09-28: a
    # canadianminingjournal.com "Mining People" roundup under Sirios, and
    # Australian trade-press and IPO articles under Waratah and WhiteRock.
    # 'mining.com.au' is its own domain, not a subdomain of 'mining.com'.
    'canadianminingjournal.com', 'stockhead.com.au', 'kalkine.com.au',
    'marketindex.com.au', 'thewest.com.au', 'businessnews.com.au',
    'miningnews.net', 'mining.com.au', 'smallcaps.com.au', 'news.google.com',
    'resourcestockdigest.com', 'goldnewsletter.com', 'grafa.com',
    'miningnewsnorth.com', 'investornews.com', 'lapresse.ca',
    # Podcast, webinar and conference-call hosts: recordings, not releases.
    'podcasts.apple.com', 'gotowebinar.com', 'zoom.us', 'choruscall.com',
]

# Path fragments of pages that sit among a company's releases but are not
# releases. Brunswick Exploration files every interview under
# /brw-in-the-news/ (8 stored by 2026-09-25), and Ore Group publishes each
# investee's "Live Webinar + Q&A" as a page of its own (5 in July 2026).
NON_RELEASE_PATH_PATTERNS = (
    # Media coverage a company keeps on its own site: /brw-in-the-news/,
    # /fc-graphite-in-the-news/ (First Canadian Graphite, 7 interviews),
    # /in-the-news/ (Nuvau, 22 articles); generalised 2026-11-29.
    re.compile(r'/(?:[a-z0-9-]+-)?in-the-news/', re.I),
    re.compile(r'-(?:live-)?webinar-(?:live-)?q-?a/?$', re.I),
    # A company's newsletter, a directory or a word of the slug: Bold Ventures'
    # /newsletter/investors-brief-november-2026/, NexGold's
    # /september-2026-newsletter/, Generation Mining's
    # /news/2025/generation-mining-yearend-2025-newsletter/ (2026-12-04; an
    # editor had rejected Bold Ventures' September brief by hand the day
    # before). Of the 26,986 rows on file, the 7 whose address names one
    # were all newsletters, or an interview by Gold Newsletter.
    re.compile(r'(?:^|[/_-])newsletters?(?=[/_.-]|$)', re.I),
)


def is_non_release_path(url: str) -> bool:
    """True when the URL's path marks an interview or event page."""
    if not url:
        return False
    path = urlparse(url.strip()).path or ''
    return any(p.search(path) for p in NON_RELEASE_PATH_PATTERNS)


# Gambling spam published on compromised company sites and crawled as their
# news: 94 stored rows on 2026-09-28 (BULGOLD 49, Electrum Copper 35,
# American Lithium 6, Ridgeline Minerals 4), in six languages. "Casino" alone
# is not spam: it is a Yukon copper-gold deposit that White Gold and GT
# Resources name in real headlines, as Sitka Gold's Blackjack zone and
# Goliath's Bingo showing are, so those words count only in gambling phrases.
# So do "gaming", "bet" and "no deposit": alone they also match "First
# Nations Gaming Agreement" or a ".../the-big-bet-pays-off" path, and every
# stored spam row they caught (6 of 94) carries one of the phrases below.
GAMBLING_SPAM_RE = re.compile(
    r'\b(?:online (?:casinos?|slots?|pokies)|web based casinos?|casinos? (?:mit|seiten|bonus|no deposit|slot)'
    r'|casino automatenspiele|slot machines?|slots? games?|free spins?|freispiele'
    r'|no deposit (?:bonus|casino|free)|games? no deposit|(?:free|mobile|online) bingo|bingo (?:games?|bonus)'
    r'|(?:online|mobile|casino|live) gaming|gaming (?:sessions?|rapides?)|sessions? de gaming'
    r'|bdm ?bet|bet(?:ting)? (?:sites?|bonus|odds)|sports? betting'
    r'|bonus(?:y| \d+%| codes?)|kasyno|kasino\w*|pokies|aviator|crash[- ](?:game|spiel)'
    r'|plinko|roobet|mobilebet|billionairespin|sportsbook|gewinne|voittojen|storting|avi ?masters'
    r'|chicken road|golden panda|lucky vibe|playngo|reel kingdom|quick.hit|short.session'
    # 2026-11-16: BULGOLD's and American Lithium's compromised sites, in
    # French, German, Spanish, Russian and Azeri, which the list above let
    # through (57 and 9 rows). Never the bare word "casino": Western
    # Copper's project is the Casino Project.
    # Nor bare "poker" or "blackjack", which name claims and zones.
    # "of blackjack" and "casino review" are not gambling phrases: "East of
    # Blackjack Zone", "Casino Review Panel".
    r'|american roulette|roulette (?:rules|un|canada)|blackjack (?:card|game|online|for)'
    r'|(?:online|free|play|rules of|game of) blackjack'
    r'|online poker|gambling|spielbank\w*|spielautomat\w*|slotsliste|tragamonedas|salle de jeu'
    r'|(?:kostenlose?|freie|free|gratis) (?:spins?|slots?)|spins? (?:keine|ohne|gratis|sans)'
    r'|giros? (?:gratis|gratuitos?|regalados?|sin|de balde|sobre)|tiradas (?:gratis|regalado|de balde)'
    r'|bonos? (?:sin|carente|falto) (?:tanque|dep[oó]sito)|casinos? (?:con|sobre|online|bono|uk|en)'
    r'|slots? (?:online|sites?|websites?|demo|sweet|shade)|(?:online|real|canada) (?:bingo|slots?)|bingo online'
    r'|казино|kazino|1win|1xbet|1хбет|1khbet|пинко|pinko|pinco giri\w*|ставки'
    # 2026-11-23: BULGOLD's "JW8 Official Website Bonus Guide for
    # Bangladeshi Players", stored by that day's crawl.
    r'|jw8|bonus guide|(?:bangladeshi|indian|pakistani|nepali|filipino) players)\b',
    re.IGNORECASE,
)


def is_gambling_spam(title: str, url: str = '') -> bool:
    """True when the headline or the URL path reads as gambling spam.

    The path counts too: Electrum release 18976 carries a real headline over
    a ".../casino-slot-quick-hit-urban-heist-adventure/" page.
    """
    path = re.sub(r'[-_/]+', ' ', urlparse((url or '').strip()).path or '')
    return bool(GAMBLING_SPAM_RE.search(title or '') or GAMBLING_SPAM_RE.search(path))


def is_media_coverage_url(url: str) -> bool:
    """True when the URL's host is a third-party media, video or social site.

    Applied to every strategy in _add_news_item, so a company that links
    interviews from its investor page does not get them stored as releases.
    Matches the hostname exactly or as a subdomain ('www.mining.com',
    'm.youtube.com'); 'troilusmining.com' is not 'mining.com'.
    """
    if not url:
        return False
    candidate = url.strip()
    if '//' not in candidate:
        candidate = '//' + candidate
    host = (urlparse(candidate).hostname or '').lower().rstrip('.')
    if not host:
        return False
    return any(host == site or host.endswith('.' + site) for site in MEDIA_COVERAGE_SITES)


def is_news_article_url(url: str) -> bool:
    """Check if a URL looks like a news article (internal or external).

    IMPORTANT: This function filters for COMPANY PRESS RELEASES only.
    It EXCLUDES third-party media coverage sites (Mining.com, Northern Miner, etc.)
    which write ABOUT companies but are NOT official press releases.
    """
    if not url:
        return False
    url_lower = url.lower()

    if is_media_coverage_url(url):
        return False

    # Skip base news listing pages (these are navigation pages, not articles)
    # Strip trailing slash for consistent matching
    url_stripped = url_lower.rstrip('/')
    if url_stripped.endswith(('/news', '/press-releases', '/press-release', '/press', '/news-releases', '/media')):
        return False
    # Skip year-based news listing pages like /news/2026 or /news/2026/
    if re.search(r'/news/\d{4}$', url_stripped):
        return False
    # Skip inverted year-news patterns like /2026/news or /2026/news/
    if re.search(r'/\d{4}/news$', url_stripped):
        return False

    # Internal news patterns (company's own news page)
    internal = ['/news/', '/press-release', '/press/', '/news-release', '/nr-', '/nr_', '/announcement']
    if any(p in url_lower for p in internal):
        return True

    # External news wire services (these distribute OFFICIAL company press releases)
    # These are legitimate because companies use them to distribute their own news
    news_wires = [
        'globenewswire.com', 'newswire.ca', 'prnewswire.com',
        'businesswire.com', 'accesswire.com', 'newsfilecorp.com',
        'cision.com', 'marketwatch.com/press-release',
        'investi.com.au',  # Australian investor relations platform for ASX announcements
    ]
    if any(p in url_lower for p in news_wires):
        return True

    # PDF news releases
    if '.pdf' in url_lower and any(p in url_lower for p in ['news', 'nr', 'release', 'press']):
        return True

    return False


class MiningDocumentCrawler:
    """
    Crawler specialized for discovering mining company documents
    Focuses on NI 43-101 reports, presentations, and technical documents
    """

    def __init__(self):
        """Initialize the crawler"""
        self.discovered_urls = set()
        self.pdf_urls = []

    async def discover_documents(
        self,
        start_url: str,
        max_depth: int = 2,
        max_pages: int = 50,
        keywords: List[str] = None
    ) -> List[Dict]:
        """
        Discover documents on a website

        Args:
            start_url: Starting URL (company website)
            max_depth: How deep to crawl (1 = just start page, 2 = one link deep, etc.)
            max_pages: Maximum pages to visit
            keywords: Keywords to filter documents (e.g., ['ni 43-101', 'technical report'])

        Returns:
            List of discovered document dictionaries with url, title, type, etc.
        """
        if keywords is None:
            keywords = [
                'ni 43-101', 'ni43-101', 'ni43101',
                'technical report', 'resource estimate',
                'pea', 'prefeasibility', 'feasibility',
                'mineral resource', 'mineral reserve'
            ]

        self.discovered_urls = set()
        self.pdf_urls = []

        # Configure browser
        browser_config = BrowserConfig(
            headless=True,
            verbose=False
        )

        # Configure crawler
        crawler_config = CrawlerRunConfig(
            cache_mode="bypass",  # Don't use cache for fresh results
        )

        async with AsyncWebCrawler(config=browser_config) as crawler:
            # Start crawling
            await self._crawl_recursive(
                crawler,
                start_url,
                max_depth=max_depth,
                current_depth=0,
                max_pages=max_pages,
                keywords=keywords,
                crawler_config=crawler_config
            )

        # Process discovered PDFs
        documents = self._process_discovered_pdfs(keywords)

        return documents

    async def _crawl_recursive(
        self,
        crawler,
        url: str,
        max_depth: int,
        current_depth: int,
        max_pages: int,
        keywords: List[str],
        crawler_config
    ):
        """Recursively crawl pages to discover documents"""

        # Stop if we've hit limits
        if current_depth > max_depth or len(self.discovered_urls) >= max_pages:
            return

        # Skip if already visited
        if url in self.discovered_urls:
            return

        self.discovered_urls.add(url)

        try:
            # Crawl the page
            result = await crawler.arun(url=url, config=crawler_config)

            if not result.success:
                logger.warning(f"[!] Failed to crawl: {url}")
                return

            # Parse HTML
            soup = BeautifulSoup(result.html, 'html.parser')

            # Special handling for news/press-release pages - extract titles from news listings
            if any(keyword in url.lower() for keyword in ['/news/', '/press-release', '/media']):
                self._extract_news_titles(soup, url)

            # Find all links
            links = soup.find_all('a', href=True)

            for link in links:
                href = link['href']
                full_url = urljoin(url, href)

                # Check if it's a PDF (handle URLs with parameters like ?v=111911)
                is_pdf = '.pdf' in href.lower() or '.pdf' in full_url.lower().split('?')[0]

                if is_pdf:
                    link_text = link.get_text(strip=True)
                    pdf_info = {
                        'url': full_url,
                        'link_text': link_text,
                        'source_page': url
                    }
                    self.pdf_urls.append(pdf_info)
                    # Safely print with Unicode handling
                    try:
                        if link_text:
                            logger.info(f"[PDF] Found: {link_text[:60]}...")
                        else:
                            # Show URL filename if no link text
                            filename = full_url.split('/')[-1].split('?')[0]
                            logger.info(f"[PDF] Found: {filename}")
                    except UnicodeEncodeError:
                        logger.info(f"[PDF] Found PDF document")

                # If it's an internal link and we haven't hit depth limit, crawl it
                elif current_depth < max_depth:
                    # Skip if it's a PDF (don't crawl PDFs as pages)
                    # Already handled above
                    pass
                    # Check if it's an internal link
                    if self._is_internal_link(url, full_url):
                        # Check if it's likely to contain documents
                        if self._is_relevant_page(full_url, link.get_text(strip=True), keywords):
                            await self._crawl_recursive(
                                crawler, full_url,
                                max_depth, current_depth + 1,
                                max_pages, keywords, crawler_config
                            )

        except Exception as e:
            logger.error(f"[ERROR] Crawling {url}: {str(e)}")

    def _is_internal_link(self, base_url: str, link_url: str) -> bool:
        """Check if a link is internal (same domain)"""
        base_domain = urlparse(base_url).netloc
        link_domain = urlparse(link_url).netloc

        # Empty domain means relative URL (internal)
        if not link_domain:
            return True

        # Same domain
        return base_domain == link_domain

    def _is_relevant_page(self, url: str, link_text: str, keywords: List[str]) -> bool:
        """
        Check if a page is likely to contain relevant documents
        Looks at URL path and link text for keywords
        """
        # Skip certain page types
        skip_patterns = [
            '/contact', '/careers', '/team', '/login', '/signin',
            'facebook.com', 'twitter.com', 'linkedin.com',
            'youtube.com', 'instagram.com'
        ]

        url_lower = url.lower()
        for pattern in skip_patterns:
            if pattern in url_lower:
                return False

        # Look for relevant keywords
        relevant_patterns = [
            '/investor', '/reports', '/technical', '/news',
            '/presentations', '/resources', '/projects',
            '/disclosure', '/documents', '/filings'
        ]

        text_lower = (url + ' ' + link_text).lower()

        for pattern in relevant_patterns:
            if pattern in text_lower:
                return True

        # Check for general keywords
        for keyword in keywords:
            if keyword.lower() in text_lower:
                return True

        return False

    def _extract_news_titles(self, soup: BeautifulSoup, source_url: str):
        """
        Extract news release titles and dates from news listing pages.
        Finds PDF links and then looks for associated title text and dates.
        """
        from urllib.parse import urljoin
        import re

        # Strategy: Find all PDF links first, then find their associated titles and dates
        # by looking at the link text itself or nearby elements

        pdf_links = soup.find_all('a', href=lambda href: href and '.pdf' in href.lower())

        for pdf_link in pdf_links:
            href = pdf_link.get('href', '')
            full_url = urljoin(source_url, href)

            # Try multiple strategies to find the title and date
            title = None
            extracted_date = None

            # Strategy 1: Check the link's own text (if it's descriptive)
            link_text = pdf_link.get_text(strip=True)
            if link_text and len(link_text) > 20 and not link_text.lower() in ['download', 'pdf', 'view', 'read more']:
                title = link_text

            # Strategy 2: Look for title in preceding siblings (common pattern: title, then PDF link)
            if not title:
                prev_sibling = pdf_link.find_previous_sibling(['a', 'h1', 'h2', 'h3', 'h4', 'h5', 'p', 'div', 'span'])
                if prev_sibling:
                    sibling_text = prev_sibling.get_text(strip=True)
                    if sibling_text and len(sibling_text) > 20 and len(sibling_text) < 300:
                        # Make sure it's not just numbers or dates
                        if not sibling_text.replace('-', '').replace('/', '').replace(',', '').replace(' ', '').isdigit():
                            title = sibling_text

            # Strategy 3: Handle GRID LAYOUTS (like Silver Spruce's uk-grid)
            # Navigate up to find grid container and look for sibling divs with date/title
            parent = pdf_link
            for _ in range(10):  # Navigate up to 10 levels
                parent = parent.parent
                if parent is None:
                    break
                classes = parent.get('class', [])
                # Check for grid-like containers
                if any(c in classes for c in ['uk-grid', 'uk-grid-small', 'grid', 'row', 'news-item', 'news-row']):
                    # Found grid container - look for date and title in direct children divs
                    divs = parent.find_all('div', recursive=False)
                    for div in divs:
                        div_classes = div.get('class', [])
                        div_text = div.get_text(strip=True)

                        # Check for date column (uk-width-1-4@s is Silver Spruce's date column)
                        if 'uk-width-1-4@s' in div_classes or any('date' in c.lower() for c in div_classes):
                            # Try to parse date from this div
                            date_pattern = r'(January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[\s,]+(\d{1,2})[\s,]+(\d{4})'
                            date_match = re.search(date_pattern, div_text, re.IGNORECASE)
                            if date_match:
                                month_name = date_match.group(1)
                                day = date_match.group(2).zfill(2)
                                year = date_match.group(3)
                                month_map = {
                                    'jan': '01', 'january': '01', 'feb': '02', 'february': '02',
                                    'mar': '03', 'march': '03', 'apr': '04', 'april': '04',
                                    'may': '05', 'jun': '06', 'june': '06', 'jul': '07', 'july': '07',
                                    'aug': '08', 'august': '08', 'sep': '09', 'september': '09',
                                    'oct': '10', 'october': '10', 'nov': '11', 'november': '11',
                                    'dec': '12', 'december': '12'
                                }
                                month_num = month_map.get(month_name.lower(), '01')
                                extracted_date = f"{year}-{month_num}-{day}"

                        # Check for title column (uk-width-expand@s is Silver Spruce's title column)
                        if 'uk-width-expand@s' in div_classes or any('title' in c.lower() or 'expand' in c.lower() for c in div_classes):
                            if div_text and len(div_text) > 20 and len(div_text) < 500:
                                if div_text.lower() not in ['pdf', 'download', 'view', 'read more']:
                                    if not title:
                                        title = div_text

                    # If we found date or title from grid, we're done with this strategy
                    if extracted_date or title:
                        break

            # Strategy 4: Fallback to parent/grandparent text search
            if not extracted_date or not title:
                parent = pdf_link.find_parent(['div', 'li', 'article', 'section', 'tr'])
                if parent:
                    grandparent = parent.find_parent(['div', 'li', 'article', 'section', 'tr'])
                    search_element = grandparent if grandparent else parent

                    # Get all text from the parent/grandparent for date extraction
                    parent_text = search_element.get_text()

                    # Extract date from parent text if not found yet
                    if not extracted_date:
                        date_pattern = r'(January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[\s,]+(\d{1,2})[\s,]+(\d{4})'
                        date_match = re.search(date_pattern, parent_text, re.IGNORECASE)
                        if date_match:
                            month_name = date_match.group(1)
                            day = date_match.group(2).zfill(2)
                            year = date_match.group(3)
                            month_map = {
                                'jan': '01', 'january': '01', 'feb': '02', 'february': '02',
                                'mar': '03', 'march': '03', 'apr': '04', 'april': '04',
                                'may': '05', 'jun': '06', 'june': '06', 'jul': '07', 'july': '07',
                                'aug': '08', 'august': '08', 'sep': '09', 'september': '09',
                                'oct': '10', 'october': '10', 'nov': '11', 'november': '11',
                                'dec': '12', 'december': '12'
                            }
                            month_num = month_map.get(month_name.lower(), '01')
                            extracted_date = f"{year}-{month_num}-{day}"

                    # Find title if not found yet
                    if not title:
                        for child in search_element.find_all(['h1', 'h2', 'h3', 'h4', 'h5', 'p', 'span', 'div', 'td']):
                            child_text = child.get_text(strip=True)
                            if child_text and len(child_text) > 20 and len(child_text) < 300:
                                # Skip if it's just numbers/dates or common link text
                                text_clean = child_text.lower()
                                if text_clean in ['pdf', 'download', 'view', 'read more']:
                                    continue
                                if not child_text.replace('-', '').replace('/', '').replace(',', '').replace(' ', '').isdigit():
                                    title = child_text
                                    break

            # If we found a good title or date, update or add the PDF
            if title or extracted_date:
                # Normalize URLs for comparison (remove trailing slash, parameters, etc.)
                full_url_normalized = full_url.split('?')[0].rstrip('/')

                # Check if this PDF is already in our list
                found = False
                for pdf_info in self.pdf_urls:
                    pdf_url_normalized = pdf_info['url'].split('?')[0].rstrip('/')
                    if pdf_url_normalized == full_url_normalized:
                        # Update the link_text if current one is poor (filename-like or short)
                        current_text = pdf_info.get('link_text', '')
                        # Check if current text looks like a filename
                        is_filename = current_text.endswith('.pdf') or len(current_text) < 30
                        if title and (not current_text or is_filename):
                            pdf_info['link_text'] = title
                            try:
                                logger.info(f"[TITLE] Updated: {current_text} -> {title[:60]}...")
                            except UnicodeEncodeError:
                                logger.info(f"[TITLE] Updated title")
                        # Store extracted date if found
                        if extracted_date and not pdf_info.get('extracted_date'):
                            pdf_info['extracted_date'] = extracted_date
                            logger.info(f"[DATE] Extracted: {extracted_date}")
                        found = True
                        break

                # If not found, add it
                if not found:
                    pdf_entry = {
                        'url': full_url,
                        'link_text': title or link_text,
                        'source_page': source_url
                    }
                    if extracted_date:
                        pdf_entry['extracted_date'] = extracted_date
                        logger.info(f"[DATE] Extracted: {extracted_date}")
                    self.pdf_urls.append(pdf_entry)
                    try:
                        if title:
                            logger.info(f"[TITLE] Found: {title[:60]}...")
                    except UnicodeEncodeError:
                        logger.info(f"[TITLE] Found title")

    def _process_discovered_pdfs(self, keywords: List[str]) -> List[Dict]:
        """
        Process discovered PDFs and categorize them
        Returns structured list with document type classification
        """
        # Deduplicate PDFs - keep best title and merge extracted_date
        seen_urls = {}
        for pdf in self.pdf_urls:
            url_normalized = pdf['url'].split('?')[0].rstrip('/')
            link_text = pdf.get('link_text', '')

            # If URL not seen yet, add it
            if url_normalized not in seen_urls:
                seen_urls[url_normalized] = pdf
            else:
                # URL exists - merge best data
                existing = seen_urls[url_normalized]
                existing_text = existing.get('link_text', '')
                existing_is_filename = existing_text.endswith('.pdf') or len(existing_text) < 30
                current_is_filename = link_text.endswith('.pdf') or len(link_text) < 30

                # Replace if current has better title than existing
                if existing_is_filename and not current_is_filename:
                    # Keep extracted_date from existing if current doesn't have one
                    if existing.get('extracted_date') and not pdf.get('extracted_date'):
                        pdf['extracted_date'] = existing['extracted_date']
                    seen_urls[url_normalized] = pdf
                elif not current_is_filename and len(link_text) > len(existing_text):
                    # Both are good titles, keep longer one
                    if existing.get('extracted_date') and not pdf.get('extracted_date'):
                        pdf['extracted_date'] = existing['extracted_date']
                    seen_urls[url_normalized] = pdf
                else:
                    # Keep existing but merge extracted_date if current has one
                    if pdf.get('extracted_date') and not existing.get('extracted_date'):
                        existing['extracted_date'] = pdf['extracted_date']

        # Use deduplicated list
        deduped_pdfs = list(seen_urls.values())
        logger.debug(f"[DEDUP] Reduced {len(self.pdf_urls)} PDFs to {len(deduped_pdfs)} unique URLs")

        documents = []

        for pdf in deduped_pdfs:
            url = pdf['url']
            link_text = pdf['link_text']
            source_page = pdf.get('source_page', '').lower()
            combined_text = (link_text + ' ' + url).lower()

            # Determine document type (check in priority order)
            # NEWS RELEASES NOW HAVE HIGHEST PRIORITY (most current company info)
            doc_type = 'other'

            # News releases - HIGHEST PRIORITY for current company information
            # Patterns: nr- (hyphen), _nr_ (underscore), _nr. (end of name), omg_nr, press-release variants
            # Also check source page - if found on /news/ page, it's likely a news release
            is_from_news_page = any(kw in source_page for kw in ['/news/', '/news-releases/', '/press-releases/', '/press/'])
            has_news_pattern = any(kw in combined_text for kw in ['/news/', 'nr-', '_nr_', '_nr.', 'omg_nr', 'press-release', 'press_release', '/press-releases/', '/news-releases/', 'news_release', 'newsrelease', 'drill_results', 'drill-results', 'announces', 'announcement'])
            # A link on a news page whose own words name a deck or a fact
            # sheet is one (2026-12-11): West Red Lake's "Corporate
            # Presentation" link to WRLG_PFS_slides_11.04.26-Final_WEB.pdf
            # was typed a release for the page it sat on, so neither the
            # deck refresh nor the report gate saw it.
            if has_news_pattern or (is_from_news_page and not _deck_type(link_text, url)):
                doc_type = 'news_release'
            # NI 43-101 reports, and the US S-K 1300 technical report summary
            # (2026-12-11: UEC's Texas Hub-and-Spoke and Yuty reports, and
            # Tier One's tieronetechrpt08252022ja.pdf, came out 'other').
            elif any(kw in combined_text for kw in ['ni 43-101', 'ni43-101', 'ni43101', '43-101', 'technical-report',
                                                     'technical report', 'technical_report', 'techrpt', 's-k 1300',
                                                     's-k1300', 'sk-1300', 'sk1300', 'sk 1300']):
                doc_type = 'ni43101'
            # Decks and fact sheets, by the deck refresh's own reading
            # (core.company_decks.deck_type). Until 2026-12-08 this branch
            # knew 'presentation' only: a fact sheet came out 'other' and the
            # nightly discovery dropped it, so no fact sheet reached the deck
            # refresh after the 2026-11-30 backfill (0 of 162 decisions logged
            # 2026-12-01..08), nor did a "Corpdeck" link.
            elif _deck_type(link_text, url):
                doc_type = _deck_type(link_text, url)
            # Financial documents
            elif any(kw in combined_text for kw in ['financial', 'annual-report', 'quarterly', '/financial']):
                doc_type = 'financial_statement'

            # Try to extract FULL DATE
            # Priority: 1) HTML-extracted date from page, 2) URL-based patterns
            full_date = pdf.get('extracted_date')  # Date extracted from HTML in _extract_news_titles
            year = None

            # Month name to number mapping
            month_map = {
                'jan': '01', 'january': '01', 'feb': '02', 'february': '02',
                'mar': '03', 'march': '03', 'apr': '04', 'april': '04',
                'may': '05', 'jun': '06', 'june': '06', 'jul': '07', 'july': '07',
                'aug': '08', 'august': '08', 'sep': '09', 'sept': '09', 'september': '09',
                'oct': '10', 'october': '10', 'nov': '11', 'november': '11',
                'dec': '12', 'december': '12'
            }

            if full_date:
                # Use extracted date from HTML (e.g., "December 3, 2025" -> "2025-12-03")
                year = full_date[:4]
            else:
                # Fall back to extracting from filename/URL - try multiple patterns
                # Pattern 1: YYYY_MM_DD or YYYY-MM-DD (e.g., 2024_11_05_nr_sse.pdf)
                date_match = re.search(r'(20\d{2})[_-](\d{2})[_-](\d{2})', combined_text)
                if date_match:
                    year = date_match.group(1)
                    month = date_match.group(2)
                    day = date_match.group(3)
                    full_date = f"{year}-{month}-{day}"
                else:
                    # Pattern 2: YYYYMMDD (8 consecutive digits)
                    date_match = re.search(r'(20\d{2})(\d{2})(\d{2})', combined_text)
                    if date_match:
                        year = date_match.group(1)
                        month = date_match.group(2)
                        day = date_match.group(3)
                        full_date = f"{year}-{month}-{day}"
                    else:
                        # Pattern 3: month-day-year format (e.g., nr-may-9-2019.pdf)
                        date_match = re.search(
                            r'(jan|january|feb|february|mar|march|apr|april|may|jun|june|jul|july|aug|august|sep|sept|september|oct|october|nov|november|dec|december)[_-](\d{1,2})[_-](20\d{2})',
                            combined_text, re.IGNORECASE
                        )
                        if date_match:
                            month_name = date_match.group(1).lower()
                            day = date_match.group(2).zfill(2)
                            year = date_match.group(3)
                            month = month_map.get(month_name, '01')
                            full_date = f"{year}-{month}-{day}"
                        else:
                            # Pattern 4: "Month Day YY" in title or filename (e.g., "March 31 25" or "mar_04_20")
                            # Accept spaces, commas, OR underscores as separators
                            date_match = re.search(
                                r'(jan|january|feb|february|mar|march|apr|april|may|jun|june|jul|july|aug|august|sep|sept|september|oct|october|nov|november|dec|december)[\s,_]+(\d{1,2})[\s,_]+(\d{2})(?!\d)',
                                combined_text, re.IGNORECASE
                            )
                            if date_match:
                                month_name = date_match.group(1).lower()
                                day = date_match.group(2).zfill(2)
                                year_short = date_match.group(3)
                                # Convert 2-digit year to 4-digit (assume 20xx for years 00-99)
                                year = f"20{year_short}"
                                month = month_map.get(month_name, '01')
                                full_date = f"{year}-{month}-{day}"
                            else:
                                # Pattern 5: "Month Day, YYYY" in title (e.g., "March 31, 2025")
                                date_match = re.search(
                                    r'(jan|january|feb|february|mar|march|apr|april|may|jun|june|jul|july|aug|august|sep|sept|september|oct|october|nov|november|dec|december)[\s,]+(\d{1,2})[\s,]+(20\d{2})',
                                    combined_text, re.IGNORECASE
                                )
                                if date_match:
                                    month_name = date_match.group(1).lower()
                                    day = date_match.group(2).zfill(2)
                                    year = date_match.group(3)
                                    month = month_map.get(month_name, '01')
                                    full_date = f"{year}-{month}-{day}"
                                else:
                                    # Fall back to HTML-extracted date if available (less reliable)
                                    html_date = pdf.get('extracted_date')
                                    if html_date:
                                        full_date = html_date
                                        year = html_date[:4]
                                    else:
                                        # Last resort: just extract year from URL
                                        date_match = re.search(r'(20\d{2})', combined_text)
                                        year = date_match.group(1) if date_match else None
                                        full_date = None

            # Determine best title - prefer descriptive link_text, fallback to cleaned filename
            title = link_text
            # If title is poor (just "PDF", "Download", too short), use filename
            if not title or title.lower() in ['pdf', 'download', 'view', 'read more'] or len(title) < 10:
                # Extract filename and clean it up
                filename = url.split('/')[-1].split('?')[0]
                if filename.endswith('.pdf'):
                    filename = filename[:-4]
                # Replace underscores/dashes with spaces, remove date prefix if present
                cleaned = filename.replace('_', ' ').replace('-', ' ')
                # Remove leading date patterns like "2024 11 05 nr sse" -> "nr sse"
                cleaned = re.sub(r'^20\d{2}\s+\d{2}\s+\d{2}\s*', '', cleaned)
                cleaned = re.sub(r'^nr\s+', '', cleaned, flags=re.IGNORECASE)  # Remove leading "nr"
                cleaned = re.sub(r'\s+', ' ', cleaned).strip()  # Normalize whitespace
                if len(cleaned) > 10:
                    title = cleaned.title()  # Title case
                else:
                    title = filename  # Keep original filename if too short

            documents.append({
                'url': url,
                'title': title,
                # The anchor text as found, before the filename fallback
                # above; the discovery gate reads it alongside the title.
                'link_text': link_text,
                'document_type': doc_type,
                'year': year,
                'date': full_date,  # Full date if available
                'source_page': pdf['source_page'],
                'relevance_score': self._calculate_relevance(combined_text, keywords)
            })

        # Sort by date (newest first), then by relevance
        # Documents with dates come first, sorted by date, then by relevance
        documents_with_dates = [d for d in documents if d.get('date')]
        documents_without_dates = [d for d in documents if not d.get('date')]

        documents_with_dates.sort(key=lambda x: x['date'], reverse=True)
        documents_without_dates.sort(key=lambda x: x['relevance_score'], reverse=True)

        return documents_with_dates + documents_without_dates

    def _filter_by_date_range(self, documents: List[Dict], months: int = 6) -> List[Dict]:
        """
        Filter documents to only include those from the last N months
        Only filters documents that have a date field
        """
        if not documents:
            return []

        cutoff_date = datetime.now() - timedelta(days=months * 30)
        filtered = []

        for doc in documents:
            if doc.get('date'):
                try:
                    doc_date = datetime.strptime(doc['date'], '%Y-%m-%d')
                    if doc_date >= cutoff_date:
                        filtered.append(doc)
                except ValueError:
                    # If date parsing fails, include the document
                    filtered.append(doc)
            else:
                # No date, include it (might be valuable)
                filtered.append(doc)

        return filtered

    def _calculate_relevance(self, text: str, keywords: List[str]) -> float:
        """
        Calculate relevance score based on keyword matches
        NEWS RELEASES now have highest priority
        """
        score = 0.0
        text_lower = text.lower()

        # HIGHEST PRIORITY: News releases (most current company info)
        news_keywords = ['/news/', 'nr-', 'press-release', 'press_release', '/press-releases/']
        for kw in news_keywords:
            if kw in text_lower:
                score += 15  # Higher score than technical reports

        # High-value keywords: Technical reports
        high_value = ['ni 43-101', 'ni43-101', 'technical report', 'resource estimate']
        for kw in high_value:
            if kw in text_lower:
                score += 10

        # Medium-value keywords
        medium_value = ['pea', 'feasibility', 'mineral resource', 'updated', 'drill', 'assay']
        for kw in medium_value:
            if kw in text_lower:
                score += 5

        # General keywords
        for kw in keywords:
            if kw.lower() in text_lower:
                score += 1

        return score


# Canonical document_type vocabulary.
#
# Two crawlers feed crawl_company_website() and they used to disagree:
# discover_documents() emits 'ni43101', while crawl_technical_documents()
# emitted 'ni_43_101', 'feasibility_study', 'resource_estimate' and
# 'technical_report'. Nothing downstream understood the second set —
# DocumentProcessingJob.DOCUMENT_TYPE_CHOICES, the orchestrator's
# HEAVY_JOB_TYPES and the worker's SUPPORTED_JOB_TYPES all list only the
# first — so every document the deep technical crawler found was discarded
# before a job could be created. That is why 312 of 396 companies have no
# technical document on file.
#
# The canonical set is DocumentProcessingJob.DOCUMENT_TYPE_CHOICES, because
# that is the contract for creating a job. Report subtypes collapse onto
# 'ni43101': it is the generic docling technical-report pipeline, and
# tasks.py gates _process_ni43101_hybrid() and the discovery notification on
# exactly that value. This is the same mapping the flag-review endpoint in
# views/news_report_flags.py already applies to pfs/dfs/mre.
#
# Keep this in step with DocumentProcessingJob.DOCUMENT_TYPE_CHOICES. Adding a
# genuinely new job type also means adding it to HEAVY_JOB_TYPES
# (gpu_orchestrator.py) AND SUPPORTED_JOB_TYPES (gpu_worker.py) — the
# orchestrator boots a GPU droplet from the first list and the worker picks
# work off the second, so a type in one but not the other spins up a droplet
# that finds nothing to do and bills until the 5-minute idle timeout.
CANONICAL_DOCUMENT_TYPES = {
    'ni43101',
    'pea',
    'news_release',
    'financial_statement',
    'presentation',
    'fact_sheet',
    'other',
}

_DOCUMENT_TYPE_ALIASES = {
    'ni_43_101': 'ni43101',
    'ni-43-101': 'ni43101',
    'technical_report': 'ni43101',
    'feasibility_study': 'ni43101',
    'prefeasibility_study': 'ni43101',
    'resource_estimate': 'ni43101',
    'mineral_resource_estimate': 'ni43101',
    'financial_stmt': 'financial_statement',
    'factsheet': 'fact_sheet',
}


def _deck_type(link_text: str, url: str):
    """'presentation', 'fact_sheet' or None: the deck refresh's own reading
    of a link (core.company_decks.deck_type), imported late because this
    module is loaded outside Django by the crawler's own scripts."""
    try:
        from core.company_decks import deck_type
    except Exception:  # noqa: BLE001 - outside Django: the old keyword reading
        text = f'{link_text or ""} {url or ""}'.lower()
        return 'presentation' if 'presentation' in text else None
    return deck_type(link_text or '', url or '')


def canonicalize_document_type(doc_type: str) -> str:
    """
    Map a crawler-emitted document_type onto the canonical job vocabulary.

    Unknown types fall back to 'other' rather than passing through, so a job is
    never created with a value DocumentProcessingJob's choices reject.
    """
    if not doc_type:
        return 'other'
    normalized = doc_type.strip().lower()
    normalized = _DOCUMENT_TYPE_ALIASES.get(normalized, normalized)
    if normalized not in CANONICAL_DOCUMENT_TYPES:
        logger.warning(
            f"[DOC-TYPE] Unrecognized document_type {doc_type!r} -> 'other'. "
            "Add an alias in _DOCUMENT_TYPE_ALIASES if this should be processed."
        )
        return 'other'
    return normalized


async def crawl_technical_documents(url: str) -> List[Dict]:
    """
    Crawl common technical document page patterns to find NI 43-101 reports, PEAs, etc.
    This handles deeply nested technical document pages that recursive crawling might miss.
    """
    from urllib.parse import urljoin

    browser_config = BrowserConfig(headless=True, verbose=False)
    # crawl4ai's default page_timeout is 60 s, and most of the patterns below
    # miss on any given site: a dead pattern cost a full minute. (2026-10-24)
    crawler_config = CrawlerRunConfig(cache_mode="bypass", page_timeout=20000)

    technical_docs = []
    seen_urls = set()

    # Common technical document URL patterns
    tech_doc_patterns = [
        '/technical-documents/',
        '/technical-reports/',
        '/technical/',
        '/reports/',
        '/ni-43-101/',
        '/43-101/',
        '/investors/reports/',
        '/investors/technical-reports/',
        '/investor-relations/reports/',
        '/investor-relations/technical-reports/',
    ]

    # Sub-paths to check under discovered project pages
    tech_subpaths = ['/technical-documents/', '/technical-reports/', '/reports/', '/documents/']

    async with AsyncWebCrawler(config=browser_config) as crawler:
        # First, try to find project pages that might have technical documents
        project_pages = []
        try:
            result = await crawler.arun(url=url, config=crawler_config)
            if result.success:
                soup = BeautifulSoup(result.html, 'html.parser')

                # Find project links that might lead to technical documents
                for link in soup.find_all('a', href=True):
                    href = link.get('href', '')
                    text = link.get_text(strip=True).lower()

                    # Check if this is a project page or technical page
                    if any(kw in href.lower() or kw in text for kw in ['project', 'technical', 'reports', '43-101']):
                        full_url = urljoin(url, href)
                        if full_url not in seen_urls and url.split('/')[2] in full_url:
                            # Take the resolved path: the old split('/', 3)[-1] hack
                            # kept only the last segment of multi-segment relative
                            # hrefs and dropped slash-free ones entirely
                            path = urlparse(full_url).path
                            if path:
                                tech_doc_patterns.append(path)
                                # If it's a project page, also add sub-paths for technical documents
                                if '/project' in path.lower():
                                    project_pages.append(path.rstrip('/'))
        except Exception as e:
            logger.warning(f"[TECH-DOCS] Error scanning {url}: {e}")

        # Add technical document sub-paths under each discovered project page
        for project_path in project_pages:
            for subpath in tech_subpaths:
                tech_doc_patterns.append(project_path + subpath)

        # Every project link on the homepage added a pattern and four
        # sub-paths, so a large project tree meant dozens of 20 s page loads.
        # The fixed patterns come first and survive the cap. (2026-10-24)
        tech_doc_patterns = list(dict.fromkeys(p for p in tech_doc_patterns if p))[:20]

        # Now check each technical document pattern
        for pattern in tech_doc_patterns:
            if not pattern:
                continue
            tech_url = urljoin(url.rstrip('/'), pattern)

            if tech_url in seen_urls:
                continue
            seen_urls.add(tech_url)

            try:
                result = await crawler.arun(url=tech_url, config=crawler_config)
                if not result.success:
                    continue

                logger.info(f"[TECH-DOCS] Scanning: {tech_url}")
                soup = BeautifulSoup(result.html, 'html.parser')

                # Find all PDF links
                for link in soup.find_all('a', href=True):
                    href = link.get('href', '')
                    if '.pdf' not in href.lower():
                        continue

                    pdf_url = urljoin(tech_url, href)
                    if pdf_url in seen_urls:
                        continue
                    seen_urls.add(pdf_url)

                    # Get title from link text or nearby elements. The anchor's
                    # own text is kept separately for the discovery gate: the
                    # parent fallback below can pull in a sibling link's text.
                    link_text = re.sub(r'\s+', ' ', link.get_text(strip=True)).strip()
                    title = link_text
                    if not title or len(title) < 10:
                        # Try parent element, but only one that holds no other
                        # link: a shared container's text is every sibling's
                        # title run together, and it labelled a 'Figure 3'
                        # link with the PEA listed beside it.
                        parent = link.parent
                        if parent and len(parent.find_all('a', href=True)) <= 1:
                            title = parent.get_text(strip=True)

                    # Clean up title
                    title = re.sub(r'\s+', ' ', title).strip()
                    if len(title) > 200:
                        title = title[:200] + '...'

                    # Determine document subtype, then map it onto the canonical
                    # job vocabulary. The subtype is kept alongside because the
                    # caller dedupes on it: a company can publish an NI 43-101,
                    # a feasibility study and an MRE, and collapsing all three to
                    # 'ni43101' before deduplication would keep only one of them.
                    # Judged on the link's name and filename, not the folder
                    # path, with 'pea' boundary-guarded ('peak', 'speaker');
                    # figures, maps, ESG files and presentations are labelled
                    # as what they are instead of 'technical_report', where
                    # they used to take a real report's dedupe slot.
                    from mcp_servers.report_hunter import technical_link_subtype
                    doc_subtype = technical_link_subtype(title, pdf_url)

                    doc_type = canonicalize_document_type(doc_subtype)

                    technical_docs.append({
                        'url': pdf_url,
                        'title': title if title else 'Technical Document',
                        'link_text': link_text,
                        'source_page': tech_url,
                        'document_type': doc_type,
                        'document_subtype': doc_subtype,
                        'source': 'technical_documents_page'
                    })
                    logger.info(f"[TECH-DOCS] Found: {title[:60]}... ({doc_subtype} -> {doc_type})")

            except Exception as e:
                continue

    return technical_docs


async def crawl_company_website(url: str, max_depth: int = 2) -> List[Dict]:
    """
    Convenience function to crawl a company website
    Returns list of discovered documents including technical reports from deep pages
    """
    crawler = MiningDocumentCrawler()

    # Standard recursive document discovery
    documents = await crawler.discover_documents(
        start_url=url,
        max_depth=max_depth,
        max_pages=50
    )

    # Also crawl technical document pages (catches deeply nested NI 43-101 reports)
    try:
        tech_docs = await crawl_technical_documents(url)
        if tech_docs:
            logger.info(f"[CRAWL] Found {len(tech_docs)} additional technical documents")
            # Merge and deduplicate by URL. The main crawl's copy of an
            # address both found is kept, with one exception: a report the
            # technical page NAMES (its link or file name says 43-101, PEA,
            # feasibility or resource estimate) that the main crawl typed
            # 'other' or 'financial_statement' takes the technical page's
            # type, or the discovery drops it. Measured on the 20 companies of
            # the 12-08 discovery run (c:/tmp/decisions/jev_audit_2026_12_08/
            # tech_merge_trial.py): the merge set aside 147 technical-page
            # copies typed as reports, 141 of them the technical page's own
            # mistakes (statements linked as "FS" or "Financials", job ads,
            # releases, decks; its generic 'technical_report' fallback) where
            # the main crawl was right; the named ones over 'other' or a
            # statement were Wallbridge's 2025 MRE, Troilus's 2020 PEA and its
            # 2023 MRE filed under /financials/, Lahontan's 2025 PEA. A named
            # one over a news release stays a release (a PFS deck, an MRE
            # announcement in that trial).
            from mcp_servers.report_hunter import _TECH_SUBTYPE_PATTERNS
            named_report_subtypes = {subtype for subtype, _pattern in _TECH_SUBTYPE_PATTERNS}
            by_url = {}
            for d in documents:
                by_url.setdefault(d['url'].split('?')[0].rstrip('/'), d)
            for doc in tech_docs:
                url_norm = doc['url'].split('?')[0].rstrip('/')
                kept = by_url.get(url_norm)
                if kept is None:
                    documents.append(doc)
                    by_url[url_norm] = doc
                elif (doc.get('document_subtype') in named_report_subtypes
                      and kept.get('document_type') in ('other', 'financial_statement')):
                    logger.info(f"[CRAWL] {doc['url'][:120]}: the technical page names it "
                                f"{doc['document_subtype']} (main crawl: {kept.get('document_type')})")
                    kept['document_type'] = doc['document_type']
                    kept['document_subtype'] = doc['document_subtype']
    except Exception as e:
        logger.warning(f"[CRAWL] Technical documents crawl error: {e}")

    # Single choke point: every document leaving this function carries a
    # document_type that DocumentProcessingJob will accept, whichever crawler
    # produced it. Callers create jobs straight from these dicts.
    for doc in documents:
        raw_type = doc.get('document_type')
        canonical = canonicalize_document_type(raw_type)
        if canonical != raw_type:
            doc.setdefault('document_subtype', raw_type)
            doc['document_type'] = canonical

    return documents


async def crawl_news_releases(url: str, months: int = 6, max_depth: int = 2, custom_news_url: str = None,
                              cached_news_url: str = None, proxy_url: str = '', thorough: bool = False) -> tuple:
    """
    Crawl a company website for NEWS RELEASES.
    OPTIMIZED: Only uses HTML news extraction for speed.
    The slow recursive PDF crawl is skipped - most news is in HTML format.

    Args:
        url: Company website URL
        months: Number of months to look back (default 6)
        max_depth: How deep to crawl (default 2) - unused, kept for API compatibility
        custom_news_url: Optional custom news page URL for sites with non-standard patterns
        cached_news_url: Optional previously successful URL to try first (auto-cached)
        proxy_url: The company's egress proxy (mcp_servers.egress_proxy.proxy_url_for),
                   '' for the direct route. Every page load and API request of
                   this crawl goes through it.
        thorough: A crawl for a company's history (the 48-month scrape): the
                  cached URL's older pages are read and the sweep still runs
                  in full; see crawl_html_news_pages.

    Returns:
        Tuple of (List of news releases, successful_url or None)
    """
    # A company whose news_url is ASX's announcements feed is read from the
    # feed alone (asx_announcements.py): its own site is one the crawler
    # cannot read (Jindalee's sits behind a bot challenge, 2026-11-29).
    if asx_announcements.feed_code(custom_news_url):
        return await _asx_feed_releases(custom_news_url, months, proxy_url), custom_news_url

    # Use optimized HTML-only extraction (much faster than recursive PDF crawl)
    # The date parsers tally the site's unambiguous numeric dates while it
    # runs; ambiguous ones are then read the same way (one reading per site).
    evidence_token = _DATE_ORDER_EVIDENCE.set(Counter())
    try:
        html_news, successful_url = await crawl_html_news_pages(url, months=months, custom_news_url=custom_news_url,
                                                                cached_news_url=cached_news_url, proxy_url=proxy_url,
                                                                thorough=thorough)
        evidence = _DATE_ORDER_EVIDENCE.get()
    finally:
        _DATE_ORDER_EVIDENCE.reset(evidence_token)
    flipped = resolve_ambiguous_dates(html_news, evidence)
    if flipped:
        logger.info(
            f"[DATES] {url}: re-read {flipped} ambiguous date(s) as "
            f"{'month-first' if evidence['mdy'] > evidence['dmy'] else 'day-first'} "
            f"(site evidence mdy={evidence['mdy']} dmy={evidence['dmy']})"
        )
    html_news = drop_ambiguous_past_cutoff(html_news)

    # IMPORTANT: Sort by date FIRST (items with dates come before items without)
    # This ensures that when we deduplicate by title, we keep the version WITH the date
    html_news_sorted = sorted(
        html_news,
        key=lambda x: (0 if x.get('date') else 1, x.get('date') or '0000-00-00'),
        reverse=False  # Items with dates first, then sorted by date ascending
    )
    # Re-sort so newest dates come first among dated items
    html_news_sorted = sorted(
        html_news_sorted,
        key=lambda x: (0 if x.get('date') else 1, x.get('date') or ''),
        reverse=False  # 0 (has date) before 1 (no date), then by date descending
    )
    # Actually let's just separate and process
    with_dates_raw = [n for n in html_news if n.get('date')]
    without_dates_raw = [n for n in html_news if not n.get('date')]
    # Sort dated items newest first
    with_dates_raw.sort(key=lambda x: x['date'], reverse=True)
    # Combine: dated items first (so they're kept during dedup), then undated
    html_news_sorted = with_dates_raw + without_dates_raw

    # Deduplicate by URL AND title (same news can have multiple URLs)
    # Process dated items first so they're kept over undated duplicates
    seen_urls = set()
    seen_content_ids = set()  # For PHP sites that use index.php?content_id=XXX
    seen_titles = set()
    unique_news = []
    for news in html_news_sorted:
        # URL normalization: preserve ID-like query params (content_id, id, article, etc.)
        # This is critical for PHP sites like Aztec that use index.php?content_id=XXX
        raw_url = news['url']
        id_params = []
        if '?' in raw_url:
            base_url, query_string = raw_url.split('?', 1)
            for param in query_string.split('&'):
                if '=' in param:
                    key, value = param.split('=', 1)
                    key_lower = key.lower()
                    # Keep params that look like content identifiers
                    # Whole-token match only: a substring test also kept tracking
                    # params (fbclid, gclid, width, slide) in the dedup key,
                    # storing the same release once per tracking variant
                    if any(part in ID_PARAM_WORDS for part in re.split(r'[^a-z0-9]+', key_lower)):
                        id_params.append(f"{key}={value}")
            # Rebuild URL with only ID params
            if id_params:
                url_normalized = f"{base_url.rstrip('/')}?{'&'.join(sorted(id_params))}"
            else:
                url_normalized = base_url.rstrip('/')
        else:
            url_normalized = raw_url.rstrip('/')

        # For PHP sites, create a content_id key that ignores path differences
        # e.g., /news/index.php?content_id=289 and /news/news-display/index.php?content_id=289
        # should be treated as the same article
        content_id_key = None
        if id_params and 'index.php' in raw_url.lower():
            # Use just the ID params as a unique key, ignoring path
            content_id_key = '&'.join(sorted(id_params))
            if content_id_key in seen_content_ids:
                continue
            seen_content_ids.add(content_id_key)

        # Normalize title for comparison (lowercase, remove extra spaces)
        title_normalized = re.sub(r'\s+', ' ', news.get('title', '').lower().strip())
        # Create title+date key to allow same title with different dates (recurring reports)
        title_date_key = f"{title_normalized}|{news.get('date', '')}"

        # Skip if we've seen this URL
        if url_normalized in seen_urls:
            continue
        # Skip if we've seen this exact title+date combo (but allow same title with different dates)
        if title_normalized and title_date_key in seen_titles:
            continue

        seen_urls.add(url_normalized)
        if title_normalized:
            seen_titles.add(title_date_key)
        unique_news.append(news)

    # Sort final result: items with dates first (newest first), then items without dates
    with_dates = sorted([n for n in unique_news if n.get('date')], key=lambda x: x['date'], reverse=True)
    without_dates = [n for n in unique_news if not n.get('date')]

    await _retry_dead_links_under_listing(with_dates, (successful_url, custom_news_url, cached_news_url),
                                          proxy_url)
    return with_dates + without_dates, successful_url


# A link whose directory is a shorter tail of the listing's own path, checked
# and, when dead, tried under the listing (DEAD-LINK). At most this many
# items a crawl, newest first.
DEAD_LINK_CHECKS_MAX = 6
_DEAD_STATUSES = frozenset((404, 410))


def _dropped_prefix_candidate(item_url: str, listing: str) -> Optional[str]:
    """`<listing>/<slug>` for an item at `/<tail>/<slug>` on the listing's own
    host, when `/<tail>/` is a shorter tail of the listing's path; else None.

    Amerigo's /investors/news/ links its three newest releases twice, once as
    /news/<slug> (404, in every form) and once relative to the page
    (/investors/news/<slug>, the release). The slug de-duplication keeps the
    first it meets, the dead one, and the store moved the rows back onto it
    every morning (2026-12-03). An item at the site's root is left out: 89
    companies keep their releases there, and a bare slug is the
    FINAL-ADDRESS rule's case."""
    try:
        item = urlparse(item_url or '')
        page = urlparse(listing or '')
    except ValueError:
        return None
    if item.query or item.scheme not in ('http', 'https') or not page.netloc:
        return None
    if (item.netloc or '').lower().removeprefix('www.') != (page.netloc or '').lower().removeprefix('www.'):
        return None
    cut = item.path.rfind('/')
    parent, slug = item.path[:cut + 1], item.path[cut + 1:]
    base = page.path.rstrip('/') + '/'
    if not slug or len(parent) <= 1 or base == parent or not base.endswith(parent):
        return None
    return f"{item.scheme}://{item.netloc}{base}{slug}"


def _page_names_headline(html: str, title: str) -> bool:
    """Four in five of the headline's words (three letters or more) are on
    the page: a site that answers 200 for any address is not taken at its
    word."""
    words = set(re.findall(r'[a-z0-9]{3,}', (title or '').lower()))
    if not words:
        return False
    text = BeautifulSoup(html or '', 'html.parser').get_text(' ').lower()
    found = set(re.findall(r'[a-z0-9]{3,}', text))
    return len(words & found) * 5 >= len(words) * 4


async def _retry_dead_links_under_listing(items: List[Dict], listings, proxy_url: str = '') -> int:
    """Move each item whose link is dead to the same slug under the listing
    it was read from (_dropped_prefix_candidate), when that page answers and
    names the headline. Returns how many moved."""
    listings = [u for u in dict.fromkeys(listings) if u]
    todo = []
    for news in items:
        for listing in listings:
            candidate = _dropped_prefix_candidate(news.get('url'), listing)
            if candidate:
                todo.append((news, candidate))
                break
        if len(todo) >= DEAD_LINK_CHECKS_MAX:
            break
    if not todo:
        return 0
    proxy, proxy_auth = aiohttp_proxy(proxy_url)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept": "text/html"}
    taken = set(n.get('url') for n in items)
    moved = 0
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
        async def status_and_html(url: str, read: bool):
            if not is_safe_url(url):
                return 0, ''
            try:
                async with session.get(url, headers=headers, proxy=proxy, proxy_auth=proxy_auth) as response:
                    return response.status, (await _read_text_capped(response) if read else '')
            except Exception as e:
                logger.debug(f"[DEAD-LINK] {url}: {e}")
                return 0, ''

        for news, candidate in todo:
            if candidate in taken:
                continue
            status, _ = await status_and_html(news['url'], False)
            if status not in _DEAD_STATUSES:
                continue
            found, html = await status_and_html(candidate, True)
            if found == 200 and _page_names_headline(html, news.get('title')):
                logger.info(f"[DEAD-LINK] {news['url']} answers {status}; the release is at {candidate}")
                taken.add(candidate)
                news['url'] = candidate
                moved += 1
            else:
                logger.info(f"[DEAD-LINK] {news['url']} answers {status}; {candidate} answers {found}, left")
    return moved


def _extract_news_from_element(element, source_url: str, base_url: str) -> Optional[Dict]:
    """
    Extract news from article/news-item element with improved handling.
    Handles structures like:
    - Laurion: <div class="news-item"><div class="date">01.07.2026</div><div class="title"><a>...</a></div></div>
    - 1911 Gold: <div class="news-item"><span class="date">December 17, 2025</span><a class="title">...</a></div>
    - Troilus: <a class="news-item" href="..."><div class="news-date">22.01.2026</div><div class="news-title">...</div></a>
    """
    try:
        date_str = None
        title = None
        link_url = None

        # Check if the element ITSELF is an <a> tag (Troilus pattern: <a class='news-item' href='...'><div>...</div></a>)
        if element.name == 'a' and element.get('href'):
            link_url = element.get('href', '')

        # Strategy 1: Look for dedicated date element (div.date, span.date, time, .news-date)
        date_elem = element.find(['div', 'span', 'time'], class_=lambda c: c and 'date' in str(c).lower())
        if date_elem:
            date_str = parse_date_standalone(date_elem.get_text(strip=True))

        # Strategy 1b: T2 Metals pattern - separate month/day spans
        # <span class="month">February 02</span><span class="day">2026</span>
        if not date_str:
            month_span = element.find('span', class_='month')
            day_span = element.find('span', class_='day')
            if month_span and day_span:
                date_text = f"{month_span.get_text(strip=True)} {day_span.get_text(strip=True)}"
                date_str = parse_date_standalone(date_text)

        # Strategy 2: Look for a dedicated title element.
        #
        # Match ANY tag carrying a title-ish class, not just <div>. Founders
        # Metals marks its headline as <span class="title"> inside a .item
        # container, so restricting this to div meant the headline was never
        # found: the cascade fell through to the generic link fallback and the
        # adjacent "Download" PDF anchor became the title for all 82 of their
        # releases.
        _TITLE_CLASSES = ("title", "news-title", "entry-title", "post-title", "headline")

        def _has_title_class(c):
            if not c:
                return False
            classes = c if isinstance(c, list) else [c]
            return any(cl in _TITLE_CLASSES for cl in classes)

        title_elem = element.find(
            ["div", "span", "p", "h2", "h3", "h4", "h5"], class_=_has_title_class
        )
        if title_elem:
            title_link = title_elem.find('a', href=True)
            if title_link:
                title = title_link.get_text(strip=True)
                link_url = title_link.get('href', '')
            else:
                # Troilus pattern: <a class="news-item"><div class="news-title">Title</div></a>
                # The title div has text but no link inside (parent is the link)
                title = title_elem.get_text(strip=True)

        # Try a.title or a with class containing 'title' (e.g., news-item__title)
        if not title:
            title_link = element.find('a', class_='title')
            if not title_link:
                title_link = element.find('a', class_=lambda c: c and 'title' in str(c).lower())
            if title_link:
                title = title_link.get_text(strip=True)
                link_url = title_link.get('href', '')

        # Try h2/h3/h4 with link
        if not title:
            for heading in element.find_all(['h2', 'h3', 'h4']):
                heading_link = heading.find('a', href=True)
                if heading_link:
                    title = heading_link.get_text(strip=True)
                    link_url = heading_link.get('href', '')
                    break
                else:
                    title = heading.get_text(strip=True)

        # Fallback: first link with substantial text
        if not title:
            for link in element.find_all('a', href=True):
                link_text = link.get_text(strip=True)
                href = link.get('href', '')
                # Skip PDF links that say "View PDF" etc
                if link_text.lower() in ['pdf', 'view', 'view pdf', 'download', 'read more']:
                    continue
                if len(link_text) > 20:
                    title = link_text
                    link_url = href
                    break

        # If no date yet, try comprehensive parsing on element text
        if not date_str:
            elem_text = element.get_text(strip=True)
            date_str, _ = parse_date_comprehensive(elem_text[:100])

        # Get link URL if we don't have one - check read-more links (T2 Metals pattern)
        if not link_url:
            read_more_link = element.find('a', class_='read-more')
            if read_more_link:
                link_url = read_more_link.get('href', '')
            else:
                # Prefer an HTML article link over a PDF. Many listings carry
                # both (Founders Metals renders "View" alongside "Download"),
                # and taking whichever came first stored the PDF as the
                # canonical URL, which is not a page Google can index.
                candidates = element.find_all('a', href=True)
                html_link = next(
                    (a for a in candidates
                     if not a.get('href', '').lower().split('?')[0].endswith('.pdf')),
                    None,
                )
                chosen = html_link or (candidates[0] if candidates else None)
                if chosen:
                    link_url = chosen.get('href', '')

        # Still none: a date that is a text node of its own, whatever the
        # markup around it. Q2 Metals' cards (2026-11-22) carry it as
        # <div class="tj-post-meta">..<span>Published :</span>..<strong>10
        # November 2026</strong>: no class says "date", and the element's
        # text read as one string is "Published :10 November 2026Q2 Metals
        # Announces...", which no parser takes. Ten releases a day were
        # logged with no date and none was stored from June on.
        # parse_date_standalone wants a whole date and nothing else, so a
        # headline or a figure in a short node is not mistaken for one; the
        # node must also stand alone (a bold date inside the excerpt's
        # sentence is the story's) and not sit in a link to another address
        # than the item's (read once the item's link is known, above).
        if not date_str:
            own_href = (link_url or '').strip()

            def _elsewhere(node):
                owner = node.find_parent('a')
                return owner is not None and (owner.get('href') or '').strip() != own_href

            date_str = _standalone_date_node(element, _elsewhere)

        # Validate
        if not title or len(title) < 10:
            return None

        # Clean title
        title = clean_news_title(title, link_url or '')

        if not is_valid_news_title(title):
            return None

        # Build full URL - use source_url (current page) for proper path resolution
        if link_url and not link_url.startswith('http'):
            link_url = urljoin(source_url, link_url)

        # An item with no link of its own used to be stored under the listing
        # page's URL, so every anchor-less item on the page became one row
        # that each new item overwrote. (2026-10-24)
        if not link_url or link_url.rstrip('/') == source_url.rstrip('/'):
            logger.debug("Rejected news item without its own URL: %r", title[:60])
            return None

        return {
            'title': title,
            'url': link_url,
            'date': date_str,
            'document_type': 'news_release',
            'year': date_str[:4] if date_str else None
        }
    except Exception as e:
        logger.debug(f"Failed to parse news item from HTML: {e}")
        return None  # Parsing failed - return None to signal no valid news item


_SQUARESPACE_DATE_SELECTOR = 'span.sqsrte-text-color--accent strong'


def _is_squarespace_pdf(tag) -> bool:
    href = tag.get('href', '') if tag.name == 'a' else ''
    return '/s/' in href and '.pdf' in href.lower()


def _squarespace_item_pdf(date_span) -> Optional[str]:
    """
    The PDF link belonging to the same Squarespace item as `date_span`.

    Climbs from the date to the smallest ancestor holding a /s/*.pdf link,
    and gives up (None) once an ancestor holds a second release date: past
    that point any PDF found belongs to a neighbouring release. An item with
    no PDF of its own is skipped rather than handed someone else's.
    """
    for ancestor in date_span.parents:
        if ancestor.name in (None, '[document]', 'html', 'body'):
            return None
        dates_inside = [
            s for s in ancestor.select(_SQUARESPACE_DATE_SELECTOR)
            if not s.get_text(strip=True).isdigit()
        ]
        if len(dates_inside) > 1:
            return None
        link = ancestor.find(_is_squarespace_pdf)
        if link is not None:
            return link.get('href')
    return None


_HEADING_TAGS = ['h1', 'h2', 'h3', 'h4', 'h5', 'h6']
# A heading that is only a year: "2026" over that year's releases.
_YEAR_ONLY_RE = re.compile(r'^\s*(20\d{2})\s*$')
# ".fe-block-<id> { grid-area: 4/2/9/10; ...": the grid row a block of
# Squarespace's Fluid Engine starts on. The phone layout's rule is written
# first and the desktop's, inside its media query, second.
_FE_GRID_ROW_RE = re.compile(r'\.(fe-block-[A-Za-z0-9_-]+)\s*\{\s*grid-area:\s*(\d+)\s*/')
_PATH_YEAR_RE = re.compile(r'(?<!\d)(20\d{2})(?!\d)')


def _fluid_engine_rows(soup) -> Dict[str, int]:
    """Block class -> the grid row it starts on in the desktop layout."""
    rows: Dict[str, int] = {}
    for style in soup.find_all('style'):
        for m in _FE_GRID_ROW_RE.finditer(style.get_text()):
            rows[m.group(1)] = int(m.group(2))  # the later rule is the desktop's
    return rows


def _fluid_engine_place(tag, rows: Dict[str, int]) -> Optional[Tuple[int, int]]:
    """(grid, row) of the Fluid Engine block a tag sits in, or None."""
    for parent in tag.parents:
        for name in (parent.get('class') or []) if hasattr(parent, 'get') else []:
            if name.startswith('fe-block-'):
                if name not in rows:
                    return None
                grid = parent.find_parent(class_='fluid-engine')
                return (id(grid), rows[name])
    return None


def _years_over_links(soup, links, page_url: str) -> Dict[int, str]:
    """id(link) -> the year of the year-only heading the link sits under.

    Inventus prints each release as a button, "Aug 18 - Inventus Selects SRK
    ...", and the year once, as a heading over that year's buttons. The page
    is Squarespace's Fluid Engine, where a block's place is its grid row and
    not its place in the markup: the "Nov 25" button of 2024 comes before the
    "2024" heading in the document and sits under it on the page. So the
    blocks are read in grid order where every heading and link has a row, in
    document order otherwise.

    A heading alone is not taken at its word. No link that its own file name
    dates (date_from_lead_and_url) may sit under another year, and something
    besides the headings has to name a year: such a link under the same
    year, or the page's address naming the page's only year (/news-2022).
    Anything else gives no years at all.
    """
    wanted = {id(link) for link in links}
    rows = _fluid_engine_rows(soup)
    entries = []
    for position, tag in enumerate(soup.find_all(_HEADING_TAGS + ['a'])):
        if tag.name == 'a':
            if id(tag) not in wanted:
                continue
            year = None
        else:
            m = _YEAR_ONLY_RE.match(tag.get_text(' ', strip=True))
            if not m:
                continue
            year = m.group(1)
        entries.append((position, year, tag, _fluid_engine_place(tag, rows)))
    if not any(year for _, year, _, _ in entries):
        return {}

    gridded = all(place is not None for _, _, _, place in entries)
    if gridded:
        first_seen: Dict[int, int] = {}
        for position, _, _, place in entries:
            first_seen.setdefault(place[0], position)
        # A heading on the row a button starts on is that button's heading.
        entries.sort(key=lambda e: (first_seen[e[3][0]], e[3][1], e[1] is None, e[0]))

    years: Dict[int, str] = {}
    current, current_grid = None, None
    for _, year, tag, place in entries:
        grid = place[0] if gridded else None
        if grid != current_grid:
            current, current_grid = None, grid
        if year:
            current = year
        elif current:
            years[id(tag)] = current
    if not years:
        return {}

    agreeing = 0
    for link in links:
        year = years.get(id(link))
        if not year:
            continue
        own = date_from_lead_and_url(link_headline(link), link.get('href'))
        if not own:
            continue
        if own[0][:4] != year:
            logger.info(f"[YEAR-HEADING] {page_url}: a file named for {own[0]} sits under the heading "
                        f"{year}; the headings are not used")
            return {}
        agreeing += 1
    if not agreeing:
        try:
            named = set(_PATH_YEAR_RE.findall(urlparse(page_url).path))
        except ValueError:
            named = set()
        found = set(years.values())
        if len(found) != 1 or not found <= named:
            return {}
    return years


def _lead_rows_under_year_headings(soup, links, page_url: str) -> Dict[int, Tuple[str, str]]:
    """id(link) -> (date, headline) for the links whose text opens with a
    month and day and whose year is the heading they sit under.

    The month and day are the page's: a file name that says another day
    ("Mar 25 - ..." over IVS_PR_2025-03-24_Final.pdf) was named when the
    release was drafted. A link its file name dates by itself gets that
    same date here, _years_over_links having refused a page where the two
    disagree on the year."""
    years = _years_over_links(soup, links, page_url)
    found: Dict[int, Tuple[str, str]] = {}
    for link in links:
        year = years.get(id(link))
        if not year:
            continue
        text = link_headline(link)
        lead = _LEAD_MONTH_DAY_RE.match(text)
        if not lead:
            continue
        headline = text[lead.end():].strip()
        day = reject_if_future(_month_day_year(lead.group(1), lead.group(2), year))
        if day and len(headline) >= 15:
            found[id(link)] = (day, headline)
    return found


# Slugs seen so far in THIS crawl (slug -> first URL seen), for deduplication
# across different URL paths. A ContextVar like _DATE_ORDER_EVIDENCE, not a
# module global: the onboarding view runs the crawl in a gunicorn gthread
# worker, where two companies' crawls in one process shared the dict and one
# site's slugs suppressed the other's releases. (2026-10-24)
_seen_slugs: contextvars.ContextVar = contextvars.ContextVar('_seen_slugs', default=None)


def _seen_slugs_map() -> Dict[str, str]:
    """This crawl's slug map, created on first use outside a crawl (tests)."""
    seen = _seen_slugs.get()
    if seen is None:
        seen = {}
        _seen_slugs.set(seen)
    return seen


# Releases dated in the last CACHED_FRESH_DAYS that passed _add_news_item's
# gates, new or already held: what a page shows, not what it adds. The sweep
# reads it per page to tell a cached listing that is still current from one
# that no longer is (crawl_html_news_pages, 2026-11-23). 90 days, the
# FAST-EXIT freshness test: a year page or a stale archive still lists
# releases inside a 48-month window and must not pass.
CACHED_FRESH_DAYS = 90
# [fresh, any]: dated in the last CACHED_FRESH_DAYS, and dated anywhere inside
# the crawl's window. The second is what the archive walk reads: an older
# page whose releases the WordPress API (the newest 100 posts) had already
# supplied still leads to the pages after it.
_dated_seen: contextvars.ContextVar = contextvars.ContextVar('_dated_seen', default=None)

# Addresses a page's own data names as something other than a press release
# (a Next.js payload's `type`: video, article, interview). No strategy stores
# them in this crawl: Nicola's news page links its videos beside its
# releases, and 25 of them were on file as releases with no text.
_non_release_urls: contextvars.ContextVar = contextvars.ContextVar('_non_release_urls', default=None)


def _is_named_non_release(url: Optional[str]) -> bool:
    named = _non_release_urls.get()
    return bool(named) and bool(url) and url.split('#', 1)[0].rstrip('/') in named


def _next_flight_items(page_html, page_url: str) -> List[Dict]:
    """News items from a Next.js page's flight payload (next_flight.py): the
    press releases, each with the date its record carries. Records typed as
    something else are remembered for `_is_named_non_release`."""
    records = next_flight.news_records(page_html)
    if not records:
        return []
    named = _non_release_urls.get()
    if named is None:
        named = set()
        _non_release_urls.set(named)
    items = []
    for record in records:
        full = _safe_urljoin(page_url, record['href'])
        if not full:
            continue
        full = full.split('#', 1)[0]
        if not record['is_release']:
            named.add(full.rstrip('/'))
            continue
        items.append({
            'title': clean_news_title(record['title'], full),
            'url': full,
            'date': record['date'],
            'document_type': 'news_release',
            'year': record['date'][:4],
        })
    return items


# The widget on Cosa's page stops at 300 items; 12 answers of 25.
DUDA_MAX_PAGES = 12
# The collections this crawl has asked for: a crawl reads its known page more
# than once, and one answer is enough.
_duda_read: contextvars.ContextVar = contextvars.ContextVar('_duda_read', default=None)


async def _duda_collection_items(http_session, page_html, page_url: str, cutoff_date: datetime) -> List[Dict]:
    """News items from the collection a Duda page draws its list from
    (duda_collection.py), asked for plainly on the page's own host: nothing
    for a page that is not such a page. Newest first where the page's script
    names the field it sorts on, and then an older answer is asked for only
    while the one before ended inside the window."""
    spec = duda_collection.page_spec(page_html)
    if not spec:
        return []
    asked = _duda_read.get()
    if asked is not None:
        if (spec['alias'], spec['collection']) in asked:
            return []
        asked.add((spec['alias'], spec['collection']))
    oldest_wanted = cutoff_date.strftime('%Y-%m-%d')
    items, seen = [], set()
    for number in range(DUDA_MAX_PAGES):
        address = duda_collection.query_url(page_url, spec, number)
        if not is_safe_url(address):
            break
        async with http_session.get(
            address, headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0 (compatible; NewsBot/1.0)"},
        ) as response:
            if response.status != 200 or 'json' not in response.headers.get('Content-Type', ''):
                logger.info(f"[DUDA-COLLECTION] {address}: HTTP {response.status}, not read")
                break
            payload = await _read_json_capped(response)
        rows = duda_collection.items(payload, spec)
        for row in rows:
            full = _safe_urljoin(page_url, row['href'])
            if not full or full in seen:
                continue
            seen.add(full)
            items.append({
                'title': clean_news_title(row['title'], full),
                'url': full,
                'date': row['date'],
                'document_type': 'news_release',
                'year': row['date'][:4],
            })
        if not rows or number + 1 >= duda_collection.total_pages(payload):
            break
        if spec['sort_field'] and rows[-1]['date'] < oldest_wanted:
            break
    return items


# A Strapi news API (Q-Gold, 2026-11-29) answers 25 items unless asked for
# more, in no date order: a page of 100 is asked for, and further pages to the
# API's own count.
STRAPI_PAGE_SIZE = 100
STRAPI_MAX_PAGES = 5
_STRAPI_UID_KEYS = ('slug', 'Slug', 'unique')


def _strapi_page_url(api_url: str, page_number: int) -> str:
    return f"{api_url}?pagination[pageSize]={STRAPI_PAGE_SIZE}&pagination[page]={int(page_number)}"


def _strapi_page_count(data) -> int:
    """The number of pages a Strapi answer says the list has (1 when unsaid)."""
    meta = data.get('meta') if isinstance(data, dict) else None
    pagination = meta.get('pagination') if isinstance(meta, dict) else None
    try:
        return max(1, int((pagination or {}).get('pageCount') or 1))
    except (TypeError, ValueError):
        return 1


def _strapi_news_items(data, base_url: str) -> List[Dict]:
    """News items from one Strapi answer ({"data": [...]}; v4 nests the fields
    under `attributes`), each at <site>/news/<its UID>. The UID field is
    `slug`, `Slug` or, on Q-Gold's site, `unique`: until 2026-11-29 only the
    first two were read, so every Q-Gold item was skipped and the crawl saw the
    dozen its page draws. An item with no UID is left out rather than given an
    address made from its title (2026-10-24: news_bodies chased a 404 for each;
    17 Q-Gold rows of February 2026 still carry such an address)."""
    items = data.get('data', []) if isinstance(data, dict) else data
    if not isinstance(items, list) or not items or not isinstance(items[0], dict):
        return []
    first = items[0].get('attributes') or items[0]
    if 'Title' not in first or 'Date' not in first:
        return []
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        fields = item.get('attributes') or item
        title = str(fields.get('Title') or '').strip()
        if len(title) < 15:
            continue
        date_raw = str(fields.get('Date') or '')
        date_str = date_raw[:10] if len(date_raw) >= 10 else None
        slug = next((str(fields[k]).strip().strip('/') for k in _STRAPI_UID_KEYS
                     if fields.get(k) and str(fields[k]).strip().strip('/')), '')
        if not slug:
            logger.debug("[STRAPI] No slug on item %r; not storing a guessed URL", title[:60])
            continue
        news_url = f"{base_url}/news/{quote(slug, safe='/-._~')}"
        out.append({
            'title': clean_news_title(title, news_url),
            'url': news_url,
            'date': date_str,
            'document_type': 'news_release',
            'year': date_str[:4] if date_str else None,
        })
    return out


async def _asx_feed_releases(feed_url: str, months: int, proxy_url: str = '') -> List[Dict]:
    """Releases from ASX's announcements feed (asx_announcements.py), inside
    the crawl's window, through the same quality gate as every strategy."""
    if not is_safe_url(feed_url):
        return []
    cutoff_date = datetime.now() - timedelta(days=months * 30)
    proxy, proxy_auth = aiohttp_proxy(proxy_url)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept": "application/json"}
    _seen_slugs.set({})
    _non_release_urls.set(set())
    news_by_url: Dict[str, Dict] = {}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
        async with session.get(feed_url, headers=headers, proxy=proxy, proxy_auth=proxy_auth) as response:
            if response.status != 200 or 'json' not in response.headers.get('Content-Type', ''):
                logger.info(f"[ASX-FEED] {feed_url}: HTTP {response.status}, not read")
                return []
            payload = await _read_json_capped(response)
    rows = asx_announcements.items(payload)
    forms = 0
    for row in rows:
        if row['is_form']:
            forms += 1
            continue
        _add_news_item(news_by_url, {'title': row['title'], 'url': row['href'], 'date': row['date'],
                                     'document_type': 'news_release', 'year': row['date'][:4]},
                       cutoff_date, "ASX-FEED")
    logger.info(f"[ASX-FEED] {len(rows)} announcements in the feed, {forms} of them ASX forms, "
                f"{len(news_by_url)} kept: {feed_url}")
    return sorted(news_by_url.values(), key=lambda n: n.get('date') or '', reverse=True)


# The QuoteMedia feeds this crawl has read (webmaster id, symbol): once a crawl.
_qmod_read: contextvars.ContextVar = contextvars.ContextVar('_qmod_read', default=None)


async def _quotemedia_items(http_session, page_html, page_url: str, cutoff_date: datetime) -> List[Dict]:
    """News items from the QuoteMedia feed a page's widget draws its list from
    (quotemedia_news.py): a token, then the headlines newest first, an older
    page asked for only while the one before ended inside the window. Nothing
    for a page without such a widget. Each item's address is its story page
    on the company's own site."""
    spec = quotemedia_news.page_spec(page_html, page_url)
    if not spec:
        return []
    asked = _qmod_read.get()
    if asked is not None:
        if (spec['wmid'], spec['symbol']) in asked:
            return []
        asked.add((spec['wmid'], spec['symbol']))
    parsed = urlparse(page_url)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                             "Chrome/131.0.0.0 Safari/537.36",
               "Origin": f"{parsed.scheme}://{parsed.netloc}", "Referer": page_url, "Accept": "application/json"}
    address = quotemedia_news.auth_url(spec)
    if not is_safe_url(address):
        return []
    async with http_session.post(address, data=b'', headers=headers) as response:
        if response.status != 200:
            logger.info(f"[QMOD-NEWS] token: HTTP {response.status}, not read ({page_url})")
            return []
        token = quotemedia_news.token(await _read_json_capped(response))
    if not token:
        logger.info(f"[QMOD-NEWS] no token given, not read ({page_url})")
        return []
    oldest_wanted = cutoff_date.strftime('%Y-%m-%d')
    feed, seen = [], set()
    for number in range(1, quotemedia_news.MAX_PAGES + 1):
        address = quotemedia_news.headlines_url(spec, token, number)
        if not is_safe_url(address):
            break
        async with http_session.get(address, headers=headers) as response:
            if response.status != 200 or 'json' not in response.headers.get('Content-Type', ''):
                logger.info(f"[QMOD-NEWS] headlines page {number}: HTTP {response.status}, not read")
                break
            payload = await _read_json_capped(response)
        rows = quotemedia_news.items(payload, spec)
        for row in rows:
            if row['href'] not in seen:
                seen.add(row['href'])
                feed.append(row)
        if not rows or number >= quotemedia_news.total_pages(payload) or rows[-1]['date'] < oldest_wanted:
            break
    # Other issuers' articles the feed carries under the company's symbol
    # (quotemedia_news.split_other_issuers, 2026-11-30): left out, and their
    # story addresses named as not releases, so no strategy stores them from
    # the rendered page either.
    feed, left_out = quotemedia_news.split_other_issuers(feed)
    if left_out:
        named = _non_release_urls.get()
        if named is None:
            named = set()
            _non_release_urls.set(named)
        for row in left_out:
            named.add(row['href'].split('#', 1)[0].rstrip('/'))
        logger.info(f"[QMOD-NEWS] {len(left_out)} items tagged with other issuers' listings left out: "
                    + "; ".join(f"{r['title'][:50]} ({','.join(r['others'][:3])})" for r in left_out[:5]))
    return [{
        'title': clean_news_title(row['title'], row['href']),
        'url': row['href'],
        'date': row['date'],
        'document_type': 'news_release',
        'year': row['date'][:4],
    } for row in feed]


# The Q4 sites whose press-release feed this crawl has read: once a crawl.
_q4_read: contextvars.ContextVar = contextvars.ContextVar('_q4_read', default=None)


async def _q4_items(http_session, page_html, page_url: str, cutoff_date: datetime) -> List[Dict]:
    """Releases from the press-release feed a Q4 site draws its list from
    (q4_press_releases.py): pages of 50, newest first, an older page asked
    for only while the one before was full and ended inside the window.
    Nothing for a page Q4 did not build. Each release's own page is its
    address; its PDF, which the rendered list links, is named as not a
    release, so no strategy stores it beside the page."""
    if not q4_press_releases.is_q4_page(page_html):
        return []
    base = q4_press_releases.origin(page_url)
    asked = _q4_read.get()
    if asked is not None:
        if base in asked:
            return []
        asked.add(base)
    named = _non_release_urls.get()
    if named is None:
        named = set()
        _non_release_urls.set(named)
    headers = {"User-Agent": _BROWSER_UA, "Referer": page_url, "Accept": "application/json"}
    oldest_wanted = cutoff_date.strftime('%Y-%m-%d')
    items, seen = [], set()
    for number in range(q4_press_releases.MAX_PAGES):
        address = q4_press_releases.feed_url(page_url, number)
        if not address or not is_safe_url(address):
            break
        async with http_session.get(address, headers=headers) as response:
            if response.status != 200 or 'json' not in response.headers.get('Content-Type', ''):
                logger.info(f"[Q4-FEED] page {number}: HTTP {response.status}, not read ({address[:90]})")
                break
            payload = await _read_json_capped(response)
        rows = q4_press_releases.items(payload, page_url)
        for row in rows:
            if row['pdf']:
                named.add(row['pdf'].split('#', 1)[0].rstrip('/'))
            if row['href'] in seen:
                continue
            seen.add(row['href'])
            items.append({
                'title': clean_news_title(row['title'], row['href']),
                'url': row['href'],
                'date': row['date'],
                'document_type': 'news_release',
                'year': row['date'][:4],
            })
        if (q4_press_releases.page_count(payload) < q4_press_releases.PAGE_SIZE
                or (rows and rows[-1]['date'] < oldest_wanted)):
            break
    return items


# The IRM lists and the web API lists this crawl has read: once a crawl each.
_irm_read: contextvars.ContextVar = contextvars.ContextVar('_irm_read', default=None)
# IRM pages asked for in this crawl, whatever list and page named them:
# Southern Cross Gold's home page names two more lists (one of them its
# announcements again, three a page).
_irm_requests: contextvars.ContextVar = contextvars.ContextVar('_irm_requests', default=None)
_webapi_read: contextvars.ContextVar = contextvars.ContextVar('_webapi_read', default=None)
# The irtools RNS lists this crawl has read (irtools_rns.py): once a crawl each.
_irtools_read: contextvars.ContextVar = contextvars.ContextVar('_irtools_read', default=None)
_BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
               "Chrome/131.0.0.0 Safari/537.36")


async def _irtools_items(http_session, page_html, page_url: str) -> List[Dict]:
    """Announcements from the irtools RNS list a page embeds (irtools_rns.py),
    one plain request for the whole list. The regulator's forms are not
    returned; their addresses are named as not releases."""
    lists = irtools_rns.list_urls(page_html)
    asked = _irtools_read.get()
    if asked is not None:
        lists = [u for u in lists if u not in asked]
        asked.update(lists)
    if not lists:
        return []
    named = _non_release_urls.get()
    if named is None:
        named = set()
        _non_release_urls.set(named)
    items, forms = [], 0
    for address in lists:
        if not is_safe_url(address):
            continue
        headers = {"User-Agent": _BROWSER_UA, "Referer": address.replace('/tools/rns/', '/tools/news/'),
                   "Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}
        async with http_session.get(address, headers=headers) as response:
            if response.status != 200:
                logger.info(f"[IRTOOLS-RNS] {address}: HTTP {response.status}, not read")
                continue
            payload = await _read_json_capped(response)
        for row in irtools_rns.items(payload):
            if row['is_form']:
                forms += 1
                named.add(row['href'].split('#', 1)[0].rstrip('/'))
                continue
            items.append({'title': clean_news_title(row['title'], row['href']), 'url': row['href'],
                          'date': row['date'], 'document_type': 'news_release', 'year': row['date'][:4]})
    logger.info(f"[IRTOOLS-RNS] {len(items)} announcements, {forms} regulatory forms left out ({page_url})")
    return items


async def _irm_items(http_session, page_html, page_url: str, cutoff_date: datetime) -> List[Dict]:
    """Announcements from the IRM list a page names (irm_newsroom.py), read
    plainly on IRM's host: each year from the current one back to the
    window's first, a page at a time while the page before ended inside the
    window. ASX's forms are not returned; their addresses are named as not
    releases, so no strategy stores them from the rendered page either."""
    bases = irm_newsroom.list_urls(page_html)
    if not bases:
        return []
    asked = _irm_read.get()
    if asked is not None:
        bases = [b for b in bases if b not in asked]
        asked.update(bases)
    named = _non_release_urls.get()
    if named is None:
        named = set()
        _non_release_urls.set(named)
    oldest_wanted = cutoff_date.strftime('%Y-%m-%d')
    headers = {"User-Agent": _BROWSER_UA, "Referer": page_url, "Accept": "text/html,*/*"}
    budget = _irm_requests.get()
    if budget is None:
        budget = [0]
        _irm_requests.set(budget)
    items, seen, requests, forms = [], set(), 0, 0
    for base in bases:
        refused = False
        for year in range(datetime.now().year, cutoff_date.year - 1, -1):
            ended_before = False
            for number in range(1, irm_newsroom.MAX_PAGES_A_YEAR + 1):
                address = irm_newsroom.page_url(base, year, number)
                if budget[0] >= irm_newsroom.MAX_REQUESTS or not is_safe_url(address):
                    break
                budget[0] += 1
                requests += 1
                async with http_session.get(address, headers=headers) as response:
                    if response.status != 200:
                        logger.info(f"[IRM-LIST] {address}: HTTP {response.status}, not read")
                        refused = True
                        break
                    html = await _read_text_capped(response)
                rows = irm_newsroom.items(html)
                for row in rows:
                    if row['href'] in seen:
                        continue
                    seen.add(row['href'])
                    if row['is_form']:
                        forms += 1
                        named.add(row['href'].split('#', 1)[0].rstrip('/'))
                        continue
                    items.append({
                        'title': clean_news_title(row['title'], row['href']),
                        'url': row['href'],
                        'date': row['date'],
                        'document_type': 'news_release',
                        'year': row['date'][:4],
                    })
                if rows and rows[-1]['date'] < oldest_wanted:
                    ended_before = True
                if not rows or ended_before or not irm_newsroom.has_page(html, number + 1):
                    break
            if ended_before or refused:
                break
    if requests:
        logger.info(f"[IRM-LIST] {requests} pages read, {len(items)} announcements, {forms} ASX forms left out "
                    f"({page_url})")
    return items


async def _webapi_news_items(http_session, page_html, page_url: str, history: bool = True) -> List[Dict]:
    """Releases from the web API a page's `<news-list>` component reads
    (webapi_news.py): one plain request on the page's own host, every
    release the site has. Outside a history crawl a page marked only by its
    body's template is not asked: seventeen sites with that template answered
    404 to the daily crawl, and Altiplano's own list gives the daily crawl
    its newest ten."""
    address = webapi_news.list_url(page_html, page_url, template_counts=history)
    if not address or not is_safe_url(address):
        return []
    asked = _webapi_read.get()
    if asked is not None:
        if address in asked:
            return []
        asked.add(address)
    headers = {"User-Agent": _BROWSER_UA, "Referer": page_url, "Accept": "application/json",
               "X-Requested-With": "XMLHttpRequest"}
    async with http_session.get(address, headers=headers) as response:
        if response.status != 200 or 'json' not in response.headers.get('Content-Type', ''):
            logger.info(f"[WEBAPI-NEWS] {address}: HTTP {response.status}, not read")
            return []
        payload = await _read_json_capped(response)
    items, seen = [], set()
    for row in webapi_news.items(payload):
        full = _safe_urljoin(page_url, row['href'])
        if not full or full in seen:
            continue
        seen.add(full)
        items.append({
            'title': clean_news_title(row['title'], full),
            'url': full,
            'date': row['date'],
            'document_type': 'news_release',
            'year': row['date'][:4],
        })
    return items


def _dated_seen_count(fresh: bool = True) -> int:
    box = _dated_seen.get()
    return (box[0] if fresh else box[1]) if box else 0


def _note_dated_seen(date_value: datetime) -> None:
    box = _dated_seen.get()
    if box is None:
        return
    box[1] += 1
    if date_value >= datetime.now() - timedelta(days=CACHED_FRESH_DAYS):
        box[0] += 1


# Dated items handed to _add_news_item at any date, before the window's
# cut: a quiet company's page still lists releases, only older ones. The
# sweep reads it to tell such a page from one whose list had not arrived
# when the browser returned (LATE-LIST).
_dated_read: contextvars.ContextVar = contextvars.ContextVar('_dated_read', default=None)


def _note_dated_read() -> None:
    box = _dated_read.get()
    if box is not None:
        box[0] += 1


def _dated_read_count() -> int:
    box = _dated_read.get()
    return box[0] if box else 0


# A table cell that holds only a date: "October 5, 2026", "2026-10-05".
TABLE_DATE_CELL_MAX = 25
TABLE_TITLE_MIN = 15
# Fewer qualifying rows than this and the table is not a news list (a
# financial table or an events box with a date or two).
TABLE_MIN_ROWS = 3


def _table_date_rows(soup, news_url: str) -> List[Dict]:
    """News items from table rows whose cells are a date and a headline,
    with the link on either cell. Solitario's WP Table Builder "News
    Library" (2026-11-14): <td><a href="/news/10052026.pdf">October 5,
    2026</a></td><td>Solitario CEO to Present ...</td>. The link strategies
    took the date as the headline there and stored nothing.

    A table counts only with TABLE_MIN_ROWS such rows; the date cell must be
    a bare date, the headline the row's longest other cell. Items still pass
    _add_news_item's gates (title, release URL, media, events, cutoff)."""
    items = []
    for table in soup.find_all('table'):
        found = []
        for row in table.find_all('tr'):
            cells = row.find_all(['td', 'th'], recursive=False)
            if len(cells) < 2:
                continue
            date_str = date_idx = None
            for i, cell in enumerate(cells):
                text = cell.get_text(' ', strip=True)
                if 6 <= len(text) <= TABLE_DATE_CELL_MAX:
                    parsed = parse_date_standalone(text)
                    if parsed:
                        date_str, date_idx = parsed, i
                        break
            if not date_str:
                continue
            others = [c for i, c in enumerate(cells) if i != date_idx]
            title_cell = max(others, key=lambda c: len(c.get_text(' ', strip=True)))
            title = re.sub(r'\s+', ' ', title_cell.get_text(' ', strip=True))
            link = title_cell.find('a', href=True) or cells[date_idx].find('a', href=True)
            if not link or len(title) < TABLE_TITLE_MIN:
                continue
            href = link['href'].strip()
            if not href.startswith('http'):
                href = urljoin(news_url, href)
            found.append({'title': clean_news_title(title, href), 'url': href, 'date': date_str,
                          'document_type': 'news_release', 'year': date_str[:4]})
        if len(found) >= TABLE_MIN_ROWS:
            items.extend(found)
    return items


# Pages in a row answering 429 before the pattern sweep gives up on a site.
RATE_LIMIT_STOP_AFTER = 2


def _is_rate_limit_answer(result) -> bool:
    """A failed crawl4ai result that is the host's HTTP 429."""
    if getattr(result, 'status_code', None) == 429:
        return True
    message = str(getattr(result, 'error_message', '') or '')
    return '429' in message or 'too many requests' in message.lower()


# Tags a Webflow collection puts on items that are not press releases.
WEBFLOW_SKIP_TAGS = frozenset({'video', 'videos', 'blog', 'blogs', 'interview', 'interviews',
                               'presentation', 'presentations', 'media', 'media coverage', 'event', 'events'})
WEBFLOW_MIN_ITEMS = 3


def _webflow_collection_items(soup, news_url: str) -> List[Dict]:
    """News items from a Webflow CMS collection list: each `.w-dyn-item`
    holding a link, a heading and a bare date. Churchill Resources
    (2026-11-17): <div role="listitem" class="... w-dyn-item"><a
    href="/media/slug"><div class="date-tag">November 13, 2026</div><h4>
    Title</h4>; Oreterra puts the date and the link side by side. The
    link strategies found nothing on either: the link's text is the whole
    card, date and "read more" included.

    The date is the item's first short leaf text that parses as one; an
    item tagged as a video, blog or interview is not a release. A page
    counts only with WEBFLOW_MIN_ITEMS such items. Items still pass
    _add_news_item's gates."""
    found = []
    for item in soup.select('.w-dyn-item'):
        link = next((a for a in item.find_all('a', href=True)
                     if a['href'].strip() and not a['href'].strip().startswith(('#', 'javascript:'))), None)
        heading = item.find(['h1', 'h2', 'h3', 'h4', 'h5', 'h6'])
        if not link or not heading:
            continue
        title = re.sub(r'\s+', ' ', heading.get_text(' ', strip=True))
        date_str, skip = None, False
        for el in item.find_all(['div', 'span', 'p', 'time']):
            if el.find(True):
                continue  # leaves only
            text = el.get_text(' ', strip=True)
            if not text or len(text) > ARTICLE_DATE_MAX:
                continue
            if text.lower() in WEBFLOW_SKIP_TAGS:
                skip = True
                break
            if date_str is None and len(text) >= 6:
                date_str = parse_date_standalone(text)
        if skip or not date_str or len(title) < TABLE_TITLE_MIN:
            continue
        href = link['href'].strip()
        if not href.startswith('http'):
            href = urljoin(news_url, href)
        found.append({'title': clean_news_title(title, href), 'url': href, 'date': date_str,
                      'document_type': 'news_release', 'year': date_str[:4]})
    return found if len(found) >= WEBFLOW_MIN_ITEMS else []


# The date of a row that sits under a year heading: "OCT 5", "Sept. 22".
YEARLESS_DATE_RE = re.compile(
    r'^(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})$', re.IGNORECASE)
YEAR_HEADING_RE = re.compile(r'^20\d{2}$')
LISTED_TITLE_MAX = 300
LISTED_MIN_ITEMS = 3
_LEAF_TAGS = ['div', 'span', 'p', 'time', 'h2', 'h3', 'h4', 'h5', 'h6']


def _own_href(a, news_url: str) -> str:
    """The absolute URL of a link, '' for an anchor, script or mail link."""
    href = (a.get('href') or '').strip()
    if not href or href.startswith(('#', 'javascript:', 'mailto:', 'tel:')):
        return ''
    return href if href.startswith('http') else urljoin(news_url, href)


def _year_heading_before(el) -> str:
    """The nearest year heading before el: a previous sibling of el, or of
    one of its three nearest ancestors, whose whole text is a year."""
    node = el
    for _ in range(4):
        if node is None:
            break
        for sibling in node.find_previous_siblings():
            text = sibling.get_text(' ', strip=True)
            if YEAR_HEADING_RE.match(text):
                return text
        node = node.parent
    return ''


def _year_group_row_items(soup, news_url: str) -> List[Dict]:
    """Rows that are one link around a date with no year, a type badge and
    the headline, grouped under a year heading. Power Metallic
    (2026-11-17): <div>2026</div><div><a href="/slug/"><div>OCT 5</div>
    <div><span>NEWS RELEASE</span></div><div><div>Title</div></div></a>...
    The link strategies saw one text, "OCT 5 NEWS RELEASE Title", with no
    year to date it by.

    The date is the row's first leaf text, the year the nearest heading
    before the row, the headline the next leaf of a headline's length (a
    summary may follow it; inline tags such as <sub> stay inside). A page
    counts only with LISTED_MIN_ITEMS such rows."""
    found = []
    for a in soup.find_all('a', href=True):
        href = _own_href(a, news_url)
        if not href:
            continue
        leaves = [re.sub(r'\s+', ' ', el.get_text(' ', strip=True))
                  for el in a.find_all(_LEAF_TAGS) if not el.find(_LEAF_TAGS)]
        leaves = [t for t in leaves if t]
        if len(leaves) < 2:
            continue
        match = YEARLESS_DATE_RE.match(leaves[0])
        if not match:
            continue
        year = _year_heading_before(a)
        month = MONTH_MAP.get(match.group(1)[:3].lower())
        if not year or not month:
            continue
        try:
            date_str = datetime(int(year), int(month), int(match.group(2))).strftime('%Y-%m-%d')
        except ValueError:
            continue
        # The headline comes before its summary; a badge is short capitals.
        title = next((t for t in leaves[1:] if TABLE_TITLE_MIN <= len(t) <= LISTED_TITLE_MAX
                      and not (t.isupper() and len(t) < 40)), '')
        if not title:
            continue
        found.append({'title': clean_news_title(title, href), 'url': href, 'date': date_str,
                      'document_type': 'news_release', 'year': date_str[:4]})
    return found if len(found) >= LISTED_MIN_ITEMS else []


def _date_link_title_items(soup, news_url: str) -> List[Dict]:
    """Paragraphs whose only link is the date and whose remaining words are
    the headline. Almadex (Squarespace, 2026-11-17): <p><a
    href="/s/DEX-10-21-26.pdf">October 21st, 2026</a><br>Almadex Expands
    Claim Block...</p>. The link's own text is a date, which no strategy
    takes for a title, and the file name carries no words.

    A page counts only with LISTED_MIN_ITEMS such paragraphs."""
    found = []
    for a in soup.find_all('a', href=True):
        text = re.sub(r'\s+', ' ', a.get_text(' ', strip=True))
        if not (6 <= len(text) <= ARTICLE_DATE_MAX) or not re.search(r'\d', text):
            continue
        parent = a.parent
        if parent is None or parent.name not in ('p', 'li', 'div', 'td'):
            continue
        if len(parent.find_all('a', href=True)) != 1:
            continue
        href = _own_href(a, news_url)
        date_str = parse_date_standalone(text) if href else None
        if not date_str:
            continue
        whole = re.sub(r'\s+', ' ', parent.get_text(' ', strip=True))
        title = whole.replace(text, '', 1).strip(' -\u2013\u2014:|')
        if not (TABLE_TITLE_MIN <= len(title) <= LISTED_TITLE_MAX):
            continue
        found.append({'title': clean_news_title(title, href), 'url': href, 'date': date_str,
                      'document_type': 'news_release', 'year': date_str[:4]})
    return found if len(found) >= LISTED_MIN_ITEMS else []


# A row's words past its date, when they are the release's opening lines and
# not a headline: shorter than this and there is nothing to check a heading
# against.
TEASER_MIN = 40
# Release pages one crawl may read for their heading (a history crawl of
# Metals Creek reads about a hundred).
HEADLINE_READS_PER_CRAWL = 150
HEADLINE_MIN, HEADLINE_MAX = 20, 300
HEADLINE_MIN_WORDS = 5
_TITLE_SEPARATOR_RE = re.compile(r'\s+[-–—|:]\s+')


def _date_link_teaser_rows(soup, news_url: str) -> List[Dict]:
    """Rows whose only link reads as a date and whose other words open the
    release itself: {'url', 'date', 'teaser'}, the headline still to find.

    Metals Creek (2026-11-25): <article class="news-post"><p><a
    href="/november-16-2026">November 16, 2026</a></p><p>Metals Creek Reports
    Encouraging Visuals in First Hole at the Ogden Gold Project Thunder Bay
    Ontario, November 16, 2026 - Metals Creek Resources Corp. (the ...</p>
    </article>. The headline runs into the dateline with nothing between
    them, so where it ends is on the release's own page only (see
    headline_on_page). A row whose date link shares its block with the words
    is DATE-LINK-TITLE's. A page counts only with LISTED_MIN_ITEMS such rows."""
    found = []
    for a in soup.find_all('a', href=True):
        text = re.sub(r'\s+', ' ', a.get_text(' ', strip=True))
        if not (6 <= len(text) <= ARTICLE_DATE_MAX) or not re.search(r'\d', text):
            continue
        block = a.parent
        if block is None or re.sub(r'\s+', ' ', block.get_text(' ', strip=True)) != text:
            continue
        row = block.parent
        if row is None or row.name not in ('article', 'li', 'div', 'section', 'tr'):
            continue
        if len(row.find_all('a', href=True)) != 1:
            continue
        href = _own_href(a, news_url)
        date_str = parse_date_standalone(text) if href else None
        if not date_str:
            continue
        whole = re.sub(r'\s+', ' ', row.get_text(' ', strip=True))
        teaser = whole.replace(text, '', 1).strip(' -–—:|')
        if len(teaser) < TEASER_MIN:
            continue
        found.append({'url': href, 'date': date_str, 'teaser': teaser})
    return found if len(found) >= LISTED_MIN_ITEMS else []


def _folded(text: str) -> str:
    return re.sub(r'[^a-z0-9]+', ' ', (text or '').lower()).strip()


def headline_on_page(page_html, teaser: str, day: str = '') -> str:
    """The headline of a release page, known by the teaser its listing shows:
    the longest of the page's headings, or of the parts of its <title> past
    the site's name, that the teaser opens with ('' when none does).

    A heading is taken only on that evidence, and Metals Creek's pages show
    why. The <h1> is the name the page was given: the section's ("News
    Updates"), a shorter wording ("... Hydrogen Property" where the release
    says "... Hydrogen Property to Brutus Mining Inc."), or the teaser's
    first hundred characters, dateline and all; the release's own headline
    is an <h6> or an <h3> further down, on two lines that are a heading each
    ("... Files with the TSXV," / "Closes First Tranche of Private
    Placement"), or a bold paragraph. So every heading and every paragraph
    that is all bold is a candidate, and neighbouring headings joined; one
    that carries the row's
    date (`day`, the dateline) is not, nor one that stops at a comma, nor
    one under five words: the teaser of "Metals Creek Resources Corp. Closes
    ..." opens with the company's name too."""
    if not page_html or not teaser:
        return ''
    soup = BeautifulSoup(page_html, 'html.parser')
    for br in soup.find_all('br'):
        br.replace_with(' ')
    # "1<sup>st</sup> Anniversary" is "1st", which a listing may write "1 st".
    for raised in soup.find_all(['sup', 'sub']):
        raised.unwrap()
    soup.smooth()
    candidates = []
    # A paragraph that is bold from end to end, in however many runs: one
    # run of it may be half the headline ("Metals Creek Samples 2.3%
    # Antimony" / "at Careless Cove in Newfoundland").
    for block in soup.find_all(['p', 'div']):
        children = [c for c in block.children if not (isinstance(c, str) and not c.strip())]
        if children and all(getattr(c, 'name', None) in ('strong', 'b') for c in children):
            candidates.append(block.get_text(' ', strip=True))
    for tag in soup.find_all(_HEADING_TAGS):
        lines = [tag.get_text(' ', strip=True)]
        candidates.append(lines[0])
        sibling = tag.find_next_sibling()
        while sibling is not None and sibling.name == tag.name and len(lines) < 3:
            words = sibling.get_text(' ', strip=True)
            if words:
                lines.append(words)
                candidates.append(' '.join(lines))
            sibling = sibling.find_next_sibling()
    title = soup.find('title')
    if title is not None:
        words = title.get_text(' ', strip=True)
        candidates.append(words)
        # "Metals Creek Resources - Metals Creek Reports Encouraging ..."
        candidates += [words[m.end():] for m in _TITLE_SEPARATOR_RE.finditer(words)]
    dateline = None
    if len(day) == 10:
        month = next((name for name, number in MONTH_MAP.items() if number == day[5:7] and len(name) == 3), '')
        if month:
            # "November 18", "Nov. 18" or "18 November".
            number = int(day[8:10])
            dateline = re.compile(rf'\b{month}[a-z]*\.?\s+0?{number}(?!\d)|(?<!\d)0?{number}\s+{month}[a-z]*',
                                  re.IGNORECASE)
    # Letters and digits alone are compared, so "1st" meets "1 st"; the
    # headline still has to end where a word of the teaser ends.
    words = _folded(re.sub(r'(\.\.\.|…)\s*$', '', teaser)).split()
    opening = ''.join(words)
    word_ends, length = set(), 0
    for word in words:
        length += len(word)
        word_ends.add(length)
    best, best_size = '', 0
    for candidate in candidates:
        candidate = re.sub(r'\s+', ' ', candidate).strip()
        folded = _folded(candidate)
        if not (HEADLINE_MIN <= len(candidate) <= HEADLINE_MAX) or len(folded.split()) < HEADLINE_MIN_WORDS:
            continue
        if candidate.endswith((',', ';', ':')) or (dateline is not None and dateline.search(candidate)):
            continue
        key = folded.replace(' ', '')
        # The teaser goes on past the headline, or was cut inside a long one.
        if ((opening.startswith(key) and len(key) in word_ends)
                or (len(opening) >= TEASER_MIN and key.startswith(opening))):
            if len(key) > best_size:
                best, best_size = candidate, len(key)
    return best


# An address spells a headline when this share of its slug's words are in
# the headline, in order; a slug under five words spells nothing.
SPELLED_SHARE = 0.8
SPELLED_SLUG_MIN_WORDS = 5
_PAGE_SUFFIX_RE = re.compile(r'\.(?:html?|php|aspx?|pdf)$')


def _slug_words(url: str) -> List[str]:
    return [w for w in re.split(r'[^a-z0-9]+', _PAGE_SUFFIX_RE.sub('', extract_url_slug(url or ''))) if w]


def _spells_a_headline(slug_words: List[str]) -> bool:
    """Five words or more that are words: "IVS_PR_2026-10-28_Final" and
    "november-16-2026" spell nothing."""
    return sum(1 for w in slug_words if w.isalpha() and len(w) >= 3) >= SPELLED_SLUG_MIN_WORDS


def _spelled_share(slug_words: List[str], text: str) -> float:
    """The share of an address's slug words that a headline has, in order.
    "cueqrec1" meets "CuEqRec¹", and a "percent" the headline writes "%" is
    simply not found."""
    words = _folded(text).split()
    at = found = 0
    for slug_word in slug_words:
        for i in range(at, len(words)):
            word = words[i]
            if word == slug_word or (min(len(word), len(slug_word)) >= 4
                                     and (word.startswith(slug_word) or slug_word.startswith(word))):
                found += 1
                at = i + 1
                break
    return found / len(slug_words) if slug_words else 0.0


def is_short_form_of_its_address(title: str, url: str) -> bool:
    """A listing's words for a release whose address spells another, longer
    headline: Power Metallic's card reads "Lion extends 25% deeper: 5.70 m @
    14.00% CuEq Rec in hole 26-125" over
    /power_metallic_extends_lion_25_percent_deeper_as_power_metallic_intercepts_5_70_meters_of_14_00/."""
    slug_words = _slug_words(url)
    return _spells_a_headline(slug_words) and _spelled_share(slug_words, title) < SPELLED_SHARE


def headline_spelled_by_address(page_html, url: str) -> str:
    """The heading of a release page that the page's own address spells, ''
    when none does. The address is the evidence that the heading is this
    release's headline and not the section's name or the site's motto: a
    slug is made from the headline the release was posted under."""
    slug_words = _slug_words(url)
    if not page_html or not _spells_a_headline(slug_words):
        return ''
    soup = BeautifulSoup(page_html, 'html.parser')
    for raised in soup.find_all(['sup', 'sub']):
        raised.unwrap()
    soup.smooth()
    candidates = [h.get_text(' ', strip=True) for h in soup.find_all(['h1', 'h2'])]
    candidates += [m.get('content') or '' for m in soup.find_all('meta', attrs={'property': 'og:title'})]
    best, best_rank = '', (0.0, 0)
    for candidate in candidates:
        candidate = re.sub(r'\s+', ' ', candidate).strip()
        if not (HEADLINE_MIN <= len(candidate) <= HEADLINE_MAX):
            continue
        rank = (_spelled_share(slug_words, candidate), len(candidate))
        if rank[0] >= SPELLED_SHARE and rank > best_rank:
            best, best_rank = candidate, rank
    return best


def _avada_post_card_items(soup, news_url: str) -> List[Dict]:
    """News items from Avada's post-card grid: each
    `.fusion-post-cards-grid-column` holding a bare date and a headline
    link. Silver X (2026-11-17): <li class="... fusion-post-cards-grid-column
    2026"><div class="fusion-text"><p>October 30, 2026</p></div><div
    class="fusion-title"><div><a href="/slug/">Title</a></div></div></li>.
    The article URL carries no news word and the date is not in the link.

    The date is the card's first short leaf text that parses as one, the
    headline its first link with a headline's length of text. A page counts
    only with LISTED_MIN_ITEMS such cards."""
    found = []
    for card in soup.select('.fusion-post-cards-grid-column'):
        link, title = None, ''
        for a in card.find_all('a', href=True):
            words = re.sub(r'\s+', ' ', a.get_text(' ', strip=True))
            if _own_href(a, news_url) and len(words) >= TABLE_TITLE_MIN:
                link, title = a, words
                break
        if link is None:
            continue
        date_str = None
        for el in card.find_all(['div', 'span', 'p', 'time']):
            if el.find(True):
                continue  # leaves only
            words = el.get_text(' ', strip=True)
            if 6 <= len(words) <= ARTICLE_DATE_MAX:
                date_str = parse_date_standalone(words)
                if date_str:
                    break
        if not date_str:
            continue
        href = _own_href(link, news_url)
        found.append({'title': clean_news_title(title, href), 'url': href, 'date': date_str,
                      'document_type': 'news_release', 'year': date_str[:4]})
    return found if len(found) >= LISTED_MIN_ITEMS else []


# A button whose words say it opens the release ("View Release", "Read
# More", "Full Article"), as against "Download PDF", "Subscribe", "Share".
RELEASE_BUTTON_RE = re.compile(
    r'^\s*(view|read|see|open|full)\b.{0,20}\b(release|more|article|news|story)\b|^\s*(read more|more|view)\s*$',
    re.IGNORECASE)
ARTICLE_DATE_MAX = 25
# Fewer such articles than this and the page is not a news list.
ARTICLE_MIN_ITEMS = 3


def _article_button_items(soup, news_url: str) -> List[Dict]:
    """News items from a list of <article> cards made of a bare date, an
    unlinked heading and one button to the release. Fortune Bay's news page
    (2026-11-15), which no other strategy read:

        <article><span>June 4, 2026</span><h1>Title</h1><p>...</p>
          <a href="/news/post/slug" class="btn">View Release</a></article>

    Kept narrow, since it sees every <article> on every site: the article
    holds no other article (a page wrapper does), exactly one heading, with
    no link in or around it (linked headings belong to other strategies),
    exactly one button whose words open the release, and a short span or
    <time> that is only a date. A page counts with ARTICLE_MIN_ITEMS of
    them. Items still pass _add_news_item's gates."""
    items = []
    for art in soup.find_all('article'):
        if art.find('article'):
            continue
        headings = art.find_all(['h1', 'h2', 'h3'])
        if len(headings) != 1:
            continue
        heading = headings[0]
        if heading.find('a') or heading.find_parent('a'):
            continue
        title = re.sub(r'\s+', ' ', heading.get_text(' ', strip=True))
        if len(title) < 10:
            continue
        buttons = [
            a for a in art.find_all('a', href=True)
            if {'btn', 'button'} & set(a.get('class') or [])
            and RELEASE_BUTTON_RE.search(a.get_text(' ', strip=True))
        ]
        if len(buttons) != 1:
            continue
        date_str = None
        for el in art.find_all(['time', 'span']):
            date_str = _only_a_date(el)
            if date_str:
                break
        if not date_str:
            continue
        href = urljoin(news_url, buttons[0]['href'].strip())
        if not is_valid_news_url(href):
            continue
        items.append({'title': clean_news_title(title, href), 'url': href, 'date': date_str,
                      'document_type': 'news_release', 'year': date_str[:4]})
    return items if len(items) >= ARTICLE_MIN_ITEMS else []


_DAY_PERMALINK_RE = re.compile(
    r'^/(?:[a-z]{2}/)?(20\d{2})/(0[1-9]|1[0-2])/(0[1-9]|[12]\d|3[01])/([^/.]{8,})/?$', re.IGNORECASE)


def _day_permalink_items(soup, news_url: str) -> List[Dict]:
    """News items from headings that link to a WordPress day permalink on the
    company's own site: /2026/10/06/<slug>/ is the post and its day.

    Carolina Rush's list (2026-11-25) shows each release as a heading linked
    that way beside a date split into a day and a month, with no year
    anywhere on the page:

        <div class="date-time"><span class="date">06</span> <span class="month">Oct</span></div>
        <h4><a href="https://thecarolinarush.com/2026/10/06/carolina-rush-expands-...">...</a></h4>

    The address has no "news" in it, so the link pass never considered it,
    and the crawl read nothing from the page. A heading with one link, a
    headline of 15 characters or more, three such headings on the page; an
    item another strategy already dated keeps that date."""
    try:
        own = urlparse(news_url).netloc.lower().removeprefix('www.')
    except ValueError:
        return []
    items, seen = [], set()
    for heading in soup.find_all(['h1', 'h2', 'h3', 'h4', 'h5']):
        links = heading.find_all('a', href=True)
        if len(links) != 1:
            continue
        full = _safe_urljoin(news_url, links[0]['href'].strip())
        if not full:
            continue
        try:
            parsed = urlparse(full.split('#', 1)[0])
        except ValueError:
            continue
        if parsed.netloc.lower().removeprefix('www.') != own:
            continue
        m = _DAY_PERMALINK_RE.match(parsed.path)
        if not m:
            continue
        day = reject_if_future(f'{m.group(1)}-{m.group(2)}-{m.group(3)}')
        title = re.sub(r'\s+', ' ', heading.get_text(' ', strip=True))
        url = f'{parsed.scheme}://{parsed.netloc}{parsed.path}'
        if not day or len(title) < 15 or url in seen:
            continue
        seen.add(url)
        items.append({'title': clean_news_title(title, url), 'url': url, 'date': day,
                      'document_type': 'news_release', 'year': day[:4]})
    return items if len(items) >= ARTICLE_MIN_ITEMS else []


ELEMENTOR_ROW_CLIMB = 8
ELEMENTOR_ROW_MAX_CHARS = 700


def _elementor_widget_date(loop_item) -> Optional[str]:
    """The date an Elementor loop item's text widget holds by itself, or None:
    a text-editor widget whose whole text (at most 30 characters) is one date.
    Two such widgets with different dates say nothing (2026-11-29, Blue
    Lagoon's rows: a date widget, a headline widget, a PDF button)."""
    found = set()
    for widget in loop_item.select('.elementor-widget-text-editor'):
        text = ' '.join(widget.get_text(' ').split())
        if not text or len(text) > 30:
            continue
        day = parse_date_standalone(text)
        if day:
            found.add(day)
    return found.pop() if len(found) == 1 else None


def _elementor_button_row_items(soup, news_url: str) -> List[Dict]:
    """News items from rows an Elementor page builds by hand: a text widget
    with the headline, a text widget that is only the date, and a button
    widget to the release. Omega Pacific's news page (2026-11-25; 38 rows,
    none on file, each button to the release at its newswire):

        <section class="elementor-inner-section">
          <div class="elementor-widget-container"><p>Omega Pacific Closes First Tranche ...</p></div>
          <div class="elementor-widget-container"><p>November 12, 2026</p></div>
          <a class="elementor-button" href="https://www.newsfilecorp.com/release/323829/...">Read More</a>

    The link's own words are "Read More", so the link pass had no headline.
    The row is the smallest block around the button that holds a date widget
    and no other release button; the headline is its other text widget.
    Narrow like the article reader: a release button by its words, exactly
    one date and one headline in the row, three such rows on the page."""
    def is_release_button(a) -> bool:
        return ('elementor-button' in (a.get('class') or [])
                and bool(RELEASE_BUTTON_RE.search(a.get_text(' ', strip=True))))

    items, seen = [], set()
    for button in soup.find_all('a', href=True):
        if not is_release_button(button):
            continue
        row, node = None, button
        for _ in range(ELEMENTOR_ROW_CLIMB):
            node = node.parent
            if node is None or node.name in ('body', 'html', 'main'):
                break
            if len([a for a in node.find_all('a', href=True) if is_release_button(a)]) != 1:
                break   # past the row: the block holds another release's button
            if len(node.get_text(' ', strip=True)) > ELEMENTOR_ROW_MAX_CHARS:
                break
            widgets = [w for w in node.find_all(class_='elementor-widget-container') if button not in w.descendants]
            dates = [d for d in (_only_a_date(w) for w in widgets) if d]
            if dates:
                row = (widgets, dates)
                break
        if row is None:
            continue
        widgets, dates = row
        headlines = [re.sub(r'\s+', ' ', w.get_text(' ', strip=True)) for w in widgets if not _only_a_date(w)]
        # A widget set inside another widget's container is the same text twice.
        headlines = list(dict.fromkeys(h for h in headlines if len(h) >= 15))
        if len(dates) != 1 or len(headlines) != 1:
            continue
        href = urljoin(news_url, button['href'].strip())
        if href in seen or not is_valid_news_url(href):
            continue
        seen.add(href)
        items.append({'title': clean_news_title(headlines[0], href), 'url': href, 'date': dates[0],
                      'document_type': 'news_release', 'year': dates[0][:4]})
    return items if len(items) >= ARTICLE_MIN_ITEMS else []


CARD_CLIMB = 6
CARD_MAX_CHARS = 900
CARD_HEADINGS = ['h1', 'h2', 'h3', 'h4']
# "October 26, 2026 at 7:00 AM EDT": the time of day after a card's date,
# which parse_date_standalone does not read.
_CARD_TIME_OF_DAY = re.compile(
    r'\s*(?:,|\bat\b|@|-|–)?\s*\d{1,2}:\d{2}(?:\s*[ap]\.?\s?m\.?)?(?:\s+[A-Z]{2,4})?\s*$', re.IGNORECASE)


def _card_date(el) -> Optional[str]:
    """The date of an element whose whole text is one, a time of day after
    it allowed; a <time datetime> by its attribute first."""
    if el.name == 'time':
        stamped = _time_element_date(el)
        if stamped:
            return stamped
    text = _CARD_TIME_OF_DAY.sub('', ' '.join(el.get_text(' ', strip=True).split()))
    if 6 <= len(text) <= ARTICLE_DATE_MAX:
        return parse_date_standalone(text)
    return None


_NUMERIC_DATE_RE = re.compile(r'^\s*(\d{1,2})[./-](\d{1,2})[./-](\d{4})\s*$')


def _wix_date_link_rows(soup, base_url: str) -> List[Dict]:
    """News items from Wix rich-text blocks that hold a link whose whole text is
    a date and, after it, the headline linked to the company's own copy.
    Goldera's /news (2026-12-02):

        <div class="wixui-rich-text" data-testid="richTextElement">
          <p><a href="https://www.globenewswire.com/news-release/...">26.10.2026</a></p>
          <p><a href="https://www.golderaexploration.com/_files/ugd/...pdf">Goldera Identifies ...</a></p></div>

    WIX-RICHTEXT wants the date and the headline linked to the same address, so
    nothing was read and the company had no release on file after August. The
    item is the headline's link on the company's own host (the wire's address
    is the date's). Numeric dates take their order from the page: day first
    when a row's first number is over 12 or none of its second numbers is,
    month first when a second number is over 12. Three rows a page."""
    host = urlparse(base_url).netloc.lower().removeprefix('www.')
    rows = []
    for block in soup.find_all(attrs={'data-testid': 'richTextElement'}):
        links = block.find_all('a', href=True)
        if len(links) < 2:
            continue
        date_text, title_link = None, None
        for a in links:
            text = ' '.join(a.get_text(' ', strip=True).split())
            if date_text is None and (_NUMERIC_DATE_RE.match(text) or (len(text) <= ARTICLE_DATE_MAX
                                                                      and parse_date_standalone(text))):
                date_text = text
            elif date_text is not None and len(text) >= 15:
                href = _safe_urljoin(base_url, a['href'].strip())
                if href and urlparse(href).netloc.lower().removeprefix('www.') == host:
                    title_link = (text, href)
                    break
        if date_text and title_link:
            rows.append((date_text, title_link))
    if len(rows) < ARTICLE_MIN_ITEMS:
        return []
    numeric = [tuple(int(x) for x in m.groups()[:2]) for m in (_NUMERIC_DATE_RE.match(d) for d, _ in rows) if m]
    day_first = any(a > 12 for a, _b in numeric) or not any(b > 12 for _a, b in numeric)
    items, seen = [], set()
    for date_text, (title, href) in rows:
        m = _NUMERIC_DATE_RE.match(date_text)
        if m:
            first, second, year = (int(x) for x in m.groups())
            day, month = (first, second) if day_first else (second, first)
            try:
                date_str = datetime(year, month, day).strftime('%Y-%m-%d')
            except ValueError:
                continue
        else:
            date_str = parse_date_standalone(date_text)
        if not date_str or href in seen or not is_valid_news_url(href):
            continue
        seen.add(href)
        items.append({'title': clean_news_title(title, href), 'url': href, 'date': date_str,
                      'document_type': 'news_release', 'year': date_str[:4]})
    return items if len(items) >= ARTICLE_MIN_ITEMS else []


CARD_DATE_CLIMB = 2


def _card_dates(card) -> set:
    """The dates that stand alone in a card, outside its heading and its links."""
    dates = set()
    for el in card.find_all(['time', 'p', 'span', 'div']):
        if el.find(CARD_HEADINGS + ['a']) or el.find_parent('a'):
            continue
        found = _card_date(el)
        if found:
            dates.add(found)
    return dates


def _button_card_items(soup, news_url: str) -> List[Dict]:
    """News items from cards of a date, an unlinked heading and one button to
    the release, set in plain <div>s with no class that names them. Rocky
    Shore's and Adyton's news pages (2026-11-25, both built with Lovable):

        <div class="rounded-lg ..."><time>October 26, 2026 at 7:00 AM EDT</time>
          <h3>Rocky Shore Discovers New Bulk-Scale MTH Gold Zone ...</h3>
          <a href="/news/2026-10-26/rocky-shore-discovers-...">Read Full Release</a></div>

    The article reader wants an <article> and a button class, the Elementor
    reader Elementor's widgets, and the link pass has only "Read Full
    Release" for a headline: nothing was read from either page. The card is
    the smallest block around the button that holds a heading and no other
    release button; it must hold exactly one heading (no link in or around
    it, 15 characters or more) and one date, which may carry a time of day.
    The date may sit beside the block that holds the heading (Homeland
    Nickel, 2026-12-02: <span class="post_date"> next to <div class="post_content">
    holding the <h2> and a "Read article" button to the PDF): the card then
    grows by up to CARD_DATE_CLIMB levels while it still holds this one
    button and this one heading. Until then the link pass read each row with
    "Read article" for its headline and stored nothing.
    Three cards a page; items still pass _add_news_item's gates."""
    buttons = [a for a in soup.find_all('a', href=True)
               if RELEASE_BUTTON_RE.search(a.get_text(' ', strip=True))]
    if len(buttons) < ARTICLE_MIN_ITEMS:
        return []
    button_ids = {id(b) for b in buttons}
    items, seen = [], set()
    for button in buttons:
        card, node = None, button
        for _ in range(CARD_CLIMB):
            node = node.parent
            if node is None or node.name in ('body', 'html', 'main'):
                break
            if sum(1 for a in node.find_all('a', href=True) if id(a) in button_ids) != 1:
                break   # past the card: the block holds another release's button
            if len(node.get_text(' ', strip=True)) > CARD_MAX_CHARS:
                break
            if node.find(CARD_HEADINGS):
                card = node
                break
        if card is None:
            continue
        headings = card.find_all(CARD_HEADINGS)
        if len(headings) != 1 or headings[0].find('a') or headings[0].find_parent('a'):
            continue
        title = re.sub(r'\s+', ' ', headings[0].get_text(' ', strip=True))
        if len(title) < 15:
            continue
        dates = _card_dates(card)
        node = card
        for _ in range(CARD_DATE_CLIMB):
            if dates:
                break
            node = node.parent
            if node is None or node.name in ('body', 'html', 'main'):
                break
            if sum(1 for a in node.find_all('a', href=True) if id(a) in button_ids) != 1:
                break
            if len(node.find_all(CARD_HEADINGS)) != 1 or len(node.get_text(' ', strip=True)) > CARD_MAX_CHARS:
                break
            dates = _card_dates(node)
        if len(dates) != 1:
            continue
        date_str = dates.pop()
        href = _safe_urljoin(news_url, button['href'].strip())
        if not href or href in seen or not is_valid_news_url(href):
            continue
        seen.add(href)
        items.append({'title': clean_news_title(title, href), 'url': href, 'date': date_str,
                      'document_type': 'news_release', 'year': date_str[:4]})
    return items if len(items) >= ARTICLE_MIN_ITEMS else []


def _has_date_class(c) -> bool:
    return bool(c) and 'date' in str(c).lower()


def _only_a_date(el) -> Optional[str]:
    """The date of an element whose whole text is one, else None."""
    text = el.get_text(' ', strip=True)
    if 6 <= len(text) <= ARTICLE_DATE_MAX:
        return parse_date_standalone(text)
    return None


def _time_element_date(el) -> Optional[str]:
    """The date of a <time datetime="...">: the attribute's year, since the
    visible text often has none (Forte Minerals: <time dateTime="2024-02-28">
    Feb 28</time>, which read from the text became this year's). The
    attribute may be a UTC stamp a day off the date the page shows, so when
    the text is the same date within a day, the text's day stands. A future
    date is refused like any other."""
    iso = re.match(r'\s*(\d{4})-(\d{2})-(\d{2})', el.get('datetime') or '')
    if not iso:
        return None
    try:
        stamped = datetime(int(iso.group(1)), int(iso.group(2)), int(iso.group(3))).date()
    except ValueError:
        return None
    shown = parse_date_standalone(el.get_text(' ', strip=True))
    if shown:
        month, day = int(shown[5:7]), int(shown[8:10])
        for year in (stamped.year, stamped.year - 1, stamped.year + 1):
            try:
                candidate = datetime(year, month, day).date()
            except ValueError:
                continue
            if abs((candidate - stamped).days) <= 1:
                stamped = candidate
                break
    return reject_if_future(stamped.strftime('%Y-%m-%d'))


def _date_inside_link(link) -> Optional[str]:
    """The date a list-row anchor carries in an element of its own (<time>,
    or a class naming a date). MetalSource's rows are one <a> around
    <div class="date"> and <div class="title">; until 2026-11-16 the generic
    link pass looked for the date only in the anchor's parent, which there
    is the whole list, and gave all 30 releases the first row's date."""
    stamped = link.find('time', datetime=True)
    if stamped is not None:
        found = _time_element_date(stamped)
        if found:
            return found
    el = link.find(['div', 'span', 'time', 'p'], class_=_has_date_class) or link.find('time')
    if el is not None:
        found = parse_date_standalone(el.get_text(' ', strip=True))
        if found:
            return found
    # No class says "date": a short element that is nothing but one. Bold
    # Ventures' rows are <a><span class="...subheadline">Nov. 11, 2026</span>
    # <h2>Title</h2></a>; since the heading alone became the headline
    # (2026-10-17) the date was looked for in the parent, the whole list,
    # and 51 releases were stored under the first row's date on 2026-10-19.
    # Not one inside the headline: "Results of Meeting Held <strong>May 5,
    # 2026</strong>" names the meeting.
    for el in link.find_all(['span', 'div', 'p', 'small', 'em', 'strong']):
        if el.find(['span', 'div', 'p', 'h1', 'h2', 'h3', 'h4', 'h5']):
            continue
        if el.find_parent(['h1', 'h2', 'h3', 'h4', 'h5', 'h6']) or el.find_parent(class_=_has_title_class):
            continue
        found = _only_a_date(el)
        if found:
            return found
    return None


def _has_title_class(c) -> bool:
    return bool(c) and 'title' in str(c).lower()


def _same_target(a, b) -> bool:
    """Two anchors to one address are one row's (a card's image link and its
    title link)."""
    return (a.get('href') or '').strip() == (b.get('href') or '').strip()


def _in_another_link(element, link) -> bool:
    """True when `element` sits inside an anchor to somewhere other than
    `link` goes: a date there is that row's, not this one's."""
    owner = element.find_parent('a')
    return owner is not None and owner is not link and not _same_target(owner, link)


# A parent that links to fewer other addresses than this is one row (its
# release and, say, a PDF), however many dates its excerpt names.
LIST_MIN_OTHER_TARGETS = 2


def _holds_dated_links(parent, link, cache: Optional[Dict] = None) -> bool:
    """True when `parent` is a list of rows, so its text is no one row's
    date: it holds an anchor to another address with a date element of its
    own, or its text carries three or more different dates across at least
    LIST_MIN_OTHER_TARGETS other addresses (one row may name its own date, a
    closing date and a record date in an excerpt).

    `cache` (one dict per page) keeps what was read of each parent: the
    generic link pass asks about the same list once per link."""
    profile = cache.get(id(parent)) if cache is not None else None
    if profile is None:
        targets, dated = set(), set()
        for other in parent.find_all('a', href=True):
            href = other['href'].strip()
            targets.add(href)
            if other.find(['div', 'span', 'time', 'p'], class_=_has_date_class):
                dated.add(href)
        dates = set(m.group(0).lower() for m in _ANY_DATE_RE.finditer(parent.get_text(' ', strip=True)))
        profile = (targets, dated, len(dates))
        if cache is not None:
            # The parent is kept with its profile so its id cannot be reused.
            cache[id(parent)] = profile
            cache.setdefault('_parents', []).append(parent)
    targets, dated, n_dates = profile
    own = (link.get('href') or '').strip()
    if dated - {own}:
        return True
    return n_dates >= 3 and len(targets - {own}) >= LIST_MIN_OTHER_TARGETS


_ANY_DATE_RE = re.compile(
    r'\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+20\d{2}'
    r'|\b\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?,?\s+20\d{2}'
    r'|\b20\d{2}([-/.])\d{1,2}\1\d{1,2}\b'
    # One separator throughout: "5-1.25" in a drill table is not a date.
    r'|\b\d{1,2}([-/.])\d{1,2}\2(?:20)?\d{2}\b',
    re.IGNORECASE)


# ---------------------------------------------------------------------------
# A row's date when it is not beside the link (2026-11-22)
#
# The generic link pass looked for an item's date in the anchor, in the
# anchor's first block parent, or in an element there whose class says
# "date"; the Elementor pass in a class of its own choosing. Seven sites keep
# theirs elsewhere, every release was read without a date, and an undated
# item is never stored:
#
#   Talisker, Silver Hammer (Adnet)  a sibling column two or three levels up:
#                                    <div class="w-full md:w-1/5">Oct 26, 2026</div>
#   Arya (Wix repeater)              a sibling rich-text block: <p>November 09, 2026</p>
#   Eloro                            <div class="date"> split into day, month and year
#   Epic Gold (Elementor grid)       <p class="elementor-heading-title">Nov 19, 2026</p>
#                                    in the widget beside the headline's
#   Juggernaut (Avada)               <h3>Oct 27,2026</h3> before each <p>, all the
#                                    rows children of one container
#   Westward                         nowhere in the markup: the page's script data
#
# _row_date reads the first five from the row itself; _script_slug_dates the
# last. Both are asked only once every nearer source has found nothing.
# ---------------------------------------------------------------------------
ROW_CLIMB_MAX = 6
# A row with an excerpt; more text than this is a section of the page.
ROW_TEXT_MAX = 1500
# An anchor to another address with this much text is another release's
# headline; less is a PDF icon, "Read more" or a share button of this row.
ROW_HEADLINE_MIN = 15
# "Published :" beside a date is a label; more words make it a sentence.
ROW_LABEL_MAX = 14
ROW_DATE_MAX = 30
_ROW_STOP_TAGS = frozenset((
    '[document]', 'html', 'body', 'main', 'ul', 'ol', 'table', 'tbody', 'thead', 'tfoot',
    'nav', 'header', 'footer', 'form',
))
_UNREAD_TAGS = ('script', 'style', 'noscript', 'template')


def _row_profile(container, cache: Optional[Dict]) -> tuple:
    """(anchors as (href, words), characters of text) of `container`, read
    once a page: every link of a list asks about the list itself."""
    profile = cache.get(id(container)) if cache is not None else None
    if profile is None:
        anchors = [((a.get('href') or '').strip(), re.sub(r'\s+', ' ', a.get_text(' ', strip=True)))
                   for a in container.find_all('a', href=True)]
        profile = (anchors, len(container.get_text(' ', strip=True)))
        if cache is not None:
            # The container is kept with its profile so its id cannot be reused.
            cache[id(container)] = profile
            cache.setdefault('_kept', []).append(container)
    return profile


def _links_its_own_page(row) -> bool:
    """`row` links a page (not a file) under words that pass as a headline:
    the release has a page, and a PDF in the same row is its attachment."""
    for a in row.find_all('a', href=True):
        href = a['href'].strip().lower()
        if not href or href.startswith(('#', 'javascript:', 'mailto:', 'tel:')) or '.pdf' in href:
            continue
        if is_valid_news_title(a.get_text(' ', strip=True)):
            return True
    return False


_PDF_ROW_DATE_RE = re.compile(r'(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s*\d{4}',
                              re.IGNORECASE)


def _pdf_row_title(li, pdf_link) -> str:
    """The headline of a list row (strategy 4i, PDF-LIST) whose first link
    to its PDF says nothing: an icon, "PDF", "Download". Dates are left out.

    Another link of the row to the same file, one with words, comes first:
    SEGO's "Recent News" sidebar (2026-12-02) gives each <li> a thumbnail
    link, a headline link and a date link to one PDF. Failing that, the
    text of the link's nearest <div> or <td> inside the row, else the row's
    own. Until then the nearest <div> was taken wherever it was: SEGO's
    thumbnail sits in spans straight under the <li>, the nearest <div> was
    the page's content row, and both of the widget's releases were stored
    under the search box, the widget's first card and the rest of the
    sidebar run together ("Search for:Search15 Oct, 26Sego Resources
    Selects ...", #22185 and #21729)."""
    href = (pdf_link.get('href') or '').strip()
    best = ''
    for a in li.find_all('a', href=True):
        if a is pdf_link or a['href'].strip() != href:
            continue
        words = _PDF_ROW_DATE_RE.sub('', a.get_text(strip=True)).strip()
        if len(words) > len(best):
            best = words
    if len(best) >= 15:
        return best
    container = li
    for ancestor in pdf_link.parents:
        if ancestor is li:
            break
        if ancestor.name in ('div', 'td'):
            container = ancestor
            break
    return _PDF_ROW_DATE_RE.sub('', container.get_text(strip=True)).strip()


def _reads_as_headline(words: str) -> bool:
    """A link's words that may be another row's headline, as against the
    row's own button. EraNova (2026-11-25) puts "Click here to watch webcast
    replay" beside the headline of the release it has a webcast for; that
    made the block two rows' and the release, the newest on the page, came
    back with no date. Words long enough to be judged as a headline
    (is_valid_news_title's twenty characters) count only if they pass as
    one; shorter ones count as they always did."""
    if len(words) < ROW_HEADLINE_MIN:
        return False
    return len(words) < 20 or is_valid_news_title(words)


def _is_one_row(container, link, cache: Optional[Dict]) -> bool:
    """True while `container` is `link`'s row alone: no second headline in
    it, and no more text than a row has."""
    anchors, chars = _row_profile(container, cache)
    if chars > ROW_TEXT_MAX:
        return False
    own = (link.get('href') or '').strip()
    return not any(href != own and _reads_as_headline(words) for href, words in anchors)


def _row_block(link, cache: Optional[Dict] = None):
    """The largest element around `link` that is its row and nothing else;
    `link` itself when its parent is already the list."""
    row = link
    for _ in range(ROW_CLIMB_MAX):
        parent = row.parent
        if parent is None or parent.name in _ROW_STOP_TAGS or not _is_one_row(parent, link, cache):
            break
        row = parent
    return row


def _stands_alone(node) -> bool:
    """False when `node` has running text beside it in its parent: a date in
    "Results of the Meeting Held <strong>May 5, 2026</strong>" is the
    meeting's. A short label ("Published :") is not running text."""
    parent = node.parent
    if parent is None:
        return True
    for sibling in parent.children:
        if sibling is node or isinstance(sibling, Comment):
            continue
        if isinstance(sibling, NavigableString) and len(sibling.strip()) > ROW_LABEL_MAX:
            return False
    return True


def _inside(node, element) -> bool:
    return any(parent is element for parent in node.parents)


def _date_in_row(row, link) -> Optional[str]:
    """The date `row` carries outside its headline: a <time datetime>, an
    element whose class names a date (read with spaces between its parts:
    Eloro's is three <div>s), or a text that is a whole date and stands
    alone. Nothing inside an anchor to another address counts."""
    for stamped in row.find_all('time', datetime=True):
        if not _in_another_link(stamped, link):
            found = _time_element_date(stamped)
            if found:
                return found
    for el in row.find_all(['div', 'span', 'time', 'p'], class_=_has_date_class):
        if _in_another_link(el, link):
            continue
        found = parse_date_standalone(re.sub(r'\s+', ' ', el.get_text(' ', strip=True)))
        if found:
            return found
    # Not the headline's own words, nor another row's.
    return _standalone_date_node(row, lambda node: _inside(node, link) or _in_another_link(node, link))


def _standalone_date_node(row, skip) -> Optional[str]:
    """The first text of `row` that is a whole date and stands alone
    (`_stands_alone`), script and style text and comments left out, and
    any node `skip(node)` refuses. Shared by `_date_in_row` and the last
    step of `_extract_news_from_element`."""
    for node in row.find_all(string=True):
        if isinstance(node, Comment) or node.parent.name in _UNREAD_TAGS:
            continue
        piece = re.sub(r'\s+', ' ', node.strip())
        if not (6 <= len(piece) <= ROW_DATE_MAX) or not any(ch.isdigit() for ch in piece):
            continue
        if skip(node):
            continue
        # The outermost element that is this text and nothing else:
        # <li><strong>10 November 2026</strong></li> stands alone as the <li>.
        holder = node
        while (holder.parent is not None and holder.parent is not row
               and holder.parent.get_text(strip=True) == node.strip()):
            holder = holder.parent
        if not _stands_alone(holder):
            continue
        found = parse_date_standalone(piece)
        if found:
            return found
    return None


def _is_blank(node) -> bool:
    if isinstance(node, Comment):
        return True
    if isinstance(node, NavigableString):
        return not node.strip()
    return node.name in ('br', 'hr')


def _only_date_element(el) -> Optional[str]:
    """The date of an element that links nowhere and whose whole text is one."""
    if isinstance(el, NavigableString) or el.find('a', href=True):
        return None
    text = re.sub(r'\s+', ' ', el.get_text(' ', strip=True))
    if 6 <= len(text) <= ROW_DATE_MAX:
        return parse_date_standalone(text)
    return None


def _dates_lead_rows(container, cache: Optional[Dict]) -> bool:
    """True when `container`'s children run date, release, date, release:
    the first of either kind is a date, and there are at least two dates
    (one date above a list is the page's, not the first row's)."""
    key = ('lead', id(container))
    known = cache.get(key) if cache is not None else None
    if known is None:
        dates, opens_with_date = 0, None
        for child in container.children:
            if isinstance(child, NavigableString):
                continue
            if _only_date_element(child):
                dates += 1
                if opens_with_date is None:
                    opens_with_date = True
                continue
            if opens_with_date is None:
                anchors = [child] if child.name == 'a' and child.get('href') else child.find_all('a', href=True)
                if any(len(a.get_text(' ', strip=True)) >= ROW_HEADLINE_MIN for a in anchors):
                    opens_with_date = False
        known = bool(opens_with_date) and dates >= 2
        if cache is not None:
            cache[key] = known
            cache.setdefault('_kept', []).append(container)
    return known


def _date_before_row(row, cache: Optional[Dict] = None) -> Optional[str]:
    """The date in the element just before `row`, where a list is a run of
    date, release, date, release in one container (Juggernaut). Where each
    date follows its release, the element before a row is the row above's,
    so the container must open with a date."""
    container = row.parent
    if container is None:
        return None
    before = row.previous_sibling
    while before is not None and _is_blank(before):
        before = before.previous_sibling
    if before is None:
        return None
    found = _only_date_element(before)
    if found and _dates_lead_rows(container, cache):
        return found
    return None


def _row_date(link, cache: Optional[Dict] = None) -> Optional[str]:
    """The date of the list row `link` is the headline of, read from the row
    itself or from a date element just before it. `cache` is one dict a
    page."""
    row = _row_block(link, cache)
    if row is not link:
        found = _date_in_row(row, link)
        if found:
            return found
    return _date_before_row(row, cache)


# A record of a page's script data that names a release by its slug and,
# after it, the instant it was published. Westward (2026-11-22) prints
# headlines only; its hydration data holds, unquoted keys and all,
#   {slug:"westward-gold-...",title:"...",publishedAt:"2026-11-13T12:30:00.000Z",...}
_SCRIPT_SLUG_RE = re.compile(r'''["']?\bslug["']?\s*:\s*"([^"\\\s]{6,300})"''')
_SCRIPT_PUBLISHED_RE = re.compile(
    r'''["']?\b(?:publishedAt|published_at|publishDate|datePublished|publicationDate)["']?\s*:\s*'''
    r'''"(20\d{2})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2})[^"]*?(Z|[+-]\d{2}:?\d{2})?)?"''')
SCRIPT_RECORD_MAX = 2000
# A release is dated where its issuer is: 00:30 UTC is still the day before.
_RELEASE_TZ = ZoneInfo('America/Toronto')


def _record_tail(text: str, start: int) -> str:
    """`text` from `start` to the end of the object it is in (the first
    unmatched closing bracket), strings skipped, with every object and
    array nested in it left out: the rest of one record's own keys. A
    related record inside it (a category, an author, a related post) has a
    publishedAt of its own, and until 2026-11-23 the first one found in the
    tail was taken for the release's."""
    depth, i, end, in_string = 0, start, min(len(text), start + SCRIPT_RECORD_MAX), False
    own: List[str] = []
    while i < end:
        ch = text[i]
        if in_string:
            if ch == '\\':
                if depth == 0:
                    own.append(text[i:i + 2])
                i += 2
                continue
            if ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in '{[':
            depth += 1
            i += 1
            continue
        elif ch in '}]':
            if depth == 0:
                break
            depth -= 1
            i += 1
            continue
        if depth == 0:
            own.append(ch)
        i += 1
    return ''.join(own)


def _script_date(match) -> Optional[str]:
    year, month, day, hour, minute, zone = match.groups()
    try:
        if hour is not None and zone:
            if zone != 'Z' and ':' not in zone:
                zone = f"{zone[:3]}:{zone[3:]}"
            stamp = datetime.fromisoformat(
                f"{year}-{month}-{day}T{hour}:{minute}:00{'+00:00' if zone == 'Z' else zone}")
            return reject_if_future(stamp.astimezone(_RELEASE_TZ).strftime('%Y-%m-%d'))
        return reject_if_future(datetime(int(year), int(month), int(day)).strftime('%Y-%m-%d'))
    except ValueError:
        return None


def _script_slug_dates(soup) -> Dict[str, str]:
    """{slug: YYYY-MM-DD} from the page's inline scripts. A slug counts only
    with a published date after it in its own record; the first record of a
    slug stands."""
    dates: Dict[str, str] = {}
    for script in soup.find_all('script'):
        if script.get('src'):
            continue
        text = script.string or script.get_text()
        if not text or 'slug' not in text:
            continue
        for match in _SCRIPT_SLUG_RE.finditer(text):
            slug = match.group(1)
            if slug in dates:
                continue
            published = _SCRIPT_PUBLISHED_RE.search(_record_tail(text, match.end()))
            found = _script_date(published) if published else None
            if found:
                dates[slug] = found
    return dates


def _url_slug(url: str) -> str:
    """The last path segment of `url`, as a script record would spell it."""
    return unquote(urlparse(url).path.rstrip('/').rsplit('/', 1)[-1])


# Rows with a page link, in the same column layout, before a UIkit row whose
# only link is its PDF is read as a release (strategy 5b-UIKIT).
UIKIT_PDF_MIN_PAGE_ROWS = 3

# Undated releases on one page before its script data is looked at.
SCRIPT_DATA_MIN_ITEMS = 3
RAW_READS_PER_CRAWL = 2


_NOT_A_RELATIVE_PATH = ('#', '?', '/', 'mailto:', 'tel:', 'javascript:', 'data:')


def _apply_base_href(soup, page_url: str) -> int:
    """Make the page's relative links absolute where it declares <base href>;
    returns how many were rewritten.

    A browser resolves a relative link against the page's <base>, not its
    address. Kobo's news page, /en/news, declares
    <base href="https://www.koboresources.com" /> and links each release as
    "en/news/press-releases/<slug>": every strategy joined that to the
    page's address and got /en/en/news/press-releases/<slug>, which answers
    404, so the company had no release on file (2026-11-24). Rewriting the
    anchors once, here, serves every strategy. Only a base on the page's own
    host, and only links written as a relative path."""
    tag = soup.find('base', href=True)
    if tag is None:
        return 0
    base = _safe_urljoin(page_url, (tag.get('href') or '').strip())
    if not base:
        return 0
    try:
        if urlparse(base).netloc.lower() != urlparse(page_url).netloc.lower():
            return 0
    except ValueError:
        return 0
    rewritten = 0
    for a in soup.find_all('a', href=True):
        href = a['href'].strip()
        if not href or href.startswith(_NOT_A_RELATIVE_PATH) or re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*:', href):
            continue
        by_base = _safe_urljoin(base, href)
        if by_base and by_base != _safe_urljoin(page_url, href):
            a['href'] = by_base
            rewritten += 1
    return rewritten


def _site(netloc: str) -> str:
    netloc = (netloc or '').lower()
    return netloc[4:] if netloc.startswith('www.') else netloc


def _apply_final_address(soup, page_url: str, final_url: str) -> int:
    """Make the page's relative links absolute against the path the page was
    served from, where a redirect changed it; returns how many were
    rewritten.

    A browser resolves a relative link against the page it landed on, not
    the address it asked for. Aztec's, Tectonic's, White Gold's and
    Silverco's listings are known as /news, which redirects to /news/, and
    link each release as "<slug>": a browser goes to /news/<slug>; every
    strategy joined it to /news and stored /<slug>, which those sites answer
    404 for (2026-11-30: 12 of 12 items, 11 of 11, 10 of 10, 16 of 36). The
    daily crawl then moved each stored row onto the dead address. The
    requested host is kept, so a redirect from www to the bare host
    (Silverco's) changes no stored address; a redirect to another site, and
    a page with a <base> (which a browser obeys instead, _apply_base_href),
    are left alone. `final_url` is crawl4ai's `redirected_url`."""
    if not final_url or soup.find('base', href=True) is not None:
        return 0
    try:
        asked, landed = urlparse(page_url), urlparse(final_url)
    except ValueError:
        return 0
    if _site(asked.netloc) != _site(landed.netloc) or asked.path == landed.path:
        return 0
    base = urlunparse((asked.scheme, asked.netloc, landed.path or '/', '', '', ''))
    rewritten = 0
    for a in soup.find_all('a', href=True):
        href = a['href'].strip()
        if not href or href.startswith(_NOT_A_RELATIVE_PATH) or re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*:', href):
            continue
        by_final = _safe_urljoin(base, href)
        if by_final and by_final != _safe_urljoin(page_url, href):
            a['href'] = by_final
            rewritten += 1
    return rewritten


_YEAR_VALUE_RE = re.compile(r'^((?:19|20)\d{2})$')
_YEAR_ID_RE = re.compile(r'^(?:tab|year|panel|pane)[-_]((?:19|20)\d{2})$', re.IGNORECASE)
_MONTH_DAY_RE = re.compile(
    rf'^(?:{_MONTH_NAMES}\.?\s*\d{{1,2}}(?:st|nd|rd|th)?|\d{{1,2}}(?:st|nd|rd|th)?\s*{_MONTH_NAMES}\.?)$',
    re.IGNORECASE)


def _tab_year(tag) -> Optional[str]:
    """The year a container stands for, when it is a listing's year tab:
    `data-year`, an id like tab-2026 / year-2026, or two of its id,
    data-id, data-title and data-tab naming the same year. One bare
    data-id="2026" is not enough: it may be a post's number."""
    if not getattr(tag, 'attrs', None):
        return None
    value = str(tag.get('data-year') or '').strip()
    if _YEAR_VALUE_RE.match(value):
        return value
    match = _YEAR_ID_RE.match(str(tag.get('id') or '').strip())
    if match:
        return match.group(1)
    named = [str(tag.get(attr) or '').strip() for attr in ('id', 'data-id', 'data-title', 'data-tab')]
    years = [v for v in named if _YEAR_VALUE_RE.match(v)]
    return years[0] if len(years) >= 2 and len(set(years)) == 1 else None


def _apply_year_tabs(soup) -> int:
    """Give a row's month-and-day date the year of the tab it sits in;
    returns how many dates were completed.

    Skyharbour's list (/news-media/news/) puts each year in a tab,
    <div id="tab-2026" data-id="2026" data-title="2026" class="tab-content">,
    and dates each row by month and day only (<div class="date"><div
    class="month">Feb</div><div class="day">13</div></div>). Every parser
    then gives such a date the most recent year (infer_year_for_month_day),
    so its releases of 2007 to 2025, read once its links resolved
    (_apply_final_address, 2026-11-30), came out as 209 releases of the past
    six months. The year is written into the date element itself, once, so
    every strategy reads a full date. Only an element marked as a date (a
    class holding "date", or <time>) whose whole text is a month and day
    is completed, by its nearest year tab."""
    completed = set()
    for el in soup.find_all(lambda t: t.name == 'time'
                            or any('date' in c.lower() for c in (t.get('class') or []))):
        # The outer date element of a nested pair is completed, not its child.
        if any(id(p) in completed for p in el.parents):
            continue
        text = ' '.join(el.get_text(' ').split())
        if not text or not _MONTH_DAY_RE.match(text):
            continue
        year = next((y for y in (_tab_year(p) for p in el.parents) if y), None)
        if not year:
            continue
        el.append(NavigableString(' '))
        tag = soup.new_tag('span', attrs={'class': 'year'})
        tag.string = year
        el.append(tag)
        completed.add(id(el))
    return len(completed)


def _is_pdf_address(url: str) -> bool:
    try:
        return urlparse(url).path.lower().endswith('.pdf')
    except ValueError:
        return False


def _same_site(a: str, b: str) -> bool:
    """Two addresses on one host, a www twin counting as the same."""
    try:
        ha, hb = urlparse(a).netloc.lower(), urlparse(b).netloc.lower()
    except ValueError:
        return False
    return bool(ha) and ha.removeprefix('www.') == hb.removeprefix('www.')


def _q4_item_links(item, page_url: str):
    """(the item's own pages on the site, its PDFs) for one Q4 `.module_item`,
    as absolute addresses in the item's order."""
    pages, pdfs = [], []
    for a in item.find_all('a', href=True):
        full = _safe_urljoin(page_url, a['href'].strip())
        if not full:
            continue
        full = full.split('#', 1)[0]
        if _is_pdf_address(full):
            pdfs.append(full)
        elif _same_site(full, page_url) and full.rstrip('/') != page_url.split('#', 1)[0].rstrip('/'):
            pages.append(full)
    return pages, pdfs


def _name_q4_pdfs(soup, page_url: str) -> int:
    """Name the PDF of each Q4 list item that also links its own page on the
    site as not a release; returns how many.

    Discovery's press-release list (dsvmining.com, Q4 Web Systems) gives each
    release a "Download PDF" button to q4cdn.com beside "Read more" to the
    release's page. The Q4 feed reader names those PDFs (2026-11-30), but only
    when the feed answers, and Cloudflare answers the droplet's feed 429 after
    a burst: the link readers then stored each PDF as a release of its own,
    headlined '(Headline)"(opens in new window)' from the button's screen-
    reader text. An item with only a PDF keeps it: that PDF is the release."""
    named = _non_release_urls.get()
    if named is None:
        named = set()
        _non_release_urls.set(named)
    count = 0
    for item in soup.select('.module_item'):
        pages, pdfs = _q4_item_links(item, page_url)
        if not pages:
            continue
        for pdf in pdfs:
            key = pdf.rstrip('/')
            if key not in named:
                named.add(key)
                count += 1
    return count


_WP_CATEGORY_CLASS_RE = re.compile(r'^category-(.+)$')
_WP_CATEGORY_LINK_RE = re.compile(r'/category/(?:[^/?#]+/)*([^/?#]+)/?(?:[?#]|$)')
_WP_ARCHIVE_PATH_RE = re.compile(r'/(?:category|tag|author)/', re.IGNORECASE)


def _name_wp_commentary(soup, page_url: str) -> int:
    """Name the links of each WordPress entry filed only under commentary
    categories as not releases; returns how many.

    WordPress writes a post's categories into its entry's classes
    (`category-uranium-spotlight-podcast`). Purepoint's pages list its weekly
    podcast, its briefings and reposted interviews beside its releases, and
    the WP-ENTRY reader stored them (18 rows judged not a release by
    2026-12-03, the newest five not yet judged). An entry with any other
    category (News, Corporate News, a project) is left alone; the category's
    name is matched as _COMMENTARY_CATEGORY_RE matches the API's."""
    named = _non_release_urls.get()
    if named is None:
        named = set()
        _non_release_urls.set(named)
    count = 0
    for entry in soup.find_all('article'):
        slugs = [m.group(1) for c in (entry.get('class') or []) for m in [_WP_CATEGORY_CLASS_RE.match(c)] if m]
        # A theme that leaves the classes off still links the categories
        # (the_category(): rel="category tag" to /category/<slug>/): Purepoint's
        # Penci archive pages, `<article class="item hentry">`.
        for a in entry.select('a[rel~="category"][href]'):
            m = _WP_CATEGORY_LINK_RE.search(a['href'])
            if m:
                slugs.append(m.group(1))
        if not slugs or not all(_COMMENTARY_CATEGORY_RE.search(unquote(s).replace('-', ' ')) for s in slugs):
            continue
        for a in entry.find_all('a', href=True):
            full = _safe_urljoin(page_url, a['href'].strip())
            if not full:
                continue
            try:
                if _WP_ARCHIVE_PATH_RE.search(urlparse(full).path):
                    continue
            except ValueError:
                continue
            key = full.split('#', 1)[0].rstrip('/')
            if key not in named:
                named.add(key)
                count += 1
    return count


def _visible_text(el) -> str:
    """An element's text without its screen-reader-only parts ("(opens in new
    window)", a button's headline again)."""
    if el is None:
        return ''
    copy = BeautifulSoup(str(el), 'html.parser')
    for hidden in copy.select('.sr-only, .visually-hidden, .screen-reader-text, .visuallyhidden'):
        hidden.decompose()
    return ' '.join(copy.get_text(' ').split())


_RELEASE_DIRS = frozenset(('press-releases', 'news-releases', 'press-release', 'news-release'))
MEDIA_SIBLING_MIN_RELEASES = 3


def _name_media_siblings(soup, page_url: str) -> int:
    """Where one page's news section files press releases in a directory of
    their own and other items beside them under "news", name the others as
    not releases; returns how many.

    Kobo's /en/news links 75 releases as /en/news/press-releases/<slug> and
    30 pieces of media coverage as /en/news/news/<slug> ("Kobo Resources on
    the fast lane ...") on the same page. Narrow on purpose: the section
    itself is called news, it holds three or more links in a releases
    directory, and only its "news" directory is named. Kuya files its
    releases under /news/news/ and has no releases directory beside it, so
    nothing is named there."""
    by_section = {}
    for a in soup.find_all('a', href=True):
        full = _safe_urljoin(page_url, a['href'].strip())
        if not full:
            continue
        try:
            parsed = urlparse(full.split('#', 1)[0])
        except ValueError:
            continue
        parts = [p for p in parsed.path.split('/') if p]
        if len(parts) < 3 or parts[-3].lower() != 'news':
            continue
        section = (parsed.netloc.lower(), '/'.join(parts[:-2]).lower())
        kind = 'release' if parts[-2].lower() in _RELEASE_DIRS else ('media' if parts[-2].lower() == 'news' else None)
        if kind:
            by_section.setdefault(section, {'release': set(), 'media': set()})[kind].add(
                f'{parsed.scheme}://{parsed.netloc}{parsed.path}'.rstrip('/'))
    named = _non_release_urls.get()
    if named is None:
        named = set()
        _non_release_urls.set(named)
    count = 0
    for found in by_section.values():
        if len(found['release']) >= MEDIA_SIBLING_MIN_RELEASES and found['media']:
            count += len(found['media'] - named)
            named |= found['media']
    return count


# ?72ef64b7_page=2: the page key of one Webflow list.
_WEBFLOW_PAGE_RE = re.compile(r'(?:^|&)[0-9a-f]{6,10}_page=[0-9]+(?:&|$)', re.IGNORECASE)


def _is_webflow_list_page(url: str) -> bool:
    """A numbered page of a Webflow list, which the server itself renders."""
    try:
        return bool(_WEBFLOW_PAGE_RE.search(urlparse(url).query or ''))
    except ValueError:
        return False


class _SentPage:
    """A page as the server sent it, standing in for the browser's result."""
    success = True
    status_code = 200

    def __init__(self, html_text: str):
        self.html = html_text


async def _raw_page_html(http_session, url: str) -> str:
    """`url` as the server sends it, before any script has run; '' when it
    cannot be had. The browser's copy of a page that hydrates itself
    (Westward's was 88 KB against 177 KB sent) no longer has the data script."""
    if not is_safe_url(url):
        return ''
    try:
        async with http_session.get(
            url, headers={"Accept": "text/html", "User-Agent": "Mozilla/5.0 (compatible; NewsBot/1.0)"},
        ) as response:
            if response.status != 200 or 'html' not in response.headers.get('Content-Type', ''):
                return ''
            return await _read_text_capped(response)
    except Exception as e:
        logger.debug(f"Plain read of {url} for its script data failed: {e}")
        return ''


# ---------------------------------------------------------------------------
# Older pages of a known listing (crawls over more than six months)
#
# The sweep ends on the known news page once that page is current, and
# nothing followed the page's own links to its older pages: after a 48-month
# scrape Talisker (25 numbered pages, ten releases each) had its ten newest
# on file, Silver Hammer one year of six. One read of 353 listings on
# 2026-11-23 found such links on 132 of them:
#
#   /news/2025  /news-2025  ?year=2025          a page per year      61
#   /page/2  /page2  /2025/page/2               numbered pages       47
#   ?page=2  ?e-page-1a2b=2  ?72ef_page=2
#   ?query-0-page=2  ?start=10                  the same, as a query  a dozen
#   <link rel="next"> and no visible link                              nine
#
# Only an address the page itself gives is asked for, and only one that is
# the listing's own with a year or a page number added (or the numbered
# page its rel="next" names, _rel_next_page). A numbered run is
# read while each page adds a release inside the window; the years asked for
# are the window's.
# ---------------------------------------------------------------------------
ARCHIVE_MIN_MONTHS = 7
ARCHIVE_PAGES_MAX = 40
ARCHIVE_SECONDS_MAX = 300
ARCHIVE_YEAR_KEYS = frozenset(('year', 'post_year', 'current_year'))
ROW_CAP_DAILY = 50
ROW_CAP_HISTORY = 600
# The known page's second read (LATE-LIST): the page's load event, then this
# long for its script to draw the list. Not "network idle": Mayfair's page
# never goes quiet and that read failed at its timeout (30 s) with nothing
# (2026-11-25); Rocky Shore's list is drawn about two seconds after load.
LATE_LIST_DELAY_S = 4
LATE_LIST_TIMEOUT_MS = 20000
ARCHIVE_PAGE_TOKENS = frozenset(('page', 'paged', 'pg', 'start', 'offset'))
SQUARESPACE_CURSOR_TOP = 10 ** 14
_PAGE_SEGMENT_RE = re.compile(r'/page[-/]?(\d{1,3})$', re.IGNORECASE)
_YEAR_TAIL_RE = re.compile(r'[-/]((?:19|20)\d{2})$')
_YEAR_VALUE_RE = re.compile(r'(?:19|20)\d{2}')

# host, base, rest: the listing (its path and query with any year and page
# number taken out). year: None or the year. chain: how the page number is
# written ('path', or the query key), None on an unnumbered page.
ArchivePlace = namedtuple('ArchivePlace', 'host base rest year chain number')


def _is_page_key(key: str) -> bool:
    """A query key that numbers the pages of a list: page, paged, rg_page,
    Webflow's 72ef64b7_page, Elementor's e-page-01d083e, WordPress's
    query-0-page, Joomla's start. Never page_id, which names one page."""
    tokens = re.split(r'[-_]', key.lower())
    return 'id' not in tokens and not ARCHIVE_PAGE_TOKENS.isdisjoint(tokens)


def _archive_place(url: str) -> Optional[ArchivePlace]:
    """Where `url` sits in a listing, or None for an address with two page
    numbers or no host."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        return None
    path = parsed.path.rstrip('/')
    chain, number, year = None, 0, None
    numbered = _PAGE_SEGMENT_RE.search(path)
    if numbered:
        chain, number, path = 'path', int(numbered.group(1)), path[:numbered.start()]
    rest = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        if value.isdigit() and len(value) <= 4 and _is_page_key(key):
            if chain is not None:
                return None
            chain, number = key.lower(), int(value)
        elif key.lower() == 'offset' and value.isdigit() and 12 <= len(value) <= 14:
            # Squarespace pages a list by a cursor, the time of the last
            # post shown in milliseconds: "?offset=1745812860449" under
            # rel="next". The older the page, the smaller the cursor, so it
            # is counted down from SQUARESPACE_CURSOR_TOP to give a page
            # number that grows with age. Until 2026-11-24 the cursor read
            # as part of another listing's address and Palamina's older
            # pages were never followed (nothing on file before August 2024).
            if chain is not None:
                return None
            chain, number = 'offset', SQUARESPACE_CURSOR_TOP - int(value)
        elif key.lower() in ARCHIVE_YEAR_KEYS and _YEAR_VALUE_RE.fullmatch(value):
            if year is not None:
                return None
            year = int(value)
        else:
            rest.append((key, value))
    if year is None:
        tail = _YEAR_TAIL_RE.search(path)
        if tail:
            year, path = int(tail.group(1)), path[:tail.start()]
    host = parsed.netloc.lower()
    return ArchivePlace(host[4:] if host.startswith('www.') else host, path.lower(),
                        tuple(sorted(rest)), year, chain, number)


def _newer_year_pages(url: str, current_year: int) -> List[str]:
    """The same listing's pages for the years after the one `url` names, up
    to `current_year`, newest first; [] when it names none or the current
    one. In January a known address that names last year (`/news/2026`,
    `news-2026`, `?current_year=2026`) still shows releases of the last 90
    days, so the daily crawl ended its sweep on it (FAST-EXIT) before the new
    year's page was asked for, until those aged out (2026-11-23: Cerrado's
    and Volta's `news_url`, twelve cached addresses, four already a year
    behind). Asked for first, a page that does not exist yet costs a 404."""
    place = _archive_place(url)
    if place is None or not place.year or place.year >= current_year or place.number:
        return []
    parsed = urlparse(url)
    old = str(place.year)
    pages = []
    for year in range(current_year, place.year, -1):
        query = parse_qsl(parsed.query, keep_blank_values=True)
        if any(k.lower() in ARCHIVE_YEAR_KEYS and v == old for k, v in query):
            query = [(k, str(year) if k.lower() in ARCHIVE_YEAR_KEYS and v == old else v) for k, v in query]
            pages.append(urlunparse(parsed._replace(query=urlencode(query))))
        else:
            cut = parsed.path.rfind(old)
            if cut == -1:
                return []
            path = parsed.path[:cut] + str(year) + parsed.path[cut + len(old):]
            pages.append(urlunparse(parsed._replace(path=path)))
    return pages


def _is_newer_year_of(url: str, listing: str) -> bool:
    """`url` is a later year's page of the same listing as `listing`."""
    a, b = _archive_place(url), _archive_place(listing)
    return (a is not None and b is not None and a[:3] == b[:3] and bool(a.year) and bool(b.year)
            and a.year > b.year and not a.number)


# WP Engine (2026-11-24). 14 of the 16 hosts that answered the daily crawl
# with 429 resolve to WP Engine's edge, 141.193.213.x, and each refused crawl
# opened the same way: three .aspx probes, BrighterIR's four pages, six
# WordPress endpoints, Strapi, two Wix checks and the investors page, a
# dozen browser loads and API calls in about ten seconds, then the known news
# page, which answered 429. One site refused while another on the same edge
# read fine a minute later, so the limit is a site's, on a burst. WP Engine
# hosts WordPress only, so the probes for other CMSs are skipped there, the
# known page is read first, and every request to the host waits its turn.
WP_ENGINE_NETWORK = ipaddress.ip_network('141.193.213.0/24')
WP_ENGINE_GAP_S = 2.0


async def _on_wp_engine(host: str) -> bool:
    """`host` resolves to WP Engine's edge."""
    if not host:
        return False
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return False
    for info in infos:
        try:
            if ipaddress.ip_address(info[4][0]) in WP_ENGINE_NETWORK:
                return True
        except ValueError:
            continue
    return False


class _HostPacer:
    """At least `gap` seconds between two requests of one crawl to the hosts
    in `hosts` (empty until a host is paced, so it costs nothing elsewhere).
    Browser loads come through _PacedCrawler, aiohttp requests through
    trace_config()."""

    def __init__(self, gap: float = WP_ENGINE_GAP_S):
        self.gap = gap
        self.hosts: Set[str] = set()
        self._last = None
        self._lock = asyncio.Lock()

    def add(self, host: str) -> None:
        host = (host or '').lower()
        if host:
            self.hosts.update({host, host[4:] if host.startswith('www.') else f'www.{host}'})

    def covers(self, url: str) -> bool:
        try:
            host = (urlparse(str(url)).hostname or '').lower()
        except ValueError:
            return False
        return host in self.hosts

    async def wait(self, url: str) -> None:
        if not self.hosts or not self.covers(url):
            return
        async with self._lock:
            loop = asyncio.get_running_loop()
            if self._last is not None:
                delay = self.gap - (loop.time() - self._last)
                if delay > 0:
                    await asyncio.sleep(delay)
            self._last = loop.time()

    def trace_config(self) -> aiohttp.TraceConfig:
        config = aiohttp.TraceConfig()

        async def on_request_start(_session, _ctx, params):
            await self.wait(str(params.url))

        config.on_request_start.append(on_request_start)
        return config


class _PacedCrawler:
    """An AsyncWebCrawler whose page loads wait their turn with the pacer."""

    def __init__(self, crawler, pacer: _HostPacer):
        self._crawler = crawler
        self._pacer = pacer

    async def arun(self, *args, **kwargs):
        await self._pacer.wait(kwargs.get('url') or (args[0] if args else ''))
        return await self._crawler.arun(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._crawler, name)


class _SkippedOnWordPressHost(Exception):
    """Raised inside a probe for another CMS on a WP Engine host; the
    probe's own handler swallows it, as it does a probe that finds nothing."""


def _same_listing(url: str, listing: str) -> bool:
    """`url` is `listing` or one of its year or numbered pages: the same
    host, path and other query, whatever the year or the page number. Until
    2026-11-23 the sweep's test for "the company's own news address" was a
    string prefix on the address without its query, so a `news_url` of
    `/news` also claimed `/news-releases/` (MetalSource's sweep ended there),
    and a `news_url` with a query never matched itself."""
    a, b = _archive_place(url), _archive_place(listing)
    return a is not None and b is not None and a[:3] == b[:3]


def _archive_links(soup, page_url: str) -> List[Tuple[str, ArchivePlace]]:
    """The addresses a page gives on its own host, each with its place:
    links, the options of a select that are addresses (a year menu), and
    rel="next"."""
    own = _archive_place(page_url)
    if own is None:
        return []
    hrefs = [a['href'] for a in soup.find_all('a', href=True)]
    # A year menu whose values are bare years is run by a script; joined to
    # the page's address "2025" would name a page nobody linked.
    hrefs += [o['value'] for o in soup.find_all('option', value=True)
              if o['value'].strip().startswith(('http://', 'https://', '/'))]
    hrefs += [tag['href'] for tag in soup.find_all('link', href=True) if 'next' in (tag.get('rel') or [])]
    found, seen = [], set()
    for href in hrefs:
        href = href.strip()
        if not href or href.startswith(('#', 'javascript:', 'mailto:', 'tel:')):
            continue
        full = _safe_urljoin(page_url, href)
        if not full:
            continue
        full = full.split('#', 1)[0]
        place = _archive_place(full)
        if place is None or place.host != own.host or place in seen:
            continue
        seen.add(place)
        found.append((full, place))
    return found


def _year_pages(links, listing: ArchivePlace, first_year: int, last_year: int) -> List[Tuple[str, ArchivePlace]]:
    """The listing's pages for the other years of the window, newest first."""
    years = {}
    for url, place in links:
        if (place.chain is None and place.year is not None and place.year != listing.year
                and first_year <= place.year <= last_year
                and (place.host, place.base, place.rest) == (listing.host, listing.base, listing.rest)):
            years.setdefault(place.year, (url, place))
    return [years[year] for year in sorted(years, reverse=True)]


def _next_pages(links, page: ArchivePlace) -> List[Tuple[str, ArchivePlace]]:
    """The page after `page` in each numbered run the page shows: the lowest
    number above its own. An unnumbered page may start several runs (a
    Webflow or Elementor page has one per list); a numbered page continues
    its own."""
    lowest = {}
    for url, place in links:
        if place.chain is None or place[:4] != page[:4]:
            continue
        if page.chain is not None and (place.chain != page.chain or place.number <= page.number):
            continue
        if place.number < 1:
            continue
        if place.chain not in lowest or place.number < lowest[place.chain][1].number:
            lowest[place.chain] = (url, place)
    return list(lowest.values())


def _rel_next_page(soup, page_url: str, page: ArchivePlace) -> List[Tuple[str, ArchivePlace]]:
    """The numbered page rel="next" names, for a page that shows no next page
    of its own address. A WordPress list set into another page continues at
    the archive's address: K2 Gold's /investors/news at /news/page/2/, New
    Found Gold's /en/news-releases at /news-releases/page/2/. (On a single
    post rel="next" is the next post, which has no page number.)"""
    for tag in soup.find_all(['link', 'a'], href=True):
        if 'next' not in (tag.get('rel') or []):
            continue
        full = _safe_urljoin(page_url, tag['href'].strip())
        place = _archive_place(full.split('#', 1)[0]) if full else None
        if (place is not None and place.host == page.host and place.chain is not None
                and place.number > page.number):
            return [(full.split('#', 1)[0], place)]
    return []


class _ArchiveWalk:
    """The older pages of the known listing still to be read in one crawl.
    Each entry is (url, place, lenient); a lenient page is asked for its
    next page even when it added nothing itself."""

    def __init__(self, known_urls, first_year: int, last_year: int):
        self.known = [place for place in (_archive_place(u) for u in known_urls if u) if place is not None]
        self.first_year, self.last_year = first_year, last_year
        self.queue = deque()
        self.seen = set()    # places queued or read
        self.read = set()    # places read as older pages
        self.retried = set()  # places asked a second time after a failed load
        self.full = False

    def adopt(self, url: str) -> None:
        """Take `url` as the listing when the crawl was given none: a
        company's first 48-month scrape (2026-11-23; until then only
        `news_url` or the cached address was followed, so a first scrape read
        the first page of its listing and no further). Only while no address
        is known, so a page the sweep guessed never displaces one."""
        place = _archive_place(url)
        if place is not None and not self.known:
            self.known.append(place)
            logger.info(f"[ARCHIVE] no known listing: following the first that gave dated releases, {url}")

    def retry(self, entry) -> None:
        """An older page that failed to load, once more at the back."""
        if entry[1] in self.retried:
            return
        self.retried.add(entry[1])
        self.queue.append(entry)
        logger.info(f"[ARCHIVE] {entry[0]} did not load; asked again after the others")

    def pop(self):
        entry = self.queue.popleft()
        self.read.add(entry[1])
        return entry

    def was_read(self, url: str) -> bool:
        """A guessed pattern that has already been read as an older page."""
        place = _archive_place(url) if self.read else None
        return place is not None and place in self.read

    def _add(self, url: str, place: ArchivePlace, lenient: bool, front: bool) -> None:
        if place in self.seen:
            return
        if len(self.read) + len(self.queue) >= ARCHIVE_PAGES_MAX:
            if not self.full:
                self.full = True
                logger.info(f"[ARCHIVE] {ARCHIVE_PAGES_MAX} older pages is the most one crawl reads; not asked: {url}")
            return
        if not is_safe_url(url):
            return
        self.seen.add(place)
        if front:
            self.queue.appendleft((url, place, lenient))
        else:
            self.queue.append((url, place, lenient))

    def after_page(self, soup, url: str, entry, found_here: bool) -> None:
        """Queue what the page just read leads to. `entry` is the queue
        entry the page came from, None for a page of the sweep."""
        if entry is None:
            place = _archive_place(url)
            if (not found_here or place is None or place.chain is not None or place in self.seen
                    or not any(place[:3] == known[:3] for known in self.known)):
                return
            # The known listing, or a year of it. Its numbered pages are
            # read first: where a listing has both, the years show the same
            # releases again and the numbered run is the one that reaches
            # past the last year linked (Talisker links 2024 to 2026 and has
            # 25 pages).
            self.seen.add(place)
            links = _archive_links(soup, url)
            following = _next_pages(links, place) or _rel_next_page(soup, url, place)
            years = _year_pages(links, place, self.first_year, self.last_year)
            for next_url, next_place in reversed(following):
                self._add(next_url, next_place, False, front=True)
            # A listing with no pages of its own may show only the newest of
            # the year: its year page then adds nothing and its page 2 does.
            for year_url, year_place in years:
                self._add(year_url, year_place, lenient=not following, front=False)
            if following or years:
                logger.info(f"[ARCHIVE] {url}: next page {'yes' if following else 'no'}, "
                            f"years {[p.year for _u, p in years]}")
            return
        _url, place, lenient = entry
        # "?page=1" beside an unnumbered first page is that page again.
        if found_here or lenient or place.number == 1:
            following = _next_pages(_archive_links(soup, url), place) or _rel_next_page(soup, url, place)
            for next_url, next_place in reversed(following):
                self._add(next_url, next_place, False, front=True)


# href="20260210-some-release": a bare, dated slug.
DATED_SLUG_RE = re.compile(r'^20\d{2}[01]\d[0-3]\d-[a-z0-9][a-z0-9-]{8,}/?$', re.IGNORECASE)
# A bare href to the news list or a year of it ("news", "news-2025").
ROOT_NEWS_HREF_RE = re.compile(r'^news(-20\d{2})?/?$', re.IGNORECASE)
# One row is enough: the shape (a bare dated slug around a date element and
# a title element, on a page whose menu links "news" the same way) is not
# met by chance, and with a higher floor a year's list with one or two
# releases in January went back to the generic link pass and its dead URLs.
DATED_SLUG_MIN_ITEMS = 1


def _dated_slug_row_items(soup, news_url: str) -> List[Dict]:
    """News items from rows that are one anchor with a bare dated slug for
    its href, around a date element and a title element. MetalSource Mining
    (a JR X Media site, 2026-11-16):

        <a class="item" href="20260210-metalsource-mining-announces-...">
          <div class="date">Feb 10th, 2026</div>
          <div class="title">Metalsource Mining Announces ...</div></a>

    The site serves the same list at /news and /news-releases/, and every
    href on it is written from the site root (its menu links to "news" and
    "news-2025"). Read at /news-releases/, the links resolved to
    /news-releases/<slug>, a "This release cannot be found" page answered
    with a 200, so 30 releases were stored with dead URLs and no body. The
    hrefs are resolved against the root here, only when the page itself
    links to the news list that way; a list that really lives in a
    directory has no bare link to "news" and is left to the other
    strategies. (The page declares no <base href>; checked 2026-11-16.)"""
    anchors = soup.find_all('a', href=True)
    if not any(ROOT_NEWS_HREF_RE.match(a['href'].strip()) for a in anchors):
        return []
    root = urljoin(news_url, '/')
    items, seen = [], set()
    for a in anchors:
        href = a['href'].strip()
        if not DATED_SLUG_RE.match(href) or href in seen:
            continue
        date_str = _date_inside_link(a)
        title_el = a.find(['div', 'span', 'p', 'h2', 'h3', 'h4'], class_=_has_title_class)
        if date_str and title_el is not None:
            title = re.sub(r'\s+', ' ', title_el.get_text(' ', strip=True))
        else:
            date_str, title = _dated_slug_heading_row(a, href)
        if not date_str or len(title) < 10:
            continue
        seen.add(href)
        url = urljoin(root, href)
        items.append({'title': clean_news_title(title, url), 'url': url, 'date': date_str,
                      'document_type': 'news_release', 'year': date_str[:4]})
    return items if len(items) >= DATED_SLUG_MIN_ITEMS else []


def _dated_slug_heading_row(a, href: str) -> Tuple[Optional[str], str]:
    """(date, headline) for the same site's rows since November 2026:

        <div class="nr-row"><time class="nr-date" datetime="2026-11-24">Nov 24, 2026</time>
          <h3 class="nr-title"><a href="20261124-metalsource-...">Metalsource ...</a></h3>
          <div class="nr-actions"><a class="nr-btn" href="20261124-...">Read</a> ...

    The link in the heading is the headline; the date is the <time> of the
    smallest block around it that holds no other release. With the old
    shape gone, nothing read /news or its year pages (news-2025 to
    news-2022) and the list was stored from /news-releases/, where the bare
    hrefs resolve into a directory: 32 releases, all of 2026 (2026-11-24)."""
    if a.find_parent(['h1', 'h2', 'h3', 'h4', 'h5']) is None:
        return None, ''
    title = re.sub(r'\s+', ' ', a.get_text(' ', strip=True))
    node = a
    for _ in range(4):
        node = node.parent
        if node is None or node.name in ('body', 'html', 'main', 'ul', 'ol', 'table', 'tbody'):
            break
        slugs = {x['href'].strip() for x in node.find_all('a', href=True) if DATED_SLUG_RE.match(x['href'].strip())}
        if slugs != {href}:
            break   # past the row: the block holds another release
        stamped = node.find('time', datetime=True)
        if stamped is not None:
            found = _time_element_date(stamped)
            if found:
                return found, title
    return None, ''


# A directory of the path that is a day: /news/2026-02-20/<slug>,
# /2026/02/20/<slug>/.
_PATH_DAY_RE = re.compile(r'/(20\d{2})([-/])(0[1-9]|1[0-2])\2(0[1-9]|[12]\d|3[01])(?=/)')


def _paths_name_other_days(first: str, second: str) -> bool:
    """Both addresses put the release under a day, and not the same day: two
    releases that share a headline, not one release at two addresses. Rocky
    Shore files each release under its day and reuses headlines ("Closes
    First Tranche of Non-Brokered Private Placement" in September 2025 and
    February 2026); the slug de-duplication kept the first it met of each
    set, and 9 of its 72 releases inside 48 months were read as copies
    (2026-11-25). An address with no day in its path is still a copy of one
    that has."""
    days = []
    for url in (first, second):
        try:
            m = _PATH_DAY_RE.search(urlparse(url).path)
        except ValueError:
            return False
        if not m:
            return False
        days.append((m.group(1), m.group(3), m.group(4)))
    return days[0] != days[1]


def _add_news_item(news_by_url: Dict[str, Dict], news: Dict, cutoff_date: datetime, source: str) -> bool:
    """
    Add news item to collection, preferring items WITH dates over items WITHOUT dates.
    Uses both URL and SLUG deduplication to catch same news with different URL paths.
    Returns True if item was added/updated, False if skipped.
    """
    seen_slugs = _seen_slugs_map()

    # Central quality gate. Every strategy funnels through here, but each one
    # validated titles inline with its own threshold (len < 10, len < 15, or
    # nothing at all), so junk that one strategy rejected another let through:
    # 82 releases titled "Download", 225 titles under 15 characters, and 14
    # rows whose URL was the listing page rather than an article. Enforcing the
    # shared validators at the choke point means a new strategy cannot
    # reintroduce the same class of defect.
    #
    # Furniture comes off first, so a headline is judged (and stored) without
    # "Read →" or a glued category label, and a furniture-only title such as
    # Westward's "News Release — August 6, 2026Read →" fails validation. A
    # separated trailing date comes off only when it is the listing's own
    # date, so a meeting or record date stays in the headline.
    title_date = None
    if news.get("title"):
        news["title"], title_date = strip_title_furniture(news["title"], news.get("date"))
    if not is_valid_news_title(news.get("title")):
        logger.debug("Rejected news item, bad title: %r", news.get("title"))
        return False
    if is_video_title(news.get("title")):
        logger.debug("Rejected news item, a video post: %r", news.get("title"))
        return False
    if not is_valid_news_url(news.get("url")):
        logger.debug("Rejected news item, listing-page URL: %r", news.get("url"))
        return False
    if is_media_coverage_url(news.get("url")):
        logger.debug("Rejected news item, third-party media URL: %r", news.get("url"))
        return False
    if is_non_release_path(news.get("url")):
        logger.debug("Rejected news item, interview/event page: %r", news.get("url"))
        return False
    if asx_announcements.is_announcement_url(news.get("url")) and asx_announcements.is_form(news.get("title")):
        # ASX's own forms are not releases, whichever strategy read the link
        # (asx_announcements.is_announcement_url, 2026-12-09).
        logger.debug("Rejected news item, an ASX form: %r", news.get("title"))
        return False
    if is_gambling_spam(news.get("title"), news.get("url")):
        logger.warning("Rejected news item, gambling spam (compromised site?): %r", news.get("url"))
        return False
    if _is_named_non_release(news.get("url")):
        logger.debug("Rejected news item, the page's own data types it as not a release: %r", news.get("url"))
        return False

    # URL normalization: preserve ID-like query params, strip tracking params
    # PHP sites often use ?content_id=123, ?id=456, ?news_id=789 for unique content
    url = news['url']
    if '?' in url:
        base_url, query_string = url.split('?', 1)
        # Parse query params and keep ID-like ones
        id_params = []
        for param in query_string.split('&'):
            if '=' in param:
                key, value = param.split('=', 1)
                key_lower = key.lower()
                # Keep params that look like content identifiers
                # Whole-token match only: a substring test also kept tracking
                # params (fbclid, gclid, width, slide) in the dedup key,
                # storing the same release once per tracking variant
                if any(part in ID_PARAM_WORDS for part in re.split(r'[^a-z0-9]+', key_lower)):
                    id_params.append(f"{key}={value}")
        # Rebuild URL with only ID params
        if id_params:
            url_norm = f"{base_url.rstrip('/')}?{'&'.join(sorted(id_params))}"
        else:
            url_norm = base_url.rstrip('/')
    else:
        url_norm = url.rstrip('/')

    slug = extract_url_slug(news['url'])

    # A year inferred from today's date loses to a full date in the URL or
    # the headline, and a day/month swap loses to the URL's date. Done here,
    # at the choke point, so every strategy gets it.
    if news.get('date'):
        corrected = reconcile_year_with_url(news['date'], news['url'])
        corrected = reconcile_day_month_with_url(corrected, news['url'])
        corrected = reconcile_year_with_title(corrected, title_date)
        if corrected != news['date']:
            logger.info(f"[{source}] date from URL/headline: {news['date']} -> {corrected} | {news['url'][-60:]}")
            news['date'] = corrected
            news['year'] = corrected[:4]
    elif title_date and reject_if_future(title_date):
        # A date glued to the headline as furniture beats storing nothing:
        # undated items are dropped by every caller. Only glued or leading
        # dates get here; strip_title_furniture never returns a date set off
        # by punctuation without a listing date, because that one is usually
        # the event's ("Meeting to be Held Thursday, June 12, 2026").
        news['date'] = title_date
        news['year'] = title_date[:4]
    else:
        # "October 22 -Headline" over a file named for 2026-10-22.
        dated = date_from_lead_and_url(news.get('title'), news.get('url'))
        if dated:
            news['date'], news['title'] = dated
            news['year'] = dated[0][:4]
            logger.info(f"[{source}] date from the link's month and day and its file name: "
                        f"{dated[0]} | {news['url'][-60:]}")

    # Check date range first
    if news.get('date'):
        try:
            parsed_date = datetime.strptime(news['date'], '%Y-%m-%d')
            _note_dated_read()
            if parsed_date < cutoff_date:
                # An ambiguous numeric date whose other reading is inside the
                # window is kept for now: resolve_ambiguous_dates reads the
                # crawl's dates in the site's own order only after every
                # strategy has run, and until 2026-11-23 the first reading
                # was cut here before it could be flipped (only the Joomla
                # list checked its page's order itself). crawl_news_releases
                # drops it after the resolve if the date it ends on is still
                # before `cutoff`.
                alternate = getattr(news['date'], 'alternate', None)
                if not (alternate and reject_if_future(alternate)
                        and datetime.strptime(alternate, '%Y-%m-%d') >= cutoff_date):
                    return False
                news[AMBIGUOUS_CUTOFF_KEY] = cutoff_date.strftime('%Y-%m-%d')
            else:
                _note_dated_seen(parsed_date)
        except (ValueError, TypeError):
            # Not a real YYYY-MM-DD string — drop the date rather than store garbage
            news['date'] = None
            news['year'] = None

    # SLUG DEDUPLICATION: Check if we've seen this slug before with a different URL
    # This catches cases like:
    #   /news/20260112-article vs /news/2026/20260112-article vs /press-releases/2026/20260112-article
    # Exclude generic page names that don't uniquely identify content (Q4 CMS uses default.aspx)
    # A bare script name (article.aspx with no id param) names the template, not
    # the release: is_script_slug skips it, or the site collapses to one row.
    generic_slugs = {'default.aspx', 'index.html', 'index.php', 'index.htm', 'news.aspx', 'default.asp'}
    if slug and len(slug) > 10 and slug.lower() not in generic_slugs and not is_script_slug(slug):
        if (slug in seen_slugs and seen_slugs[slug] != url_norm
                and not _paths_name_other_days(seen_slugs[slug], url_norm)):
            # Same slug, different URL - skip this duplicate
            return False
        seen_slugs[slug] = url_norm

    # If URL not seen yet, add it
    if url_norm not in news_by_url:
        news_by_url[url_norm] = news
        logger.info(f"[{source}] {news['title'][:50]}... | {news.get('date', 'no date')}")
        return True

    # URL already exists - update if new item has date and existing doesn't
    existing = news_by_url[url_norm]
    if news.get('date') and not existing.get('date'):
        news_by_url[url_norm] = news
        logger.info(f"[{source}] UPDATED with date: {news['title'][:50]}... | {news.get('date')}")
        return True

    return False


# The WordPress REST list is read 100 posts a page, and older pages only
# while the page before was full and ended inside the crawl's window.
WP_API_PAGE_SIZE = 100
WP_API_MAX_PAGES = 5
_LANGUAGE_DIR_RE = re.compile(r'^/(en)(?:/|$)', re.IGNORECASE)


def _language_dir(*addresses) -> str:
    """'en' when one of a company's known addresses sits under /en/, else ''.

    A bilingual WordPress site (WPML) keeps its second language in a
    directory, REST API included: midlandexploration.com/wp-json lists the
    French posts and /en/wp-json the English ones. Until 2026-11-24 only the
    root API was asked, so Midland's English archive was never read (its
    listing prints no dates) and a history crawl stored French headlines the
    language check did not know."""
    for address in addresses:
        if not address:
            continue
        m = _LANGUAGE_DIR_RE.match(urlparse(address).path or '')
        if m:
            return m.group(1).lower()
    return ''


def _posts_under(posts, language: str) -> bool:
    """Most posts of a WordPress API answer live under /<language>/."""
    paths = [urlparse(str(p.get('link') or '')).path.lower() for p in posts if isinstance(p, dict)]
    if not paths:
        return False
    return sum(1 for path in paths if path.startswith(f'/{language}/')) * 2 > len(paths)


def _same_headlines(posts, other_posts) -> bool:
    """Two WordPress API answers carry the same posts: a third or more of
    the shorter list's headlines are in the other."""
    def headlines(items):
        found = set()
        for p in items:
            title = p.get('title') if isinstance(p, dict) else None
            text = title.get('rendered', '') if isinstance(title, dict) else str(title or '')
            text = ' '.join(html.unescape(text).lower().split())
            if text:
                found.add(text)
        return found

    a, b = headlines(posts), headlines(other_posts)
    if not a or not b:
        return False
    return len(a & b) * 3 >= min(len(a), len(b))


def _oldest_post_inside(posts, cutoff_date: datetime) -> bool:
    """The last post of a page (the API lists newest first) is inside the window."""
    try:
        return datetime.strptime(str(posts[-1].get('date') or '')[:10], '%Y-%m-%d') >= cutoff_date
    except (ValueError, AttributeError, IndexError, TypeError):
        return False


async def _wp_api_page(http_session, api_url: str):
    """One page of a WordPress REST list: (posts, HTTP status). posts is None
    unless the answer is a non-empty JSON list of posts (title, link, date)."""
    async with http_session.get(
        api_url,
        headers={
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (compatible; NewsBot/1.0)"
        },
    ) as response:
        if response.status != 200:
            return None, response.status
        if 'application/json' not in response.headers.get('Content-Type', ''):
            return None, response.status
        data = await _read_json_capped(response)
    if not isinstance(data, list) or len(data) == 0:
        return None, 200
    first_post = data[0]
    if not isinstance(first_post, dict) or any(key not in first_post for key in ('title', 'link', 'date')):
        return None, 200
    return data, 200


async def _wp_api_posts(http_session, api_url: str, base_url: str, language: str, cutoff_date: datetime):
    """Every post a WordPress REST endpoint lists inside the window:
    (posts, HTTP status of the first page, the address read).

    The site's /<language>/ API replaces the root one when the root lists
    the other language's posts and the directory's lists its own. Older
    pages are asked for while the page before was full and its oldest post
    is inside the window: the first 100 posts of Midland's English API end
    in January 2023 and a 48-month crawl wants November 2022."""
    posts, status = await _wp_api_page(http_session, api_url)
    if not posts:
        return None, status, api_url
    if language and not _posts_under(posts, language):
        language_url = api_url.replace(f"{base_url}/wp-json/", f"{base_url}/{language}/wp-json/", 1)
        try:
            language_posts, _ = await _wp_api_page(http_session, language_url)
        except Exception as e:
            logger.debug(f"WordPress /{language}/ API check failed ({language_url}): {e}")
            language_posts = None
        # Another language's posts, not the same ones under a second address:
        # a site that serves its English posts at / and at /en/ alike keeps
        # the addresses its releases are stored under.
        if (language_posts and _posts_under(language_posts, language)
                and not _same_headlines(posts, language_posts)):
            logger.info(f"[WORDPRESS] {language_url}: the /{language}/ posts are read, "
                        f"not the site's other language")
            posts, api_url = language_posts, language_url
    page, last = 1, posts
    while (len(last) >= WP_API_PAGE_SIZE and page < WP_API_MAX_PAGES
           and _oldest_post_inside(last, cutoff_date)):
        page += 1
        try:
            last, _ = await _wp_api_page(http_session, f"{api_url}&page={page}")
        except Exception as e:
            logger.debug(f"WordPress API page {page} failed ({api_url}): {e}")
            break
        if not last:
            break
        logger.info(f"[WORDPRESS] {api_url}&page={page}: {len(last)} older posts")
        posts = posts + last
    return posts, 200, api_url


# A WordPress category that holds commentary, interviews or media, never the
# company's releases: Purepoint files a weekly "Uranium Spotlight Podcast"
# (47 of its newest 100 posts), "Uranium Spotlight Briefing", and the
# interviews it reposts under "Proactive Investors" and "Crux Investor"
# beside its releases ("News", "Corporate News" or a project's name), and
# its posts endpoint lists them all. Neither "Media" nor "Blog" is here:
# some companies file their releases under such a name. Nor "Video": on the
# 2026-12-03 survey of the 93 WordPress APIs the crawl reads, Peruvian
# Metals' 2022 production releases, a Waratah acquisition and an Appia drill
# programme sat under "Videos" alone; the matches kept were Orosur's
# interviews and webinars, the "In the News" of Brunswick, Camino, Nuvau and
# FC Graphite, all interviews or press articles.
_COMMENTARY_CATEGORY_RE = re.compile(
    r'podcast|briefing|interview|webinar|webcast|proactive|crux|in the news|media coverage|commentary',
    re.IGNORECASE)


async def _wp_commentary_categories(http_session, api_url: str, posts) -> Dict[int, str]:
    """{id: name} of the categories the posts are filed under whose name is
    commentary (_COMMENTARY_CATEGORY_RE); {} when the posts name fewer than
    two categories, or the names cannot be had. One request a crawl."""
    ids = sorted({c for p in posts if isinstance(p, dict) for c in (p.get('categories') or [])
                  if isinstance(c, int)})
    if len(ids) < 2:
        return {}
    root = api_url.split('/wp-json/', 1)[0]
    names_url = f"{root}/wp-json/wp/v2/categories?include={','.join(map(str, ids[:100]))}&per_page=100"
    try:
        async with http_session.get(names_url, headers={"Accept": "application/json",
                                                        "User-Agent": "Mozilla/5.0 (compatible; NewsBot/1.0)"}) as response:
            if response.status != 200 or 'json' not in response.headers.get('Content-Type', ''):
                return {}
            data = await _read_json_capped(response)
    except Exception as e:
        logger.debug(f"WordPress categories read failed ({names_url}): {e}")
        return {}
    if not isinstance(data, list):
        return {}
    return {c['id']: str(c.get('name') or '') for c in data
            if isinstance(c, dict) and isinstance(c.get('id'), int)
            and _COMMENTARY_CATEGORY_RE.search(html.unescape(str(c.get('name') or '')))}


def _only_commentary(post, commentary: Dict[int, str]) -> bool:
    """The post is filed under commentary categories and nothing else."""
    categories = [c for c in (post.get('categories') or []) if isinstance(c, int)]
    return bool(commentary) and bool(categories) and all(c in commentary for c in categories)


# A post's body below this many characters of text says too little to call
# two posts the same (page-builder sites give an empty `content`).
WP_REPOST_MIN_CHARS = 200


def _wp_post_text(post, field: str) -> str:
    raw = post.get(field)
    raw = raw.get('rendered', '') if isinstance(raw, dict) else str(raw or '')
    return ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', raw)).split()).lower()


def _wp_repost_copies(posts) -> Set[str]:
    """Links of posts that repeat an earlier post of the same list: the same
    headline and the same body. NexGold's site republished two posts of July
    2026 (equity grants, Goldboro drill results) 30 times under slugs -5 to
    -18, dated July 17 to August 6, and a C$10M closing and three other
    releases the same way; its posts endpoint lists every copy, and the
    store's same-headline match spans three days, so a history crawl stored
    them as releases (deleted 2026-12-03). The earliest post of each group
    is the release. A reused headline over another body (Grizzly's five
    "Announces Private Placement") is another release and stays."""
    groups: Dict[tuple, list] = {}
    for post in posts or []:
        if not isinstance(post, dict) or not post.get('link'):
            continue
        body = _wp_post_text(post, 'content')
        if len(body) < WP_REPOST_MIN_CHARS:
            continue
        key = (_wp_post_text(post, 'title'), hashlib.sha1(body.encode('utf-8')).hexdigest())
        groups.setdefault(key, []).append(post)
    copies: Set[str] = set()
    for group in groups.values():
        if len(group) < 2:
            continue
        group.sort(key=lambda p: (str(p.get('date') or ''), str(p.get('link'))))
        copies.update(str(p['link']) for p in group[1:])
    return copies


def _news_browser_config(proxy_url: str = '') -> BrowserConfig:
    """The browser for one company's news crawl. crawl_html_news_pages starts
    and closes it, no other company shares the process, so the company's
    egress proxy goes on the browser itself (Playwright's launch proxy, with
    its credentials) and every page load of the crawl uses it."""
    proxy = crawl4ai_proxy_config(proxy_url)
    if proxy is None:
        return BrowserConfig(headless=True, verbose=False)
    return BrowserConfig(headless=True, verbose=False, proxy_config=proxy)


async def crawl_html_news_pages(url: str, months: int = 6, custom_news_url: str = None, cached_news_url: str = None,
                                proxy_url: str = '', thorough: bool = False) -> tuple:
    """
    Crawl HTML news pages from a company website.
    Supports: external news wires, multiple date formats, various HTML layouts.

    Args:
        url: Company website URL
        months: Number of months to look back
        custom_news_url: Optional custom news page URL for sites with non-standard patterns
                        (e.g., /en/puma-news/ instead of /en/news/)
        cached_news_url: Optional previously successful URL to try first (auto-cached)
        proxy_url: The company's egress proxy URL or '' (see crawl_news_releases)
        thorough: A crawl for a company's history (the 48-month scrape). The
                  cached URL is the first page that once found news: nobody
                  chose it, it may be one year of a listing, and the site
                  may keep releases elsewhere. Its older pages are read, on
                  their own time, and the sweep then runs in full: neither
                  the cached page nor a WordPress API answer (the newest
                  100 posts) ends it. Ending the sweep once the page was
                  current and its older pages were read was tried on 26
                  companies on 2026-11-23: Garibaldi lost two dated PDFs
                  that only the sweep's other pages link.

    Returns:
        Tuple of (List of news releases, successful_url or None)
    """
    _seen_slugs.set({})  # Fresh slug tracker for this crawl (this task's context only)
    _non_release_urls.set(set())
    _duda_read.set(set())
    _qmod_read.set(set())
    _q4_read.set(set())
    _irm_read.set(set())
    _irm_requests.set([0])
    _webapi_read.set(set())
    _irtools_read.set(set())
    _dated_seen.set([0, 0])
    _dated_read.set([0])

    news_by_url: Dict[str, Dict] = {}  # Map URL -> news item (prefer items with dates)
    successful_news_url = None  # Track which URL pattern found news
    # The cached listing loaded and listed a release of the last
    # CACHED_FRESH_DAYS, whether or not a feed or the WordPress API had
    # supplied it first: it is handed back as the crawl's address, so the
    # scrape tasks keep it. Until
    # 2026-11-23 the first page to ADD a release won, and where the cached
    # page added nothing new a later guess replaced it (Erdene's home page,
    # Fitzroy's and Legacy's /news/all, which answers 404).
    cached_still_lists = False
    # Raw item count returned by a structured source (WordPress REST, Strapi,
    # RSS) before the date cutoff trims it. Used only to confirm that the
    # cached URL is redundant -- never to skip it. See the [UNION-EXIT] check.
    structured_api_items = 0
    cutoff_date = datetime.now() - timedelta(days=months * 30)
    # Rows one page's list is read to. The daily crawl's three months never
    # need more than the first 50; a crawl for a company's history does:
    # Troilus keeps all its years in one document behind tabs (240 rows,
    # 2018 to 2026), the reader stopped at the 50th, and the 48-month scrape
    # stored nothing before 2024 (2026-11-25). Rows before the window are
    # dropped by the shared gate either way.
    row_cap = ROW_CAP_DAILY if months <= 6 else ROW_CAP_HISTORY

    browser_config = _news_browser_config(proxy_url)
    # The structured sources (WordPress REST, RSS, Strapi) are read with
    # aiohttp: the same proxy, credentials split off the URL as aiohttp wants.
    http_proxy, http_proxy_auth = aiohttp_proxy(proxy_url)

    # Fast config for daily news scraping - no delays, short timeout
    # The slow config (5s delay, networkidle) caused 2+ hour scrapes
    # page_timeout=15000 (15 seconds) prevents slow/unreachable sites from blocking
    # (default was 60000ms which caused 300+ second scrapes when multiple URLs timed out)
    crawler_config = CrawlerRunConfig(
        cache_mode="bypass",
        page_timeout=15000,  # 15 seconds max per URL (was 60s default)
    )
    # The known page read again, given time to draw its list (LATE-LIST).
    late_config = CrawlerRunConfig(
        cache_mode="bypass",
        page_timeout=LATE_LIST_TIMEOUT_MS,
        wait_until="load",
        delay_before_return_html=LATE_LIST_DELAY_S,
    )

    # Track scrape start time for time-based early exit
    scrape_start_time = datetime.now()

    pacer = _HostPacer()
    async with AsyncWebCrawler(config=browser_config) as raw_crawler, \
            aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15),
                                  proxy=http_proxy, proxy_auth=http_proxy_auth,
                                  trace_configs=[pacer.trace_config()]) as http_session:
        crawler = _PacedCrawler(raw_crawler, pacer)
        current_year = datetime.now().year

        # Normalize URL - remove trailing slashes to avoid double slashes
        url = url.rstrip('/')

        # Extract domain for WordPress subdomain check (Angkor pattern)
        from urllib.parse import urlparse
        parsed_url = urlparse(url)
        domain = parsed_url.netloc.replace('www.', '')

        # A WP Engine site: paced, and only WordPress is probed (WP_ENGINE_GAP_S).
        wordpress_host = await _on_wp_engine(parsed_url.hostname or '')
        if wordpress_host:
            pacer.add(parsed_url.hostname)
            for known in (custom_news_url, cached_news_url):
                if known:
                    pacer.add(urlparse(known).hostname or '')
            logger.info(f"[WP-ENGINE] {parsed_url.hostname}: requests {WP_ENGINE_GAP_S:g} s apart, "
                        f"no probes for other CMSs")

        # ============================================================
        # SPECIAL CASE: ASP.NET Evergreen CMS (Harvest Gold pattern)
        # These sites use JavaScript year selectors that require interaction
        # Check for /news/default.aspx pattern
        # Use the base domain (scheme + netloc) not the full URL which might include paths
        # ============================================================
        base_url = f"{parsed_url.scheme}://{parsed_url.netloc}"

        # SSRF protection: Validate base URL before making any requests
        if not is_safe_url(base_url):
            logger.warning(f"[SSRF] Blocked unsafe URL: {base_url}")
            return list(news_by_url.values()), None

        # The company's known news page is asked for before anything else,
        # and the pattern loop below reads this answer instead of asking
        # again. The fixed probes that follow (three .aspx pages, six
        # WordPress endpoints, Strapi, the Wix feeds, the investors page)
        # are a dozen requests in ten seconds, and a host that rate-limits
        # answered the news page, asked after them, with 429: Magma Silver,
        # Prismo, Golden Pursuit and Carolina Rush stored nothing for months
        # while each page answered a lone request (2026-11-19). The cached
        # address too, when no news_url is set (2026-11-24): the WP Engine
        # sites that answered 429 had a cached address only.
        prefetched_pages = {}
        known_first = custom_news_url or cached_news_url
        if known_first and is_safe_url(known_first.rstrip('/')):
            first_url = known_first.rstrip('/')
            try:
                first_result = await crawler.arun(url=first_url, config=crawler_config)
                if first_result.success:
                    prefetched_pages[first_url] = first_result
                    logger.info(f"[{'CUSTOM' if custom_news_url else 'CACHED'}-URL] Read the known news page "
                                f"first: {first_url}")
            except Exception as e:
                logger.debug(f"Known news page first read failed ({first_url}): {e}")

        aspx_news_urls = [
            f'{base_url}/news/default.aspx',
            f'{base_url}/news/news.aspx',
            f'{base_url}/news-releases/default.aspx',
        ]

        for aspx_url in ([] if wordpress_host else aspx_news_urls):
            try:
                # First check if the page exists and has Evergreen structure
                result = await crawler.arun(url=aspx_url, config=crawler_config)
                if not result.success:
                    continue

                soup = BeautifulSoup(result.html, 'html.parser')

                # Check for Evergreen year selector
                year_select = soup.select_one('select.evergreen-dropdown')
                if not year_select:
                    continue

                logger.info(f"[ASPX] Found Evergreen CMS page: {aspx_url}")

                # Get available years from the dropdown
                years = [opt.get('value') for opt in year_select.select('option') if opt.get('value')]
                # Only process recent years (within the cutoff window)
                cutoff_year = (datetime.now() - timedelta(days=months * 30)).year
                # A dropdown value is site-controlled text ("all", "2026-archive"); int() on it raised. (2026-10-24)
                years_to_check = [y for y in years if y and y.strip().isdigit() and int(y) >= cutoff_year][:3]  # Max 3 years

                for year in years_to_check:
                    try:
                        # Use JavaScript to select the year and get the content
                        js_code = f'''
                        const select = document.querySelector("select.evergreen-dropdown");
                        if (select) {{
                            select.value = "{year}";
                            select.dispatchEvent(new Event("change", {{ bubbles: true }}));
                        }}
                        await new Promise(r => setTimeout(r, 2000));
                        '''

                        year_config = CrawlerRunConfig(
                            cache_mode="bypass",
                            js_code=js_code,
                            wait_until="networkidle",
                            page_timeout=30000
                        )

                        year_result = await crawler.arun(url=aspx_url, config=year_config)
                        if not year_result.success:
                            continue

                        year_soup = BeautifulSoup(year_result.html, 'html.parser')

                        # Extract news items from Evergreen structure
                        for item in year_soup.select('.evergreen-news-item, .evergreen-item'):
                            try:
                                # Get date
                                date_elem = item.select_one('.evergreen-news-date, .evergreen-item-date-time')
                                date_str = None
                                if date_elem:
                                    date_str = parse_date_standalone(date_elem.get_text(strip=True))

                                # Get title and link
                                link = item.select_one('.evergreen-news-headline-link, .evergreen-item-title, a[href*="/news/"]')
                                if not link:
                                    continue

                                title = link.get_text(strip=True)
                                href = link.get('href', '')

                                if not title or len(title) < 15:
                                    continue

                                # Build full URL
                                if href and not href.startswith('http'):
                                    href = urljoin(aspx_url, href)

                                news = {
                                    'title': clean_news_title(title, href),
                                    'url': href,
                                    'date': date_str,
                                    'document_type': 'news_release',
                                    'year': date_str[:4] if date_str else year
                                }
                                _add_news_item(news_by_url, news, cutoff_date, f"ASPX-{year}")
                            except Exception as e:
                                logger.debug(f"Skipping malformed ASPX news item: {e}")
                                continue  # Skip malformed item, continue with next

                        logger.info(f"[ASPX] Processed year {year}")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next
            except Exception as e:
                logger.debug(f"Skipping failed pattern: {e}")
                continue  # Skip failed pattern, try next

        # ============================================================
        # SPECIAL CASE: BrighterIR (Orosur, UK-listed companies)
        # These sites use BrighterIR iframe widgets for news
        # News is loaded via AJAX from polaris.brighterir.com API
        # ============================================================
        try:
            # Bound before the skip: the sweep's year-page and month parsing
            # further down this function use `regex` too.
            import re as regex
            if wordpress_host:
                raise _SkippedOnWordPressHost()   # four browser loads, never a WP Engine site

            # Check homepage and investor pages for BrighterIR iframe
            brighter_pages = [
                f'{base_url}/',
                f'{base_url}/investors/',
                f'{base_url}/investors/news/',
                f'{base_url}/investors/regulatory-news-alerts/',
            ]

            brighter_slug = None
            for page_url in brighter_pages:
                try:
                    result = await crawler.arun(url=page_url, config=crawler_config)
                    if not result.success:
                        continue

                    # Look for BrighterIR iframe
                    # Pattern: polaris.brighterir.com/public/{slug}/news/rns
                    match = regex.search(r'polaris\.brighterir\.com/public/([^/]+)/news', result.html)
                    if match:
                        brighter_slug = match.group(1)
                        logger.info(f"[BRIGHTERIR] Found BrighterIR widget: {brighter_slug}")
                        break
                except Exception:
                    continue

            if brighter_slug:
                # Fetch news from BrighterIR API
                # Fetch large page to get recent news (API returns in default order, we filter by cutoff)
                api_url = f"https://polaris.brighterir.com/public/{brighter_slug}/news/rns?draw=1&start=0&length=500"
                async with http_session.get(
                    api_url,
                    headers={
                        "X-Requested-With": "XMLHttpRequest",
                        "Accept": "application/json"
                    },
                ) as response:
                        if response.status == 200:
                            data = await _read_json_capped(response)
                            items_found = 0
                            for item in data.get('data', []):
                                try:
                                    # Parse headline - extract title and URL from HTML
                                    headline_html = item.get('headline', '')
                                    headline_match = regex.search(r'href="([^"]+)"[^>]*>([^<]+)</a>', headline_html)
                                    if not headline_match:
                                        continue

                                    news_url = headline_match.group(1)
                                    # Every entity, not a hand-picked two
                                    title = html.unescape(headline_match.group(2)).strip()

                                    if not title or len(title) < 15:
                                        continue

                                    # Parse timestamp - format: <time datetime="2020-04-14">
                                    timestamp_html = item.get('timestamp', '')
                                    date_match = regex.search(r'datetime="(\d{4}-\d{2}-\d{2})"', timestamp_html)
                                    date_str = date_match.group(1) if date_match else None

                                    news = {
                                        'title': clean_news_title(title, news_url),
                                        'url': news_url,
                                        'date': date_str,
                                        'document_type': 'news_release',
                                        'year': date_str[:4] if date_str else None
                                    }
                                    _add_news_item(news_by_url, news, cutoff_date, "BRIGHTERIR")
                                    items_found += 1
                                except Exception as e:
                                    logger.debug(f"Skipping malformed BrighterIR item: {e}")
                                    continue

                            logger.info(f"[BRIGHTERIR] Found {items_found} news items from API")
        except Exception as e:
            logger.debug(f"BrighterIR extraction failed: {e}")

        # ============================================================
        # SPECIAL CASE: WordPress REST API (Silvercorp Metals, North Peak, etc.)
        # Many mining sites use WordPress with REST API enabled
        # News is available via /wp-json/wp/v2/posts endpoint
        # ENHANCED: Also check custom post types like press-release (North Peak)
        # This is MUCH more reliable than HTML scraping for WP sites
        # that use JavaScript to render content (Beaver Builder, etc.)
        # ============================================================
        try:
            # Try WordPress REST API endpoints - custom post types first, standard posts last
            wp_endpoints = [
                f"{base_url}/wp-json/wp/v2/press-release?per_page=100",  # North Peak, etc.
                f"{base_url}/wp-json/wp/v2/press-releases?per_page=100",  # Alternative naming
                f"{base_url}/wp-json/wp/v2/news-release?per_page=100",
                f"{base_url}/wp-json/wp/v2/news-releases?per_page=100",
                f"{base_url}/wp-json/wp/v2/news?per_page=100",
                f"{base_url}/wp-json/wp/v2/posts?per_page=100",  # Standard posts (last - often blog/media)
            ]

            # The directory the company's known address sits under ('en'): a
            # bilingual site's API there lists the English posts.
            wp_language = _language_dir(custom_news_url, cached_news_url, url)

            wp_items_total = 0
            for wp_api_url in wp_endpoints:
                # Stop checking more endpoints if we already found press releases
                # (avoids mixing blog posts with press releases)
                if wp_items_total >= 10:
                    break

                try:
                    data, wp_status, wp_api_url = await _wp_api_posts(
                        http_session, wp_api_url, base_url, wp_language, cutoff_date)
                    if wp_status == 429:
                        # Rate-limited: five more endpoints only extend it.
                        logger.info(f"[WORDPRESS] {base_url} answered 429, not trying further endpoints")
                        break
                    if not data:
                        continue

                    # Spam filter keywords - skip posts with these in title
                    # (some WordPress sites have compromised databases)
                    spam_keywords = ['casino', 'poker', 'gambling', 'slot', 'bitcoin',
                                    'freispiele', 'giros', 'spins', 'ruleta', 'tragamonedas',
                                    'spielautomat', 'jackpot slot', 'betting', 'sportsbook']

                    items_found = 0
                    spam_count = 0
                    commentary = await _wp_commentary_categories(http_session, wp_api_url, data)
                    named = _non_release_urls.get()
                    if named is None:
                        named = set()
                        _non_release_urls.set(named)
                    commentary_count = 0
                    # The same post published again under a -N slug: the
                    # earliest is the release (_wp_repost_copies).
                    reposts = _wp_repost_copies(data)
                    for post in data:
                        try:
                            if post.get('link') and str(post['link']) in reposts:
                                named.add(str(post['link']).split('#', 1)[0].rstrip('/'))
                                continue
                            # A post filed only under a podcast, briefing or
                            # interview category is not a release, and no
                            # other strategy of this crawl stores its address.
                            if _only_commentary(post, commentary):
                                commentary_count += 1
                                if post.get('link'):
                                    named.add(str(post['link']).split('#', 1)[0].rstrip('/'))
                                continue
                            # Extract title (may contain HTML entities)
                            title_obj = post.get('title', {})
                            title = title_obj.get('rendered', '') if isinstance(title_obj, dict) else str(title_obj)
                            # The REST API gives the title as HTML: decode every
                            # entity (a hand-written list missed '&#038;' and left
                            # 115 titles with one by 2026-10-03).
                            title = html.unescape(title)

                            if not title or len(title) < 15:
                                continue

                            # Skip spam content
                            title_lower = title.lower()
                            if any(spam in title_lower for spam in spam_keywords):
                                spam_count += 1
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
                                'title': clean_news_title(title, news_url),
                                'url': news_url,
                                'date': date_str,
                                'document_type': 'news_release',
                                'year': date_str[:4] if date_str else None
                            }
                            _add_news_item(news_by_url, news, cutoff_date, "WORDPRESS-API")
                            items_found += 1
                        except Exception as e:
                            logger.debug(f"Skipping malformed WordPress post: {e}")
                            continue

                    if reposts:
                        logger.info(f"[WP-REPOST] {len(reposts)} posts repeating an earlier post's headline "
                                    f"and text left out: {wp_api_url}")
                    if commentary_count:
                        logger.info(f"[WP-COMMENTARY] {commentary_count} posts filed only under "
                                    f"{', '.join(sorted(set(commentary.values())))} left out: {wp_api_url}")
                    if items_found > 0:
                        if spam_count > 0:
                            logger.info(f"[WORDPRESS] Filtered {spam_count} spam posts")
                        logger.info(f"[WORDPRESS] Found {items_found} news items from {wp_api_url}")
                        wp_items_total += items_found
                except aiohttp.ClientError:
                    continue  # Endpoint doesn't exist or failed
                except Exception as e:
                    logger.debug(f"WordPress endpoint check failed ({wp_api_url}): {e}")
                    continue

            if wp_items_total > 0:
                logger.info(f"[WORDPRESS] Total: {wp_items_total} news items from REST API")
                structured_api_items = max(structured_api_items, wp_items_total)
        except Exception as e:
            logger.debug(f"WordPress REST API extraction failed: {e}")

        # ============================================================
        # SPECIAL CASE: Strapi CMS API (Q-Gold, React-based sites)
        # Some mining sites use Strapi headless CMS with React frontend
        # News is available via /api/news endpoint as JSON
        # ============================================================
        try:
            if wordpress_host:
                raise _SkippedOnWordPressHost()
            # Try Strapi API endpoint
            strapi_api_url = f"{base_url}/api/news"
            logger.info(f"[STRAPI] Checking Strapi CMS API: {strapi_api_url}")

            items_found, answered = 0, False
            for page_number in range(1, STRAPI_MAX_PAGES + 1):
                async with http_session.get(
                    _strapi_page_url(strapi_api_url, page_number),
                    headers={
                        "Accept": "application/json",
                        "User-Agent": "Mozilla/5.0 (compatible; NewsBot/1.0)"
                    },
                ) as response:
                    if response.status != 200 or 'application/json' not in response.headers.get('Content-Type', ''):
                        break
                    data = await _read_json_capped(response)
                answered = True
                rows = _strapi_news_items(data, base_url)
                for news in rows:
                    _add_news_item(news_by_url, news, cutoff_date, "STRAPI-API")
                items_found += len(rows)
                if not rows or page_number >= _strapi_page_count(data):
                    break
            if answered:
                logger.info(f"[STRAPI] Found {items_found} news items from Strapi API")
        except Exception as e:
            logger.debug(f"Strapi CMS API extraction failed: {e}")

        # ============================================================
        # SPECIAL CASE: Wix Sites with RSS Feed
        # Wix sites render content with JavaScript, making HTML scraping difficult
        # However, Wix blogs have a standard RSS feed at /blog-feed.xml
        # This RSS feed contains all blog posts with proper dates and URLs
        # ============================================================
        try:
            if wordpress_host:
                raise _SkippedOnWordPressHost()
            if SafeET is None:
                raise RuntimeError("defusedxml missing; not parsing third-party RSS with the stdlib parser")

            # Try Wix RSS feed endpoint
            wix_rss_url = f"{base_url}/blog-feed.xml"
            logger.info(f"[WIX-RSS] Checking Wix RSS feed: {wix_rss_url}")

            async with http_session.get(
                wix_rss_url,
                headers={
                    "Accept": "application/rss+xml, application/xml, text/xml",
                    "User-Agent": "Mozilla/5.0 (compatible; NewsBot/1.0)"
                },
            ) as response:
                if response.status == 200:
                    content_type = response.headers.get('Content-Type', '')
                    if 'xml' in content_type:
                        xml_content = await _read_text_capped(response)
                        # Parse RSS XML (defusedxml: no entity expansion, no DTD fetch)
                        root = SafeET.fromstring(xml_content)
                        channel = root.find('channel')
                        if channel is not None:
                            items_found = 0
                            for item in channel.findall('item'):
                                try:
                                    title_elem = item.find('title')
                                    link_elem = item.find('link')
                                    pubdate_elem = item.find('pubDate')

                                    if title_elem is None or link_elem is None:
                                        continue

                                    title = title_elem.text or ''
                                    # Clean CDATA wrapper if present
                                    title = title.strip()
                                    if not title or len(title) < 15:
                                        continue

                                    news_url = link_elem.text or ''
                                    if not news_url:
                                        continue

                                    # Parse pubDate (format: "Thu, 22 Jan 2026 12:03:27 GMT")
                                    date_str = None
                                    if pubdate_elem is not None and pubdate_elem.text:
                                        try:
                                            from email.utils import parsedate_to_datetime
                                            dt = parsedate_to_datetime(pubdate_elem.text)
                                            date_str = dt.strftime('%Y-%m-%d')
                                        except Exception:
                                            # Try to parse manually
                                            pubdate_text = pubdate_elem.text
                                            date_match = re.search(r'(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(\d{4})', pubdate_text)
                                            if date_match:
                                                day = date_match.group(1).zfill(2)
                                                month = MONTH_MAP.get(date_match.group(2).lower(), '01')
                                                year = date_match.group(3)
                                                date_str = f"{year}-{month}-{day}"

                                    news = {
                                        'title': clean_news_title(title, news_url),
                                        'url': news_url,
                                        'date': date_str,
                                        'document_type': 'news_release',
                                        'year': date_str[:4] if date_str else None
                                    }
                                    _add_news_item(news_by_url, news, cutoff_date, "WIX-RSS")
                                    items_found += 1
                                except Exception as e:
                                    logger.debug(f"Skipping malformed Wix RSS item: {e}")
                                    continue

                            logger.info(f"[WIX-RSS] Found {items_found} news items from RSS feed")
        except Exception as e:
            logger.debug(f"Wix RSS feed extraction failed: {e}")

        # ============================================================
        # SPECIAL CASE: Wix Sites without RSS (Red Canyon pattern)
        # Some Wix sites don't have RSS but use /news/ page with posts
        # Posts have URLs like /news/article-slug and dates as "Jan 26, 2026"
        # ============================================================
        try:
            if wordpress_host:
                raise _SkippedOnWordPressHost()
            wix_news_url = f"{base_url}/news"
            logger.info(f"[WIX-HTML] Checking Wix news page: {wix_news_url}")

            wix_result = await crawler.arun(url=wix_news_url, config=crawler_config)
            if wix_result.success:
                wix_soup = BeautifulSoup(wix_result.html, 'html.parser')

                # Check if this looks like a Wix site
                is_wix = 'wix' in wix_result.html.lower() or 'parastorage' in wix_result.html.lower()

                if is_wix:
                    # Find all news links (Wix uses /news/slug pattern)
                    news_links = []
                    for a in wix_soup.find_all('a', href=True):
                        href = a.get('href', '')
                        # Normalize URL
                        if href.startswith('/'):
                            href = urljoin(base_url, href)
                        # Check for news article pattern - look for /news/ followed by a slug
                        # Skip bare /news or /news/ links
                        if '/news/' in href:
                            # Extract path after /news/
                            news_idx = href.find('/news/')
                            path_after_news = href[news_idx + 6:].rstrip('/')
                            # Must have a slug (not empty)
                            if path_after_news and path_after_news != 'news':
                                text = a.get_text(strip=True)
                                # If text is generic like "Read More", extract title from URL slug
                                if not text or text.lower() in ['read more', 'news', 'more', 'view']:
                                    # Extract title from URL slug
                                    slug = path_after_news.split('?')[0].split('#')[0]
                                    text = slug.replace('-', ' ').replace('%20', ' ').title()
                                if text and len(text) > 5:
                                    news_links.append({'url': href, 'title': text})

                    # Find all dates in span elements (format: "Jan 26, 2026")
                    dates_found = []
                    date_pattern = re.compile(r'(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* (\d{1,2}),? (\d{4})')
                    for span in wix_soup.find_all('span'):
                        text = span.get_text(strip=True)
                        match = date_pattern.match(text)
                        if match:
                            month_abbr, day, year = match.groups()
                            month_map = {'Jan': '01', 'Feb': '02', 'Mar': '03', 'Apr': '04', 'May': '05', 'Jun': '06',
                                        'Jul': '07', 'Aug': '08', 'Sep': '09', 'Oct': '10', 'Nov': '11', 'Dec': '12'}
                            date_str = f"{year}-{month_map.get(month_abbr[:3], '01')}-{int(day):02d}"
                            dates_found.append(date_str)

                    # Filter to unique URLs first (needed to pair dates below)
                    seen_urls = set()
                    unique_links = []
                    for link in news_links:
                        url_clean = link['url'].rstrip('/').lower()
                        if url_clean not in seen_urls:
                            seen_urls.add(url_clean)
                            unique_links.append(link)

                    # Wix renders each date twice. Deduplicating by VALUE was
                    # wrong: two same-day releases collapsed to one date and
                    # shifted every later article's date up by one. Detect the
                    # duplication structure instead.
                    n = len(unique_links)
                    if len(dates_found) == 2 * n and dates_found[::2] == dates_found[1::2]:
                        # Adjacent pairs: [A, A, B, B, ...]
                        matched_dates = dates_found[::2]
                    elif len(dates_found) == 2 * n and dates_found[:n] == dates_found[n:]:
                        # Whole list repeated: [A, B, ..., A, B, ...]
                        matched_dates = dates_found[:n]
                    else:
                        # Fall back to collapsing only ADJACENT duplicates
                        matched_dates = [d for i, d in enumerate(dates_found)
                                         if i == 0 or d != dates_found[i - 1]]

                    items_found = 0
                    for i, link in enumerate(unique_links):
                        try:
                            date_str = matched_dates[i] if i < len(matched_dates) else None

                            news = {
                                'title': clean_news_title(link['title'], link['url']),
                                'url': link['url'],
                                'date': date_str,
                                'document_type': 'news_release',
                                'year': date_str[:4] if date_str else None
                            }
                            if _add_news_item(news_by_url, news, cutoff_date, "WIX-HTML"):
                                items_found += 1
                        except Exception as e:
                            logger.debug(f"Skipping malformed Wix HTML item: {e}")
                            continue

                    if items_found > 0:
                        logger.info(f"[WIX-HTML] Found {items_found} news items from Wix HTML")

                    # ============================================================
                    # WIX-BUTTON: Wix sites with wixui-button "Read More" links
                    # Pattern: <a class="wixui-button" href="external-url"> preceded by
                    #   wixui-rich-text divs with title (h2/h3) and date text
                    # Each news item: [icon] → title div → date div → button div
                    # Used by: Frontier Lithium (mailchi.mp/newswire.ca links)
                    # ============================================================
                    wix_btn_items = 0
                    wix_date_re = re.compile(
                        r'^(January|February|March|April|May|June|July|August|September|October|November|December)'
                        r'\s+\d{1,2},?\s*\d{4}$',
                        re.IGNORECASE
                    )
                    for btn_a in wix_soup.select('a.wixui-button[href]'):
                        try:
                            href = btn_a.get('href', '').strip()
                            if not href or not href.startswith('http'):
                                continue
                            if not is_valid_news_url(href):
                                continue

                            # Walk backwards through preceding elements to find title and date
                            btn_container = btn_a.parent
                            title_text = None
                            date_text = None

                            for prev_el in btn_container.find_all_previous():
                                if prev_el.name == 'div' and 'wixui-rich-text' in ' '.join(prev_el.get('class', [])):
                                    el_text = prev_el.get_text(strip=True)
                                    if not el_text:
                                        continue
                                    if wix_date_re.match(el_text) and not date_text:
                                        date_text = el_text
                                    elif len(el_text) > 15 and not title_text:
                                        has_heading = prev_el.find(['h2', 'h3', 'h4'])
                                        if has_heading or (el_text.isupper() and len(el_text) > 20):
                                            title_text = el_text
                                    if title_text and date_text:
                                        break
                                # Stop at previous button boundary
                                if prev_el.name == 'a' and 'wixui-button' in ' '.join(prev_el.get('class', [])):
                                    break

                            if not title_text or len(title_text) < 10:
                                continue

                            date_str = parse_date_standalone(date_text) if date_text else None

                            news = {
                                'title': clean_news_title(title_text, href),
                                'url': href,
                                'date': date_str,
                                'document_type': 'news_release',
                                'year': date_str[:4] if date_str else None
                            }
                            if _add_news_item(news_by_url, news, cutoff_date, "WIX-BUTTON"):
                                wix_btn_items += 1
                        except Exception:
                            continue

                    if wix_btn_items > 0:
                        logger.info(f"[WIX-BUTTON] Found {wix_btn_items} news items from Wix buttons")

                    # ============================================================
                    # WIX-RICHTEXT: Wix sites with paired wixui-rich-text__text links
                    # Pattern: Each news item has TWO <a class="wixui-rich-text__text">
                    #   links with the SAME href - one containing date (in <h2>),
                    #   one containing title (in <p>)
                    # Links go to internal pages (/YYMMDD-pr) or PDFs (/_files/ugd/...)
                    # Used by: Greenheart Gold
                    # ============================================================
                    wix_rt_items = 0
                    wix_rt_date_re = re.compile(r'^\d{2}/\d{2}/\d{4}$')

                    # Group wixui-rich-text__text links by href
                    wix_rt_by_href = {}
                    for a_tag in wix_soup.find_all('a', href=True):
                        classes = ' '.join(a_tag.get('class', []))
                        if 'wixui-rich-text__text' not in classes:
                            continue
                        href = a_tag.get('href', '').strip()
                        if href.startswith('/'):
                            href = urljoin(base_url, href)
                        # Only internal links on same domain
                        if not href.startswith(base_url):
                            continue
                        # Skip homepage, nav pages, and mailto
                        path = href.replace(base_url, '').strip('/')
                        if not path or path in ('news', 'projects', 'about', 'investors', 'contact', 'legal'):
                            continue
                        if not is_valid_news_url(href):
                            continue
                        text = a_tag.get_text(strip=True)
                        if text:
                            wix_rt_by_href.setdefault(href, []).append(text)

                    for href, texts in wix_rt_by_href.items():
                        if len(texts) < 2:
                            continue
                        date_text = None
                        title_text = None
                        for t in texts:
                            if wix_rt_date_re.match(t) and not date_text:
                                date_text = t
                            elif len(t) > 15 and not title_text:
                                title_text = t

                        if not title_text or not date_text:
                            continue

                        # Parse MM/DD/YYYY (North American Wix sites), validating the
                        # result — a DD/MM site like "25/12/2026" would otherwise
                        # produce the invalid string "2026-25-12" without raising
                        parts = date_text.split('/')
                        date_str = f"{parts[2]}-{parts[0]}-{parts[1]}"
                        try:
                            datetime.strptime(date_str, '%Y-%m-%d')
                        except ValueError:
                            date_str = f"{parts[2]}-{parts[1]}-{parts[0]}"
                            try:
                                datetime.strptime(date_str, '%Y-%m-%d')
                            except ValueError:
                                date_str = parse_date_standalone(date_text)

                        news = {
                            'title': clean_news_title(title_text, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        if _add_news_item(news_by_url, news, cutoff_date, "WIX-RICHTEXT"):
                            wix_rt_items += 1

                    if wix_rt_items > 0:
                        logger.info(f"[WIX-RICHTEXT] Found {wix_rt_items} news items from Wix rich text links")

                    # WIX-DATELINK: a rich-text block of a date-only link (to a
                    # wire) and the headline linked to the company's own copy
                    # (Goldera, 2026-12-02).
                    for news in _wix_date_link_rows(wix_soup, base_url):
                        _add_news_item(news_by_url, news, cutoff_date, "WIX-DATELINK")

        except Exception as e:
            logger.debug(f"Wix HTML extraction failed: {e}")

        # ============================================================
        # SPECIAL CASE: Investors page with news-item divs (Bulgold pattern)
        # Some sites have news on /investors/ page with custom structure:
        # <div class="news-item col-md-12" data-year="2025">
        #   <a class="news-item-base-cont" href="...">
        #     <div class="news-item-date">
        #       <div class="news-item-date-day">12</div>
        #       <div class="news-item-date-month">Dec</div>
        #       <div class="news-item-date-year">2025</div>
        #     </div>
        #     <div class="news-item-title">Title Here</div>
        #   </a>
        # </div>
        # ============================================================
        try:
            investors_url = f"{base_url}/investors/"
            logger.info(f"[INVESTORS-PAGE] Checking investors page: {investors_url}")

            inv_result = await crawler.arun(url=investors_url, config=crawler_config)
            if inv_result.success:
                inv_soup = BeautifulSoup(inv_result.html, 'html.parser')

                # Look for news-item divs with data-year attribute
                news_items = inv_soup.find_all('div', class_=lambda c: c and 'news-item' in c, attrs={'data-year': True})

                if news_items:
                    items_found = 0
                    month_map = {'jan': '01', 'feb': '02', 'mar': '03', 'apr': '04', 'may': '05', 'jun': '06',
                                'jul': '07', 'aug': '08', 'sep': '09', 'oct': '10', 'nov': '11', 'dec': '12'}

                    for item in news_items:
                        try:
                            # Get link
                            link = item.find('a', class_='news-item-base-cont')
                            if not link:
                                link = item.find('a', href=True)
                            if not link:
                                continue

                            href = link.get('href', '')
                            if not href:
                                continue
                            if href.startswith('/'):
                                href = urljoin(base_url, href)

                            # Skip PDF links
                            if href.endswith('.pdf'):
                                continue

                            # Get title
                            title_elem = item.find(class_='news-item-title')
                            if not title_elem:
                                continue
                            title = title_elem.get_text(strip=True)
                            if not title or len(title) < 10:
                                continue

                            # Get date from separate day/month/year elements
                            day_elem = item.find(class_='news-item-date-day')
                            month_elem = item.find(class_='news-item-date-month')
                            year_elem = item.find(class_='news-item-date-year')

                            date_str = None
                            if day_elem and month_elem and year_elem:
                                day = day_elem.get_text(strip=True).zfill(2)
                                month_text = month_elem.get_text(strip=True).lower()[:3]
                                year = year_elem.get_text(strip=True)
                                month = month_map.get(month_text, '01')
                                date_str = f"{year}-{month}-{day}"
                            elif item.get('data-year'):
                                # Fallback to data-year attribute
                                date_str = f"{item.get('data-year')}-01-01"

                            news = {
                                'title': clean_news_title(title, href),
                                'url': href,
                                'date': date_str,
                                'document_type': 'news_release',
                                'year': date_str[:4] if date_str else None
                            }
                            if _add_news_item(news_by_url, news, cutoff_date, "INVESTORS-PAGE"):
                                items_found += 1
                        except Exception as e:
                            logger.debug(f"Skipping malformed investors page item: {e}")
                            continue

                    if items_found > 0:
                        logger.info(f"[INVESTORS-PAGE] Found {items_found} news items from investors page")
        except Exception as e:
            logger.debug(f"Investors page extraction failed: {e}")

        # Streamlined news page patterns
        # IMPORTANT: Order matters! Year-based patterns should be early to capture
        # historical news before timeout kicks in (60-90 seconds)
        news_page_patterns = []

        # If a custom news URL is provided, add it FIRST (highest priority)
        # This handles sites with non-standard paths like /en/puma-news/
        if custom_news_url:
            custom_news_url = custom_news_url.rstrip('/')
            # SSRF protection: Validate custom URL
            if not is_safe_url(custom_news_url):
                logger.warning(f"[SSRF] Blocked unsafe custom URL: {custom_news_url}")
            else:
                # A later year's page of a known address that names a year
                # goes ahead of it (_newer_year_pages).
                newer = [u for u in _newer_year_pages(custom_news_url, current_year) if is_safe_url(u)]
                if newer:
                    logger.info(f"[CUSTOM-URL] Newer year pages first: {newer}")
                news_page_patterns.extend(newer)
                news_page_patterns.append(custom_news_url)

                # Detect year pattern in URL (e.g., /press-releases-2026 or /news/2026)
                # and create variants for other years automatically
                year_pattern_match = regex.search(r'[-/](\d{4})$', custom_news_url)
                if year_pattern_match:
                    # URL ends with a year pattern - create variants for other years
                    url_year = int(year_pattern_match.group(1))
                    # Fresh name: assigning to base_url here clobbered the
                    # scheme://netloc base used by later strategies (DUDA-CMS),
                    # resolving their links against the custom URL's host/path
                    custom_base = custom_news_url[:year_pattern_match.start()]
                    separator = year_pattern_match.group(0)[0]  # '-' or '/'

                    # Add current year and previous years (skip if already in URL)
                    for year in [current_year, current_year - 1, current_year - 2]:
                        if year != url_year:
                            news_page_patterns.append(f'{custom_base}{separator}{year}')
                    logger.info(f"[CUSTOM-URL] Using custom news URL with year variants: {custom_news_url} (base: {custom_base})")
                else:
                    # No year pattern detected - add standard year path variants
                    news_page_patterns.append(f'{custom_news_url}/{current_year}/')
                    news_page_patterns.append(f'{custom_news_url}/{current_year - 1}/')
                    logger.info(f"[CUSTOM-URL] Using custom news URL: {custom_news_url}")

        # If a cached news URL is provided (auto-detected from previous scrapes),
        # add it early (after custom_news_url but before standard patterns)
        # This dramatically speeds up daily scrapes by trying the known working URL first
        if cached_news_url and cached_news_url.strip():
            cached_news_url = cached_news_url.rstrip('/')
            if not is_safe_url(cached_news_url):
                logger.warning(f"[SSRF] Blocked unsafe cached URL: {cached_news_url}")
            else:
                newer = [u for u in _newer_year_pages(cached_news_url, current_year)
                         if is_safe_url(u) and u not in news_page_patterns]
                if newer:
                    logger.info(f"[CACHED-URL] Newer year pages first: {newer}")
                news_page_patterns.extend(newer)
                news_page_patterns.append(cached_news_url)
                logger.info(f"[CACHED-URL] Trying previously successful URL first: {cached_news_url}")

        # Standard patterns follow
        news_page_patterns.extend([
            f'{url}/news/',
            f'{url}/news/all/',  # Aston Bay
            # Multilingual site patterns (/en/, /es/ prefixes) - Panoro Minerals, etc.
            # Put these early as they're more specific than base patterns
            f'{url}/en/news/',
            f'{url}/en/news/{current_year}/',
            f'{url}/en/news/{current_year - 1}/',
            f'{url}/en/news/{current_year - 2}/',
            f'{url}/en/news-releases/',
            f'{url}/en/press-releases/',
            # Starcore pattern: /en/investors/news/YYYY/
            f'{url}/en/investors/',  # News embedded in investors page
            f'{url}/en/investors/news/',
            f'{url}/en/investors/news/{current_year}/',
            f'{url}/en/investors/news/{current_year - 1}/',
            f'{url}/en/investors/news/{current_year - 2}/',
            f'{url}/news-releases/',
            # Northisle WordPress pattern: ?post_year= filtering (needs trailing slash before query params)
            f'{url}/news-releases/?post_year={current_year}',
            f'{url}/news-releases/?post_year={current_year - 1}',
            f'{url}/news-releases/?post_year={current_year - 2}',
            f'{url}/news-releases/?post_year={current_year - 3}',
            f'{url}/press-releases/',
            f'{url}/press-release/',  # Morien Resources - singular form
            f'{url}/press/',  # Morien Resources - article listing under /press/
            f'{url}/pressreleases/',  # Northern Shield - no hyphen variant
            # WordPress category patterns (New Age Metals, many WP sites)
            f'{url}/category/press/',
            f'{url}/category/news/',
            f'{url}/category/press-releases/',
            f'{url}/category/news-releases/',
            f'{url}/investors/news/',
            f'{url}/investors/news-releases/',  # Canada Nickel
            f'{url}/investor-relations/news-releases/',  # NEO Battery Materials
            f'{url}/investor-relations/press-releases/',  # IR press releases pattern
            # News-and-media patterns (Bunker Hill Mining)
            f'{url}/news-and-media/',
            f'{url}/news-and-media/news-releases/',
            f'{url}/news-and-media/press-releases/',
            f'{url}/news/press-releases/',
            f'{url}/news/{current_year}/',  # Garibaldi, Silver Tiger (year-based)
            f'{url}/news/{current_year - 1}/',  # Previous year - Silver Tiger has /news/2025/
            f'{url}/news/{current_year - 2}/',  # Two years ago
            f'{url}/news/news-{current_year}',  # Firefox Gold: /news/news-2026
            f'{url}/news/news-{current_year - 1}',
            f'{url}/news/news-{current_year - 2}',
            f'{url}/news-{current_year}/',  # ATEX Resources (year-suffix pattern)
            f'{url}/news-{current_year - 1}/',  # ATEX Resources (previous year)
            # Year-based archive pages under news-releases (Aftermath Silver pattern)
            f'{url}/news-releases/{current_year}/',
            f'{url}/news-releases/{current_year - 1}/',
            # Arizona Metals / Duda CMS pattern: /{year}-news-releases
            f'{url}/{current_year}-news-releases',
            f'{url}/{current_year - 1}-news-releases',
            f'{url}/{current_year - 2}-news-releases',
            # Transition Metals / Gridbox pattern: /{year} (recent) and /{year}-press-releases (older)
            f'{url}/{current_year}',  # Just year for recent news
            f'{url}/{current_year - 1}',
            f'{url}/{current_year - 2}-press-releases',  # year-press-releases for older
            f'{url}/{current_year - 3}-press-releases',
            f'{url}/{current_year - 4}-press-releases',
            # Squarespace pattern: /press-releases-{year} (Volta Metals)
            f'{url}/press-releases-{current_year}',
            f'{url}/press-releases-{current_year - 1}',
            f'{url}/press-releases-{current_year - 2}',
            # Tectonic Metals / Northern Dynasty pattern: /news/news-releases/ and /news/news-releases/YYYY/
            f'{url}/news/news-releases/',  # Base pattern (Tectonic Metals shows all on main page)
            f'{url}/news/news-releases/{current_year}/',
            f'{url}/news/news-releases/{current_year - 1}/',
            f'{url}/news/news-releases/{current_year - 2}/',
            f'{url}/news/news-releases/{current_year - 3}/',
            # GoGold Resources pattern: /investors/press-releases/YYYY/
            f'{url}/investors/press-releases/{current_year}/',
            f'{url}/investors/press-releases/{current_year - 1}/',
            # Also check year-based under press-releases
            f'{url}/press-releases/{current_year}/',
            f'{url}/press-releases/{current_year - 1}/',
            # Query parameter year filtering (Cassiar Gold pattern)
            f'{url}/news/?current_year={current_year}',
            f'{url}/news/?current_year={current_year - 1}',
            f'{url}/news?current_year={current_year}',
            f'{url}/news?current_year={current_year - 1}',
            # Q4 Web Systems CMS pattern: /news-and-updates/news/default.aspx (Western Exploration)
            f'{url}/news-and-updates/news/default.aspx',
            f'{url}/news-and-updates/news/{current_year}/default.aspx',
            f'{url}/news-and-updates/news/{current_year - 1}/default.aspx',
            f'{url}/news-and-updates/news/{current_year - 2}/default.aspx',
            f'{url}/news-and-updates/news/{current_year - 3}/default.aspx',
            url,  # Homepage fallback for 55 North Mining style sites
        ])

        # Only add wp.* subdomain patterns for known domains that use this structure
        # This avoids DNS resolution failures for sites that don't have wp.* subdomains
        wp_subdomain_domains = ['angkorresources.com', 'angkorgold.ca']
        if any(wp_domain in domain for wp_domain in wp_subdomain_domains):
            news_page_patterns.extend([
                f'https://wp.{domain}/news-releases/',
                f'https://wp.{domain}/press-releases/',
            ])

        # Determine timeout based on scrape depth
        # For onboarding (months > 6), allow more time to find historical news
        # For daily scrapes (months <= 6), use shorter timeouts
        # Daily limits raised from 60s/90s to 150s/180s — the old values were too aggressive
        # and caused the scraper to time out before reaching URL patterns with newer releases
        time_limit_with_news = 300 if months > 6 else 150  # 5 min for onboarding, 2.5 min for daily
        time_limit_no_news = 300 if months > 6 else 180    # 5 min for onboarding, 3 min for daily

        rate_limited_pages = 0
        raw_reads = 0  # plain re-reads of a page for its script data (RAW_READS_PER_CRAWL)
        headline_reads = 0  # release pages read for their heading (HEADLINE_READS_PER_CRAWL)
        # A crawl over more than six months also reads the older pages the
        # known listing links to, each one right after the page that gave it
        # and before the next guessed pattern (_ArchiveWalk).
        follow_archive = months >= ARCHIVE_MIN_MONTHS
        archive = _ArchiveWalk((custom_news_url, cached_news_url), cutoff_date.year, current_year)
        fast_exit_due = False
        # Seconds spent on those older pages. A thorough crawl does not count
        # them against the sweep's limits below: the sweep after them keeps
        # the minutes it had before they were read.
        archive_seconds = 0.0
        archive_started = None
        # The company's own news page(s), and those already asked for again
        # to let their list arrive (one re-read each a crawl).
        known_pages = {u.rstrip('/') for u in (custom_news_url, cached_news_url) if u}
        late_pending, late_tried = set(), set()
        pattern_queue = deque(news_page_patterns)
        while archive.queue or pattern_queue:
            if archive_started is not None:
                archive_seconds += (datetime.now() - archive_started).total_seconds()
                archive_started = None
                if archive.queue and archive_seconds > ARCHIVE_SECONDS_MAX:
                    logger.info(f"[ARCHIVE] {archive_seconds:.0f}s on older pages, "
                                f"{len(archive.queue)} left unread, the first: {archive.queue[0][0]}")
                    archive.queue.clear()

            # The known listing was current, and its older pages are read:
            # the sweep ends as it does after the listing alone.
            if fast_exit_due and not archive.queue:
                logger.info(f"[FAST-EXIT] Known URL and its older pages read ({len(news_by_url)} items), "
                            f"skipping remaining patterns")
                break

            # A host that has started answering 429 is not asked for sixty
            # more guessed URLs: each one extends the limit it has put on
            # this address. Renforth's (WordPress.com), Magma Silver's,
            # Prismo's and Golden Pursuit's answered every pattern of the
            # daily sweep that way and stored nothing for months
            # (2026-11-17); Solitario's banned the address outright.
            if rate_limited_pages >= RATE_LIMIT_STOP_AFTER:
                logger.info(f"[RATE-LIMITED] {rate_limited_pages} pages in a row answered 429, "
                            f"skipping remaining patterns")
                break

            # PRE-PATTERN TIME CHECK: Skip remaining patterns if we've exceeded time limits
            # This check runs BEFORE each URL fetch, so we don't waste time on slow URLs
            elapsed_so_far = (datetime.now() - scrape_start_time).total_seconds()
            if thorough:
                elapsed_so_far -= archive_seconds
            if elapsed_so_far > time_limit_with_news and len(news_by_url) > 0:
                logger.info(f"[TIME-EXIT] {elapsed_so_far:.1f}s elapsed with {len(news_by_url)} items, skipping remaining patterns")
                break
            if elapsed_so_far > time_limit_no_news:
                logger.info(f"[TIME-EXIT] {elapsed_so_far:.1f}s elapsed, skipping remaining patterns")
                break

            archive_page = archive.pop() if archive.queue else None
            if archive_page is not None:
                news_url = archive_page[0]
                archive_started = datetime.now()
            else:
                news_url = pattern_queue.popleft()
                if archive.was_read(news_url):
                    continue

            # Track news count before this URL to detect if it finds news
            news_count_before = len(news_by_url)
            dated_before = sum(1 for item in news_by_url.values() if item.get('date'))
            dated_seen_before = _dated_seen_count()
            listed_before = _dated_seen_count(fresh=False)
            read_before = _dated_read_count()

            try:
                result = prefetched_pages.pop(news_url, None)
                # An older page of a Webflow list is read as the server sends
                # it. Avino's own script draws the list's first page over
                # whichever page was asked for, so the rendered copy of every
                # older page held the newest four releases and a 48-month
                # scrape stored twelve (2026-11-24). The browser is asked
                # only when the plain request gives nothing.
                if result is None and archive_page is not None and _is_webflow_list_page(news_url):
                    sent_html = await _raw_page_html(http_session, news_url)
                    if sent_html:
                        result = _SentPage(sent_html)
                if result is None:
                    waited = news_url.rstrip('/') in late_pending
                    late_pending.discard(news_url.rstrip('/'))
                    result = await crawler.arun(url=news_url, config=late_config if waited else crawler_config)
                if not result.success:
                    if _is_rate_limit_answer(result):
                        rate_limited_pages += 1
                    else:
                        rate_limited_pages = 0
                        # An older page that failed to load is asked once
                        # more, after the others (Aftermath's 2025 page on
                        # 2026-11-23: 13 releases short until a re-run). Not
                        # a 429: asking again only extends the limit. Nor a
                        # 404, which the page will answer again: a year the
                        # listing does not have.
                        status = getattr(result, 'status_code', None)
                        if archive_page is not None and (not status or status == 408 or status >= 500):
                            archive.retry(archive_page)
                    continue
                rate_limited_pages = 0

                soup = BeautifulSoup(result.html, 'html.parser')
                logger.info(f"[SCAN] {news_url}")
                based = _apply_base_href(soup, news_url)
                if based:
                    logger.info(f"[BASE-HREF] {based} relative links resolved against the page's <base>: {news_url}")
                landed_at = getattr(result, 'redirected_url', None) or ''
                landed = _apply_final_address(soup, news_url, landed_at)
                if landed:
                    logger.info(f"[FINAL-ADDRESS] {landed} relative links resolved against {landed_at}, "
                                f"where {news_url} redirects")
                yeared = _apply_year_tabs(soup)
                if yeared:
                    logger.info(f"[YEAR-TAB] {yeared} month-and-day dates given their tab's year: {news_url}")
                media_named = _name_media_siblings(soup, news_url)
                if media_named:
                    logger.info(f"[MEDIA-SIBLINGS] {media_named} links beside the page's press-releases directory "
                                f"are not stored: {news_url}")
                q4_pdfs_named = _name_q4_pdfs(soup, news_url)
                if q4_pdfs_named:
                    logger.info(f"[Q4-PDF] {q4_pdfs_named} PDFs beside their release's own page are not stored: "
                                f"{news_url}")
                wp_named = _name_wp_commentary(soup, news_url)
                if wp_named:
                    logger.info(f"[WP-COMMENTARY] {wp_named} links of posts filed only under commentary categories "
                                f"are not stored: {news_url}")

                # ============================================================
                # SPECIAL CASE: a Next.js page whose list is in its flight
                # payload (Nicola Mining, 2026-11-24): every release with its
                # date, where the page shows one year behind a script-run
                # menu. Read before the strategies, so the records typed as
                # videos or articles are known when the links are read.
                # ============================================================
                try:
                    flight_items = _next_flight_items(result.html, news_url)
                    if flight_items:
                        added = sum(1 for item in flight_items
                                    if _add_news_item(news_by_url, item, cutoff_date, "NEXT-DATA"))
                        logger.info(f"[NEXT-DATA] {len(flight_items)} releases in the page's data, "
                                    f"{added} inside the window: {news_url}")
                except Exception as e:
                    logger.debug(f"Next.js payload read failed ({news_url}): {e}")

                # ============================================================
                # SPECIAL CASE: a Duda page whose list a widget draws from a
                # collection once the page has loaded (Cosa, 2026-11-25): the
                # browser's copy usually has no release in it yet. The
                # collection is asked for itself, plainly.
                # ============================================================
                try:
                    duda_items = await _duda_collection_items(http_session, result.html, news_url, cutoff_date)
                    if duda_items:
                        added = sum(1 for item in duda_items
                                    if _add_news_item(news_by_url, item, cutoff_date, "DUDA-COLLECTION"))
                        logger.info(f"[DUDA-COLLECTION] {len(duda_items)} releases in the page's collection, "
                                    f"{added} inside the window: {news_url}")
                except Exception as e:
                    logger.debug(f"Duda collection read failed ({news_url}): {e}")

                # ============================================================
                # SPECIAL CASE: a page whose list QuoteMedia's widget draws
                # once the page has loaded (Hercules, First Canadian Graphite,
                # 2026-11-29): the feed is asked for itself, plainly.
                # ============================================================
                try:
                    qmod_items = await _quotemedia_items(http_session, result.html, news_url, cutoff_date)
                    if qmod_items:
                        added = sum(1 for item in qmod_items
                                    if _add_news_item(news_by_url, item, cutoff_date, "QMOD-NEWS"))
                        logger.info(f"[QMOD-NEWS] {len(qmod_items)} releases in the page's QuoteMedia feed, "
                                    f"{added} inside the window: {news_url}")
                except Exception as e:
                    logger.debug(f"QuoteMedia feed read failed ({news_url}): {e}")

                # ============================================================
                # SPECIAL CASE: a Q4 site whose press-release list its own
                # script draws from the site's feed (Discovery Mining,
                # 2026-11-30): the feed is asked for itself, plainly.
                # ============================================================
                try:
                    q4_items = await _q4_items(http_session, result.html, news_url, cutoff_date)
                    if q4_items:
                        added = sum(1 for item in q4_items
                                    if _add_news_item(news_by_url, item, cutoff_date, "Q4-FEED"))
                        logger.info(f"[Q4-FEED] {len(q4_items)} releases in the site's press-release feed, "
                                    f"{added} inside the window: {news_url}")
                except Exception as e:
                    logger.debug(f"Q4 feed read failed ({news_url}): {e}")

                # ============================================================
                # SPECIAL CASE: a page whose announcements IRM's newsroom
                # script draws from a list on IRM's host (Southern Cross
                # Gold, 2026-11-29): the list is read itself, year by year.
                # ============================================================
                try:
                    irm_items = await _irm_items(http_session, result.html, news_url, cutoff_date)
                    if irm_items:
                        added = sum(1 for item in irm_items
                                    if _add_news_item(news_by_url, item, cutoff_date, "IRM-LIST"))
                        logger.info(f"[IRM-LIST] {len(irm_items)} announcements in the page's IRM list, "
                                    f"{added} inside the window: {news_url}")
                except Exception as e:
                    logger.debug(f"IRM list read failed ({news_url}): {e}")

                # ============================================================
                # SPECIAL CASE: a page that embeds irtools' RNS news widget
                # (Orosur Mining, 2026-12-02): the widget's JSON list is read
                # itself, every announcement in one answer.
                # ============================================================
                try:
                    irtools_items = await _irtools_items(http_session, result.html, news_url)
                    if irtools_items:
                        added = sum(1 for item in irtools_items
                                    if _add_news_item(news_by_url, item, cutoff_date, "IRTOOLS-RNS"))
                        logger.info(f"[IRTOOLS-RNS] {len(irtools_items)} announcements in the page's irtools list, "
                                    f"{added} inside the window: {news_url}")
                except Exception as e:
                    logger.debug(f"irtools list read failed ({news_url}): {e}")

                # ============================================================
                # SPECIAL CASE: a page whose `<news-list>` component draws
                # every release from the site's web API (Altiplano Metals,
                # 2026-11-29): its older pages all show the newest ten.
                # ============================================================
                try:
                    webapi_items = await _webapi_news_items(http_session, result.html, news_url,
                                                            history=months > 6)
                    if webapi_items:
                        added = sum(1 for item in webapi_items
                                    if _add_news_item(news_by_url, item, cutoff_date, "WEBAPI-NEWS"))
                        logger.info(f"[WEBAPI-NEWS] {len(webapi_items)} releases in the site's web API, "
                                    f"{added} inside the window: {news_url}")
                except Exception as e:
                    logger.debug(f"Web API news read failed ({news_url}): {e}")

                # ============================================================
                # SPECIAL CASE: Investi Widget (Australian ASX announcements)
                # Detects Investi JavaScript widget and calls API directly
                # ============================================================
                try:
                    investi_script = soup.find('script', src=lambda x: x and 'investi.com.au' in x)
                    investi_div = soup.find('div', id='investi-announcements')

                    if investi_script or investi_div:
                        logger.info(f"[INVESTI] Detected Investi widget on page")

                        # Extract API key from script URL
                        api_key = None
                        if investi_script:
                            src = investi_script.get('src', '')
                            api_key_match = re.search(r'apiKey=([a-f0-9-]+)', src)
                            if api_key_match:
                                api_key = api_key_match.group(1)

                        # Extract ticker - try multiple methods
                        ticker = None

                        # Method 1: From Investi PDF links in rendered HTML
                        investi_links = soup.find_all('a', href=lambda x: x and 'investi.com.au/api/announcements/' in x)
                        if investi_links:
                            href = investi_links[0].get('href', '')
                            ticker_match = re.search(r'/api/announcements/([a-z0-9]+)/', href.lower())
                            if ticker_match:
                                ticker = ticker_match.group(1).upper()

                        # Method 2: Search raw HTML for Investi announcement URLs
                        if not ticker:
                            raw_html = str(result.html) if hasattr(result, 'html') else str(soup)
                            ticker_match = re.search(r'investi\.com\.au/api/announcements/([a-z0-9]+)/', raw_html.lower())
                            if ticker_match:
                                ticker = ticker_match.group(1).upper()

                        if api_key and ticker:
                            logger.info(f"[INVESTI] Found API key and ticker: {ticker}")

                            # Call Investi API directly
                            investi_api_url = f"https://api.investi.com.au/api/announcements?ticker={ticker}&limit=50&apiKey={api_key}"

                            async with http_session.get(investi_api_url) as resp:
                                if resp.status == 200:
                                    announcements = await resp.json()
                                    items_found = 0

                                    for ann in announcements:
                                        try:
                                            title = ann.get('headline', '').strip()
                                            date_str_raw = ann.get('date', '')  # ISO format: 2026-01-30T10:03:44
                                            local_path = ann.get('localPath', '')  # /api/announcements/mth/xxx.pdf

                                            if not title or not local_path:
                                                continue
                                            # ASX's own forms and meeting papers are not
                                            # news (asx_announcements.is_form; the reader
                                            # applied no rule until 2026-12-06, so Mithril
                                            # and AuMEGA stored every notice of meeting).
                                            if asx_announcements.is_form(title):
                                                continue

                                            # Parse ISO date
                                            date_str = None
                                            if date_str_raw:
                                                try:
                                                    dt = datetime.fromisoformat(date_str_raw.replace('Z', '+00:00'))
                                                    date_str = dt.strftime('%Y-%m-%d')
                                                except (ValueError, TypeError):
                                                    pass

                                            # Build full PDF URL
                                            pdf_url = f"https://api.investi.com.au{local_path}"

                                            news = {
                                                'title': title,
                                                'url': pdf_url,
                                                'date': date_str,
                                                'document_type': 'news_release',
                                                'year': date_str[:4] if date_str else None
                                            }
                                            _add_news_item(news_by_url, news, cutoff_date, "INVESTI-API")
                                            items_found += 1
                                        except Exception as e:
                                            logger.debug(f"Skipping malformed Investi announcement: {e}")
                                            continue

                                    logger.info(f"[INVESTI-API] Found {items_found} announcements from Investi API")
                except Exception as e:
                    logger.debug(f"Investi API extraction failed: {e}")

                # ============================================================
                # STRATEGY: Squarespace press releases (Volta Metals pattern)
                # Date in <span class="sqsrte-text-color--accent"><strong>Jan 26, 2026</strong></span>
                # Title in next <p> element
                # PDF links in /s/*.pdf pattern
                # ============================================================
                if 'squarespace' in result.html.lower():
                    # Each date is paired with the PDF inside its own item
                    # block (_squarespace_item_pdf). Pairing the n-th date
                    # with the n-th PDF on the page shifted every Volta
                    # release by one as soon as an item had no PDF or an
                    # extra one: "Closing of Non-Brokered LIFE Offering" was
                    # stored with the met-results PDF (flag 1163), and Volta
                    # was 8 of the 17 remaining title/body mismatches.
                    for date_span in soup.select('span.sqsrte-text-color--accent strong'):
                        try:
                            date_text = date_span.get_text(strip=True)
                            # Skip year-only labels like "2026"
                            if date_text.isdigit() and len(date_text) == 4:
                                continue
                            date_str = parse_date_standalone(date_text)
                            if not date_str:
                                continue

                            # Find the next paragraph for title
                            parent_p = date_span.find_parent('p')
                            if parent_p:
                                next_p = parent_p.find_next_sibling('p')
                                if next_p:
                                    title = next_p.get_text(strip=True)
                                    if title and len(title) > 15:
                                        pdf_url = _squarespace_item_pdf(date_span)
                                        if pdf_url:
                                            pdf_url = urljoin(news_url, pdf_url)
                                            news = {
                                                'title': clean_news_title(title, pdf_url),
                                                'url': pdf_url,
                                                'date': date_str,
                                                'document_type': 'news_release',
                                                'year': date_str[:4] if date_str else None
                                            }
                                            _add_news_item(news_by_url, news, cutoff_date, "SQUARESPACE")
                        except Exception as e:
                            logger.debug(f"Skipping Squarespace item: {e}")
                            continue

                # ============================================================
                # STRATEGY 1: G2 Goldfields pattern - dates in <strong> tags
                # <strong>January 06, 2026</strong> followed by text and globenewswire link
                # ============================================================
                for strong in soup.find_all('strong'):
                    strong_text = strong.get_text(strip=True)
                    date_str = parse_date_standalone(strong_text)
                    if not date_str:
                        continue

                    # Look for the next p or text with the title and link
                    next_elem = strong.find_next(['p', 'div'])
                    if not next_elem:
                        continue

                    next_text = next_elem.get_text(strip=True)
                    link = next_elem.find('a', href=True)
                    if not link:
                        continue

                    href = link.get('href', '')
                    # Check for external news wire
                    if not any(nw in href.lower() for nw in ['globenewswire', 'newswire', 'prnewswire', 'businesswire']):
                        continue

                    # Extract title (text before "– Read More" or similar)
                    title = re.sub(r'\s*[-–—]\s*(Read\s*More|More|View).*$', '', next_text, flags=re.IGNORECASE).strip()

                    if len(title) < 15:
                        continue

                    full_url = _safe_urljoin(news_url, href)
                    if not full_url:
                        continue
                    news = {
                        'title': title,
                        'url': full_url,
                        'date': date_str,
                        'document_type': 'news_release',
                        'year': date_str[:4] if date_str else None
                    }
                    _add_news_item(news_by_url, news, cutoff_date, "G2")

                # ============================================================
                # STRATEGY: Electrum Discovery / post-item pattern
                # Structure: <div class="post-item">
                #   <div class="post-item__date">
                #     <div class="post-item__day">22</div>
                #     <div class="post-item__other-date">01, 2026</div>
                #   </div>
                #   <div class="post-item__content">
                #     <h4 class="post-item__title"><a class="post-item__link" href="URL">Title</a></h4>
                #     <div class="post-item__date-mobile">22 Jan, 2026</div>
                #   </div>
                # </div>
                # ============================================================
                for post_item in soup.select('.post-item, div.post-item'):
                    try:
                        # Get title and URL from post-item__title link
                        title_link = post_item.select_one('.post-item__title a, h4.post-item__title a')
                        if not title_link:
                            continue

                        title = title_link.get_text(strip=True)
                        href = title_link.get('href', '')

                        if not title or len(title) < 15 or not href:
                            continue

                        # Try to get date from post-item__date-mobile first (easier format: "22 Jan, 2026")
                        date_str = None
                        date_mobile = post_item.select_one('.post-item__date-mobile')
                        if date_mobile:
                            date_text = date_mobile.get_text(strip=True)
                            # Parse "22 Jan, 2026" format
                            date_match = re.match(r'(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*,?\s*(\d{4})', date_text, re.IGNORECASE)
                            if date_match:
                                day = date_match.group(1).zfill(2)
                                month_abbr = date_match.group(2)[:3].lower()
                                year = date_match.group(3)
                                month = MONTH_MAP.get(month_abbr, '01')
                                date_str = f"{year}-{month}-{day}"

                        # Fallback: parse from post-item__day + post-item__other-date
                        if not date_str:
                            day_elem = post_item.select_one('.post-item__day')
                            other_date_elem = post_item.select_one('.post-item__other-date')
                            if day_elem and other_date_elem:
                                day = day_elem.get_text(strip=True).zfill(2)
                                other_text = other_date_elem.get_text(strip=True)  # "01, 2026"
                                # Parse "MM, YYYY" format
                                other_match = re.match(r'(\d{1,2}),?\s*(\d{4})', other_text)
                                if other_match:
                                    month = other_match.group(1).zfill(2)
                                    year = other_match.group(2)
                                    date_str = f"{year}-{month}-{day}"

                        # Build full URL
                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "POST-ITEM")
                    except Exception as e:
                        logger.debug(f"Skipping malformed post-item: {e}")
                        continue

                # ============================================================
                # STRATEGY: Arizona Metals / Duda CMS postArticle pattern
                # Two variations:
                # 1. Arizona Metals: Title in link text, date in postDescription
                # 2. Arras Minerals: Date in link text, title in postDescription
                # Structure: <div class="postArticle">
                #   <div class="postTitle"><h3><a href="/slug">Title OR Date</a></h3></div>
                #   <div class="postDescription">Date OR Title</div>
                # </div>
                # ============================================================
                for post_article in soup.select('.postArticle, div.postArticle'):
                    try:
                        # Get link element
                        title_elem = post_article.select_one('.postTitle a, .postTitle h3 a, h3 a')
                        if not title_elem:
                            continue

                        link_text = title_elem.get_text(strip=True)
                        href = title_elem.get('href', '')

                        if not link_text or not href:
                            continue

                        # Make URL absolute
                        if href.startswith('/'):
                            href = urljoin(base_url, href)

                        # Check if link text looks like a date (Arras Minerals pattern)
                        # Dates look like "January 22, 2026" or "December 16, 2025"
                        link_is_date = bool(re.match(
                            r'^(January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+\d{4}$',
                            link_text,
                            re.IGNORECASE
                        ))

                        if link_is_date:
                            # Arras Minerals pattern: link text is date, title is in postDescription
                            desc_elem = post_article.select_one('.postDescription')
                            if desc_elem:
                                title = desc_elem.get_text(strip=True)
                            else:
                                title = f"News Release - {link_text}"  # Fallback
                            date_text = link_text
                        else:
                            # Arizona Metals pattern: link text is title, date elsewhere
                            title = link_text
                            date_text = post_article.get_text()

                        if not title or len(title) < 15:
                            continue

                        # Extract date from text - look for patterns like "January 13, 2026"
                        date_str = None
                        date_match = re.search(
                            r'(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),?\s+(\d{4})',
                            date_text,
                            re.IGNORECASE
                        )
                        if date_match:
                            month_name = date_match.group(1).lower()[:3]
                            day = date_match.group(2).zfill(2)
                            year = date_match.group(3)
                            month = MONTH_MAP.get(month_name, '01')
                            date_str = f"{year}-{month}-{day}"

                        # Fallback: try "DD Month YYYY" pattern
                        if not date_str:
                            date_match = re.search(
                                r'(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December),?\s+(\d{4})',
                                date_text,
                                re.IGNORECASE
                            )
                            if date_match:
                                day = date_match.group(1).zfill(2)
                                month_name = date_match.group(2).lower()[:3]
                                year = date_match.group(3)
                                month = MONTH_MAP.get(month_name, '01')
                                date_str = f"{year}-{month}-{day}"

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "DUDA-CMS")
                    except Exception as e:
                        logger.debug(f"Skipping malformed postArticle: {e}")
                        continue

                # ============================================================
                # STRATEGY: Osisko Development / list-item pattern
                # Structure: <div class="list-item">
                #   <div class="date"><div class="month">Jan</div><div class="day">28</div><div class="year">2026</div></div>
                #   <div class="text"><div class="title flex"><a href="slug">Title</a><a class="pdf">PDF</a></div></div>
                # </div>
                # Key: News page URL is a relative slug (not PDF), date is in separate month/day/year divs
                # ============================================================
                for list_item in soup.select('.list-item, div.list-item'):
                    try:
                        # Get date from separate month/day/year divs
                        date_div = list_item.select_one('.date, div.date')
                        if not date_div:
                            continue

                        month_elem = date_div.select_one('.month, div.month')
                        day_elem = date_div.select_one('.day, div.day')
                        year_elem = date_div.select_one('.year, div.year')

                        if not (month_elem and day_elem and year_elem):
                            continue

                        month_text = month_elem.get_text(strip=True)
                        day_text = day_elem.get_text(strip=True)
                        year_text = year_elem.get_text(strip=True)

                        # Parse month
                        month_num = MONTH_MAP.get(month_text.lower()[:3], None)
                        if not month_num:
                            continue

                        date_str = f"{year_text}-{month_num}-{day_text.zfill(2)}"

                        # Find the news link (NOT the PDF link - look for a without .pdf class)
                        # The title is in .title or .text div
                        title_container = list_item.select_one('.title, .text, div.title, div.text')
                        if not title_container:
                            continue

                        # Find the first link that is NOT a PDF link
                        news_link = None
                        for link in title_container.select('a'):
                            href = link.get('href', '')
                            link_class = link.get('class', [])
                            # Skip PDF links (class="pdf" or href ends with .pdf)
                            if 'pdf' in link_class or href.lower().endswith('.pdf') or '/_resources/' in href:
                                continue
                            news_link = link
                            break

                        if not news_link:
                            continue

                        href = news_link.get('href', '')
                        title = news_link.get_text(strip=True)

                        if not title or len(title) < 15:
                            continue

                        # Build full URL
                        if href and not href.startswith('http'):
                            # Handle relative URLs - common on WordPress sites
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': year_text
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "LIST-ITEM")
                    except Exception as e:
                        logger.debug(f"Skipping malformed list-item: {e}")
                        continue

                # ============================================================
                # STRATEGY: Skyharbour / Tab-based news with month/day in date div
                # Structure: <div id="tab-2026" data-id="2026" class="tab-content">
                #   <div class="date"><div class="month">Jan</div><div class="day">23</div></div>
                #   <div class="text"><div class="title"><a href="slug">Title</a></div></div>
                # </div>
                # Key: Year comes from parent tab container (id="tab-YYYY" or data-id="YYYY")
                # Date structure has month/day child divs but NO year div
                # ============================================================
                for tab in soup.select('[id^="tab-"], [data-id], .tab-content'):
                    try:
                        # Extract year from tab container
                        tab_year = None
                        tab_id = tab.get('id', '')
                        tab_data_id = tab.get('data-id', '')
                        tab_data_title = tab.get('data-title', '')

                        # Try to get year from various attributes
                        for attr_val in [tab_id, tab_data_id, tab_data_title]:
                            year_match = re.search(r'(20\d{2})', str(attr_val))
                            if year_match:
                                tab_year = year_match.group(1)
                                break

                        if not tab_year:
                            continue

                        # Find all news items within this tab
                        # Look for date/text pairs - date has month/day divs, text has title link
                        date_divs = tab.select('div.date')

                        for date_div in date_divs:
                            try:
                                month_elem = date_div.select_one('.month, div.month')
                                day_elem = date_div.select_one('.day, div.day')

                                if not (month_elem and day_elem):
                                    continue

                                month_text = month_elem.get_text(strip=True)
                                day_text = day_elem.get_text(strip=True).strip()

                                # Parse month
                                month_num = MONTH_MAP.get(month_text.lower()[:3], None)
                                if not month_num:
                                    continue

                                date_str = f"{tab_year}-{month_num}-{day_text.zfill(2)}"

                                # Find the sibling text/title div with the link
                                # Could be next sibling or within parent
                                parent = date_div.parent
                                title_link = None
                                title = None

                                # Try to find title in sibling .text div
                                text_div = parent.select_one('.text, div.text')
                                if text_div:
                                    title_link = text_div.select_one('.title a, div.title a, a')

                                # If not found, try next sibling
                                if not title_link:
                                    next_sib = date_div.find_next_sibling()
                                    if next_sib:
                                        title_link = next_sib.select_one('a') or (next_sib if next_sib.name == 'a' else None)

                                if not title_link:
                                    continue

                                href = title_link.get('href', '')
                                title = title_link.get_text(strip=True)

                                if not title or len(title) < 15:
                                    continue

                                # Build full URL
                                if href and not href.startswith('http'):
                                    href = urljoin(news_url, href)

                                news = {
                                    'title': clean_news_title(title, href),
                                    'url': href,
                                    'date': date_str,
                                    'document_type': 'news_release',
                                    'year': tab_year
                                }
                                _add_news_item(news_by_url, news, cutoff_date, "TAB-DATE")
                            except Exception as e:
                                logger.debug(f"Skipping malformed tab news item: {e}")
                                continue
                    except Exception as e:
                        logger.debug(f"Skipping malformed tab: {e}")
                        continue

                # ============================================================
                # STRATEGY 2: WordPress/document card news (Canada Nickel)
                # Uses: .wp-block-post-title h3 a, time or p.date
                # ============================================================
                for post in soup.select('.wp-block-post, li.wp-block-post, .document-card'):
                    try:
                        # Get title from h3 with link
                        title_elem = post.select_one('.wp-block-post-title a, .document-card-title a, h3 a')
                        if not title_elem:
                            continue

                        title = title_elem.get_text(strip=True)
                        href = title_elem.get('href', '')

                        if not title or len(title) < 15:
                            continue

                        # Get date from time element or p.date
                        date_str = None

                        # Try time element first
                        time_elem = post.select_one('time.wp-block-post-date, time')
                        if time_elem:
                            # Try datetime attribute first
                            if time_elem.get('datetime'):
                                date_match = re.search(r'(\d{4})-(\d{2})-(\d{2})', time_elem['datetime'])
                                if date_match:
                                    date_str = f"{date_match.group(1)}-{date_match.group(2)}-{date_match.group(3)}"
                            # Fallback to text content
                            if not date_str:
                                date_str = parse_date_standalone(time_elem.get_text(strip=True))

                        # Try p.date element (Canada Nickel pattern)
                        if not date_str:
                            date_elem = post.select_one('p.date, .date, span.date')
                            if date_elem:
                                date_str = parse_date_standalone(date_elem.get_text(strip=True))

                        # Build full URL
                        if href and not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': urljoin(news_url, href),
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "WP-BLOCK")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY: Northisle WordPress theme pattern
                # Structure: <div class="news-releases__post">
                #   <div class="news-ttl"><span>Title</span><div class="date">January 21, 2026</div></div>
                #   <a href="..." class="btn-link">Read More</a>
                # </div>
                # ============================================================
                for post in soup.select('.news-releases__post'):
                    try:
                        # Get title from .news-ttl span
                        title_elem = post.select_one('.news-ttl span')
                        if not title_elem:
                            continue
                        title = title_elem.get_text(strip=True)
                        if not title or len(title) < 15:
                            continue

                        # Get date from .date
                        date_elem = post.select_one('.date')
                        date_str = None
                        if date_elem:
                            date_str = parse_date_standalone(date_elem.get_text(strip=True))

                        # Get link from a.btn-link
                        link = post.select_one('a.btn-link')
                        if not link:
                            continue
                        href = link.get('href', '')
                        if not href:
                            continue

                        # Build full URL
                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "NORTHISLE-WP")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY: DAT-ARTICAL pattern (Mayfair Gold)
                # Structure: <div class="dat-artical">
                #   <div class="date"><h3>December 18, 2025</h3></div>
                #   <div class="articals"><h3><a href="...">Title</a></h3></div>
                # </div>
                # ============================================================
                for artical in soup.select('.dat-artical, div.dat-artical'):
                    try:
                        # Get date from .date h3
                        date_elem = artical.select_one('.date h3, .date')
                        date_str = None
                        if date_elem:
                            date_str = parse_date_standalone(date_elem.get_text(strip=True))

                        # Get title and link from .articals h3 a
                        link = artical.select_one('.articals h3 a, .articals a, h3 a')
                        if not link:
                            continue

                        title = link.get_text(strip=True)
                        href = link.get('href', '')

                        if not title or len(title) < 15:
                            continue

                        # Build full URL
                        if href and not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "DAT-ARTICAL")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY: div.post with month/day spans pattern
                # Handles TWO formats:
                # Format 1 (Targa): <span class="month">January</span><span class="day">15</span>
                # Format 2 (T2 Metals): <span class="month">February 02</span><span class="day">2026</span>
                # Key difference: Format 2 has day inside month span, year in day span
                # ============================================================
                for post in soup.select('div.post'):
                    try:
                        # Look for span.month and span.day in this post
                        month_span = post.select_one('span.month')
                        day_span = post.select_one('span.day')

                        if not month_span or not day_span:
                            continue

                        month_text = month_span.get_text(strip=True).lower()
                        day_text = day_span.get_text(strip=True)

                        # Map full month names to numbers
                        month_map_full = {
                            'january': '01', 'february': '02', 'march': '03', 'april': '04',
                            'may': '05', 'june': '06', 'july': '07', 'august': '08',
                            'september': '09', 'october': '10', 'november': '11', 'december': '12'
                        }

                        # Check if day_text is actually a year (T2 Metals format)
                        # e.g., span.month="February 02", span.day="2026"
                        if day_text.isdigit() and len(day_text) == 4 and int(day_text) >= 2020:
                            # T2 Metals format: month span contains "Month DD", day span contains year
                            year = int(day_text)
                            # Parse month and day from month_text (e.g., "february 02")
                            month_match = regex.match(r'([a-z]+)\s*(\d{1,2})', month_text)
                            if month_match:
                                month_name = month_match.group(1)
                                day = month_match.group(2).zfill(2)
                                month_num = month_map_full.get(month_name)
                                if not month_num:
                                    month_num = MONTH_MAP.get(month_name[:3], None)
                            else:
                                continue
                        else:
                            # Standard format: month span is just month, day span is just day
                            month_num = month_map_full.get(month_text)
                            if not month_num:
                                # Try abbreviated month
                                month_num = MONTH_MAP.get(month_text[:3], None)
                            day = day_text.zfill(2)
                            # Infer year from month AND day. Comparing month
                            # alone returns the current year for any date later
                            # this month, i.e. the future — on 2026-08-20 a
                            # Targa release headed "August 25" became
                            # 2026-08-25 when the page plainly said 2025.
                            post_month = int(month_num) if month_num else 0
                            year = infer_year_for_month_day(post_month, int(day)) if month_num else datetime.now().year

                        if not month_num:
                            continue

                        date_str = f"{year}-{month_num}-{day}"

                        # Get title from h3
                        title_elem = post.select_one('h3')
                        if not title_elem:
                            continue

                        title = title_elem.get_text(strip=True)
                        if not title or len(title) < 15:
                            continue

                        # Find a link - prefer article link over PDF
                        source_url = None
                        for link in post.find_all('a', href=True):
                            href = link.get('href', '')
                            if href and not href.lower().endswith('.pdf'):
                                source_url = href
                                break

                        # If no article link, use PDF link
                        if not source_url:
                            for link in post.find_all('a', href=True):
                                href = link.get('href', '')
                                if href:
                                    source_url = href
                                    break

                        if not source_url:
                            continue

                        # Build full URL
                        if not source_url.startswith('http'):
                            source_url = urljoin(news_url, source_url)

                        news = {
                            'title': clean_news_title(title, source_url),
                            'url': source_url,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': str(year)
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "DIV-POST-MONTHDAY")
                    except Exception as e:
                        logger.debug(f"Skipping malformed div.post item: {e}")
                        continue

                # ============================================================
                # STRATEGY 3: Aston Bay pattern - date in stacked divs (Mon/DD/YYYY)
                # Structure: <div class="flex"><div class="uk-width-auto">date</div><div class="uk-width-expand">title</div></div>
                # ============================================================
                for flex_container in soup.select('div.flex.flex-wrap, div[class*="flex"][class*="items-center"]'):
                    try:
                        # Look for date box with stacked month/day/year
                        date_box = flex_container.select_one('div.uk-width-auto, div[class*="shadow"]')
                        if not date_box:
                            continue

                        # Extract month, day, year from separate divs
                        divs = date_box.find_all('div', recursive=True)
                        texts = [d.get_text(strip=True) for d in divs if d.get_text(strip=True)]

                        # Look for pattern: [Mon, DD, YYYY] in text list
                        month_str = day_str = year_str = None
                        for t in texts:
                            t_lower = t.lower()
                            if t_lower in MONTH_MAP:
                                month_str = MONTH_MAP[t_lower]
                            elif t.isdigit() and 1 <= int(t) <= 31 and not year_str:
                                day_str = t.zfill(2)
                            elif t.isdigit() and len(t) == 4 and t.startswith('20'):
                                year_str = t

                        if not (month_str and day_str and year_str):
                            continue

                        date_str = f"{year_str}-{month_str}-{day_str}"

                        # Find the title link in sibling expand div
                        title_div = flex_container.select_one('div.uk-width-expand, div.px-4')
                        if not title_div:
                            continue

                        title_link = title_div.find('a', href=True)
                        if not title_link:
                            continue

                        title = title_link.get_text(strip=True)
                        href = title_link.get('href', '')

                        if not title or len(title) < 15:
                            continue

                        # Build full URL
                        if href and not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': urljoin(news_url, href),
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "ASTON")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY 4: Garibaldi uk-grid pattern - date/title in separate columns
                # Structure: <div uk-grid><div class="uk-width-1-5">DATE</div><div class="uk-width-expand">TITLE</div>...</div>
                # ============================================================
                for grid in soup.select('[uk-grid], .uk-grid'):
                    try:
                        # Look for date column (uk-width-1-5@s or similar)
                        date_col = grid.select_one('[class*="uk-width-1-5"], [class*="uk-width-auto"]')
                        if not date_col:
                            continue

                        date_text = date_col.get_text(strip=True)
                        date_str = parse_date_standalone(date_text)
                        if not date_str:
                            continue

                        # Look for title column (uk-width-expand@s)
                        title_col = grid.select_one('[class*="uk-width-expand"]')
                        if not title_col:
                            continue

                        title = title_col.get_text(strip=True)
                        if not title or len(title) < 15:
                            continue

                        # Find the VIEW or PDF link
                        view_link = grid.select_one('a[href*="/news/"]')
                        pdf_link = grid.select_one('a[href*=".pdf"]')

                        href = None
                        if view_link:
                            href = view_link.get('href', '')
                        elif pdf_link:
                            href = pdf_link.get('href', '')

                        if not href:
                            continue

                        # Build full URL
                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': urljoin(news_url, href),
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "UK-GRID")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY 4b: Avino news-entry pattern
                # Structure: <div class="news-entry" uk-grid><div class="date">DATE</div><div class="title"><a>TITLE</a></div></div>
                # ============================================================
                for entry in soup.select('.news-entry'):
                    try:
                        # Look for date column
                        date_col = entry.select_one('.date, [class*="uk-width-1-5"]')
                        if not date_col:
                            continue

                        date_text = date_col.get_text(strip=True)
                        date_str = parse_date_standalone(date_text)
                        if not date_str:
                            continue

                        # Look for title column with link
                        title_col = entry.select_one('.title, [class*="uk-width-4-5"], [class*="uk-width-expand"]')
                        if not title_col:
                            continue

                        link = title_col.select_one('a')
                        if not link:
                            continue

                        title = link.get_text(strip=True)
                        href = link.get('href', '')

                        if not title or not href:
                            continue

                        # Build full URL
                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': urljoin(news_url, href),
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "NEWS-ENTRY")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY 4c: Blue Lagoon news-archive-list pattern
                # Structure: <ul class="news-archive-list"><li><p class="date">DATE</p><p class="title">TITLE</p><p class="file"><a href="PDF">PDF</a></p></li></ul>
                # ============================================================
                for li in soup.select('ul.news-archive-list li'):
                    try:
                        # Get date from p.date
                        date_el = li.select_one('p.date')
                        if not date_el:
                            continue

                        date_text = date_el.get_text(strip=True)
                        date_str = parse_date_standalone(date_text)
                        if not date_str:
                            continue

                        # Get title from p.title
                        title_el = li.select_one('p.title')
                        if not title_el:
                            continue

                        title = title_el.get_text(strip=True)
                        if not title:
                            continue

                        # Get PDF link from p.file a
                        file_el = li.select_one('p.file a')
                        if not file_el:
                            continue

                        href = file_el.get('href', '')
                        if not href:
                            continue

                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "NEWS-ARCHIVE-LIST")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY: Surge Copper / Tailwind flex-based news layout
                # Structure: <div class="flex flex-wrap py-3 ...">
                #   <div class="w-full md:w-1/5 px-2">Nov 19, 2025</div>
                #   <div class="flex-1 ..."><a href="/news-releases/...">Title</a></div>
                # </div>
                # Key: Date is in first child div (Tailwind width class), title link in flex-1 div
                # ============================================================
                for flex_row in soup.select('div.flex.flex-wrap'):
                    try:
                        # Skip if this doesn't look like a news row (check for news-related classes)
                        row_classes = ' '.join(flex_row.get('class', []))
                        if 'nav' in row_classes.lower() or 'header' in row_classes.lower():
                            continue

                        # Get direct children divs
                        child_divs = flex_row.find_all('div', recursive=False)
                        if len(child_divs) < 2:
                            continue

                        # First div should contain the date (look for Tailwind width classes)
                        first_div = child_divs[0]
                        first_classes = ' '.join(first_div.get('class', []))

                        # Check for Tailwind responsive width classes (w-1/5, md:w-1/5, etc.)
                        if not any(c in first_classes for c in ['w-1/', 'w-full', 'px-2', 'md:w-1/']):
                            continue

                        date_text = first_div.get_text(strip=True)
                        date_str = parse_date_standalone(date_text)
                        if not date_str:
                            continue

                        # Find the link in subsequent divs (look for flex-1 or similar)
                        title_link = None
                        for div in child_divs[1:]:
                            div_classes = ' '.join(div.get('class', []))
                            if 'flex-1' in div_classes or 'flex-grow' in div_classes:
                                title_link = div.select_one('a[href]')
                                if title_link:
                                    break

                        if not title_link:
                            # Fallback: just find any link in the row
                            title_link = flex_row.select_one('a[href*="/news"]')

                        if not title_link:
                            continue

                        href = title_link.get('href', '')
                        title = title_link.get_text(strip=True)

                        if not title or len(title) < 15:
                            continue

                        # Skip PDF links
                        if href.lower().endswith('.pdf'):
                            continue

                        # Build full URL
                        if href and not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "TAILWIND-FLEX")
                    except Exception as e:
                        logger.debug(f"Skipping malformed flex news item: {e}")
                        continue

                # ============================================================
                # STRATEGY: Grande Portage / Tailwind flex layout (no flex-wrap)
                # Structure: <div class="flex">
                #   <div class="w-1/5">January 19, 2026</div>
                #   <div class="w-4/5"><a href="/news/...">Title</a></div>
                # </div>
                # Key: Date in w-1/5 child, title link in w-4/5 child
                # ============================================================
                for flex_row in soup.select('div.flex'):
                    try:
                        # Get direct children divs
                        child_divs = flex_row.find_all('div', recursive=False)
                        if len(child_divs) < 2:
                            continue

                        # Look for w-1/5 (date) and w-4/5 (title) pattern
                        date_div = None
                        title_div = None
                        for div in child_divs:
                            div_classes = ' '.join(div.get('class', []))
                            if 'w-1/5' in div_classes:
                                date_div = div
                            elif 'w-4/5' in div_classes:
                                title_div = div

                        if not date_div or not title_div:
                            continue

                        # Extract date
                        date_text = date_div.get_text(strip=True)
                        date_str = parse_date_standalone(date_text)
                        if not date_str:
                            continue

                        # Extract title and link from title_div
                        title_link = title_div.select_one('a[href]')
                        if not title_link:
                            continue

                        href = title_link.get('href', '')
                        title = title_link.get_text(strip=True)

                        if not title or len(title) < 15:
                            continue

                        # Skip PDF links
                        if href.lower().endswith('.pdf'):
                            continue

                        # Build full URL
                        if href and not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "TAILWIND-W15-W45")
                    except Exception as e:
                        logger.debug(f"Skipping malformed w-1/5 news item: {e}")
                        continue

                # ============================================================
                # STRATEGY 4d.5: Elementor Toggle/Accordion pattern (Lahontan Gold, Avalon)
                # Structure: <div id="elementor-tab-content-XXXX" class="elementor-tab-content ..." data-tab="N">
                #   <p>Date</p><p><a href="...">Title</a></p>
                #   <p>Date</p><p><a href="...">Title</a></p>
                # Alternating <p> tags with dates and links
                # Year may be in tab title: <div class="elementor-tab-title" data-tab="N">2026</div>
                # Date may be without year: "January 19" or "November 24th"
                # ============================================================
                for tab_content in soup.select('[id^="elementor-tab-content-"]'):
                    try:
                        # Get year from associated tab title if available
                        tab_year = None
                        data_tab = tab_content.get('data-tab')
                        if data_tab:
                            # Find matching tab title by data-tab attribute
                            tab_title = soup.select_one(f'.elementor-tab-title[data-tab="{data_tab}"]')
                            if tab_title:
                                title_text = tab_title.get_text(strip=True)
                                year_match = re.match(r'^(20\d{2})$', title_text)
                                if year_match:
                                    tab_year = year_match.group(1)

                        # Get all <p> tags in this tab
                        p_tags = tab_content.find_all('p', recursive=False)
                        if len(p_tags) < 2:
                            # Also check for nested p tags
                            p_tags = tab_content.find_all('p')

                        i = 0
                        while i < len(p_tags) - 1:
                            try:
                                date_p = p_tags[i]
                                link_p = p_tags[i + 1]

                                # Check if first p contains a date (no link)
                                if date_p.find('a'):
                                    # This p has a link, skip to check next pair
                                    i += 1
                                    continue

                                date_text = date_p.get_text(strip=True)

                                # Try to parse with year first
                                date_str = parse_date_standalone(date_text)

                                # If no year in date text and we have tab_year, construct full date
                                if not date_str and tab_year:
                                    # Handle formats like "January 19", "November 24th", "Oct 9th"
                                    # Remove ordinal suffixes (st, nd, rd, th)
                                    clean_date = re.sub(r'(\d+)(st|nd|rd|th)', r'\1', date_text, flags=re.IGNORECASE)
                                    # Try "Month DD, YYYY" format
                                    date_str = parse_date_standalone(f"{clean_date}, {tab_year}")
                                    if not date_str:
                                        # Try "Month DD YYYY" format (no comma)
                                        date_str = parse_date_standalone(f"{clean_date} {tab_year}")

                                # Check if second p contains a link
                                link = link_p.find('a')
                                if not link:
                                    i += 1
                                    continue

                                href = link.get('href', '')
                                title = link.get_text(strip=True)

                                if not href or not title or len(title) < 10:
                                    i += 2
                                    continue

                                # Make URL absolute
                                if href and not href.startswith('http'):
                                    href = urljoin(news_url, href)

                                # For Elementor toggle, allow PDF links on the same domain
                                # These are often direct press release PDFs (Lahontan pattern)
                                href_domain = urlparse(href).netloc.replace('www.', '')
                                source_domain = urlparse(news_url).netloc.replace('www.', '')
                                is_same_domain_pdf = href.lower().endswith('.pdf') and href_domain == source_domain

                                if not is_same_domain_pdf and not is_valid_news_url(href):
                                    i += 2
                                    continue

                                # Extract year from URL path - more reliable than displayed date
                                # URL patterns: /2026/01/ or filenames like 27JAN2026-FINAL.pdf
                                url_year = None
                                url_year_match = re.search(r'/(\d{4})/\d{1,2}/', href)
                                if url_year_match:
                                    url_year = url_year_match.group(1)
                                else:
                                    # Check filename for patterns like 27JAN2026
                                    filename_year_match = re.search(r'\d{1,2}[A-Z]{3}(\d{4})', href.upper())
                                    if filename_year_match:
                                        url_year = filename_year_match.group(1)

                                # If URL year differs from parsed date year, use URL year
                                final_date = date_str
                                if url_year and date_str:
                                    parsed_year = date_str[:4]
                                    if url_year != parsed_year:
                                        final_date = url_year + date_str[4:]

                                news = {
                                    'title': clean_news_title(title, href),
                                    'url': href,
                                    'date': final_date,
                                    'document_type': 'news_release',
                                    'year': final_date[:4] if final_date else None
                                }
                                _add_news_item(news_by_url, news, cutoff_date, "ELEMENTOR-TOGGLE")
                                i += 2  # Move to next date/link pair
                            except Exception:
                                i += 1
                                continue
                    except Exception as e:
                        logger.debug(f"Skipping malformed elementor-tab item: {e}")
                        continue

                # ============================================================
                # STRATEGY 4d.6: Divi Toggle/Accordion pattern (Cantex)
                # Structure: <div class="et_pb_toggle ...">
                #   <h5 class="et_pb_toggle_title">2026</h5>
                #   <div class="et_pb_toggle_content">
                #     <p><strong>28 JANUARY 2026</strong>Title text – <a href="PDF">Read More</a></p>
                #   </div>
                # </div>
                # Date is in <strong>, title is text after date, link is "Read More" to PDF
                # ============================================================
                for toggle in soup.select('.et_pb_toggle'):
                    try:
                        # Get year from toggle title (h5.et_pb_toggle_title)
                        toggle_year = None
                        title_el = toggle.select_one('.et_pb_toggle_title')
                        if title_el:
                            title_text = title_el.get_text(strip=True)
                            year_match = re.match(r'^(20\d{2})$', title_text)
                            if year_match:
                                toggle_year = year_match.group(1)

                        # Get content div
                        content_div = toggle.select_one('.et_pb_toggle_content')
                        if not content_div:
                            continue

                        # Process each <p> element
                        for p_tag in content_div.find_all('p'):
                            try:
                                # Get the strong element containing date
                                strong_el = p_tag.find('strong')
                                if not strong_el:
                                    continue

                                date_text = strong_el.get_text(strip=True)
                                # Parse date (format: "28 JANUARY 2026" or "15 AUGUST 2025")
                                date_str = parse_date_standalone(date_text)

                                # If no year in date, try adding toggle_year
                                if not date_str and toggle_year:
                                    date_str = parse_date_standalone(f"{date_text} {toggle_year}")

                                # Get the link (usually "Read More")
                                link = p_tag.find('a', href=True)
                                if not link:
                                    continue

                                href = link.get('href', '')
                                if not href:
                                    continue

                                # Make URL absolute
                                if not href.startswith('http'):
                                    href = urljoin(news_url, href)

                                # Extract title: text after <strong> but before the link
                                # Full p text minus date and "Read More" link text
                                full_text = p_tag.get_text(strip=True)
                                link_text = link.get_text(strip=True)

                                # Remove date from beginning and link text from end
                                title = full_text
                                if date_text and title.startswith(date_text):
                                    title = title[len(date_text):].strip()
                                if link_text and title.endswith(link_text):
                                    title = title[:-len(link_text)].strip()

                                # Clean up separators like " – " or " - "
                                title = re.sub(r'\s*[–—-]\s*$', '', title).strip()

                                if not title or len(title) < 10:
                                    continue

                                # Allow same-domain PDFs (press releases)
                                href_domain = urlparse(href).netloc.replace('www.', '')
                                source_domain = urlparse(news_url).netloc.replace('www.', '')
                                is_same_domain_pdf = href.lower().endswith('.pdf') and href_domain == source_domain

                                if not is_same_domain_pdf and not is_valid_news_url(href):
                                    continue

                                news = {
                                    'title': clean_news_title(title, href),
                                    'url': href,
                                    'date': date_str,
                                    'document_type': 'news_release',
                                    'year': date_str[:4] if date_str else toggle_year
                                }
                                _add_news_item(news_by_url, news, cutoff_date, "DIVI-TOGGLE")
                            except Exception:
                                continue
                    except Exception as e:
                        logger.debug(f"Skipping malformed divi-toggle item: {e}")
                        continue

                # ============================================================
                # STRATEGY 4d.7: Joomla Category List table (Firefox Gold, Homeland Uranium)
                # Structure: <table class="com-content-category__table ...">
                #   <tr class="cat-list-row0">
                #     <th class="list-title"><a href="...">Title</a></th>
                #     <td class="list-date small">20 Jan, 2026</td>
                #   </tr>
                # </table>
                # Date format detection: Some Joomla sites use DD.MM.YYYY (European)
                # which is ambiguous when both day/month <= 12. Detect format by
                # checking if ANY date on the page has first number > 12 (must be DD).
                # ============================================================
                joomla_cat_rows = soup.select('tr[class^="cat-list-row"]')
                if joomla_cat_rows:
                    # Detect DD.MM.YYYY vs MM.DD.YYYY from unambiguous dates
                    joomla_is_dmy = False
                    for _cr in joomla_cat_rows:
                        _dc = _cr.select_one('.list-date')
                        if _dc:
                            # Dots or dashes: Silver Dollar's list reads "07-10-26".
                            _dm = re.match(r'^(\d{1,2})([.\-])(\d{1,2})\2\d{2,4}$', _dc.get_text(strip=True))
                            if _dm and int(_dm.group(1)) > 12:
                                joomla_is_dmy = True
                                break

                for cat_row in joomla_cat_rows:
                    try:
                        # Get title from .list-title link
                        title_cell = cat_row.select_one('.list-title')
                        if not title_cell:
                            continue
                        link = title_cell.find('a', href=True)
                        if not link:
                            continue

                        href = link.get('href', '')
                        title = link.get_text(strip=True)
                        if not href or not title or len(title) < 10:
                            continue

                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        if not is_valid_news_url(href):
                            continue

                        # Get date from .list-date
                        date_cell = cat_row.select_one('.list-date')
                        date_str = None
                        if date_cell:
                            date_text = date_cell.get_text(strip=True)
                            # If DD.MM.YYYY format detected, parse directly
                            if joomla_is_dmy:
                                dmy_match = re.match(r'^(\d{1,2})([.\-])(\d{1,2})\2(20\d{2}|\d{2})$', date_text)
                                if dmy_match:
                                    day, sep, month, year = dmy_match.groups()
                                    if sep == '-' and len(year) == 2 and int(day) > 12:
                                        # "26-11-05" may be year-first.
                                        date_str = _short_dashed_date(day, month, year)
                                    else:
                                        if len(year) == 2:
                                            year = f"20{year}"
                                        # None for a month above 12 or a future date.
                                        date_str = reject_if_future(
                                            f"{year}-{month.zfill(2)}-{day.zfill(2)}")
                                else:
                                    date_str = parse_date_standalone(date_text)
                            else:
                                date_str = parse_date_standalone(date_text)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "JOOMLA-CATLIST")
                    except Exception as e:
                        logger.debug(f"Skipping malformed joomla cat-list item: {e}")
                        continue

                # STRATEGY 4d.7b: table rows of a bare date and a headline,
                # the link on either cell (Solitario's WP Table Builder list).
                try:
                    for news in _table_date_rows(soup, news_url):
                        _add_news_item(news_by_url, news, cutoff_date, "TABLE-DATE-ROW")
                except Exception as e:
                    logger.debug(f"Skipping table date rows: {e}")

                # STRATEGY 4d.7b2: a Webflow CMS collection list (Churchill,
                # Oreterra): link, heading and bare date per `.w-dyn-item`.
                try:
                    for news in _webflow_collection_items(soup, news_url):
                        _add_news_item(news_by_url, news, cutoff_date, "WEBFLOW")
                except Exception as e:
                    logger.debug(f"Skipping webflow collection items: {e}")

                # STRATEGY 4d.7b3: three listing shapes with the date outside
                # the headline link: rows under a year heading (Power
                # Metallic), a date link followed by the headline (Almadex),
                # Avada post cards (Silver X).
                for label, finder in (("YEAR-GROUP-ROW", _year_group_row_items),
                                      ("DATE-LINK-TITLE", _date_link_title_items),
                                      ("AVADA-POST-CARD", _avada_post_card_items)):
                    try:
                        for news in finder(soup, news_url):
                            # Power Metallic's cards carry a short form the
                            # site wrote, not the release's headline, which
                            # is the heading of its page and what its
                            # address spells. Read for a row inside the
                            # window whose own words the address does not
                            # spell; the daily crawl put the short forms
                            # back over 14 headlines corrected by hand.
                            if (label == "YEAR-GROUP-ROW" and headline_reads < HEADLINE_READS_PER_CRAWL
                                    and news['url'].rstrip('/') not in news_by_url
                                    and datetime.strptime(news['date'], '%Y-%m-%d') >= cutoff_date
                                    and is_short_form_of_its_address(news['title'], news['url'])):
                                headline_reads += 1
                                spelled = headline_spelled_by_address(
                                    await _raw_page_html(http_session, news['url']), news['url'])
                                if spelled:
                                    news['title'] = clean_news_title(spelled, news['url'])
                            _add_news_item(news_by_url, news, cutoff_date, label)
                    except Exception as e:
                        logger.debug(f"Skipping {label} items: {e}")

                # STRATEGY 4d.7b4: rows whose link is their date and whose
                # words open the release (Metals Creek). The headline is on
                # the release's own page, read plainly, and only for a row
                # inside the window that no other reader has taken.
                try:
                    for row in _date_link_teaser_rows(soup, news_url):
                        if row['url'].rstrip('/') in news_by_url:
                            continue
                        if datetime.strptime(row['date'], '%Y-%m-%d') < cutoff_date:
                            continue
                        if headline_reads >= HEADLINE_READS_PER_CRAWL:
                            break
                        headline_reads += 1
                        headline = headline_on_page(await _raw_page_html(http_session, row['url']),
                                                    row['teaser'], row['date'])
                        if not headline:
                            logger.info(f"[DATE-LINK-TEASER] no heading on the page opens its teaser: {row['url']}")
                            continue
                        news = {'title': clean_news_title(headline, row['url']), 'url': row['url'],
                                'date': row['date'], 'document_type': 'news_release', 'year': row['date'][:4]}
                        _add_news_item(news_by_url, news, cutoff_date, "DATE-LINK-TEASER")
                except Exception as e:
                    logger.debug(f"Skipping date-link teaser rows: {e}")

                # STRATEGY 4d.7c: articles of a bare date, an unlinked heading
                # and a "View Release" button (Fortune Bay's news page).
                try:
                    for news in _article_button_items(soup, news_url):
                        _add_news_item(news_by_url, news, cutoff_date, "ARTICLE-BTN")
                except Exception as e:
                    logger.debug(f"Skipping article-button items: {e}")

                # STRATEGY 4d.7c2: rows an Elementor page builds from a
                # headline widget, a date widget and a "Read More" button
                # (Omega Pacific).
                try:
                    for news in _elementor_button_row_items(soup, news_url):
                        _add_news_item(news_by_url, news, cutoff_date, "ELEMENTOR-BTN")
                except Exception as e:
                    logger.debug(f"Skipping Elementor button rows: {e}")

                # STRATEGY 4d.7c3: cards of a date, an unlinked heading and a
                # "Read Full Release" button in plain <div>s (Rocky Shore,
                # Adyton).
                try:
                    for news in _button_card_items(soup, news_url):
                        _add_news_item(news_by_url, news, cutoff_date, "BUTTON-CARD")
                except Exception as e:
                    logger.debug(f"Skipping button cards: {e}")

                # STRATEGY 4d.7d: rows that are one <a href="YYYYMMDD-slug">
                # around a date and a title, on a site whose bare hrefs mean
                # the site root (MetalSource). Before the generic link pass,
                # so its slug wins the de-duplication.
                try:
                    for news in _dated_slug_row_items(soup, news_url):
                        _add_news_item(news_by_url, news, cutoff_date, "DATED-SLUG")
                except Exception as e:
                    logger.debug(f"Skipping dated-slug rows: {e}")

                # ============================================================
                # STRATEGY 4d.8: Super RSS Reader Pro plugin (Metals Group)
                # WordPress plugin that pulls RSS feeds and renders as tabbed grid
                # Structure: <div class="srr-item">
                #   <div class="srr-title"><a href="..." title="Full Title">Title</a></div>
                #   <div class="srr-meta"><time class="srr-date">3 February 2026</time></div>
                # </div>
                # ============================================================
                srr_items = soup.select('div.srr-item')
                if srr_items:
                    srr_count = 0
                    for srr_item in srr_items:
                        try:
                            title_div = srr_item.select_one('div.srr-title a')
                            if not title_div:
                                continue

                            href = title_div.get('href', '')
                            # Prefer title attribute (untruncated) over text content
                            title = title_div.get('title', '') or title_div.get_text(strip=True)
                            if not href or not title or len(title) < 10:
                                continue

                            if not href.startswith('http'):
                                href = urljoin(news_url, href)

                            if not is_valid_news_url(href):
                                continue

                            # Get date from time.srr-date
                            date_str = None
                            time_el = srr_item.select_one('time.srr-date')
                            if time_el:
                                date_str = parse_date_standalone(time_el.get_text(strip=True))

                            news = {
                                'title': clean_news_title(title, href),
                                'url': href,
                                'date': date_str,
                                'document_type': 'news_release',
                                'year': date_str[:4] if date_str else None
                            }
                            if _add_news_item(news_by_url, news, cutoff_date, "SRR"):
                                srr_count += 1
                        except Exception as e:
                            logger.debug(f"Skipping malformed SRR item: {e}")
                            continue

                    if srr_count > 0:
                        logger.info(f"[SRR] Found {srr_count} news items from Super RSS Reader")

                # ============================================================
                # STRATEGY 4d.9: Tectonic Metals / Blender news-listing pattern
                # Structure: <div class="news-listing">
                #   <div class="item full|column">
                #     <div class="date">Feb 5, 2026</div>
                #     <div class="title">Title text...</div>
                #     <a href="relative-slug" class="button">Read +</a>
                #   </div>
                # </div>
                # ============================================================
                for item in soup.select('.news-listing .item, div.news-listing > div.item'):
                    try:
                        # Get date from div.date
                        date_el = item.select_one('.date, div.date')
                        date_str = None
                        if date_el:
                            date_text = date_el.get_text(strip=True)
                            date_str = parse_date_standalone(date_text)

                        # Get title from div.title
                        title_el = item.select_one('.title, div.title')
                        if not title_el:
                            continue
                        title = title_el.get_text(strip=True)
                        if not title or len(title) < 10:
                            continue

                        # Get link from a.button or any link
                        link = item.select_one('a.button, a[href]')
                        if not link:
                            continue
                        href = link.get('href', '')
                        if not href:
                            continue

                        # Make URL absolute
                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        if not is_valid_news_url(href):
                            continue

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "NEWS-LISTING")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news-listing item: {e}")
                        continue

                # ============================================================
                # STRATEGY 4d.10: Joomla Gridbox BA-BLOG-POST pattern (Transition Metals)
                # Structure: <div class="ba-blog-post">
                #   <div class="ba-blog-post-content">
                #     <div class="ba-blog-post-title-wrapper">
                #       <h2 class="ba-blog-post-title"><a href="/news/slug">Title</a></h2>
                #     </div>
                #     <div class="ba-blog-post-info-wrapper">
                #       <span class="ba-blog-post-date"><span>January 27th, 2026</span></span>
                #     </div>
                #   </div>
                # </div>
                # ============================================================
                for post in soup.select('.ba-blog-post'):
                    try:
                        # Get title from .ba-blog-post-title a
                        title_link = post.select_one('.ba-blog-post-title a')
                        if not title_link:
                            continue

                        title = title_link.get_text(strip=True)
                        if not title or len(title) < 10:
                            continue

                        href = title_link.get('href', '')
                        if not href:
                            continue

                        # Make URL absolute
                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        if not is_valid_news_url(href):
                            continue

                        # Get date from .ba-blog-post-date span
                        date_str = None
                        date_el = post.select_one('.ba-blog-post-date span')
                        if date_el:
                            date_text = date_el.get_text(strip=True)
                            date_str = parse_date_standalone(date_text)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "BA-BLOG-POST")
                    except Exception as e:
                        logger.debug(f"Skipping malformed ba-blog-post item: {e}")
                        continue

                # ============================================================
                # STRATEGY 4d.11: Sitekit CMS DOM structure (Treasure Oakes)
                # Structure: News items in collapsible sections with:
                #   div.secHead > div.secTitle > a.secCptn[href] > span.fmCptnMain (date)
                #   div.secBody p.plain font.plainlarge (title)
                # Detection: nccdn.net CDN or SK.React.Component in HTML
                # ============================================================
                if 'nccdn.net' in result.html or 'SK.React.Component' in result.html:
                    # Find all section headers with secCptn links
                    for sec_head in soup.select('.secHead'):
                        try:
                            # Get the link with date
                            link = sec_head.select_one('a.secCptn[href]')
                            if not link:
                                continue

                            href = link.get('href', '')
                            if not href or href == '#':
                                continue

                            # Get date from span.fmCptnMain inside the link
                            date_el = link.select_one('.fmCptnMain')
                            if not date_el:
                                continue

                            date_text = date_el.get_text(strip=True)
                            date_str = parse_date_standalone(date_text)

                            # Find the corresponding secBody for the title
                            # Usually it's the next sibling after secHead's parent
                            sec_body = sec_head.find_next_sibling('div', class_='secBody')
                            if not sec_body:
                                # Try finding via parent
                                parent = sec_head.parent
                                if parent:
                                    sec_body = parent.select_one('.secBody')

                            if not sec_body:
                                continue

                            # Get title - try font.plainlarge first (most reliable),
                            # then iterate p.plain elements to find non-empty text
                            title = ''
                            title_el = sec_body.select_one('font.plainlarge')
                            if title_el:
                                title = title_el.get_text(strip=True)
                            if not title:
                                # Try all p.plain elements and find one with text
                                for p_el in sec_body.select('p.plain'):
                                    p_text = p_el.get_text(strip=True)
                                    if p_text and len(p_text) >= 10:
                                        title = p_text
                                        break

                            if not title or len(title) < 10:
                                continue

                            # Validate URL
                            if not href.startswith('http'):
                                href = urljoin(news_url, href)

                            if not is_valid_news_url(href):
                                continue

                            news = {
                                'title': clean_news_title(title, href),
                                'url': href,
                                'date': date_str,
                                'document_type': 'news_release',
                                'year': date_str[:4] if date_str else None
                            }
                            _add_news_item(news_by_url, news, cutoff_date, "SITEKIT-DOM")
                        except Exception as e:
                            logger.debug(f"Skipping malformed sitekit item: {e}")
                            continue

                # ============================================================
                # STRATEGY 4d.12: Q4 Web Systems MODULE-NEWS pattern (Western Exploration)
                # Structure: div.module_item containing:
                #   - div.module_date-text > span.module_date-text (date)
                #   - div.module_headline > a.module_headline-link (title + URL)
                # or, Discovery's press-release list (2026-12-01):
                #   - div.module_headline-text > p: the date, then
                #     span.module_date-time holding the headline
                #   - div.module_links: "Download PDF" to q4cdn and
                #     "Read more" to the release's own page
                # The release's own page is the address wherever the item
                # links one (its PDF is named by _name_q4_pdfs), and the
                # headline is read without its screen-reader text.
                # ============================================================
                for item in soup.select('.module_item'):
                    try:
                        date_el = item.select_one('.module_date-text')
                        headline_box = item.select_one('.module_headline-text')
                        own_pages, _pdfs = _q4_item_links(item, news_url)
                        if date_el:
                            date_str = parse_date_standalone(date_el.get_text(strip=True))
                            link = item.select_one('.module_headline-link, .module_headline a')
                            if not link:
                                continue
                            href = link.get('href', '')
                            if not href:
                                continue
                            title = _visible_text(link)
                        elif headline_box and headline_box.select_one('.module_date-time') and own_pages:
                            headline_el = headline_box.select_one('.module_date-time')
                            title = _visible_text(headline_el)
                            date_copy = BeautifulSoup(str(headline_box), 'html.parser')
                            for el in date_copy.select('.module_date-time'):
                                el.decompose()
                            date_str = parse_date_standalone(_visible_text(date_copy))
                            href = own_pages[0]
                        else:
                            continue
                        if not title or len(title) < 10:
                            continue

                        # Build full URL
                        if not href.startswith('http'):
                            href = urljoin(news_url, href)
                        if _is_pdf_address(href) and own_pages:
                            href = own_pages[0]

                        if not is_valid_news_url(href):
                            continue

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "MODULE-NEWS")
                    except Exception as e:
                        logger.debug(f"Skipping malformed module-news item: {e}")
                        continue

                # ============================================================
                # STRATEGY 4d: Ultimate Elements Grid pattern (CanAlaska)
                # Structure: <div class="uc_post_title"><a><div class="ue_p_title">TITLE</div></a></div>
                #            <div class="ue-meta-data"><div class="ue-grid-item-meta-data">DATE</div></div>
                # ============================================================
                # Find all title elements
                for title_div in soup.select('.uc_post_title'):
                    try:
                        # Get the link
                        link = title_div.select_one('a')
                        if not link:
                            continue

                        href = link.get('href', '')
                        if not href:
                            continue

                        # Get title from ue_p_title inside link
                        title_el = link.select_one('.ue_p_title') or link
                        title = title_el.get_text(strip=True)
                        if not title or len(title) < 10:
                            continue

                        # Find date - look in next siblings for ue-meta-data or ue-grid-item-meta-data
                        date_str = None
                        # Check siblings after title_div
                        for sibling in title_div.find_next_siblings():
                            date_el = sibling.select_one('.ue-grid-item-meta-data') if sibling.name else None
                            if not date_el and hasattr(sibling, 'get') and 'ue-grid-item-meta-data' in sibling.get('class', []):
                                date_el = sibling
                            if date_el:
                                date_text = date_el.get_text(strip=True)
                                date_str = parse_date_standalone(date_text)
                                break
                            # Stop if we hit another title
                            if sibling.select_one('.uc_post_title'):
                                break

                        # Also try parent container
                        if not date_str:
                            parent = title_div.find_parent(['div', 'article', 'li'])
                            for _ in range(5):
                                if parent is None:
                                    break
                                date_el = parent.select_one('.ue-grid-item-meta-data')
                                if date_el:
                                    date_text = date_el.get_text(strip=True)
                                    date_str = parse_date_standalone(date_text)
                                    break
                                parent = parent.find_parent(['div', 'article', 'li'])

                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "UE-GRID")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY 4e: Cassiar Gold pattern - news_item with h3 date
                # Structure: <div class="news_item"><h3>23 January 2026</h3><p><a href="...">Title</a></p></div>
                # ============================================================
                for news_item in soup.select('.news_item, .newsItem'):
                    try:
                        # Get date from h3
                        date_el = news_item.select_one('h3')
                        date_str = None
                        if date_el:
                            date_str = parse_date_standalone(date_el.get_text(strip=True))

                        # Get link and title from p > a
                        link = news_item.select_one('p a, a')
                        if not link:
                            continue

                        href = link.get('href', '')
                        title = link.get_text(strip=True)

                        if not href or not title or len(title) < 10:
                            continue

                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "NEWS-ITEM-H3")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY 4f: Cosa Resources pattern - div.news-link with date in parent
                # Structure: <div class="flex...">Jan 21, 2026<div class="news-link"><a href="...">Title</a></div></div>
                # ============================================================
                for news_link in soup.select('div.news-link, .news-link'):
                    try:
                        link = news_link.select_one('a')
                        if not link:
                            continue

                        href = link.get('href', '')
                        title = link.get_text(strip=True)

                        if not href or not title or len(title) < 10:
                            continue

                        # Skip if not a news release URL
                        if '/news' not in href.lower():
                            continue

                        date_str = _news_link_date(news_link)

                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "NEWS-LINK")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY 4g: Globex Mining pattern - PDF press releases with embedded titles
                # Structure: Text contains "Month DD, YYYY<Title>View English PDF" where link says "View PDF"
                # The actual title is between the date and the generic PDF link text
                # ============================================================
                for pdf_link in soup.select('a[href*=".pdf"]'):
                    try:
                        href = pdf_link.get('href', '')
                        link_text = pdf_link.get_text(strip=True).lower()

                        # Only process generic PDF link text (not actual titles)
                        if not any(x in link_text for x in ['view', 'pdf', 'download', 'english', 'french']):
                            continue

                        # Skip if already found this URL
                        if href in news_by_url:
                            continue

                        # Get parent element that contains both date and title
                        parent = pdf_link.find_parent()
                        while parent and parent.name not in ['tr', 'div', 'li', 'article', 'p', 'td']:
                            parent = parent.find_parent()

                        if not parent:
                            continue

                        parent_text = parent.get_text(strip=True)

                        # Extract date and title using regex
                        # Pattern: MonthName DD, YYYY followed by title text followed by View/Share
                        match = re.match(
                            r'(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),?\s+(20\d{2})\s*(.+?)(?:View|Share|Download|PDF|English|French)',
                            parent_text, re.IGNORECASE
                        )

                        if not match:
                            continue

                        month_name, day, year, title = match.groups()
                        title = title.strip()

                        # Skip if title is too short or looks like a generic label
                        if len(title) < 15:
                            continue

                        # Build date string
                        month = MONTH_MAP.get(month_name.lower(), '01')
                        date_str = f"{year}-{month}-{day.zfill(2)}"

                        # Build full URL
                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': year
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "PDF-EMBEDDED-TITLE")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY 4h: GoGold Resources pattern - div.file with p and span
                # Structure: <div class="file"><p>Title<br/><span>Date</span></p><a href="PDF">Download</a></div>
                # ============================================================
                for file_div in soup.select('div.file'):
                    try:
                        # Find the paragraph with title and date
                        p_elem = file_div.select_one('p')
                        if not p_elem:
                            continue

                        # Extract date from span inside p
                        date_span = p_elem.select_one('span')
                        date_str = None
                        if date_span:
                            date_str = parse_date_standalone(date_span.get_text(strip=True))

                        # Extract title - it's the text before the span/br
                        # Get all text and remove the date part
                        full_text = p_elem.get_text(separator=' ', strip=True)
                        title = full_text
                        if date_span:
                            date_text = date_span.get_text(strip=True)
                            title = full_text.replace(date_text, '').strip()

                        if not title or len(title) < 15:
                            continue

                        # Find PDF link
                        link = file_div.select_one('a[href*=".pdf"], a.btn')
                        if not link:
                            continue

                        href = link.get('href', '')
                        if not href:
                            continue

                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "FILE-DIV")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY 4i: ProcessWire CMS / Generic PDF List pattern (Viva Gold)
                # Structure: <li> elements containing PDF links with dates in sibling text
                # Example: <li><div><div>Jan 14, 2026</div></div><div><a href="...pdf">Title</a></div></li>
                # Key: PDF links ARE the news items, not links to HTML pages
                # ============================================================
                for li in soup.select('li'):
                    try:
                        # Find PDF link in this list item
                        pdf_link = li.select_one('a[href$=".pdf"], a[href*=".pdf"]')
                        if not pdf_link:
                            continue

                        href = pdf_link.get('href', '')
                        if not href or '.pdf' not in href.lower():
                            continue

                        # A row that links its release's own page under the
                        # headline is that page's, and the PDF beside it is
                        # the same release's file. Yukon Metals (2026-11-25)
                        # puts the headline link and an empty PDF icon in each
                        # <li>; the file was stored a second time under its
                        # file name ("24 07 17 Star River Nr Final") or the
                        # list's run-together text, 35 rows.
                        if _links_its_own_page(li):
                            continue

                        # Skip if already found this URL
                        url_norm = href.split('?')[0].rstrip('/')
                        if any(url_norm in str(existing.get('url', '')) for existing in news_by_url.values()):
                            continue

                        # Get title from link text (should be descriptive, not "PDF" or "Download")
                        title = pdf_link.get_text(strip=True)
                        if not title or len(title) < 15 or title.lower() in ['pdf', 'download', 'view', 'view pdf']:
                            # The row's other words for the file, minus dates
                            title = _pdf_row_title(li, pdf_link)
                            if not title or len(title) < 15:
                                continue

                        # Look for date in list item text
                        li_text = li.get_text(strip=True)
                        date_str = None
                        date_pattern = r'(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+(\d{1,2}),?\s*(20\d{2})'
                        date_match = re.search(date_pattern, li_text, re.IGNORECASE)
                        if date_match:
                            month_abbr = date_match.group(1)[:3].lower()
                            day = date_match.group(2).zfill(2)
                            year = date_match.group(3)
                            month = MONTH_MAP.get(month_abbr, '01')
                            date_str = f"{year}-{month}-{day}"

                        # Build full URL
                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "PDF-LIST")
                    except Exception as e:
                        logger.debug(f"Skipping malformed PDF list item: {e}")
                        continue

                # ============================================================
                # STRATEGY 5a: 55 North Mining - Homepage PDF news pattern
                # News links to PDFs with date in span, title as text
                # ============================================================
                for news_div in soup.select('div.news'):
                    try:
                        # Find PDF link
                        link = news_div.select_one('a[href$=".pdf"], a[href*=".pdf"]')
                        if not link:
                            for a in news_div.select('a'):
                                if '.pdf' in a.get('href', '').lower():
                                    link = a
                                    break
                        if not link:
                            continue

                        href = link.get('href', '')
                        if not href:
                            continue

                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        # Extract date from span inside link
                        date_str = None
                        date_span = link.select_one('span')
                        if date_span:
                            date_text = date_span.get_text(strip=True).lstrip('\xa0').strip()
                            date_str = parse_date_standalone(date_text)

                        # Extract title
                        full_text = link.get_text(separator=' ', strip=True)
                        title = full_text
                        if date_span:
                            date_text = date_span.get_text(strip=True)
                            title = full_text.replace(date_text, '').strip()
                        title = re.sub(r'^\s*[\-–—]\s*', '', title).strip()

                        if not title or len(title) < 15:
                            continue

                        news = {
                            'title': clean_news_title(title, href),
                            'url': urljoin(news_url, href),
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "PDF-NEWS")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY 5a-SQUARESPACE: Squarespace PDF-only news pages (BWR Exploration)
                # Structure: Direct PDF links (often /s/*.pdf) where filename contains date+title
                # Examples: /s/2025-12-31-BWR_News-Release_Final.pdf
                #           /s/20250820_BWR_Comprehensive-News-Release_Final.pdf
                #           /s/Press-release-BWR-Electro-Dec-27-2024.pdf
                # Key: Extract date and title from the PDF filename itself
                # ============================================================
                squarespace_pdfs = soup.select('a[href*="/s/"][href$=".pdf"], a.sqs-button-element[href$=".pdf"], a.sqs-block-button-element[href$=".pdf"]')
                if len(squarespace_pdfs) >= 3:  # At least 3 PDF links to consider this a PDF news page
                    # Buttons that read "Aug 18 - Headline" under a heading
                    # that is the year (Inventus): the headline and the day
                    # are the button's, not the file name's ("IVS_PR_..."
                    # leaves no title at all and the link was skipped).
                    lead_rows = _lead_rows_under_year_headings(soup, squarespace_pdfs, news_url)
                    for pdf_link in squarespace_pdfs:
                        try:
                            href = pdf_link.get('href', '')
                            if not href or '.pdf' not in href.lower():
                                continue

                            # Build full URL
                            if not href.startswith('http'):
                                href = urljoin(news_url, href)

                            # Skip if already found
                            url_norm = href.split('?')[0].rstrip('/')
                            if any(url_norm in str(existing.get('url', '')) for existing in news_by_url.values()):
                                continue

                            led = lead_rows.get(id(pdf_link))
                            if led:
                                news = {
                                    'title': clean_news_title(led[1], href),
                                    'url': href,
                                    'date': led[0],
                                    'document_type': 'news_release',
                                    'year': led[0][:4]
                                }
                                _add_news_item(news_by_url, news, cutoff_date, "YEAR-HEADING")
                                continue

                            # Extract filename for date/title parsing
                            filename = href.split('/')[-1].replace('.pdf', '').replace('.PDF', '')

                            # Try to extract date from filename - multiple patterns
                            date_str = None
                            title = None

                            # Pattern 1: YYYY-MM-DD at start (e.g., 2025-12-31-BWR_News-Release)
                            date_match = re.match(r'^(\d{4})-(\d{2})-(\d{2})[-_](.+)$', filename)
                            if date_match:
                                year, month, day = date_match.group(1), date_match.group(2), date_match.group(3)
                                date_str = f"{year}-{month}-{day}"
                                title = date_match.group(4)

                            # Pattern 2: YYYYMMDD at start (e.g., 20250820_BWR_Comprehensive)
                            if not date_str:
                                date_match = re.match(r'^(\d{4})(\d{2})(\d{2})[-_](.+)$', filename)
                                if date_match:
                                    year, month, day = date_match.group(1), date_match.group(2), date_match.group(3)
                                    date_str = f"{year}-{month}-{day}"
                                    title = date_match.group(4)

                            # Pattern 3: Month-DD-YYYY anywhere (e.g., Press-release-BWR-Feb-14-2025-FINAL)
                            if not date_str:
                                date_match = re.search(r'[-_](Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)[-_]?(\d{1,2})[-_]?(\d{4})', filename, re.IGNORECASE)
                                if date_match:
                                    month_abbr = date_match.group(1)[:3].lower()
                                    day = date_match.group(2).zfill(2)
                                    year = date_match.group(3)
                                    month = MONTH_MAP.get(month_abbr, '01')
                                    date_str = f"{year}-{month}-{day}"
                                    # Title from parts before and after date (but not the "FINAL" etc after)
                                    title = filename[:date_match.start()]

                            # Pattern 3b: MM-DD-YYYY anywhere (e.g., BWR-News-Release-05-21-2024-Plans)
                            if not date_str:
                                date_match = re.search(r'[-_](\d{2})[-_](\d{2})[-_](\d{4})(?:[-_]|$)', filename)
                                if date_match:
                                    month, day, year = date_match.group(1), date_match.group(2), date_match.group(3)
                                    # Validate month/day ranges
                                    if 1 <= int(month) <= 12 and 1 <= int(day) <= 31:
                                        date_str = f"{year}-{month}-{day}"
                                        # Title from before the date, plus meaningful part after (but stop at common suffixes)
                                        before = filename[:date_match.start()]
                                        after = filename[date_match.end():].lstrip('-_')
                                        # Include "after" if it's meaningful (like "Plans-to-Adjourn-AGM")
                                        if after and not re.match(r'^(final|edited?|v\d+|\d+)$', after, re.IGNORECASE):
                                            title = f"{before} {after}" if before else after
                                        else:
                                            title = before

                            # Pattern 4: DDMONYYYY in filename (e.g., 27JAN2026-FINAL)
                            if not date_str:
                                date_match = re.search(r'(\d{1,2})(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)(\d{4})', filename, re.IGNORECASE)
                                if date_match:
                                    day = date_match.group(1).zfill(2)
                                    month_abbr = date_match.group(2)[:3].lower()
                                    year = date_match.group(3)
                                    month = MONTH_MAP.get(month_abbr, '01')
                                    date_str = f"{year}-{month}-{day}"
                                    # Title from before the date
                                    title = filename[:date_match.start()] if date_match.start() > 0 else filename[date_match.end():]

                            # Pattern 5: YYYY-MM-DD elsewhere in filename
                            if not date_str:
                                date_match = re.search(r'(\d{4})[-_](\d{2})[-_](\d{2})', filename)
                                if date_match:
                                    year, month, day = date_match.group(1), date_match.group(2), date_match.group(3)
                                    date_str = f"{year}-{month}-{day}"
                                    # Title from remainder
                                    title = filename[:date_match.start()] + filename[date_match.end():]

                            # Clean up title from filename
                            if not title:
                                title = filename

                            # Clean title: replace underscores/hyphens with spaces, remove common suffixes
                            title = re.sub(r'[-_]+', ' ', title)
                            title = re.sub(r'\b(final|FINAL|Final|edited?|v\d+)\b', '', title, flags=re.IGNORECASE)
                            title = re.sub(r'\s+', ' ', title).strip()
                            title = title.strip(' -_')

                            # Skip if title is too short or generic
                            if not title or len(title) < 10:
                                continue

                            news = {
                                'title': clean_news_title(title, href),
                                'url': href,
                                'date': date_str,
                                'document_type': 'news_release',
                                'year': date_str[:4] if date_str else None
                            }
                            _add_news_item(news_by_url, news, cutoff_date, "SQUARESPACE-PDF")
                        except Exception as e:
                            logger.debug(f"Skipping malformed Squarespace PDF: {e}")
                            continue

                # ============================================================
                # STRATEGY 5b-NEW: WP Posts Pro plugin (Centurion Minerals pattern)
                # Uses: div.wpp_section with span[itemprop="datePublished"] and b[itemprop="name"] a
                # ============================================================
                for wpp_section in soup.select('div.wpp_section, .wpp_group'):
                    try:
                        # Get date from span with itemprop="datePublished"
                        date_elem = wpp_section.select_one('span[itemprop="datePublished"]')
                        if not date_elem:
                            continue

                        date_str = parse_date_standalone(date_elem.get_text(strip=True))
                        if not date_str:
                            continue

                        # Get title from b[itemprop="name"] a or just find the link
                        title_link = wpp_section.select_one('b[itemprop="name"] a, b a, a[href]')
                        if not title_link:
                            continue

                        title = title_link.get_text(strip=True)
                        href = title_link.get('href', '')

                        if not title or len(title) < 15:
                            continue

                        # Build full URL
                        if href and not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "WPP")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY 5b-POWERPACK: PowerPack Posts Grid with schema.org metadata
                # (GR Silver Mining pattern)
                # Structure: div.pp-content-post with meta[itemprop="mainEntityOfPage"] for title
                # and meta[itemprop="datePublished"] for date in YYYY-MM-DD format
                # ============================================================
                for post in soup.select('div.pp-content-post'):
                    try:
                        # Get title from meta tag
                        title_meta = post.select_one('meta[itemprop="mainEntityOfPage"]')
                        if not title_meta:
                            continue
                        title = title_meta.get('content', '')

                        # Get date from meta tag (YYYY-MM-DD format)
                        date_meta = post.select_one('meta[itemprop="datePublished"]')
                        if not date_meta:
                            continue
                        date_str = date_meta.get('content', '')

                        if not title or not date_str or len(title) < 15:
                            continue

                        # Validate date format
                        if not re.match(r'^\d{4}-\d{2}-\d{2}$', date_str):
                            continue

                        # Get post URL if available
                        link = post.select_one('a[href]')
                        href = link.get('href', '') if link else news_url

                        if href and not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "POWERPACK")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY 5b-ELEMENTOR: Elementor Loop pattern
                # Handles multiple layouts:
                # - LaFleur: h1.elementor-heading-title + time element + a.elementor-button
                # - Argenta Silver: Wrapped <a> with h2 for date + h2 for title
                # ============================================================
                for loop_item in soup.select('.e-loop-item, [data-elementor-type="loop-item"]'):
                    try:
                        title = None
                        date_str = None
                        href = None

                        # Check if the whole item is wrapped in an <a> tag (Argenta pattern)
                        # Look for a.e-con link or direct child <a> tag
                        wrapper_link = loop_item.select_one('a.e-con[href]')
                        if not wrapper_link:
                            # Check for direct child <a> that wraps content
                            for child in loop_item.children:
                                if hasattr(child, 'name') and child.name == 'a' and child.get('href'):
                                    wrapper_link = child
                                    break
                        if wrapper_link:
                            href = wrapper_link.get('href', '')

                        # Get all headings - some sites use h1, some use h2
                        headings = loop_item.select('h1.elementor-heading-title, h2.elementor-heading-title, .elementor-heading-title')

                        if len(headings) >= 2:
                            # Multiple headings: first is usually date, second is title (Argenta pattern)
                            first_text = headings[0].get_text(strip=True)
                            second_text = headings[1].get_text(strip=True)

                            # Try to parse date from first heading
                            parsed_date = parse_date_standalone(first_text)
                            if parsed_date:
                                date_str = parsed_date
                                title = second_text
                            else:
                                # First heading is title, try date from second
                                parsed_date = parse_date_standalone(second_text)
                                if parsed_date:
                                    date_str = parsed_date
                                    title = first_text
                                else:
                                    # Neither is a pure date, use first as title
                                    title = first_text
                        elif len(headings) == 1:
                            # Single heading - title might have embedded date
                            title = headings[0].get_text(strip=True)

                        if not title or len(title) < 10:
                            continue

                        # Extract date from time element if not found in headings
                        if not date_str:
                            time_elem = loop_item.select_one('li[itemprop="datePublished"] time, time')
                            if time_elem:
                                datetime_attr = time_elem.get('datetime', '')
                                if datetime_attr:
                                    date_match = re.search(r'(\d{4})-(\d{2})-(\d{2})', datetime_attr)
                                    if date_match:
                                        date_str = f"{date_match.group(1)}-{date_match.group(2)}-{date_match.group(3)}"
                                if not date_str:
                                    date_str = parse_date_standalone(time_elem.get_text(strip=True))

                        # A text widget holding the date alone (Blue Lagoon,
                        # 2026-11-29: "Sep 8, 2026", the headline widget, a PDF
                        # button). Read undated, its PDF was later taken by a
                        # link that dated it from other words, and that link's
                        # text replaced the stored headline.
                        if not date_str:
                            date_str = _elementor_widget_date(loop_item)

                        # Extract URL if not from wrapper link
                        if not href:
                            for button in loop_item.select('a.elementor-button[href]'):
                                btn_href = button.get('href', '')
                                if btn_href.startswith('#') or 'action' in btn_href.lower():
                                    continue
                                if btn_href.startswith('http') or btn_href.startswith('/'):
                                    href = btn_href
                                    break

                        # Fallback to date link
                        if not href:
                            date_link = loop_item.select_one('li[itemprop="datePublished"] a[href]')
                            if date_link:
                                href = date_link.get('href', '')

                        # Last resort - any link in the item
                        if not href:
                            any_link = loop_item.select_one('a[href]')
                            if any_link:
                                link_href = any_link.get('href', '')
                                if not link_href.startswith('#'):
                                    href = link_href

                        if not href:
                            continue

                        # Build full URL
                        if href and not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "ELEMENTOR")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY 5b-NEWSCARD: Liberty Gold news-card pattern
                # Structure: <a class="news-card" href="URL">
                #   <div>...<p class="elementor-heading-title">DATE</p>...</div>
                #   <div>...<h2 class="elementor-heading-title">TITLE</h2>...</div>
                # </a>
                # ============================================================
                for news_card in soup.select('a.news-card[href]'):
                    try:
                        href = news_card.get('href', '')
                        if not href or href.startswith('#'):
                            continue

                        # Find all heading elements inside
                        headings = news_card.select('.elementor-heading-title')
                        if len(headings) < 2:
                            continue

                        # First heading is typically date, second is title
                        date_text = headings[0].get_text(strip=True)
                        title = headings[1].get_text(strip=True)

                        # Parse date
                        date_str = parse_date_standalone(date_text)

                        # If first wasn't date, try swapping
                        if not date_str and len(headings) >= 2:
                            date_str = parse_date_standalone(title)
                            if date_str:
                                title = date_text

                        if not title or len(title) < 15:
                            continue

                        # Build full URL
                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "NEWSCARD")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY 5b-UIKIT: Scottie Resources UIKit Grid pattern
                # Uses uk-grid with date in first column, title in second, links in third
                # Structure: div[uk-grid] > div.uk-width-1-4@s (date) + div.uk-width-expand@s (title) + div (VIEW/PDF links)
                #
                # A row whose only link is its PDF is the release too, where
                # the same list has rows with a page link: Azimut gives a
                # page to its 33 newest releases and a PDF alone to the 464
                # before them, and only the 33 were ever read (2026-11-23).
                # Without such rows beside it a dated PDF row may be a list
                # of filings, and is left alone.
                # ============================================================
                uikit_page_rows: Counter = Counter()   # rows with a page link, by column layout
                uikit_pdf_rows: List[Tuple[tuple, Dict]] = []
                for grid in soup.select('[uk-grid], .uk-grid'):
                    try:
                        # Look for the three-column structure
                        columns = grid.find_all('div', recursive=False)
                        if len(columns) < 2:
                            continue

                        # First column should contain a date
                        date_col = columns[0]
                        date_text = date_col.get_text(strip=True)
                        date_str = parse_date_standalone(date_text)
                        if not date_str:
                            continue

                        # Second column should contain the title
                        title_col = columns[1] if len(columns) > 1 else None
                        if not title_col:
                            continue
                        title = title_col.get_text(strip=True)
                        if not title or len(title) < 15:
                            continue

                        # Skip non-news items (navigation elements, not geological terms)
                        title_lower = title.lower()
                        if any(skip == title_lower or title_lower.startswith(skip + ' ') or ' ' + skip + ' ' not in title_lower and title_lower.endswith(' ' + skip)
                               for skip in ['subscribe', 'menu', 'home']):
                            continue
                        # "contact" as standalone nav item but not geological "contact zone"
                        if title_lower in ['contact', 'contact us'] or title_lower.startswith('contact us'):
                            continue

                        # Find VIEW link in any column (usually the third)
                        href = None
                        for col in columns:
                            view_link = col.find('a', href=True, string=re.compile(r'view', re.I))
                            if view_link:
                                href = view_link.get('href', '')
                                break
                            # Also try any link that's not PDF
                            for link in col.find_all('a', href=True):
                                link_href = link.get('href', '')
                                link_text = link.get_text(strip=True).lower()
                                if link_text != 'pdf' and '.pdf' not in link_href.lower():
                                    if '/news/' in link_href or '/press' in link_href:
                                        href = link_href
                                        break

                        layout = tuple(' '.join(col.get('class') or []) for col in columns)
                        if not href:
                            # The PDF is the release only when it is the
                            # row's one link: a row that also links a page
                            # this reader does not take (/investors/<slug>,
                            # a newswire) is left alone, as before, rather
                            # than stored under its PDF beside that page.
                            pdf_re = re.compile(r'\.pdf(?:$|[?#])', re.I)
                            pdf_link = grid.find('a', href=pdf_re)
                            other_links = [
                                a for a in grid.find_all('a', href=True)
                                if not pdf_re.search(a['href'].strip())
                                and not a['href'].strip().startswith(('#', 'javascript:', 'mailto:', 'tel:'))
                            ]
                            pdf_url = _safe_urljoin(news_url, pdf_link['href'].strip()) \
                                if pdf_link and not other_links else None
                            if pdf_url:
                                uikit_pdf_rows.append((layout, {
                                    'title': clean_news_title(title, pdf_url),
                                    'url': pdf_url,
                                    'date': date_str,
                                    'document_type': 'news_release',
                                    'year': date_str[:4],
                                }))
                            continue

                        # Build full URL
                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        uikit_page_rows[layout] += 1
                        _add_news_item(news_by_url, news, cutoff_date, "UIKIT")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next
                for layout, news in uikit_pdf_rows:
                    if uikit_page_rows[layout] >= UIKIT_PDF_MIN_PAGE_ROWS:
                        _add_news_item(news_by_url, news, cutoff_date, "UIKIT-PDF")

                # ============================================================
                # STRATEGY 5b: ATEX Resources - Article with time element
                # Uses <article> tags with <time datetime="..."> elements
                # ============================================================
                for article in soup.select('article.post-format-standard, article.post'):
                    try:
                        # Get link from post-content div
                        content_div = article.select_one('.post-content, .entry-content, .article-content')
                        if not content_div:
                            content_div = article

                        link = content_div.select_one('a[href]')
                        if not link:
                            continue

                        title = link.get_text(strip=True)
                        href = link.get('href', '')

                        if not title or len(title) < 15:
                            continue

                        # Skip media/video content
                        if any(skip in href.lower() for skip in ['/media/', 'youtube.com', 'vimeo.com']):
                            continue

                        # Get date from time element
                        date_str = None
                        time_elem = article.select_one('time[datetime]')
                        if time_elem:
                            datetime_attr = time_elem.get('datetime', '')
                            date_match = re.search(r'(\d{4})-(\d{2})-(\d{2})', datetime_attr)
                            if date_match:
                                date_str = f"{date_match.group(1)}-{date_match.group(2)}-{date_match.group(3)}"

                        # Fallback to time element text
                        if not date_str and time_elem:
                            date_str = parse_date_standalone(time_elem.get_text(strip=True))

                        # Build full URL
                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': urljoin(news_url, href),
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "ARTICLE")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY 5c: WordPress archive lists (Angkor WP subdomain)
                # Standard WP article/entry list with h2.entry-title
                # ============================================================
                for entry in soup.select('article.post, article.hentry, article.type-post'):
                    try:
                        # Get title link
                        title_elem = entry.select_one('h2.entry-title a, h2 a, .entry-title a, h3 a')
                        if not title_elem:
                            continue

                        title = title_elem.get_text(strip=True)
                        href = title_elem.get('href', '')

                        if not title or len(title) < 15:
                            continue

                        # Get date
                        date_str = None

                        # Try time element
                        time_elem = entry.select_one('time.entry-date, time, .posted-on time')
                        if time_elem:
                            datetime_attr = time_elem.get('datetime', '')
                            if datetime_attr:
                                date_match = re.search(r'(\d{4})-(\d{2})-(\d{2})', datetime_attr)
                                if date_match:
                                    date_str = f"{date_match.group(1)}-{date_match.group(2)}-{date_match.group(3)}"
                            if not date_str:
                                date_str = parse_date_standalone(time_elem.get_text(strip=True))

                        # Try date class elements
                        if not date_str:
                            date_elem = entry.select_one('.entry-date, .post-date, .date, .posted-on, span.published, .post-meta span')
                            if date_elem:
                                date_str = parse_date_standalone(date_elem.get_text(strip=True))

                        # Build full URL
                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': urljoin(news_url, href),
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "WP-ENTRY")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY 5c-GRID: News section grid layout (New Pacific Metals pattern)
                # Structure: <div class="row news-section">
                #   <div class="col-lg-2">Dec 4, 2025</div>
                #   <div class="col-lg-7"><a href="...">Title</a></div>
                # </div>
                # ============================================================
                news_grid_rows = soup.select('.news-section, .news-row')
                if '/news' in news_url and news_grid_rows:
                    logger.debug(f"[NEWS-GRID-DEBUG] Found {len(news_grid_rows)} news-section rows on {news_url}")
                for news_row in news_grid_rows:
                    try:
                        # Find all column divs
                        cols = news_row.select('div[class*="col-"]')
                        if len(cols) < 2:
                            continue

                        # First column typically has date
                        date_str = None
                        date_col = cols[0]
                        date_text = date_col.get_text(strip=True)
                        if date_text:
                            date_str = parse_date_standalone(date_text)

                        # Second or third column has the link/title
                        title = None
                        href = None
                        for col in cols[1:]:
                            link = col.select_one('a[href]')
                            if link:
                                title = link.get_text(strip=True)
                                href = link.get('href', '')
                                break

                        if not title or not href or len(title) < 15:
                            continue

                        # Build full URL
                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "NEWS-GRID")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY 5c-FLEX: Tailwind flex-wrap layout (ProcessWire/Adnet sites)
                # Pattern: <div class="flex flex-wrap -mx-*">
                #            <div class="w-1/5">date div</div>
                #            <div class="w-3/4">title text</div>
                #            <div class="w-1/5"><a href="/news/..."></a></div>
                #          </div>
                # Used by: Prospector Metals, other Adnet-built sites
                # ============================================================
                if '/news' in news_url:
                    # Find flex-wrap containers with negative margins (layout containers)
                    flex_containers = soup.find_all('div', class_=lambda c: c and 'flex-wrap' in str(c) and '-mx-' in str(c))
                    for container in flex_containers[:100]:
                        try:
                            # Look at DIRECT children only (the width-based columns)
                            direct_children = container.find_all('div', recursive=False)
                            if len(direct_children) < 2:
                                continue

                            # Extract date from container text
                            container_text = container.get_text(strip=True)
                            date_match = re.search(r'(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(\d{1,2}),?\s+(\d{4})', container_text, re.IGNORECASE)
                            if not date_match:
                                continue

                            month_map = {'jan': '01', 'feb': '02', 'mar': '03', 'apr': '04', 'may': '05', 'jun': '06',
                                        'jul': '07', 'aug': '08', 'sep': '09', 'oct': '10', 'nov': '11', 'dec': '12'}
                            month = month_map.get(date_match.group(1).lower()[:3], '01')
                            day = date_match.group(2).zfill(2)
                            year = date_match.group(3)
                            date_str = f"{year}-{month}-{day}"

                            # Find news link in container
                            news_link = None
                            for link in container.find_all('a', href=True):
                                href = link.get('href', '')
                                if '/news/' in href and not href.rstrip('/').endswith('/news'):
                                    news_link = urljoin(news_url, href)
                                    break

                            if not news_link or news_link in news_by_url:
                                continue

                            # Extract title from direct children with width classes (w-3/4, w-3/5, etc.)
                            title = None
                            for child in direct_children:
                                child_class = ' '.join(child.get('class', []))
                                # Skip link containers and narrow width columns
                                if child.find('a', href=True):
                                    continue
                                # Look for wider columns (w-3/4, w-3/5, w-2/3, etc.)
                                if 'w-3/' in child_class or 'w-2/3' in child_class or 'w-full' in child_class:
                                    child_text = child.get_text(strip=True)
                                    # Skip if text is just a date
                                    if re.match(r'^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d', child_text):
                                        continue
                                    if len(child_text) > 15 and (not title or len(child_text) > len(title)):
                                        title = child_text

                            if not title or len(title) < 15:
                                continue

                            news = {
                                'title': clean_news_title(title, news_link),
                                'url': news_link,
                                'date': date_str,
                                'document_type': 'news_release',
                                'year': year
                            }
                            _add_news_item(news_by_url, news, cutoff_date, "FLEX-WRAP")
                        except Exception as e:
                            logger.debug(f"Skipping flex-wrap news item: {e}")
                            continue

                # ============================================================
                # STRATEGY 5d: Freegold Ventures - a.latest with h3 date
                # Links with "latest" class containing h3 date (Mon DD format)
                # <a class="latest" href="..."><h3>Jan 15</h3>Title</a>
                # ============================================================
                for latest_link in soup.select('a.latest[href]'):
                    try:
                        href = latest_link.get('href', '')
                        if not href:
                            continue

                        # Get date from h3 element inside
                        date_str = None
                        h3_elem = latest_link.select_one('h3')
                        if h3_elem:
                            date_str = parse_date_standalone(h3_elem.get_text(strip=True))

                        # Get title - text content excluding the h3
                        # Clone the element and remove h3 to get remaining text
                        title_parts = []
                        for child in latest_link.children:
                            if hasattr(child, 'name') and child.name == 'h3':
                                continue
                            text = child.get_text(strip=True) if hasattr(child, 'get_text') else str(child).strip()
                            if text:
                                title_parts.append(text)
                        title = ' '.join(title_parts)

                        if not title or len(title) < 15:
                            continue

                        # Build full URL
                        if not href.startswith('http'):
                            href = urljoin(news_url, href)

                        news = {
                            'title': clean_news_title(title, href),
                            'url': href,
                            'date': date_str,
                            'document_type': 'news_release',
                            'year': date_str[:4] if date_str else None
                        }
                        _add_news_item(news_by_url, news, cutoff_date, "LATEST")
                    except Exception as e:
                        logger.debug(f"Skipping malformed news item: {e}")
                        continue  # Skip malformed item, continue with next

                # ============================================================
                # STRATEGY 5: Structured news-item elements with date/title divs
                # Handles: Laurion (.news-item .date), 1911 Gold, Troilus (<a class='news-item'>), etc.
                # ============================================================
                for selector in ['.news-item', '.news_item', '.press-release', '.news-release', 'article.post', 'div.post', 'article', 'a.news-item']:
                    for item in soup.select(selector)[:row_cap]:
                        news = _extract_news_from_element(item, news_url, url)
                        if news:
                            _add_news_item(news_by_url, news, cutoff_date, "ITEM")

                # ============================================================
                # STRATEGY 3: All links - catch external news services and internal
                # ============================================================
                list_profiles: Dict = {}
                row_profiles: Dict = {}
                undated_links: List[Dict] = []
                for link in soup.find_all('a', href=True):
                    href = link.get('href', '')
                    text = link_headline(link)

                    if not text or len(text) < 15 or len(text) > 300:
                        continue

                    # Build full URL
                    if href.startswith('http'):
                        full_url = href
                    else:
                        # Resolve against the page the link was found on, not the
                        # homepage — path-relative links on /news/YYYY/ archives
                        # otherwise resolve to the wrong URL
                        full_url = _safe_urljoin(news_url, href)
                        if not full_url:
                            continue

                    # Check if it's a news article URL (internal or external)
                    if not is_news_article_url(full_url):
                        continue

                    # Extract date and clean title using comprehensive parser
                    date_str, cleaned_title = parse_date_comprehensive(text)

                    # The row's own date element first: a theme that wraps the
                    # whole row in one <a> keeps the date inside it.
                    if not date_str:
                        date_str = _date_inside_link(link)

                    # If no date in link text, check parent element
                    if not date_str:
                        parent = link.find_parent(['div', 'li', 'article', 'tr', 'td', 'p'])
                        if parent:
                            # Look for itemprop="datePublished" (WP Posts Pro pattern)
                            date_elem = parent.find(['span', 'time'], attrs={'itemprop': 'datePublished'})
                            if date_elem and not _in_another_link(date_elem, link):
                                date_str = parse_date_standalone(date_elem.get_text(strip=True))
                            # Look for dedicated date element by class
                            if not date_str:
                                date_elem = parent.find(['div', 'span', 'time'], class_=_has_date_class)
                                if date_elem and not _in_another_link(date_elem, link):
                                    date_str = parse_date_standalone(date_elem.get_text(strip=True))
                            # Fallback to parsing parent text, unless the parent
                            # is the whole list (its first date is another row's)
                            if not date_str and not _holds_dated_links(parent, link, list_profiles):
                                date_str, _ = parse_date_comprehensive(parent.get_text(strip=True))

                    # Still none: the row's own block, however far up its
                    # date sits, or the element just before the row (see
                    # _row_date).
                    if not date_str:
                        date_str = _row_date(link, row_profiles)

                    # Use cleaned title or original
                    title = cleaned_title if cleaned_title and len(cleaned_title) > 15 else text
                    # A card with no heading tag: its one long block is the
                    # headline, not the label, date and button around it
                    # (the date above was still read from the whole text).
                    card_title = card_headline(link)
                    if card_title and is_valid_news_title(clean_news_title(card_title, full_url)):
                        title = card_title
                    title = clean_news_title(title, full_url)

                    if not is_valid_news_title(title):
                        continue

                    news = {
                        'title': title,
                        'url': full_url,
                        'date': date_str,
                        'document_type': 'news_release',
                        'year': date_str[:4] if date_str else None
                    }
                    if _add_news_item(news_by_url, news, cutoff_date, "LINK") and not news.get('date'):
                        undated_links.append(news)

                # Releases this page lists with no date anywhere in its
                # markup: the page's script data may hold it by slug
                # (Westward). The rendered page has usually dropped that
                # script once it ran, so the page is asked for once more,
                # plainly; twice a crawl at most, since a site with one such
                # page has it on every year's list.
                if len(undated_links) >= SCRIPT_DATA_MIN_ITEMS:
                    script_dates = _script_slug_dates(soup)
                    if not script_dates and raw_reads < RAW_READS_PER_CRAWL:
                        raw_reads += 1
                        raw_html = await _raw_page_html(http_session, news_url)
                        if raw_html:
                            script_dates = _script_slug_dates(BeautifulSoup(raw_html, 'html.parser'))
                    for undated in undated_links:
                        found = script_dates.get(_url_slug(undated['url']))
                        if found:
                            _add_news_item(news_by_url, {**undated, 'date': found, 'year': found[:4]},
                                           cutoff_date, "SCRIPT-DATA")

                # ============================================================
                # STRATEGY 3b: headings linked to a WordPress day permalink
                # (/2026/10/06/<slug>/), which the link pass above does not
                # consider when the address has no "news" in it (Carolina
                # Rush). After the other readers: an item one of them dated
                # keeps that date.
                # ============================================================
                try:
                    for news in _day_permalink_items(soup, news_url):
                        _add_news_item(news_by_url, news, cutoff_date, "DAY-PERMALINK")
                except Exception as e:
                    logger.debug(f"Skipping day-permalink headings: {e}")

                # ============================================================
                # STRATEGY 4: Elementor-based news layouts
                # ============================================================
                elementor_headings = soup.find_all(['h2', 'h3'], class_=re.compile(r'elementor-heading-title'))
                for heading in elementor_headings[:row_cap]:
                    heading_link = heading.find('a', href=True)
                    if not heading_link:
                        continue

                    title = heading_link.get_text(strip=True)
                    href = heading_link.get('href', '')

                    if not title or len(title) < 15 or re.match(r'^\d{4}$', title):
                        continue

                    if any(p in title.lower() for p in ['skip to content', 'menu', 'contact', 'home', 'about', 'subscribe']):
                        continue

                    full_url = _safe_urljoin(news_url, href) if not href.startswith('http') else href
                    if not full_url:
                        continue

                    # Extract date using comprehensive parser
                    date_str, cleaned_title = parse_date_comprehensive(title)

                    # Look for date in nearby elements
                    if not date_str:
                        search_container = heading
                        for _ in range(5):
                            if search_container.parent:
                                search_container = search_container.parent
                            else:
                                break

                        date_elements = search_container.find_all(['span', 'h3', 'p', 'div'],
                            class_=re.compile(r'icon-box-title|date|time', re.I))
                        for elem in date_elements:
                            date_str = parse_date_standalone(elem.get_text(strip=True))
                            if date_str:
                                break

                    # Epic Gold's grid: the date is a heading widget beside
                    # the headline's, with no class that says so.
                    if not date_str:
                        date_str = _row_date(heading_link, row_profiles)

                    # Clean and validate
                    title = clean_news_title(cleaned_title if cleaned_title else title, full_url)
                    if not is_valid_news_title(title):
                        continue

                    news = {
                        'title': title,
                        'url': full_url,
                        'date': date_str,
                        'document_type': 'news_release',
                        'year': date_str[:4] if date_str else None
                    }
                    _add_news_item(news_by_url, news, cutoff_date, "ELEMENTOR")

                # ============================================================
                # LATE-LIST: the company's own news page listed no dated
                # release at any date, so its list may be drawn by a script
                # that had not finished when the browser returned. Rocky
                # Shore's page (2026-11-25) is a React app that asks its API
                # for every release after load: read without waiting, it
                # held no release at all, read a few seconds later it held
                # all 95. Read once more that way, before any guessed page
                # (LATE_LIST_DELAY_S); a quiet company's page still lists
                # older releases and is not read again.
                # ============================================================
                page_key = news_url.rstrip('/')
                if (archive_page is None and page_key in known_pages
                        and page_key not in late_tried and _dated_read_count() == read_before):
                    late_tried.add(page_key)
                    late_pending.add(page_key)
                    pattern_queue.appendleft(news_url)
                    logger.info(f"[LATE-LIST] the known page listed no dated release; read again "
                                f"{LATE_LIST_DELAY_S} s after it loads: {news_url}")
                    continue

                # ============================================================
                # TRACK SUCCESSFUL URL - for caching to speed up future scrapes
                # ============================================================
                found_here = len(news_by_url) > news_count_before
                # Only a page that gave dated releases names the address: an
                # undated item is never stored, and a 404 page that lists the
                # site's posts in its sidebar had become the cached address.
                dated_added = sum(1 for item in news_by_url.values() if item.get('date')) - dated_before
                if (cached_news_url and _dated_seen_count() > dated_seen_before
                        and news_url.rstrip('/').split('?')[0] == cached_news_url.rstrip('/').split('?')[0]):
                    cached_still_lists = True

                if not successful_news_url and dated_added > 0:
                    successful_news_url = news_url
                    logger.info(f"[CACHE] URL found news, marking for cache: {news_url}")

                if follow_archive:
                    # A company's first history scrape knows no address: the
                    # first page that gave dated releases is its listing.
                    if (thorough and successful_news_url == news_url and archive_page is None
                            and not custom_news_url and not cached_news_url):
                        archive.adopt(news_url)
                    # The listing's first page is judged on the dated
                    # releases it lists, not on what it added: one the
                    # WordPress API (the newest 100 posts) or a feed had
                    # supplied added nothing and was not followed (K2 Gold,
                    # Alaska Silver). Its older pages still are judged on what
                    # they add: a year that repeats the numbered run ends there.
                    listed_here = found_here or (archive_page is None
                                                 and _dated_seen_count(fresh=False) > listed_before)
                    archive.after_page(soup, news_url, archive_page, listed_here)

                # EARLY EXIT: a known-good URL that is demonstrably current ends
                # the sweep.
                #
                # Evaluated outside the `not successful_news_url` guard above.
                # Nested inside it, any earlier pattern that turned up a single
                # item disqualified the cached URL from ever ending the sweep --
                # Banyan Gold's cached page carries a release from eight days
                # ago and still scanned all 75 patterns for exactly that reason.
                if found_here:
                    news_url_clean = news_url.rstrip('/').split('?')[0]  # Normalize for comparison
                    is_cached = cached_news_url and news_url_clean == cached_news_url.rstrip('/').split('?')[0]
                    is_custom = bool(custom_news_url) and _same_listing(news_url, custom_news_url)
                    if is_cached or is_custom:
                        # The item-count bar was raised from 5 to 15 because a
                        # cached page can be stale -- an archive that no longer
                        # carries the newest releases. But count is a poor proxy
                        # for staleness: a live news page listing eight releases
                        # fails it, and 79% of companies WITH a known good URL
                        # went on to probe all ~75 patterns anyway, 59% of them
                        # running until the time limit cut them off.
                        #
                        # Freshness is what the count was standing in for, so
                        # test that instead. 90 days rather than 45: a junior
                        # between drill programmes goes quiet for a couple of
                        # months as a matter of course, and a stale year-archive
                        # URL carries items many months older than that, so the
                        # wider window still separates the two.
                        cutoff = datetime.now() - timedelta(days=90)
                        recent = sum(
                            1 for item in news_by_url.values()
                            if (_news_date(item.get('date')) or datetime.min) > cutoff
                        )
                        # Dated items only: an undated one is never stored,
                        # so it says nothing of whether this is the news list.
                        # Fireweed's cached address became its filings page,
                        # 82 undated statements and MD&As, and the sweep ended
                        # there every morning from September to November 2026
                        # while /news/ listed four new releases.
                        dated = sum(1 for item in news_by_url.values() if item.get('date'))
                        current = dated >= 15 or (recent >= 1 and dated >= 3)
                        if thorough and not is_custom:
                            # A history crawl and a page nobody chose: the
                            # sweep runs whatever the page holds (see the
                            # docstring).
                            current = False
                        if current:
                            if archive.queue:
                                # Its older pages first (the top of the loop
                                # ends the sweep once they are read).
                                fast_exit_due = True
                            else:
                                logger.info(
                                    f"[FAST-EXIT] Known URL found {len(news_by_url)} items "
                                    f"({recent} within 90 days), skipping remaining patterns"
                                )
                                break

                # The cached URL was fetched and added nothing the structured
                # source had not already supplied. For this site the API is a
                # superset of the canonical news page, so guessing the
                # remaining patterns is unlikely to surface what neither holds.
                #
                # Note this runs only after actually visiting the cached URL --
                # the earlier attempt at this skipped the sweep outright on the
                # strength of the API alone, and cost A2 Gold 80 of its 84
                # releases.
                if structured_api_items >= 20 and not found_here and news_by_url and not thorough:
                    url_clean = news_url.rstrip('/').split('?')[0]
                    if cached_news_url and url_clean == cached_news_url.rstrip('/').split('?')[0]:
                        logger.info(
                            f"[UNION-EXIT] Cached URL added nothing beyond the "
                            f"{structured_api_items}-item API response "
                            f"({len(news_by_url)} in window) — skipping remaining patterns"
                        )
                        break

                # ============================================================
                # EARLY EXIT CHECKS - prevent scrapes from running 2+ hours
                # ============================================================

                # EARLY EXIT 1: For daily scraping, stop if we found enough recent news
                # Threshold raised from 3 to 10 — the old value of 3 caused the scraper
                # to exit before reaching URL patterns where newer releases lived,
                # resulting in missed news (e.g., Feb 10th releases not captured)
                if months <= 6:  # Only for short-term scraping (daily scrape uses months=3)
                    recent_cutoff = datetime.now() - timedelta(days=30)
                    recent_count = sum(
                        1 for item in news_by_url.values()
                        if (_news_date(item.get('date')) or datetime.min) > recent_cutoff
                    )
                    if recent_count >= 10:
                        logger.info(f"[EARLY-EXIT] Found {recent_count} recent news items, stopping URL pattern search")
                        break

                # EARLY EXIT 2: Time-based limits to prevent long-running scrapes
                # Uses same time limits as PRE-PATTERN check: 5 min for onboarding, 60-90s for daily
                elapsed_seconds = (datetime.now() - scrape_start_time).total_seconds()
                if thorough:
                    elapsed_seconds -= archive_seconds
                    if archive_started is not None:
                        elapsed_seconds -= (datetime.now() - archive_started).total_seconds()
                if elapsed_seconds > time_limit_with_news and len(news_by_url) > 0:
                    logger.info(f"[TIME-EXIT] Scrape running for {elapsed_seconds:.1f}s with {len(news_by_url)} items, stopping early")
                    break
                if elapsed_seconds > time_limit_no_news and len(news_by_url) == 0:
                    logger.info(f"[TIME-EXIT] Scrape running for {elapsed_seconds:.1f}s with no news found, giving up")
                    break

            except Exception as e:
                # A URL pattern that does not exist is the common case and
                # is handled above (result.success); anything that reaches
                # here is a strategy that blew up part-way through a page
                # that DID load, abandoning every strategy after it. That was
                # invisible until 2026-10-24: logged, with the traceback.
                logger.warning(f"[PATTERN] {news_url}: strategy error, rest of page skipped: {e}", exc_info=True)
                continue

        if archive.queue:
            logger.info(f"[ARCHIVE] the crawl ended with {len(archive.queue)} older pages unread, "
                        f"the first: {archive.queue[0][0]}")

    # Secondary deduplication by title+date (same news can appear on multiple pages with different URLs)
    # Prefer items with article-like URLs over archive/listing page URLs
    seen_titles = {}  # Map "title|date" -> news item
    for news in news_by_url.values():
        title_key = f"{news['title'].lower().strip()}|{news.get('date', '')}"

        if title_key not in seen_titles:
            seen_titles[title_key] = news
        else:
            # If we already have this title+date, keep the one with a more specific URL
            # (longer URL path usually means it's the actual article, not an archive page)
            existing_url = seen_titles[title_key]['url']
            new_url = news['url']

            # Prefer URLs that look like article pages (longer, more specific paths)
            # Avoid archive pages like /news/, /news/2026/, etc.
            existing_is_archive = existing_url.rstrip('/').endswith(('/news', '/press', '/media')) or \
                                  re.search(r'/news/\d{4}/?$', existing_url) or \
                                  re.search(r'/\d{4}/?$', existing_url)
            new_is_archive = new_url.rstrip('/').endswith(('/news', '/press', '/media')) or \
                             re.search(r'/news/\d{4}/?$', new_url) or \
                             re.search(r'/\d{4}/?$', new_url)

            # Prefer non-archive URL over archive URL
            if existing_is_archive and not new_is_archive:
                seen_titles[title_key] = news
            elif not existing_is_archive and not new_is_archive:
                # Both are article URLs - keep the longer one (more specific)
                if len(new_url) > len(existing_url):
                    seen_titles[title_key] = news

    deduped_news = list(seen_titles.values())
    if len(deduped_news) < len(news_by_url):
        logger.debug(f"[DEDUP] Removed {len(news_by_url) - len(deduped_news)} duplicate news items by title+date")

    # Tertiary deduplication by URL slug (catch same news with different URL paths)
    # e.g., /news/20260112-article vs /news/2026/20260112-article vs /press-releases/20260112-article
    # Exclude generic page names that don't uniquely identify content (Q4 CMS uses default.aspx)
    generic_slugs_final = {'default.aspx', 'index.html', 'index.php', 'index.htm', 'news.aspx', 'default.asp'}
    seen_slugs_final = {}  # Map slug -> news item
    for news in deduped_news:
        slug = extract_url_slug(news['url'])
        if slug and len(slug) > 10 and slug.lower() not in generic_slugs_final and not is_script_slug(slug):  # Only for meaningful slugs
            if slug not in seen_slugs_final:
                seen_slugs_final[slug] = news
            elif _paths_name_other_days(seen_slugs_final[slug]['url'], news['url']):
                # Another release under the same headline (Rocky Shore).
                seen_slugs_final[news['url']] = news
            else:
                # Keep the one with the simpler/shorter URL path (usually the canonical one)
                existing_url = seen_slugs_final[slug]['url']
                new_url = news['url']
                # Prefer URLs with fewer path segments
                existing_depth = existing_url.count('/')
                new_depth = new_url.count('/')
                if new_depth < existing_depth:
                    seen_slugs_final[slug] = news
        else:
            # Short slugs (like 'news', '2026') - keep all, use URL as key
            seen_slugs_final[news['url']] = news

    final_news = list(seen_slugs_final.values())
    if len(final_news) < len(deduped_news):
        logger.debug(f"[DEDUP] Removed {len(deduped_news) - len(final_news)} duplicate news items by URL slug")

    # Not over a later year's page of the cached listing: that is the hand-over
    # _newer_year_pages is for, and the old year still lists December's
    # releases in January.
    if cached_still_lists and successful_news_url != cached_news_url and not (
            successful_news_url and _is_newer_year_of(successful_news_url, cached_news_url)):
        logger.info(f"[CACHE] Kept the cached URL, which still lists releases: {cached_news_url}"
                    + (f" (not {successful_news_url})" if successful_news_url else ""))
        successful_news_url = cached_news_url
    return final_news, successful_news_url
