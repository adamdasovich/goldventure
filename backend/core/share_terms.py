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

A consolidation whose history came restated from Yahoo has no marker
(`fix_listing`: Sunday Lake Gold's 20:1 of 2026-10-19, whose two Wallbridge
rounds read 788.5% of today's shares until 2026-11-28): it is recorded as a
`ShareConsolidation` row (Django admin, "Share consolidations"), read here
beside the markers. A row that a marker already records (the same ratio, its
last old-share day within MARKER_SLACK_DAYS) is not counted twice.

Not seen: an earlier consolidation whose marker a later restatement of the
same rows replaced, unless it has a row.
"""

from __future__ import annotations

import math
import re
from datetime import date
from decimal import Decimal
from typing import Dict, Iterable, List, Optional, Tuple

# (A old shares, B new shares, the last day in old shares)
Consolidation = Tuple[Decimal, Decimal, date]

# A ShareConsolidation row and a price-row marker for the same event: the
# marker's `through` is the day adjust_price_history was told, which can sit
# a few trading days from the row's.
MARKER_SLACK_DAYS = 10


def consolidations(company_ids: Iterable[int]) -> Dict[int, List[Consolidation]]:
    from core.index_calc import split_markers
    from core.models import ShareConsolidation
    company_ids = list(company_ids)
    out: Dict[int, List[Consolidation]] = {
        cid: [(a, b, through) for _marker, a, b, through in ms]
        for cid, ms in split_markers(company_ids).items()}
    for row in ShareConsolidation.objects.filter(company_id__in=company_ids):
        known = out.setdefault(row.company_id, [])
        if any(a * row.new_shares == b * row.old_shares
               and abs((through - row.last_old_day).days) <= MARKER_SLACK_DAYS
               for a, b, through in known):
            continue
        known.append((row.old_shares, row.new_shares, row.last_old_day))
    return {cid: sorted(ms, key=lambda c: c[2]) for cid, ms in out.items() if ms}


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


# A release headline that names a share consolidation, not a land package
# ("Waratah Consolidates Spur Gold District", "Consolidates District-Scale
# Position at Sixtymile"). A ratio is whole numbers: "Expands Golden Gate
# Zone From 0.85 Km2 To 1.17 Km2" read as "2 To 1" until 2026-12-05.
# "Consolidation" alone counts after an effective date, a completion, an
# announcement or a proposal, unless "of" follows (a land package, "of
# Interests at Eleonore South"), share capital aside: Vizsla Copper's
# "Announces Effective Date for Consolidation and Upsize ..." (2025-12-01, a
# 10:1) held nothing and its receipt read 95.4% (2026-12-08). Replayed over
# every headline on file that day: 19 more, all share consolidations, no
# receipt changed (each predates the company's first round on file or is on
# record).
CONSOLIDATION_TITLE = re.compile(
    r'share consolidation|consolidation of (its |the )?(common )?shares|post-consolidation|'
    r'\b\d+[- ](to|for)[- ](1|one)\b(?![.,]\d)|reverse (stock )?split|'
    r'\beffective date (of|for) (the |its )?consolidation\b|'
    r'\b(completes?|completion of|announces?|announced|proposed|approval of|approves?) (the |its |a )?(proposed )?'
    r'consolidation\b(?! of (?!(its |the )?(share capital|shares|common shares)))', re.I)

# A headline that says the consolidation will not go ahead settles the
# headlines before it: Goliath proposed "up to 1:7" on 2025-12-16 and on
# 2026-01-15 announced "BOD Exercised Its Discretion Not To Proceed With
# Consolidation"; its receipt and its marks were held on the proposal alone.
CONSOLIDATION_CALLED_OFF = re.compile(
    r'not (to )?proceed(ing)? with (the |its |a )?((proposed|share) )*consolidation|'
    r'consolidation (is |has been |was )?(cancel|withdraw|abandon|terminat)|'
    r'(cancel|withdraw|abandon|terminat)\w* (the |its |of )*((proposed|share) )*consolidation', re.I)


def names_consolidation(title: str, signals=None) -> bool:
    """A headline naming a share consolidation: CONSOLIDATION_TITLE, or
    since 2026-12-08 Jev's share_consolidation answer on the release
    (core/release_signals.py) at JEV['CONSOLIDATION_MIN'] (0.85). Replayed
    over the 586 headlines a wide word net finds: at 0.85 Jev named six the
    pattern does not ("RIO SILVER TO COMPLETE 5:1 CONSOLIDATION", Goldgroup's
    "4:1 Consolidation Ratio", Stallion's "New Consolidation Ratio",
    Waratah's "Completion of Capital Consolidation", VR's "amends
    Consolidation", Oreterra's "Commence Trading Post Consolidation") and
    nothing that is not one. The pattern stays first: Jev is asked about the
    company by its current name, so a headline under a former name (Allegiant
    for A2 Gold, Eros for Trident) reads to it as another company's."""
    if CONSOLIDATION_TITLE.search(title or ''):
        return True
    from django.conf import settings
    from core.release_signals import probability_of
    p = probability_of(signals, 'share_consolidation')
    return p is not None and p >= float(getattr(settings, 'JEV', {}).get('CONSOLIDATION_MIN', 0.85))


def consolidation_headlines(rows) -> list:
    """Of (id, date, title) rows, oldest first, those whose headline names a
    share consolidation (names_consolidation) and that no later headline
    calls off. A row may carry the release's jev_signals as a fourth item;
    the result is (id, date, title) rows."""
    rows = [tuple(r) + (None,) * (4 - len(r)) for r in rows]
    called_off = [day for _id, day, title, _sig in rows if CONSOLIDATION_CALLED_OFF.search(title or '')]
    settled = max(called_off) if called_off else None
    return [(rid, day, title) for rid, day, title, sig in rows
            if names_consolidation(title, sig) and not CONSOLIDATION_CALLED_OFF.search(title or '')
            and (settled is None or day > settled)]


def unrecorded_consolidation_releases(company_id: int, start: date, end: date) -> list:
    """Releases from `start` to `end` whose headline names a share
    consolidation, when the company has neither a 'split-adj' marker nor a
    ShareConsolidation row with its last old-share day in that span. For
    `fix_listing` and `backfill_price_history`, which write Yahoo's
    split-adjusted series: the history they write carries no marker, so
    nothing else would record the consolidation (Sunday Lake Gold, 2026-11-28).
    Headlines a later one calls off are left out (consolidation_headlines).
    [(release id, date, title)]."""
    from core.models import NewsRelease
    known = consolidations([company_id]).get(company_id, [])
    if any(start <= through <= end for _a, _b, through in known):
        return []
    return consolidation_headlines(
        NewsRelease.objects.filter(company_id=company_id, release_date__gte=start, release_date__lte=end)
        .order_by('release_date', 'id').values_list('id', 'release_date', 'title', 'jev_signals'))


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
