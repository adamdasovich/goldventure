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

from datetime import date
from decimal import Decimal
from typing import Dict, Iterable, List, Optional, Tuple

# (A old shares, B new shares, the last day in old shares)
Consolidation = Tuple[Decimal, Decimal, date]


def consolidations(company_ids: Iterable[int]) -> Dict[int, List[Consolidation]]:
    from core.index_calc import split_markers
    return {cid: [(a, b, through) for _marker, a, b, through in ms]
            for cid, ms in split_markers(company_ids).items()}


def to_current_terms(count: Optional[int], on: Optional[date], known: List[Consolidation]) -> Optional[int]:
    """`count` shares dated `on`, in today's shares: times B/A for every
    consolidation whose old-share days include `on`. Unchanged with no date
    or none known."""
    if not count or on is None:
        return count
    value = Decimal(count)
    for a, b, through in known:
        if on <= through and a > 0:
            value = value * b / a
    return int(value.to_integral_value())


def financing_day(financing) -> Optional[date]:
    """The day a round's securities were issued: its closing date, else the
    day it was announced."""
    return getattr(financing, 'closing_date', None) or getattr(financing, 'announced_date', None)


def describe(known: List[Consolidation]) -> List[Dict[str, str]]:
    def ratio(a, b):
        return f'{a.normalize():f}:{b.normalize():f}'
    return [{'ratio': ratio(a, b), 'last_old_share_day': through.isoformat()} for a, b, through in known]
