"""
The TSX trading calendar: weekdays minus exchange holidays. Shared by the
index calculation (core/index_calc.py), the price fetch guard and the
stale-price alarm (mcp_servers/stock_price_scraper.py).

The holidays are derived by rule (`tsx_holidays(year)`), the exchange's
own pattern: fixed dates observed on the Monday when they fall on a
weekend, nth-Monday statutory days, Good Friday from the Gregorian Easter
computus, and the Christmas / Boxing Day pair which moves as a unit.
`TSX_HOLIDAYS` is the union over the years the platform works in (the
feed's first year through two years past the process start) for the ORM's
`date__in` filters; `is_trading_day` also consults the rule directly so a
year outside that range is never silently a run of trading days.

The rule was written to reproduce the hand-typed 2026 and 2027 sets it
replaced (core/tests_trading_calendar.py pins both verbatim). The TMX
calendar for a new year should still be checked against `tsx_holidays`
when it is posted; a discrepancy there is a rule change, made here.
"""

from datetime import date, timedelta
from decimal import Decimal
from functools import lru_cache
from typing import FrozenSet, List

# A quote this far from the last close in use is a different instrument or
# an unrestated consolidation, never a trade: the feed rejects it
# (stock_price_scraper._is_plausible) and the index freezes a name on it
# (index_calc). One number, owned here so neither side re-invents it.
PRICE_JUMP_RATIO = Decimal('5')

# The feed's first year; the index back-history starts in it.
FIRST_YEAR = 2026
# Years past the import-time year the precomputed set covers.
YEARS_AHEAD = 2


def easter_sunday(year: int) -> date:
    """Gregorian Easter (the Anonymous / Meeus-Jones-Butcher algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7  # noqa: E741
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """The n-th `weekday` (Monday=0) of the month."""
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _observed(d: date) -> date:
    """A fixed-date holiday falling on a weekend is observed on the Monday."""
    if d.weekday() == 5:
        return d + timedelta(days=2)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


@lru_cache(maxsize=None)
def tsx_holidays(year: int) -> FrozenSet[date]:
    """The days the Toronto Stock Exchange is closed in `year` (weekdays
    only; weekends are handled by `is_trading_day`).

    New Year's Day        Jan 1, Monday when on a weekend
    Family Day            third Monday of February
    Good Friday           two days before Easter Sunday
    Victoria Day          the last Monday before May 25
    Canada Day            Jul 1, Monday when on a weekend
    Civic Holiday         first Monday of August
    Labour Day            first Monday of September
    Thanksgiving          second Monday of October
    Christmas Day         Dec 25, and Boxing Day Dec 26, observed as a pair:
    Boxing Day            Fri 25 -> Fri 25 + Mon 28; Sat 25 -> Mon 27 + Tue 28;
                          Sun 25 -> Mon 26 + Tue 27; otherwise both as dated.
    Remembrance Day is not an exchange holiday.
    """
    may25 = date(year, 5, 25)
    out = {
        _observed(date(year, 1, 1)),
        nth_weekday(year, 2, 0, 3),
        easter_sunday(year) - timedelta(days=2),
        may25 - timedelta(days=may25.weekday() or 7),   # the Monday strictly before May 25
        _observed(date(year, 7, 1)),
        nth_weekday(year, 8, 0, 1),
        nth_weekday(year, 9, 0, 1),
        nth_weekday(year, 10, 0, 2),
    }
    christmas = date(year, 12, 25)
    if christmas.weekday() == 4:        # Friday: Boxing Day moves to Monday
        out |= {christmas, date(year, 12, 28)}
    elif christmas.weekday() == 5:      # Saturday: Monday and Tuesday
        out |= {date(year, 12, 27), date(year, 12, 28)}
    elif christmas.weekday() == 6:      # Sunday: Monday and Tuesday
        out |= {date(year, 12, 26), date(year, 12, 27)}
    else:
        out |= {christmas, date(year, 12, 26)}
    return frozenset(out)


def holidays_between(first_year: int, last_year: int) -> set:
    """Every exchange holiday from `first_year` through `last_year`."""
    out = set()
    for year in range(first_year, last_year + 1):
        out |= tsx_holidays(year)
    return out




def is_trading_day(d: date) -> bool:
    # TSX_HOLIDAYS is read at call time: tests patch it to add a holiday.
    return d.weekday() < 5 and d not in TSX_HOLIDAYS and d not in tsx_holidays(d.year)


def next_trading_day(d: date) -> date:
    d += timedelta(days=1)
    while not is_trading_day(d):
        d += timedelta(days=1)
    return d


def prev_trading_day(d: date) -> date:
    d -= timedelta(days=1)
    while not is_trading_day(d):
        d -= timedelta(days=1)
    return d


def trading_days(start: date, end: date) -> List[date]:
    """Inclusive."""
    out = []
    d = start
    while d <= end:
        if is_trading_day(d):
            out.append(d)
        d += timedelta(days=1)
    return out


def last_trading_days(end: date, n: int) -> List[date]:
    """The n trading days ending at `end` (included when it is one)."""
    out = []
    d = end if is_trading_day(end) else prev_trading_day(end)
    while len(out) < n:
        out.append(d)
        d = prev_trading_day(d)
    out.reverse()
    return out


def trading_days_since(earlier: date, later: date) -> int:
    """Trading days after `earlier` up to and including `later`."""
    if later <= earlier:
        return 0
    return len(trading_days(earlier + timedelta(days=1), later))


def is_month_end_trading_day(d: date) -> bool:
    return is_trading_day(d) and next_trading_day(d).month != d.month


def today_et() -> date:
    """Today in the exchange's time zone (settings.TIME_ZONE, America/Toronto).
    `date.today()` is the process's local date, UTC on the droplet, and is a
    day ahead of the market from 8 PM ET."""
    from django.utils import timezone
    return timezone.localtime(timezone.now()).date()


# Defined last: it needs today_et (Toronto's year, never the droplet's UTC
# one, which is a day ahead from 8 PM ET). Read at call time by
# is_trading_day, so tests can patch it.
TSX_HOLIDAYS = holidays_between(FIRST_YEAR, today_et().year + YEARS_AHEAD)
