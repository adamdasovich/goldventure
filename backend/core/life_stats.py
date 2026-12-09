"""
LIFE offerings on file, for the LIFE guide (SEO plan of 2026-12-09: "life
offering" and "listed issuer financing exemption" are about 220 searches a
month in Canada, the US and Australia, and no page here answered them).

A LIFE round is `Financing.is_life`: sold in whole or in part under the
Listed Issuer Financing Exemption (Part 5A of NI 45-106), as the round's own
release says. What the guide states from the record, over the 12 months to
today (Toronto's day):

- how many closed equity rounds (`Financing.EQUITY_TYPES`) were LIFE rounds,
  what they raised, their median and largest size. A round's amount is the
  whole round as recorded: where a LIFE offering was sold beside a
  concurrent private placement and both were recorded as one round, the
  placement's dollars are in it, and the page says so;
- how many carried a warrant (a unit class) and how many a flow-through
  class;
- the days from announcement to closing. A round recorded from its closing
  release carries the closing day as its announced day, so only rounds
  announced before they closed are timed;
- LIFE rounds still open, announced in the last `OPEN_DAYS` days. The
  exemption gives 45 days from the announcement to close, so an older open
  row is a closing nobody has recorded, not an offer still standing;
- the newest closed rounds, each with its release.

Amounts and prices are Canadian dollars, as the financing table stores them.
"""

from __future__ import annotations

import statistics
from datetime import timedelta

from core.models import Financing, FinancingStructure
from core.trading_calendar import today_et

WINDOW_DAYS = 365
RECENT = 8
OPEN_ROWS = 8
OPEN_DAYS = 60
# NI 45-106 s. 5A.2: the offering closes no later than the 45th day after
# the news release that announces it.
CLOSE_LIMIT_DAYS = 45

FT = FinancingStructure.FLOW_THROUGH_KINDS
UNITS = FinancingStructure.UNIT_KINDS


def _pct(part: int, whole: int) -> float | None:
    return round(part * 100 / whole, 1) if whole else None


def _row(f, structures) -> dict:
    first = structures[0] if structures else None
    return {
        'financing_id': f.id,
        'company': {
            'id': f.company_id,
            'name': f.company.name,
            'slug': getattr(f.company, 'slug', None),
            'ticker': f.company.ticker_symbol or None,
            'exchange': f.company.exchange or None,
        },
        'announced_date': f.announced_date.isoformat() if f.announced_date else None,
        'closing_date': f.closing_date.isoformat() if f.closing_date else None,
        'amount': float(f.amount_raised_usd or 0),
        'kind': first.kind if first else None,
        'price': float(first.price) if first and first.price else None,
        'units': any(s.kind in UNITS for s in structures),
        'flow_through': any(s.kind in FT for s in structures),
        'release_url': f.press_release_url or None,
    }


def _ordered(f) -> list:
    return sorted(f.structures.all(), key=lambda s: (s.sort_order, s.id))


def summary(today=None) -> dict:
    today = today or today_et()
    since = today - timedelta(days=WINDOW_DAYS)
    equity = Financing.objects.filter(is_deleted=False, financing_type__in=Financing.EQUITY_TYPES)
    closed = list(
        equity.filter(status='closed', closing_date__gt=since, closing_date__lte=today)
        .select_related('company')
        .prefetch_related('structures')
        .order_by('-closing_date', '-id')
    )
    life = [(f, _ordered(f)) for f in closed if f.is_life]

    amounts = [float(f.amount_raised_usd or 0) for f, _ in life]
    days = [
        (f.closing_date - f.announced_date).days
        for f, _ in life
        if f.announced_date and f.closing_date and f.closing_date > f.announced_date
    ]
    by_exchange: dict[str, int] = {}
    for f, _ in life:
        key = (f.company.exchange or '').lower() or 'other'
        by_exchange[key] = by_exchange.get(key, 0) + 1

    open_since = today - timedelta(days=OPEN_DAYS)
    open_rounds = list(
        equity.filter(is_life=True, is_closed=False, announced_date__gte=open_since,
                      announced_date__lte=today)
        .exclude(status__in=('closed', 'cancelled'))
        .select_related('company')
        .prefetch_related('structures')
        .order_by('-announced_date', '-id')
    )

    n = len(life)
    return {
        'as_of': today.isoformat(),
        'since': (since + timedelta(days=1)).isoformat(),
        'window_days': WINDOW_DAYS,
        'equity_rounds': len(closed),
        'life_rounds': n,
        'life_share_pct': _pct(n, len(closed)),
        'life_dollars': sum(amounts),
        'median_amount': statistics.median(amounts) if amounts else None,
        'largest_amount': max(amounts) if amounts else None,
        'with_units': sum(1 for _, s in life if any(x.kind in UNITS for x in s)),
        'with_flow_through': sum(1 for _, s in life if any(x.kind in FT for x in s)),
        'timed_rounds': len(days),
        'days_to_close_median': statistics.median(days) if days else None,
        'closed_within_limit': sum(1 for d in days if d <= CLOSE_LIMIT_DAYS),
        'close_limit_days': CLOSE_LIMIT_DAYS,
        'by_exchange': dict(sorted(by_exchange.items(), key=lambda kv: -kv[1])),
        'open_days': OPEN_DAYS,
        'open_count': len(open_rounds),
        'open': [_row(f, _ordered(f)) for f in open_rounds[:OPEN_ROWS]],
        'recent': [_row(f, s) for f, s in life[:RECENT]],
    }
