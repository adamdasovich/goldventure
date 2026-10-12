"""
The TSX trading calendar: weekdays minus exchange holidays. Shared by the
index calculation (core/index_calc.py), the price fetch guard and the
stale-price alarm (mcp_servers/stock_price_scraper.py).

2027 follows the exchange's published pattern and should be checked
against the TMX calendar when it is posted.
"""

from datetime import date, timedelta
from decimal import Decimal
from typing import List

# A quote this far from the last close in use is a different instrument or
# an unrestated consolidation, never a trade: the feed rejects it
# (stock_price_scraper._is_plausible) and the index freezes a name on it
# (index_calc). One number, owned here so neither side re-invents it.
PRICE_JUMP_RATIO = Decimal('5')

TSX_HOLIDAYS = {
    date(2026, 1, 1), date(2026, 2, 16), date(2026, 4, 3), date(2026, 5, 18),
    date(2026, 7, 1), date(2026, 8, 3), date(2026, 9, 7), date(2026, 10, 12),
    date(2026, 12, 25), date(2026, 12, 28),
    date(2027, 1, 1), date(2027, 2, 15), date(2027, 3, 26), date(2027, 5, 24),
    date(2027, 7, 1), date(2027, 8, 2), date(2027, 9, 6), date(2027, 10, 11),
    date(2027, 12, 27), date(2027, 12, 28),
}


def is_trading_day(d: date) -> bool:
    return d.weekday() < 5 and d not in TSX_HOLIDAYS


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
