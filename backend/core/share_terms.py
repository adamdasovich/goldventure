"""
Share counts of different days in today's shares.

A financing's securities are counted in the shares of its day, and a
consolidation since then changes what each was worth: Strike Point Gold's
two placements before its 10:1 of 2026-10-05 read as 123% of today's shares
outstanding on the Dilution Tracker and in Socrates' dilution history
(2026-11-27). The consolidations known are the ones the price history was
restated for (`adjust_price_history`'s 'split-adj A:B to DATE' markers, read
by `index_calc.split_markers`): A old shares became B new, and DATE is the
last day priced in old shares. A count dated on or before DATE is in old
shares.

Not seen: a consolidation whose history came restated from Yahoo with no
marker (`fix_listing`: Sunday Lake Gold's 20:1 of 2026-10), and an earlier
consolidation whose marker a later restatement of the same rows replaced.
"""

from __future__ import annotations

import math
from datetime import date
from decimal import Decimal
from typing import Dict, Iterable, List, Optional, Tuple

# (A old shares, B new shares, the last day in old shares)
Consolidation = Tuple[Decimal, Decimal, date]


def consolidations(company_ids: Iterable[int]) -> Dict[int, List[Consolidation]]:
    from core.index_calc import split_markers
    return {cid: [(a, b, through) for _marker, a, b, through in ms]
            for cid, ms in split_markers(company_ids).items()}


def priced_in_new_shares(price, close, a: Decimal, b: Decimal) -> bool:
    """A round dated before a consolidation may still have been sold in new
    shares: subscription receipts that convert after it (Strike Point's
    C$191M at C$2.00 on 2026-09-09, its placements of that month at C$0.20,
    the 10:1 effective 2026-10-06). The stored history before the
    consolidation is restated into new shares, so a round sold in old shares
    is priced near its day's close x B/A and one sold in new shares near the
    close itself; whichever is nearer (on a log scale) says which."""
    price, close = float(price or 0), float(close or 0)
    if price <= 0 or close <= 0 or a <= 0 or b <= 0:
        return False
    old = close * float(b) / float(a)
    return abs(math.log(price / close)) < abs(math.log(price / old))


def to_current_terms(count: Optional[int], on: Optional[date], known: List[Consolidation],
                     price=None, close=None) -> Optional[int]:
    """`count` shares dated `on`, in today's shares: times B/A for every
    consolidation whose old-share days include `on`, unless the round's
    `price` against the restated `close` of its day says it was sold in new
    shares (priced_in_new_shares). Unchanged with no date or none known."""
    if not count or on is None:
        return count
    value = Decimal(count)
    for a, b, through in known:
        if on <= through and a > 0:
            if price and close and priced_in_new_shares(price, close, a, b):
                continue
            value = value * b / a
    return int(value.to_integral_value())


def current_counts(company_id: int, financings) -> Tuple[Dict[int, Optional[int]], List[Consolidation]]:
    """({financing id: securities issued in today's shares}, the company's
    consolidations), for the Dilution Tracker and insights_dilution_history."""
    from core.index_calc import closes_as_of
    known = consolidations([company_id]).get(company_id, [])
    out = {}
    for f in financings:
        count, day = f.securities_issued, financing_day(f)
        close = None
        if known and count and day and f.price_per_share and any(day <= t for _a, _b, t in known):
            row = closes_as_of([company_id], day).get(company_id)
            close = row[0] if row else None
        out[f.id] = to_current_terms(count, day, known, f.price_per_share, close)
    return out, known


def financing_day(financing) -> Optional[date]:
    """The day a round's securities were issued: its closing date, else the
    day it was announced."""
    return getattr(financing, 'closing_date', None) or getattr(financing, 'announced_date', None)


def describe(known: List[Consolidation]) -> List[Dict[str, str]]:
    def ratio(a, b):
        return f'{a.normalize():f}:{b.normalize():f}'
    return [{'ratio': ratio(a, b), 'last_old_share_day': through.isoformat()} for a, b, through in known]
