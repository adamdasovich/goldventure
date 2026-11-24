"""
Closes that moved 5x or more from one stored day to the next: an unrestated
consolidation, a split, or a bad print (2026-11-23).

Six consolidations stayed unrestated for four to ten months (Oreterra's from
January, Gold X2's from July). They were found from a Socrates answer that
quoted a +7,643% move, and the scan that found the rest was run by hand on
2026-11-22. A consolidation restated with `manage.py adjust_price_history`
leaves no such step in the series, so what this finds is still to be looked
at. It is listed in the Saturday share-count mail
(tasks_share_counts.refresh_share_counts); it reads only.

A jump the index admin page accepted as a real move (an `accept` event for
the company dated on or after it) is left out: it was looked at.
"""

from datetime import timedelta
from decimal import Decimal
from typing import Dict, Iterable, List

from .trading_calendar import PRICE_JUMP_RATIO, today_et

LOOKBACK_DAYS = 400


def unrestated_jumps(companies: Iterable, days: int = LOOKBACK_DAYS, today=None) -> List[Dict]:
    """One row per day-to-day close step of PRICE_JUMP_RATIO or more, either
    way, in the last `days` days, newest first."""
    from .models import IndexEvent, StockPrice

    companies = {c.id: c for c in companies}
    if not companies:
        return []
    since = (today or today_et()) - timedelta(days=days)
    accepted: Dict[int, List] = {}
    for detail, on in (IndexEvent.objects.filter(kind='accept', date__gte=since)
                       .values_list('detail', 'date')):
        cid = (detail or {}).get('company_id')
        if cid:
            accepted.setdefault(cid, []).append(on)

    rows = (StockPrice.objects.filter(company_id__in=list(companies), date__gte=since, close_price__gt=0)
            .order_by('company_id', 'date').values_list('company_id', 'date', 'close_price'))
    found = []
    prev = None
    for cid, day, close in rows:
        if prev is not None and prev[0] == cid:
            before, after = Decimal(prev[2]), Decimal(close)
            ratio = after / before
            if ratio >= PRICE_JUMP_RATIO or ratio <= 1 / PRICE_JUMP_RATIO:
                if not any(on >= day for on in accepted.get(cid, [])):
                    c = companies[cid]
                    found.append({'company_id': cid, 'name': c.name, 'ticker': c.ticker_symbol,
                                  'exchange': c.exchange, 'from_date': prev[1], 'to_date': day,
                                  'before': before, 'after': after, 'ratio': ratio})
        prev = (cid, day, close)
    found.sort(key=lambda j: j['to_date'], reverse=True)
    return found


def format_jump(j: Dict) -> str:
    direction = 'up' if j['ratio'] > 1 else 'down'
    times = j['ratio'] if j['ratio'] > 1 else 1 / j['ratio']
    return (f"{j['name']} ({(j['exchange'] or '').upper()}:{j['ticker']}, id {j['company_id']}): "
            f"{j['before']:g} on {j['from_date']} to {j['after']:g} on {j['to_date']}, "
            f"{direction} {times:.1f}x")
