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

A second pass (2026-11-29, `repeat_ids`): one insider's own report listed
more than once. It looks only at the filings the first rule leaves
standing, so it never marks the filing that rule kept for a trade. A
group is one insider's filings of one company with the same transaction
date, signed amount, unit price, ownership type, security and TMX type
code (an exercise beside an open-market trade of the same size may be a
misfiling and its correction, and is left alone). In a group:

- filings with the same balance after are one report listed twice: the
  latest filed stands (then the highest transaction id). Alkane's Ian
  Gandel sold 6,000,000 shares on 2025-10-01 and TMX lists it four times,
  each with the balance 7,311,747: C$18.5M of sells counted three times
  over. Unless the balance before the day, P, shows them to be trades: a
  filer who puts the day's closing balance on each of n identical lots
  gives P + n x amount = K, and those n stand (P + m x amount = K for
  some m below n: the latest m stand). With no P, or no such m (other
  trades that day), the equal balances alone decide, as before.
- a filing with no balance beside filings that all show one balance K is
  an earlier or partial copy only when the arithmetic proves one trade on
  both sides of the day, in that security and ownership:
    before: the insider's last balance before that day, P, gives
      P + amount = K (no second trade of that size came before the one
      showing K). Pan American's 1,263,416 New Pacific shares of
      2025-10-21 (19,807,848 before, 21,071,264 after) read as one
      placement filed twice.
    after: the insider's first balance after that day, N, with its own
      amount b, gives N - b = K (the day ended at K). Without it a second
      trade made after the one showing K is indistinguishable from a
      copy: 20,000 held, 10,000 bought twice, the first filed with 30,000
      and the second blank, passes the first test alone, and the next
      filing would start from 40,000. Added the same day, after the first
      version had marked 88 blank copies on the test before alone.
  P + n x amount = K is n trades and stays; no P, no N, or a sum that
  fails, stays (Nemesia's 3,344,500 Faraday shares of 2026-08-31: other
  trades that day move the balance by 9,352,305).
- a group where every filing is blank stays: there is nothing to test.

Dry run of 2026-11-29, first version (the test before the day only): 99
filings (11 same-balance copies, 88 blank copies) beside the first rule's
598.
"""

import logging
from bisect import bisect_left
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Dict, Iterable, Optional, Set

logger = logging.getLogger(__name__)

HOLDER = '10% Security Holder of Issuer'
HOLDER_RELATIONSHIPS = {HOLDER, 'Director or Senior Officer of 10% Security Holder'}
THROUGH = {'Indirect', 'Combo'}
BALANCE_TOLERANCE = Decimal('0.5')

_FIELDS = ('id', 'company_id', 'transaction_date', 'amount', 'unit_price', 'insider_number',
           'relationship', 'ownership_type', 'tmx_transaction_id',
           'balance_after', 'security_designation', 'tmx_type_code', 'filing_date')


def _get(row, name):
    return row[name] if isinstance(row, dict) else getattr(row, name)


def _opt(row, name):
    """A field the second pass reads; a row without it reads None."""
    return row.get(name) if isinstance(row, dict) else getattr(row, name, None)


def duplicate_ids(rows: Iterable) -> Set[int]:
    """The ids among `rows` (filings or dicts with _FIELDS) that report a
    trade another filing in `rows` already stands for: a trade several
    insiders reported (`holder_duplicate_ids`), then one insider's report
    listed more than once (`repeat_ids`)."""
    rows = list(rows)
    holder = holder_duplicate_ids(rows)
    return holder | repeat_ids(rows, holder)


def _holding(r):
    return (_get(r, 'company_id'), _get(r, 'insider_number'),
            (_opt(r, 'security_designation') or '').strip().lower(), _get(r, 'ownership_type'))


def _latest(r):
    return (_opt(r, 'filing_date') or date.min, _get(r, 'tmx_transaction_id'))


def _trades_behind(prior, amount, shown, n: int) -> int:
    """How many of n filings showing the same balance are trades: the m in
    1..n with prior + m x amount = shown, else 1 (one report listed n
    times; also when there is no prior balance to test)."""
    if prior is not None:
        for m in range(1, n + 1):
            if abs(prior + m * amount - shown) <= BALANCE_TOLERANCE:
                return m
    return 1


def repeat_ids(rows: Iterable, already: Set[int] = frozenset()) -> Set[int]:
    """The ids among `rows` that repeat one insider's own report of a trade
    (module docstring, second pass). Filings in `already` are left out
    entirely: neither marked nor read as a balance. So is a filing with no
    insider number: the field may be blank, and blank filings of different
    people would read as one insider's balances."""
    rows = [r for r in rows if _get(r, 'id') not in already and (_get(r, 'insider_number') or '').strip()]
    history = defaultdict(list)
    for r in rows:
        balance = _opt(r, 'balance_after')
        if balance is not None:
            history[_holding(r)].append((_get(r, 'transaction_date'), _get(r, 'tmx_transaction_id'), balance,
                                         _get(r, 'amount')))
    for h in history.values():
        h.sort()

    def balance_before(r):
        h = history.get(_holding(r), [])
        i = bisect_left(h, (_get(r, 'transaction_date'),))
        return h[i - 1][2] if i else None

    def start_of_next(r):
        """The balance the insider's first filing after r's day started
        from (its balance less its own amount), or None without one."""
        h = history.get(_holding(r), [])
        i = bisect_left(h, (_get(r, 'transaction_date') + timedelta(days=1),))
        return h[i][2] - h[i][3] if i < len(h) else None

    groups = defaultdict(list)
    for r in rows:
        if not _get(r, 'amount'):
            continue
        groups[_holding(r) + (_get(r, 'transaction_date'), _get(r, 'amount'), _get(r, 'unit_price'),
                              _opt(r, 'tmx_type_code'))].append(r)
    out: Set[int] = set()
    for group in groups.values():
        if len(group) < 2:
            continue
        by_balance, blank = defaultdict(list), []
        for r in group:
            balance = _opt(r, 'balance_after')
            if balance is None:
                blank.append(r)
            else:
                by_balance[balance].append(r)
        prior, amount = balance_before(group[0]), _get(group[0], 'amount')
        for shown, same in by_balance.items():
            if len(same) > 1:
                # One report listed again, unless the balance before the day
                # shows the equal balances to be that many trades (docstring).
                trades = _trades_behind(prior, amount, shown, len(same))
                kept = {_get(r, 'id') for r in sorted(same, key=_latest, reverse=True)[:trades]}
                out.update(_get(r, 'id') for r in same if _get(r, 'id') not in kept)
        if blank and len(by_balance) == 1:
            # One trade only when the balance before the day leads to the
            # balance shown and the next filing starts from it (docstring).
            shown = next(iter(by_balance))
            after = start_of_next(group[0])
            if (prior is not None and after is not None
                    and abs(prior + amount - shown) <= BALANCE_TOLERANCE
                    and abs(after - shown) <= BALANCE_TOLERANCE):
                out.update(_get(r, 'id') for r in blank)
    return out


def holder_duplicate_ids(rows: Iterable) -> Set[int]:
    """The first rule (module docstring): the ids among `rows` that report a
    trade a 10% holder's filing, or the one standing for it, already holds."""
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
