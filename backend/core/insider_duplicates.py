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
code (an exercise beside an open-market trade of the same size is the
third pass's rule C). In a group:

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

A third pass (2026-11-30) marks blank copies the second cannot prove, on
the filings the first two leave standing: (A) `day_chain_ids`, a day whose
balance-bearing filings chain from the balance before it, every blank
filing being one of those trades; (B) `first_holding_ids`, a blank copy of
an insider's first trade in a holding (the balance shown is the amount, no
earlier balance); (C) `exercise_copy_ids`, a blank open-market filing of
shares also filed with a balance under an exercise, placement or plan code.
Each function's docstring has its case.

A list, not a fourth rule (2026-12-06): `OWNER_CONFIRMED_COPIES` names the
filings the owner read on SEDI and called copies (Nemesia's second Faraday
filing). The nightly recompute would clear a mark made by hand.
"""

import logging
from bisect import bisect_left
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Dict, Iterable, Optional, Set

from mcp_servers.tmx_insider_client import TMX_TYPE_CATEGORY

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
    standing_out = holder | repeat_ids(rows, holder)
    return (standing_out | day_chain_ids(rows, standing_out) | first_holding_ids(rows, standing_out)
            | exercise_copy_ids(rows, standing_out) | confirmed_copy_ids(rows))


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


# ---------------------------------------------------------------------------
# Third pass (2026-11-30, the owner's choice of three rules after a dry run):
# reports filed again that the second pass cannot prove. Each rule looks only
# at the filings the first two passes leave standing, marks only filings with
# no balance, and never the filing that shows the balance. Dry run that day
# over every company (c:/tmp/decisions/insider_three_rules_dry_run_2026_11_30.py):
# 61 filings in 33 groups, each read as a trade filed more than once; the
# 365-day sums lost C$1,366,600 of sells (A), C$45,000 of placements (B) and
# C$1,025,000 of open-market buys (C).
# ---------------------------------------------------------------------------
OPEN_MARKET_CODES = frozenset(code for code, category in TMX_TYPE_CATEGORY.items() if category == 'open_market')


def _near(a, b) -> bool:
    return a is not None and b is not None and abs(a - b) <= BALANCE_TOLERANCE


def _judged(rows: Iterable, already: Set[int]):
    """(filings to judge, their balance histories by holding): the standing
    filings with an insider number, as the second pass reads them."""
    rows = [r for r in rows if _get(r, 'id') not in already and (_get(r, 'insider_number') or '').strip()]
    history = defaultdict(list)
    for r in rows:
        balance = _opt(r, 'balance_after')
        if balance is not None:
            history[_holding(r)].append((_get(r, 'transaction_date'), _get(r, 'tmx_transaction_id'), balance))
    for h in history.values():
        h.sort()
    return [r for r in rows if _get(r, 'amount')], history


def _before_day(history, holding, day):
    h = history.get(holding, [])
    i = bisect_left(h, (day,))
    return h[i - 1][2] if i else None


def _trade(r):
    return (_get(r, 'amount'), _get(r, 'unit_price'), _opt(r, 'tmx_type_code'))


def day_chain_ids(rows: Iterable, already: Set[int] = frozenset()) -> Set[int]:
    """Rule A, a day's report filed again. One holding's filings of one day
    that show a balance form a chain from the balance before the day, each
    balance the one before plus its own amount (in some order), two trades
    or more; every blank filing of that day is one of those trades by
    amount, price and TMX code, and every trade has a blank copy: the blanks
    are the day filed again. Gayton at Amerigo, 2026-03-03: four sells
    (293,740 to 273,740, 253,740, 213,740, 193,740) filed in four batches,
    14 filings, C$569,400 of sells counted as C$1,936,000. The second pass
    tests each trade against the balance before the day and the next
    filing, which only the day's first and last trade can meet. The next
    filing is not asked to start from the chain's end: Gayton's (2026-08-10)
    starts 50,000 lower, and that test would keep every copy."""
    rows, history = _judged(rows, already)
    days = defaultdict(list)
    for r in rows:
        days[(_holding(r), _get(r, 'transaction_date'))].append(r)
    out: Set[int] = set()
    for (holding, day), group in days.items():
        shown = [r for r in group if _opt(r, 'balance_after') is not None]
        blank = [r for r in group if _opt(r, 'balance_after') is None]
        if len(shown) < 2 or not blank:
            continue
        running = _before_day(history, holding, day)
        if running is None:
            continue
        left = sorted(shown, key=lambda r: _get(r, 'tmx_transaction_id'))
        trades = set()
        while left:
            step = next((r for r in left if _near(running + _get(r, 'amount'), _opt(r, 'balance_after'))), None)
            if step is None:
                break
            left.remove(step)
            running = _opt(step, 'balance_after')
            trades.add(_trade(step))
        if left or {_trade(r) for r in blank} != trades:
            continue
        out.update(_get(r, 'id') for r in blank)
    return out


def first_holding_ids(rows: Iterable, already: Set[int] = frozenset()) -> Set[int]:
    """Rule B, the first trade in a holding filed twice. Blank filings beside
    one balance K (one holding, day, amount, price and TMX code), no earlier
    balance in that holding, and K is the amount: the balance before was 0
    and the blanks are copies. Mostly option and rights grants filed twice;
    FCG's DeLuca, 100,000 @ C$0.45 of 2026-11-17, was a placement counted
    twice. The second pass, with no balance before the day, keeps them."""
    rows, history = _judged(rows, already)
    groups = defaultdict(list)
    for r in rows:
        groups[(_holding(r), _get(r, 'transaction_date')) + _trade(r)].append(r)
    out: Set[int] = set()
    for (holding, day, amount, _price, _code), group in groups.items():
        shown = {_opt(r, 'balance_after') for r in group if _opt(r, 'balance_after') is not None}
        blank = [r for r in group if _opt(r, 'balance_after') is None]
        if not blank or len(shown) != 1 or _before_day(history, holding, day) is not None:
            continue
        if _near(next(iter(shown)), amount):
            out.update(_get(r, 'id') for r in blank)
    return out


def exercise_copy_ids(rows: Iterable, already: Set[int] = frozenset()) -> Set[int]:
    """Rule C, shares filed again under an open-market code. One holding,
    day, amount and price filed with a balance under a code that is not an
    open-market one (an exercise, a placement, a plan) and with no balance
    under an open-market code: the open-market filing is the same shares
    under the wrong code. Discovery's William John, 500,000 @ C$2.05 of
    2026-01-23: an option exercise also filed (and amended) as an
    open-market buy, C$1,025,000 in the buy signal. An open-market filing
    that carries the balance is left: which of the two is wrong is not
    clear from the filings."""
    rows, _history = _judged(rows, already)
    groups = defaultdict(list)
    for r in rows:
        groups[(_holding(r), _get(r, 'transaction_date'), _get(r, 'amount'), _get(r, 'unit_price'))].append(r)
    out: Set[int] = set()
    for group in groups.values():
        if len({_opt(r, 'tmx_type_code') for r in group}) < 2:
            continue
        market_blank = [r for r in group if _opt(r, 'tmx_type_code') in OPEN_MARKET_CODES
                        and _opt(r, 'balance_after') is None]
        if market_blank and any(_opt(r, 'tmx_type_code') not in OPEN_MARKET_CODES
                                and _opt(r, 'balance_after') is not None for r in group):
            out.update(_get(r, 'id') for r in market_blank)
    return out


# Filings the owner has read on SEDI and called copies of another filing,
# keyed (company id, TMX transaction id): `mark()` recomputes the flag on
# every nightly visit, so a hand mark would be cleared the next night.
# Nemesia S.a.r.l.'s 3,344,500 Faraday Copper shares at C$5.57 of 2026-08-31
# (code 5, both filed 2026-09-03) are 26767 with the balance 56,039,005
# and 26768, transaction 4773122, with none; other trades that day move the
# balance by 9,352,305, so no pass above can prove it. A general rule (a
# blank filing beside one that shows its balance, all else equal) was
# replayed over every filing on 2026-12-06 and would have marked 60 more, most
# of them separate trades (Pan American's C$4.5M placement in New Pacific,
# Wober's day of sales and exercises), so it is a list, not a rule.
OWNER_CONFIRMED_COPIES = frozenset({(291, 4773122)})


def confirmed_copy_ids(rows: Iterable) -> Set[int]:
    """The ids among `rows` the owner called copies (OWNER_CONFIRMED_COPIES)."""
    return {_get(r, 'id') for r in rows
            if (_get(r, 'company_id'), _get(r, 'tmx_transaction_id')) in OWNER_CONFIRMED_COPIES}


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
