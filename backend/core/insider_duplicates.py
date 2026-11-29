"""One trade reported by several insiders is counted once (2026-11-29).

SEDI asks every insider who has control or direction over shares to file,
so a single purchase arrives as several filings with the same company, day,
amount and price under different insider numbers:

- a 10% holder's own filing (Direct) and the person or company that controls
  it (Indirect or Combo): 2176423 Ontario Ltd. and Eric Sprott on 77 rounds;
  Double Zero Capital with Wen Hou and Brand Name GP;
- the holder and each of its directors and senior officers ("Director or
  Senior Officer of 10% Security Holder", Combo): Pan American Silver's
  C$7.0M of Galleon Gold's round of 2026-10-19 was filed twelve times and
  read as C$84.1M, "100% of the round, 16 insiders"; Silvercorp's
  3,083,536 New Pacific shares ten times.

Every sum across insiders (the summary's buys, sells and placements, the
Placement Tracker, clusters, exports, the weekly report) reads `signal()`,
`placements()` or `private_purchases()`, which leave out a filing marked
`duplicate_report`. A person's own page reads their filings whole: each
of them did report it.

The rule, within a group of filings of one company with the same
transaction date, signed amount and unit price, filed by two or more
insiders, at least one of them a 10% holder or a director or officer of
one: the Direct filings are each a trade of their own; the Indirect and
Combo filings report shares held through someone, so they are the holder's
trade. If a Direct holder filing is in the group, every Indirect / Combo
filing there is a duplicate of it; if not, one of them (the 10% holder's,
else the earliest transaction id) stands for the trade and the rest are
duplicates. A group with no holder in it is left alone: two directors
each buying 100,000 units of a placement, one directly and one through a
company, are two trades.
"""

import logging
from collections import defaultdict
from typing import Dict, Iterable, Optional, Set

logger = logging.getLogger(__name__)

HOLDER = '10% Security Holder of Issuer'
HOLDER_RELATIONSHIPS = {HOLDER, 'Director or Senior Officer of 10% Security Holder'}
THROUGH = {'Indirect', 'Combo'}

_FIELDS = ('id', 'company_id', 'transaction_date', 'amount', 'unit_price', 'insider_number',
           'relationship', 'ownership_type', 'tmx_transaction_id')


def _get(row, name):
    return row[name] if isinstance(row, dict) else getattr(row, name)


def duplicate_ids(rows: Iterable) -> Set[int]:
    """The ids among `rows` (filings or dicts with _FIELDS) that report a
    trade another filing in `rows` already stands for."""
    groups = defaultdict(list)
    for r in rows:
        amount = _get(r, 'amount')
        if not amount:
            continue
        groups[(_get(r, 'company_id'), _get(r, 'transaction_date'), amount, _get(r, 'unit_price'))].append(r)
    out: Set[int] = set()
    for group in groups.values():
        if len({_get(r, 'insider_number') for r in group}) < 2:
            continue
        if not any(_get(r, 'relationship') in HOLDER_RELATIONSHIPS for r in group):
            continue
        through = [r for r in group if _get(r, 'ownership_type') in THROUGH]
        if not through:
            continue
        direct_holder = any(_get(r, 'ownership_type') == 'Direct' and _get(r, 'relationship') in HOLDER_RELATIONSHIPS
                            for r in group)
        if direct_holder:
            out.update(_get(r, 'id') for r in through)
            continue
        keep = min(through, key=lambda r: (_get(r, 'relationship') != HOLDER, _get(r, 'tmx_transaction_id')))
        out.update(_get(r, 'id') for r in through if _get(r, 'id') != _get(keep, 'id'))
    return out


def mark(company_ids: Optional[Iterable[int]] = None, apply: bool = False) -> Dict:
    """Recompute `duplicate_report` for these companies' filings (every
    company when None). {'companies', 'filings', 'duplicates', 'to_mark',
    'to_clear', 'marked_ids', 'cleared_ids'}; writes only with apply."""
    from core.models import InsiderFiling

    qs = InsiderFiling.objects.all()
    if company_ids is not None:
        qs = qs.filter(company_id__in=list(company_ids))
    rows = list(qs.values(*_FIELDS, 'duplicate_report'))
    dups = duplicate_ids(rows)
    flagged = {r['id'] for r in rows if r['duplicate_report']}
    to_mark, to_clear = sorted(dups - flagged), sorted(flagged - dups)
    if apply:
        if to_mark:
            InsiderFiling.objects.filter(id__in=to_mark).update(duplicate_report=True)
        if to_clear:
            InsiderFiling.objects.filter(id__in=to_clear).update(duplicate_report=False)
    return {'companies': len({r['company_id'] for r in rows}), 'filings': len(rows), 'duplicates': len(dups),
            'to_mark': len(to_mark), 'to_clear': len(to_clear), 'marked_ids': to_mark, 'cleared_ids': to_clear}
