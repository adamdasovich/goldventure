"""
The watchlist's price moves as the briefing shows them: each company's move
in the last completed session, and its move over the briefing's window.

Read by core/views/dashboard.py (the dashboard card, the mover chips, the
headline facts and the Saturday email) and by Socrates' watchlist briefing
(mcp_servers/insights_tools.py, `insights_daily_briefing`), so an answer
and the dashboard give the same figures. Nothing here writes.

Two rules, both from 2026-11-24, when a Tuesday briefing told its reader
that 1911 Gold was "down 15.4% this week" the morning after it closed up
4.8%:

* The session's move is a figure of its own. The briefing carried only the
  window's change, so the day it was opened on was nowhere on it.
* The window is the index strip's: from the last close on or before
  `session - window_days` to the last close on or before `session`. It used
  to run from each company's first stored close inside the window, which
  left the window's first day out (a Saturday briefing measured Monday's
  close to Friday's) and gave a name that skipped a day a later start than
  its neighbours, so one page quoted the same index over three spans.
"""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import NamedTuple, Optional

from .trading_calendar import PRICE_JUMP_RATIO, is_trading_day

# How far before a window's first day the closes are read. The window's
# base is the last close on or before that day, and a thinly traded name's
# can be weeks old (a no-trade day has had no price row since 2026-10-31).
# With the dashboard's 7-day window that is 30 days of closes; a base older
# still is fetched for the companies that need one (add_carried_bases).
BASE_LOOKBACK_DAYS = 23


def closes_by_company(company_ids, today: date, window_days: int) -> dict:
    """{company_id: [StockPrice, ...]}, oldest first, for a whole watchlist
    in one query: the closes a window of `window_days` is read from. A row
    stamped on a weekend or a TSX holiday is left out, as the index
    calculation leaves it out: it is not a session."""
    from .models import StockPrice

    out = defaultdict(list)
    rows = StockPrice.objects.filter(
        company_id__in=list(company_ids),
        date__gte=today - timedelta(days=window_days + BASE_LOOKBACK_DAYS),
        date__lte=today,
    ).order_by('company_id', 'date')
    for row in rows:
        if is_trading_day(row.date):
            out[row.company_id].append(row)
    return out


def add_carried_bases(closes: dict, session: Optional[date], window_days: int) -> None:
    """Give a thinly traded company the close its window is measured from;
    `closes` is changed in place.

    closes_by_company reads `window_days + BASE_LOOKBACK_DAYS` back. A
    company whose last close before the window is older than that has rows
    inside the window and none on or before its first day, and read_window
    would measure it from its first close inside: the rule this module
    replaced (closes of October 20, November 18 and 23 read on the 24th
    gave +8.3% from the 18th, where the close carried into the window gives
    +30%). For those companies only, one query fetches the last close on or
    before the window's first day, however old, as index_calc.closes_as_of
    prices a name on a day, and puts it at the head of the rows. A company
    with no close in the range at all is left without a price, as before."""
    if session is None:
        return
    from .models import StockPrice
    from .trading_calendar import tsx_holidays

    start = session - timedelta(days=window_days)
    missing = [
        company_id for company_id, rows in closes.items()
        if rows and start < rows[0].date <= session
    ]
    if not missing:
        return
    # Weekend and holiday rows are not sessions (closes_by_company); left
    # out in the query, so the newest row it returns is a session's.
    holidays = set(tsx_holidays(start.year)) | set(tsx_holidays(start.year - 1))
    older = (
        StockPrice.objects.filter(company_id__in=missing, date__lte=start)
        .exclude(date__week_day__in=(1, 7)).exclude(date__in=holidays)
        .order_by('company_id', '-date').distinct('company_id')
    )
    for row in older:
        if is_trading_day(row.date):
            closes[row.company_id].insert(0, row)


def index_session() -> Optional[date]:
    """The newest day the JMI master was calculated from a full day's
    closes: session_date's `index_date`, for the dashboard and for
    Socrates' watchlist briefing. None when there is no such day.

    The index run writes a row dated today whatever the fetch brought in,
    and marks it `carried` when under 90% of the index's weight has a close
    that day (index_calc.COVERAGE_MIN: a feed outage at the 4:30 PM fetch).
    That day is not a session yet. Read from any row, as it was until the
    review of 2026-11-24, it became the session and every company the fetch
    had missed was shown as not having traded. A `held` level counts: it is
    held for its size or a reconciliation gap, with the closes in. The
    master's rows are read whether or not the index is shown."""
    from .models.indexes import IndexValue

    return (
        IndexValue.objects.filter(index__commodity='').exclude(status='carried')
        .order_by('-date').values_list('date', flat=True).first()
    )


def session_date(closes: dict, today: date, index_date: Optional[date] = None) -> Optional[date]:
    """The last completed session: the day every figure on a briefing is
    read at.

    With `index_date` (index_session: the newest day the master was
    calculated from a full day's closes), that day: the indexes are
    calculated when the day's price fetch has finished. A close
    stamped today counts only then (the fetch writes for about a minute,
    and the onboarding backfill stamps a quote with today's date before the
    session has ended). A close on an earlier trading day always counts, so
    a day the index calculation missed still moves the briefing on. Without
    an index date, the newest close on file.

    A company with no row for the session has no close ON FILE for it: it
    did not trade (a no-trade day has no row), or the feed missed it. The
    two cannot be told apart here, so nothing built on this says "did not
    trade"."""
    if index_date is None:
        return max((rows[-1].date for rows in closes.values() if rows), default=None)
    earlier = [r.date for rows in closes.values() for r in rows[-2:] if r.date < today]
    return max([index_date] + earlier)


def move_pct(new, old) -> Optional[float]:
    """The percent change from `old` to `new`. None when either is missing,
    or when the ratio is outside the feed's own 5x band
    (trading_calendar.PRICE_JUMP_RATIO): a feed error or a consolidation
    not yet restated, which the alerts digest and the indexes do not report
    as a move either."""
    if not new or not old:
        return None
    ratio = Decimal(new) / Decimal(old)
    if ratio >= PRICE_JUMP_RATIO or ratio <= Decimal(1) / PRICE_JUMP_RATIO:
        return None
    return round(float((ratio - 1) * 100), 2)


class Window(NamedTuple):
    """One company's closes as a briefing reads them at a session."""
    latest: object              # the last close on or before the session
    previous: Optional[object]  # the close before it
    base: Optional[object]      # the close the window's change is measured from
    start: date                 # the day an index is read at for the same span
    traded: bool                # `latest` is the session's own close


def read_window(rows, session: Optional[date], window_days: int) -> Optional[Window]:
    """`rows` (one company's closes, oldest first) read at `session`; None
    without a close on or before it.

    A company that did not trade on a day has no row for it and its close
    stands, which is how an index carries it: the last close on or before a
    day is its price that day. The base is therefore the last close on or
    before `session - window_days`, whatever its date, and the company's
    span is the strip's. A history that starts inside the window is
    measured from its first close, and `start` is then that close's date."""
    if session is not None:
        rows = [r for r in rows if r.date <= session]
    if not rows:
        return None
    latest = rows[-1]
    end = session or latest.date
    start = end - timedelta(days=window_days)
    base = next((r for r in reversed(rows) if r.date <= start), None)
    if base is None and rows[0] is not latest:
        base = rows[0]
        start = base.date
    return Window(
        latest=latest,
        previous=rows[-2] if len(rows) > 1 else None,
        base=base,
        start=start,
        traded=latest.date == end,
    )


def window_closes(rows, window: Optional[Window], limit: int) -> list:
    """The closes a window's change is made of, oldest first: the close it
    is measured from, then every stored close after it up to the session,
    each with its move against the close before it (the first has none: it
    is the starting point). At most `limit`, the newest. A day with no row
    is a day with no close on file for the company.

    For Socrates' watchlist briefing: with the window's change alone, 55
    North's flat week of November 2026 (a 23% fall on the Friday, a 33%
    rise on the Monday) was explained as a move "in Monday's session
    alone"."""
    if window is None or limit <= 0:
        return []
    first = window.base.date if window.base is not None else window.latest.date
    out = []
    previous = None
    for row in rows:
        if row.date > window.latest.date:
            break
        if row.date >= first:
            item = {'date': row.date.isoformat(), 'close': float(row.close_price)}
            if row.date > first and previous is not None:
                item['change_pct'] = move_pct(row.close_price, previous.close_price)
            out.append(item)
        previous = row
    return out[-limit:]


def price_block(window: Optional[Window]) -> Optional[dict]:
    """The briefing's price block for one company.

    `day_change_pct` is the session's move against the close before it, and
    None for a company with no close on file for the session: its last move
    belongs to `as_of`, an earlier day. `change_pct` is the window's
    change, from the close of `week_from`."""
    if window is None:
        return None
    latest, previous, base = window.latest, window.previous, window.base
    return {
        'latest': float(latest.close_price),
        'currency': latest.currency,
        'as_of': latest.date.isoformat(),
        'traded_in_session': window.traded,
        'day_change_pct': (
            move_pct(latest.close_price, previous.close_price)
            if window.traded and previous is not None else None
        ),
        'previous_date': previous.date.isoformat() if previous is not None else None,
        'change_pct': move_pct(latest.close_price, base.close_price) if base is not None else None,
        'week_from': base.date.isoformat() if base is not None else None,
    }
