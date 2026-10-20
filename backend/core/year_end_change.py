"""
A change of fiscal year-end, read from a transition filing's cover at
finalize, instead of a human entering it (docs/FINANCIAL_DOCUMENTS_PIPELINE.md
§9; Tudor, Heliostar, ATEX and South Pacific were entered by hand).

Three ways a cover says it (NI 51-102 s. 4.8 transition-year filings):

- "for the fifteen months ended March 31, 2025": a transition period of
  13 to 18 months. The new year-end is the stated date; the old one is
  that date less the period's length (December 31), which is also the
  last period end filed under it (`changed_after`).
- "for the nine months ended December 31, 2025 and the year ended March
  31, 2025": a short transition period (9 to 11 months) named with the
  comparative full year. The new year-end is the first date, the old one
  the second, which is `changed_after`; the two dates must be the stated
  number of months apart, or the sentence is something else.
- "changed its fiscal year end from March 31 to December 31", wherever
  the cover says it: the dates without years. `changed_after` is the last
  old-year-end date before the filing's period end (the cover's first
  month-end date).

No processed filing on file carried any of these on 2026-10-19 (the
newest 3,000 were searched), so the patterns are written from the rule's
wording and the four hand-entered cases, and every application is flagged
`year_end_changed` for review. A locked year-end is not changed, only
flagged. An already-recorded identical change is left alone.
"""
import calendar
import re
from datetime import date, timedelta
from typing import Dict, Optional, Tuple

from core.trading_calendar import today_et
from mcp_servers.financial_hunter import _MONTH_NAME, _MONTHS, _dates_with_pos, month_end, parse_period_end

_WORDS = {'nine': 9, 'ten': 10, 'eleven': 11, 'thirteen': 13, 'fourteen': 14, 'fifteen': 15,
          'sixteen': 16, 'seventeen': 17, 'eighteen': 18}
_LONG = re.compile(
    r'(?<![a-z0-9])(?P<n>thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|1[3-8])[\s-]+'
    r'months?(?:[\s-]+(?:transition[\s-]+)?periods?)?[\s-]+end(?:ed|ing)(?:\s+on)?\s*',
    re.IGNORECASE)
_SHORT = re.compile(
    r'(?<![a-z0-9])(?:(?:three|six|3|6)[\s-]+and[\s-]+)?(?P<n>nine|ten|eleven|9|10|11)[\s-]+'
    r'months?(?:[\s-]+(?:transition[\s-]+)?periods?)?[\s-]+end(?:ed|ing)(?:\s+on)?\s*',
    re.IGNORECASE)
_AND_YEAR = re.compile(
    r'^[^.;]{0,40}?\band\s+(?:the\s+|for\s+the\s+)?(?:(?:twelve|12)[\s-]+months?|(?:fiscal\s+|financial\s+)?year)'
    r'[\s-]+end(?:ed|ing)(?:\s+on)?\s*', re.IGNORECASE)
_FROM_TO = re.compile(
    rf'chang(?:e|ed|es|ing)\s+(?:in\s+|of\s+)?(?:its\s+|the\s+|their\s+)?(?:fiscal\s+|financial\s+)?year[\s-]*end'
    rf'(?:\s+date)?\s+(?:from|of)\s+{_MONTH_NAME}\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(?:19|20)\d{{2}})?'
    rf'\s+to\s+{_MONTH_NAME}\s+(\d{{1,2}})(?:st|nd|rd|th)?', re.IGNORECASE)


def _months(word: str) -> int:
    return _WORDS.get(word.lower()) or int(word)


def _date_after(text: str, pos: int) -> Optional[Tuple[date, int]]:
    """The first date within 40 characters of `pos`, with where it ends."""
    for p, d in _dates_with_pos(text[pos:pos + 40]):
        if d is not None and p <= 3:
            return d, pos + p
    return None


def _minus_months(d: date, n: int) -> date:
    y, m = d.year, d.month - n
    while m <= 0:
        y, m = y - 1, m + 12
    return month_end(y, m) if d.day == calendar.monthrange(d.year, d.month)[1] else date(y, m, min(d.day, 28))


def _months_apart(later: date, earlier: date, n: int) -> bool:
    return abs((_minus_months(later, n) - earlier).days) <= 5


def _last_year_end_before(d: date, month: int, day: int) -> date:
    y = d.year
    while True:
        try:
            cand = date(y, month, min(day, calendar.monthrange(y, month)[1]))
        except ValueError:
            cand = month_end(y, month)
        if cand < d:
            return cand
        y -= 1


_TRANSITION_WORD = re.compile(r'transition', re.IGNORECASE)


def detect_year_end_change(text: str, annual: bool = False) -> Optional[Dict]:
    """{'month', 'day', 'previous_month', 'previous_day', 'changed_after',
    'how', 'phrase'} from a cover, or None.

    The short form ("nine months ended X and the year ended Y") is also how
    many juniors phrase an ordinary Q3 interim's comparative ("nine months
    ended September 30, 2026 and the year ended December 31, 2025"), and
    the dates sit nine months apart there too. It is read only with
    corroboration: `annual` (the row is catalogued as an annual filing),
    the word "transition" on the cover, or a stated change of year-end.
    The long form (13 to 18 months) is unambiguous."""
    if not text:
        return None
    for m in _LONG.finditer(text):
        found = _date_after(text, m.end())
        if not found:
            continue
        new, _ = found
        n = _months(m.group('n'))
        old = _minus_months(new, n)
        return {'month': new.month, 'day': new.day, 'previous_month': old.month, 'previous_day': old.day,
                'changed_after': old, 'how': 'long_transition',
                'phrase': text[m.start():m.end() + 20].strip()}
    corroborated = annual or bool(_TRANSITION_WORD.search(text)) or bool(_FROM_TO.search(text))
    for m in _SHORT.finditer(text) if corroborated else ():
        found = _date_after(text, m.end())
        if not found:
            continue
        new, end = found
        tail = text[end:end + 120]
        y = _AND_YEAR.search(tail)
        if not y:
            continue
        found_old = _date_after(tail, y.end())
        if not found_old:
            continue
        old, _ = found_old
        n = _months(m.group('n'))
        if old >= new or not _months_apart(new, old, n) or (old.month, old.day) == (new.month, new.day):
            continue
        return {'month': new.month, 'day': new.day, 'previous_month': old.month, 'previous_day': old.day,
                'changed_after': old, 'how': 'short_transition',
                'phrase': text[m.start():end + y.end() + 20].strip()}
    m = _FROM_TO.search(text)
    if m:
        old_month, new_month = _MONTHS.get(m.group(1).lower()), _MONTHS.get(m.group(3).lower())
        old_day, new_day = int(m.group(2)), int(m.group(4))
        if old_month and new_month and (old_month, old_day) != (new_month, new_day):
            # The last old year-end before the stated period began: "year
            # ended December 31, 2025" after a September 30 year-end puts it
            # at 2024-09-30 (ATEX), the period's 12 months back. With no
            # length stated, the cover is taken as the transition filing's
            # own, and the old year-end just before its period end is it.
            period_end = parse_period_end(text)
            changed_after = None
            if period_end:
                length = _period_length(text)
                before = _minus_months(period_end, length) + timedelta(days=1) if length else period_end
                changed_after = _last_year_end_before(before, old_month, old_day)
            return {'month': new_month, 'day': new_day, 'previous_month': old_month, 'previous_day': old_day,
                    'changed_after': changed_after, 'how': 'stated_change', 'phrase': m.group(0)}
    return None


_LENGTH = re.compile(
    r'(?<![a-z0-9])(?:(?:three|six|nine|twelve|3|6|9|12)[\s-]+and[\s-]+)?'
    r'(?P<n>three|six|nine|twelve|3|6|9|12|1[3-8]|ten|eleven|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen)'
    r'[\s-]+months?(?:[\s-]+periods?)?[\s-]+end(?:ed|ing)|(?P<year>(?<![a-z])years?[\s-]+end(?:ed|ing))',
    re.IGNORECASE)
_SMALL = {'three': 3, 'six': 6, 'nine': 9, 'twelve': 12}


def _period_length(text: str) -> Optional[int]:
    """Months in the first period the cover states, or None."""
    m = _LENGTH.search(text)
    if not m:
        return None
    if m.group('year'):
        return 12
    word = m.group('n').lower()
    return _SMALL.get(word) or _WORDS.get(word) or int(word)


def apply_year_end_change(state, fd, change: Dict, today: Optional[date] = None) -> str:
    """Record `change` on the hunt state. Returns 'applied', 'known' (the
    same change is on record), 'locked' (a human locked the year-end;
    nothing written) or 'incomplete' (no changed_after could be fixed)."""
    if not change.get('changed_after'):
        return 'incomplete'
    # The same change of year-end already on record is known whatever its
    # date: a later annual cover repeating "changed its year end from X to
    # Y" would otherwise re-date changed_after from its own period and
    # move every filing in between back under the old calendar.
    same = (state.fiscal_year_end_month == change['month'] and state.fiscal_year_end_day == change['day']
            and state.previous_fiscal_year_end_month == change['previous_month']
            and state.previous_fiscal_year_end_day == change['previous_day']
            and state.fiscal_year_end_changed_after is not None)
    if same:
        return 'known'
    if state.fiscal_year_end_locked:
        return 'locked'
    today = today or today_et()
    state.fiscal_year_end_month, state.fiscal_year_end_day = change['month'], change['day']
    state.previous_fiscal_year_end_month = change['previous_month']
    state.previous_fiscal_year_end_day = change['previous_day']
    state.fiscal_year_end_changed_after = change['changed_after']
    state.notes = (state.notes + '\n' if state.notes else '') + (
        f"{today.isoformat()}: year-end {change['month']}/{change['day']}, "
        f"{change['previous_month']}/{change['previous_day']} until {change['changed_after'].isoformat()}: "
        f"read from the cover of document {fd.document_id} ({change['how']}: \"{change['phrase']}\")")
    state.save(update_fields=['fiscal_year_end_month', 'fiscal_year_end_day', 'previous_fiscal_year_end_month',
                              'previous_fiscal_year_end_day', 'fiscal_year_end_changed_after', 'notes',
                              'updated_at'])
    return 'applied'
