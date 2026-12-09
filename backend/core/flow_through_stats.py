"""
Flow-through rounds on file, for the flow-through guide (SEO plan of
2026-12-09, the guide's rework: "flow through shares" + "canada" are 1,040
searches a month in Canada and the guide sat at 57-70).

What the guide states from the record, over the 12 months to today
(Toronto's day):

- how many closed equity rounds (`Financing.EQUITY_TYPES`) sold a
  flow-through class, and the flow-through classes' dollars;
- the premium: the first flow-through class's price against the hard-dollar
  class of the same kind (flow-through shares against hard-dollar shares,
  flow-through units against hard-dollar units). A share against a unit is
  left out: the unit carries a warrant the share does not, so the gap is not
  the premium alone. On 2026-12-09: 46 like-for-like pairs, median 20%, half
  between 12% and 39% (53 pairs of any kinds gave the same median);
- the share of those rounds closed in November or December (44%), which
  the look-back rule explains;
- the newest rounds, each with its release.

Amounts and prices are Canadian dollars, as the financing table stores them.
"""

from __future__ import annotations

import statistics
from datetime import timedelta
from decimal import Decimal

from core.models import Financing, FinancingStructure
from core.trading_calendar import today_et

WINDOW_DAYS = 365
RECENT = 8
LIKE_FOR_LIKE = {'ft_shares': 'wc_shares', 'ft_units': 'wc_units'}
FT = FinancingStructure.FLOW_THROUGH_KINDS


def _pct(x: float | None) -> float | None:
    return None if x is None else round(x * 100, 1)


def _premium(structures) -> tuple[float | None, FinancingStructure | None, FinancingStructure | None]:
    """(premium, flow-through class, hard-dollar class) of one round, or
    (None, ft, None) when the round has no like-for-like hard-dollar class
    with a price."""
    first_ft = next((s for s in structures if s.kind in LIKE_FOR_LIKE), None)
    any_ft = first_ft or next((s for s in structures if s.kind in FT), None)
    if not first_ft or not first_ft.price:
        return None, any_ft, None
    wc = next((s for s in structures if s.kind == LIKE_FOR_LIKE[first_ft.kind]), None)
    if not wc or not wc.price or wc.price <= 0:
        return None, first_ft, None
    return float(first_ft.price / wc.price) - 1, first_ft, wc


def summary(today=None) -> dict:
    today = today or today_et()
    since = today - timedelta(days=WINDOW_DAYS)
    rounds = list(
        Financing.objects.filter(
            is_deleted=False,
            status='closed',
            financing_type__in=Financing.EQUITY_TYPES,
            closing_date__gt=since,
            closing_date__lte=today,
        )
        .select_related('company')
        .prefetch_related('structures')
        .order_by('-closing_date', '-id')
    )
    ft_rounds = []
    for f in rounds:
        structures = sorted(f.structures.all(), key=lambda s: (s.sort_order, s.id))
        if any(s.kind in FT for s in structures):
            ft_rounds.append((f, structures))

    ft_dollars = Decimal(0)
    premiums = []
    year_end = 0
    recent = []
    for f, structures in ft_rounds:
        ft_amount = sum((s.amount or Decimal(0)) for s in structures if s.kind in FT)
        ft_dollars += ft_amount
        if f.closing_date.month in (11, 12):
            year_end += 1
        premium, ft, wc = _premium(structures)
        if premium is not None:
            premiums.append(premium)
        if len(recent) < RECENT:
            recent.append({
                'financing_id': f.id,
                'company': {
                    'id': f.company_id,
                    'name': f.company.name,
                    'slug': getattr(f.company, 'slug', None),
                    'ticker': f.company.ticker_symbol or None,
                    'exchange': f.company.exchange or None,
                },
                'closing_date': f.closing_date.isoformat(),
                'ft_amount': float(ft_amount),
                'ft_kind': ft.kind if ft else None,
                'ft_price': float(ft.price) if ft and ft.price else None,
                'hard_dollar_price': float(wc.price) if wc else None,
                'premium_pct': _pct(premium),
                'ft_series': sum(1 for s in structures if s.kind in FT),
                'release_url': f.press_release_url or None,
            })

    quartiles = None
    if len(premiums) >= 4:
        q1, q2, q3 = statistics.quantiles(premiums, n=4)
        quartiles = [_pct(q1), _pct(q2), _pct(q3)]
    n = len(ft_rounds)
    return {
        'as_of': today.isoformat(),
        'since': (since + timedelta(days=1)).isoformat(),
        'window_days': WINDOW_DAYS,
        'equity_rounds': len(rounds),
        'flow_through_rounds': n,
        'flow_through_share_pct': _pct(n / len(rounds)) if rounds else None,
        'flow_through_dollars': float(ft_dollars),
        'premium_pairs': len(premiums),
        'premium_median_pct': _pct(statistics.median(premiums)) if premiums else None,
        'premium_quartiles_pct': quartiles,
        'premium_zero_or_less': sum(1 for p in premiums if p <= 0),
        'closed_nov_dec': year_end,
        'closed_nov_dec_pct': _pct(year_end / n) if n else None,
        'recent': recent,
    }
