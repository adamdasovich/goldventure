"""
JMI index calculation: eligibility, commodity assignment, cap factors, the
divisor chain and the daily level. Functions over rows already in
PostgreSQL; nothing here reaches the network or Claude.

The rules (the "Junior Mining Index Proposal" doc of 2026-10-12 is the
reference; the user-facing text is on /indexes):

  universe    public, active, TSX / TSX-V / CSE, ticker set
  size        C$5M to C$500M at entry, C$3M to C$625M to stay
              (last close x shares outstanding, in the listing currency, CAD)
  price       >= C$0.05 at entry, >= C$0.03 to stay
  history     >= 60 closes in the feed, and a close on >= 20 of the last 30
              trading days (10 to stay)
  liquidity   median daily value traded over 63 trading days >= C$10,000
              (C$5,000 to stay), applied from 2027-01-01 when the feed has
              three months of volume
  weighting   price x shares x cap factor over a divisor; 10% cap on the
              master, 15% on a sub-index; a sub-index under 15 members is
              equal-weighted, under 5 is not calculated
  calendar    weekdays minus TSX_HOLIDAYS. Since 2026-10-31 a Stockwatch
              row is dated the exchange's own last-trade day (review 3
              C29; stock_price_scraper.save_price): a holiday or a day a
              name did not trade has no row, and a name with no row on a
              day is priced at its latest earlier close and counted as
              carried, not fresh. Rows written before that carry the
              fetch date, so holiday-dated copies exist in the history
              and are still excluded here, and the continuity count for
              a thin name is only honest once the 30-day window has
              passed that date.
  reviews     reference date = second Friday of Mar/Jun/Sep/Dec, effective
              after the close of the third Friday (the S&P/TSX convention).
              Nothing is added in between; a name leaves in between only
              when it is deactivated, leaves the exchanges, or has no close
              for 10 trading days (removed at the month-end close).
  checks      a day publishes only when >= 90% of weight has a close dated
              that day, the index moved under 8%, and the return reconciles
              to the weighted constituent returns.
  freezes     a close 5x from the previous close in use (the feed's own
              plausibility band) is a consolidation the feed never restated
              or a different instrument, never a trade. The name is priced
              at its previous close (IndexConstituent.held_price) every day
              until the history is restated (a split-adjust marker) or an
              admin accepts the print; both releases are absorbed by the
              divisor. Moves inside 5x flow; the feed's large-move email is
              the control.

Every divisor change is an IndexEvent with before and after values.
"""

import logging
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from statistics import median
from typing import Dict, Iterable, List, Optional, Set, Tuple

from contextlib import contextmanager

from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Max, Prefetch, Q

from .models import (
    Company, IndexConstituent, IndexDefinition, IndexEvent, IndexValue, Project,
    ShareCountSnapshot, StockPrice,
)
from .models.indexes import ensure_definitions
from .trading_calendar import (  # noqa: F401  (re-exported)
    TSX_HOLIDAYS, is_month_end_trading_day, is_trading_day, last_trading_days, next_trading_day,
    prev_trading_day, today_et, trading_days, trading_days_since,
)

logger = logging.getLogger(__name__)

EXCHANGES = ('tsx', 'tsxv', 'cse')
CAP_MIN = Decimal('5000000')
CAP_MAX = Decimal('500000000')
CAP_MIN_INCUMBENT = Decimal('3000000')
CAP_MAX_INCUMBENT = Decimal('625000000')
PRICE_MIN = Decimal('0.05')
PRICE_MIN_INCUMBENT = Decimal('0.03')
MIN_HISTORY_CLOSES = 60
# The daily feed covers the universe from this date (38 closes on Feb 2,
# 274 on Feb 4, full from Feb 5). Before 60 trading days have passed since
# then, the history test asks for closes on every trading day the feed has
# had, which is what the reconstructed period can show.
FEED_START = date(2026, 2, 4)
CONTINUITY_WINDOW = 30
CONTINUITY_MIN = 20
CONTINUITY_MIN_INCUMBENT = 10
LIQUIDITY_FROM = date(2027, 1, 1)
LIQUIDITY_DAYS = 63
LIQUIDITY_MIN = Decimal('10000')
LIQUIDITY_MIN_INCUMBENT = Decimal('5000')
STALE_REMOVE_DAYS = 10
COVERAGE_MIN = Decimal('0.90')
# An equal-weighted basket (under `equal_weight_below` members, 7-20% of the
# weight each) fails the coverage gate on any day one thin member does not
# trade, now that the feed writes no row for a no-trade day (C29). For such
# a basket a member counts as fresh with a close inside the last
# FRESH_WINDOW_DAYS trading days (today and the four before it), and only on
# a day the master itself published: the master's own gate is the
# feed-alive check, so a feed outage still carries every index. Owner's
# choice of 2026-10-31 (N days rather than a persisted quoted-through date).
FRESH_WINDOW_DAYS = 5
# A close this far from the previous close in use is a different instrument
# or an unrestated consolidation, not a trade. One number with the feed's
# plausibility band (stock_price_scraper.MAX_PRICE_RATIO), kept in the
# calendar module so neither side owns it.
from .trading_calendar import PRICE_JUMP_RATIO as FREEZE_RATIO  # noqa: E402
INDEX_MOVE_MAX = Decimal('0.08')
RECONCILE_TOLERANCE = Decimal('0.000001')
# A TSX-V or CSE name computing above this is a share-count error, not a
# junior (Bunker Hill on 2026-10-12: the pre-split 1.37B shares x C$3.54;
# the exchange's 47.2M made it a C$153M name and it was admitted 2026-10-15).
VENTURE_CAP_SANITY = Decimal('5000000000')
# A share count that moved more than this against the last snapshot, with
# no split-adjusted price row to explain it, is held for review.
SHARE_CHANGE_MAX = Decimal('2')
RUN_LOCK = 'indexes-run-lock'
RUN_LOCK_TTL = 900
CACHE_VERSION_KEY = 'indexes:version'
ANCHOR_NOTE = 'index starts after this close'

STAGE_RANK = {
    'production': 11, 'development': 10, 'permitting': 9, 'fs': 8, 'pfs': 7,
    'pea': 6, 'resource': 5, 'advanced_exploration': 4, 'early_exploration': 3,
    'grassroots': 2, 'care_maintenance': 1, 'closed': 0,
}

_SPLIT_RE = re.compile(r'split-adj\s+([\d.]+):([\d.]+) to (\d{4}-\d{2}-\d{2})')

ONE = Decimal('1')
ZERO = Decimal('0')


# ---------------------------------------------------------------------------
# Calendar (core/trading_calendar.py; re-exported for the readers below)
# ---------------------------------------------------------------------------

def history_required(as_of: date) -> int:
    """MIN_HISTORY_CLOSES, or fewer while the feed is younger than that: 90%
    of the trading days the feed has had, so one missed fetch in the first
    weeks does not keep a company out of the base basket."""
    return max(1, min(MIN_HISTORY_CLOSES, int(len(trading_days(FEED_START, as_of)) * 0.9)))


def continuity_required(as_of: date, incumbent: bool) -> int:
    """CONTINUITY_MIN (or the incumbent figure) scaled down while the feed
    is younger than the 30-day window."""
    base = CONTINUITY_MIN_INCUMBENT if incumbent else CONTINUITY_MIN
    available = min(CONTINUITY_WINDOW, len(trading_days(FEED_START, as_of)))
    return max(1, int(base * available / CONTINUITY_WINDOW))


def nth_friday(year: int, month: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (4 - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def review_dates(start: date, end: date) -> List[Tuple[date, date]]:
    """(reference, effective) pairs with the effective date in [start, end]:
    the second and third Fridays of March, June, September and December."""
    out = []
    for year in range(start.year, end.year + 1):
        for month in (3, 6, 9, 12):
            eff = nth_friday(year, month, 3)
            # A holiday third Friday (Good Friday can be one) rolls back to
            # the last trading day before it; otherwise the review is skipped
            # and the quarter runs on the old basket.
            while not is_trading_day(eff):
                eff -= timedelta(days=1)
            if start <= eff <= end:
                out.append((nth_friday(year, month, 2), eff))
    return out


# ---------------------------------------------------------------------------
# Commodity
# ---------------------------------------------------------------------------

def assign_commodity(company, projects) -> Tuple[str, str]:
    """(commodity, how). The order is the rule: the admin override, the
    flagship project, the majority of projects, the tied commodity with
    the most advanced project, else '' (how = 'none' or 'tie')."""
    override = getattr(company, 'index_commodity', '') or ''
    if override:
        return override, 'override'
    projects = list(projects)
    flagship = [p for p in projects if p.is_flagship and p.primary_commodity]
    if flagship:
        return flagship[0].primary_commodity, 'flagship'
    coms = [p.primary_commodity for p in projects if p.primary_commodity]
    if not coms:
        return '', 'none'
    counts = Counter(coms)
    top, n = counts.most_common(1)[0]
    if n * 2 > len(coms):
        return top, 'majority'
    tied = [k for k, v in counts.items() if v == n]

    def best_stage(k):
        return max(STAGE_RANK.get(p.project_stage, 0) for p in projects if p.primary_commodity == k)

    ranked = sorted(tied, key=best_stage, reverse=True)
    if len(ranked) > 1 and best_stage(ranked[0]) == best_stage(ranked[1]):
        return '', 'tie'
    return ranked[0], 'stage'


# ---------------------------------------------------------------------------
# Candidates and the screen
# ---------------------------------------------------------------------------

@dataclass
class Candidate:
    company_id: int
    name: str
    ticker: str
    exchange: str
    price: Optional[Decimal] = None
    price_date: Optional[date] = None
    # The printed close when `price` is a frozen name's held price.
    actual_price: Optional[Decimal] = None
    shares: Optional[int] = None
    shares_source: str = ''
    closes_total: int = 0
    closes_window: int = 0
    liquidity: Optional[Decimal] = None
    commodity: str = ''
    commodity_how: str = ''
    incumbent: bool = False
    eligible: bool = False
    reason: str = ''
    flags: List[str] = field(default_factory=list)

    @property
    def cap(self) -> Optional[Decimal]:
        if self.price is None or not self.shares:
            return None
        return Decimal(self.price) * Decimal(self.shares)


def universe_queryset():
    """Public, active, approved, Canadian-listed, with a ticker. Projects are
    prefetched active-only: a sold project kept as an inactive row must not
    decide the sub-index."""
    return (
        Company.objects
        .filter(is_deleted=False, is_active=True, status='public', exchange__in=EXCHANGES,
                approval_status='approved')
        .exclude(ticker_symbol='')
        .prefetch_related(Prefetch('projects', queryset=Project.objects.filter(is_active=True)))
    )


def closes_as_of(company_ids: Iterable[int], day: date) -> Dict[int, Tuple[Decimal, date, str]]:
    """Latest close on or before `day` per company: {id: (price, date, source)}.
    A name with no row on `day` (no trade that day since the feed stamps
    trade days, 2026-10-31) resolves to its last print, as the copies the
    feed used to write did. Holiday-dated rows are those copies and are
    skipped."""
    rows = (
        StockPrice.objects
        .filter(company_id__in=list(company_ids), date__lte=day, close_price__gt=0)
        .exclude(date__in=TSX_HOLIDAYS)
        .order_by('company_id', '-date')
        .distinct('company_id')
        .values_list('company_id', 'close_price', 'date', 'source')
    )
    return {cid: (price, d, src) for cid, price, d, src in rows}


def shares_as_of(companies, day: date) -> Dict[int, Tuple[int, str]]:
    """A snapshot dated exactly `day` wins: the second-Friday task writes
    one per candidate on the reference date, so the review applied a week
    later uses the reference date's counts. Otherwise the company's current
    count, and for a company whose field was cleared, its latest earlier
    snapshot. (The back-history therefore carries today's counts, which the
    methodology page says.)"""
    ids = [c.id for c in companies]
    exact = dict(ShareCountSnapshot.objects.filter(company_id__in=ids, date=day)
                 .values_list('company_id', 'shares'))
    out = {}
    missing = []
    for c in companies:
        if exact.get(c.id):
            out[c.id] = (exact[c.id], f'snapshot {day.isoformat()}')
        elif c.shares_outstanding:
            out[c.id] = (c.shares_outstanding, 'company')
        else:
            missing.append(c.id)
    if missing:
        snaps = (
            ShareCountSnapshot.objects
            .filter(company_id__in=missing, date__lte=day)
            .order_by('company_id', '-date')
            .distinct('company_id')
            .values_list('company_id', 'shares', 'date')
        )
        for cid, shares, d in snaps:
            out[cid] = (shares, f'snapshot {d.isoformat()}')
    return out


def _previous_snapshots(ids, day: date) -> Dict[int, Tuple[int, date]]:
    rows = (
        ShareCountSnapshot.objects
        .filter(company_id__in=ids, date__lt=day)
        .order_by('company_id', '-date')
        .distinct('company_id')
        .values_list('company_id', 'shares', 'date')
    )
    return {cid: (shares, d) for cid, shares, d in rows}


def liquidity_as_of(ids, day: date) -> Dict[int, Decimal]:
    """Median daily value traded over the window, a day with no volume
    (or no row) counting as zero: a name that trades six days in sixty-three
    has a median of nothing."""
    window = last_trading_days(day, LIQUIDITY_DAYS)
    per: Dict[int, Dict[date, Decimal]] = {}
    rows = (
        StockPrice.objects
        .filter(company_id__in=ids, date__in=window)
        .values_list('company_id', 'date', 'close_price', 'volume')
    )
    for cid, d, close, vol in rows:
        per.setdefault(cid, {})[d] = Decimal(close) * Decimal(vol or 0)
    return {cid: Decimal(median(by_day.get(d, ZERO) for d in window)) for cid, by_day in per.items()}


def build_candidates(as_of: date, incumbent_ids: Iterable[int] = (),
                     held: Optional[Dict[int, Decimal]] = None) -> List[Candidate]:
    """Every company in the universe with what the screen needs. `held`
    maps a frozen incumbent to the price the index uses for it, which is
    then also the price its size is judged on."""
    incumbent_ids = set(incumbent_ids)
    held = held or {}
    companies = list(universe_queryset())
    ids = [c.id for c in companies]
    closes = closes_as_of(ids, as_of)
    shares = shares_as_of(companies, as_of)
    prev_snaps = _previous_snapshots(ids, as_of)
    totals = dict(
        StockPrice.objects.filter(company_id__in=ids, date__lte=as_of, close_price__gt=0)
        .exclude(date__in=TSX_HOLIDAYS)
        .values('company_id').annotate(n=Count('id')).values_list('company_id', 'n')
    )
    # Rows on the window's trading days. Since the feed stamps trade days
    # (2026-10-31) a thin name has one only on the days it traded, which
    # is what the 20-of-30 / 10-of-30 rule was written to count.
    window = last_trading_days(as_of, CONTINUITY_WINDOW)
    in_window = dict(
        StockPrice.objects.filter(company_id__in=ids, date__in=window, close_price__gt=0)
        .values('company_id').annotate(n=Count('id')).values_list('company_id', 'n')
    )
    liq = liquidity_as_of(ids, as_of) if as_of >= LIQUIDITY_FROM else {}
    markers = split_markers(list(prev_snaps)) if prev_snaps else {}
    # A count the admin accepted as of this date (accept_count) is the
    # baseline, not a change to judge against the one before it.
    accepted_ids = set(
        ShareCountSnapshot.objects.filter(company_id__in=ids, date=as_of, source='accepted')
        .values_list('company_id', flat=True)
    )

    out = []
    for c in companies:
        cand = Candidate(company_id=c.id, name=c.name, ticker=c.ticker_symbol, exchange=c.exchange,
                         incumbent=c.id in incumbent_ids)
        if c.id in closes:
            cand.price, cand.price_date, _ = closes[c.id]
        if c.id in held:
            cand.actual_price = cand.price
            cand.price = Decimal(held[c.id])
        if c.id in shares:
            cand.shares, cand.shares_source = shares[c.id]
        cand.closes_total = totals.get(c.id, 0)
        cand.closes_window = in_window.get(c.id, 0)
        cand.liquidity = liq.get(c.id)
        cand.commodity, cand.commodity_how = assign_commodity(c, c.projects.all())
        prev = prev_snaps.get(c.id)
        if prev and cand.shares and prev[0] and c.id not in accepted_ids:
            ratio = Decimal(cand.shares) / Decimal(prev[0])
            if ratio > SHARE_CHANGE_MAX or ratio < ONE / SHARE_CHANGE_MAX:
                # Explained when the feed's latest restatement for the name
                # has the same ratio (new per old = B/A): a consolidation
                # whose history was adjusted is not an error.
                explained = any(abs(ratio * a / b - ONE) < Decimal('0.1')
                                for _, a, b, _ in markers.get(c.id, []))
                if not explained:
                    cand.flags.append(
                        f"share count {ratio:.2f}x the {prev[1].isoformat()} snapshot with no "
                        f"matching split-adjusted price history")
        out.append(cand)
    return out


def screen(c: Candidate, as_of: date) -> Candidate:
    """Sets eligible / reason on the candidate and returns it."""
    inc = c.incumbent

    def fail(reason):
        c.eligible = False
        c.reason = reason
        return c

    if c.price is None:
        return fail('no close')
    if not c.shares:
        return fail('no share count')
    cap = c.cap
    if c.exchange != 'tsx' and cap > VENTURE_CAP_SANITY:
        flag = f"computes to C${cap / Decimal(1e9):.1f}B on {c.exchange}"
        if flag not in c.flags:
            c.flags.append(flag)
        return fail('share count sanity')
    if c.flags:
        return fail('share count sanity')
    lo = CAP_MIN_INCUMBENT if inc else CAP_MIN
    hi = CAP_MAX_INCUMBENT if inc else CAP_MAX
    if cap < lo:
        return fail('cap below floor')
    if cap > hi:
        return fail('cap above ceiling')
    # A frozen name is weighted at its held price, but it is judged on its
    # printed close too: if the print is real the company has outgrown the
    # index, and if it is an unrestated consolidation the count is wrong.
    # Either way it does not belong until someone resolves it.
    if c.actual_price is not None and c.shares:
        printed = Decimal(c.actual_price) * Decimal(c.shares)
        if c.exchange != 'tsx' and printed > VENTURE_CAP_SANITY:
            return fail('share count sanity')
        if printed > hi:
            return fail('cap above ceiling at the printed close')
    if c.price < (PRICE_MIN_INCUMBENT if inc else PRICE_MIN):
        return fail('price below floor')
    if c.closes_total < history_required(as_of):
        return fail('history')
    if c.closes_window < continuity_required(as_of, inc):
        return fail('continuity')
    if as_of >= LIQUIDITY_FROM:
        need = LIQUIDITY_MIN_INCUMBENT if inc else LIQUIDITY_MIN
        if c.liquidity is None or c.liquidity < need:
            return fail('liquidity')
    c.eligible = True
    c.reason = ''
    return c


# ---------------------------------------------------------------------------
# Weights
# ---------------------------------------------------------------------------

def cap_factors(mvs: Dict[int, Decimal], cap: Decimal) -> Dict[int, Decimal]:
    """Cap factors so that no name weighs more than `cap`. Capped names sit
    exactly at the cap; the excess goes to the others in proportion to
    their market value. An infeasible cap (cap x N < 1) leaves everyone
    uncapped."""
    f = {k: ONE for k in mvs}
    n = len(mvs)
    if n == 0 or cap <= 0 or cap * n < ONE:
        return f
    capped: Set[int] = set()
    for _ in range(n + 1):
        free = [k for k in mvs if k not in capped]
        if not free:
            return {k: ONE for k in mvs}
        free_total = sum(mvs[k] for k in free)
        if free_total <= 0:
            return {k: ONE for k in mvs}
        total = free_total / (ONE - cap * len(capped))
        over = [k for k in free if mvs[k] / total > cap]
        if not over:
            for k in capped:
                f[k] = cap * total / mvs[k]
            for k in free:
                f[k] = ONE
            return f
        capped.update(over)
    return {k: ONE for k in mvs}


def equal_factors(mvs: Dict[int, Decimal]) -> Dict[int, Decimal]:
    n = len(mvs)
    if n == 0:
        return {}
    total = sum(mvs.values())
    return {k: (total / n) / v if v else ONE for k, v in mvs.items()}


def weighting_for(index: IndexDefinition, n_members: int) -> str:
    if index.is_master:
        return 'cap'
    return 'equal' if n_members < index.equal_weight_below else 'cap'


# ---------------------------------------------------------------------------
# Baskets and market value
# ---------------------------------------------------------------------------

def basket_on(index: IndexDefinition, day: date):
    return (
        IndexConstituent.objects
        .filter(index=index, effective_from__lte=day)
        .filter(Q(effective_to__isnull=True) | Q(effective_to__gt=day))
        .select_related('company')
    )


def market_value(rows, closes: Dict[int, Tuple[Decimal, date, str]],
                 prices: Optional[Dict[int, Decimal]] = None,
                 shares: Optional[Dict[int, Decimal]] = None) -> Decimal:
    """Sum of price x shares x cap factor. A frozen spell is priced at its
    held price; `prices` overrides either, `shares` the spell's count (a
    correction replay)."""
    total = ZERO
    for r in rows:
        p = (prices or {}).get(r.company_id)
        if p is None and r.held_price is not None:
            p = r.held_price
        if p is None:
            p = closes.get(r.company_id, (None,))[0]
        if p is None:
            continue
        n = (shares or {}).get(r.company_id, r.shares)
        total += Decimal(p) * Decimal(n) * Decimal(r.cap_factor)
    return total


def _q6(v: Decimal) -> Decimal:
    return v.quantize(Decimal('0.000001'))


def _q10(v: Decimal) -> Decimal:
    return v.quantize(Decimal('0.0000000001'))


def cache_version() -> int:
    """Every public index cache key carries this number; bumping it drops
    them all at once (history keys take a free-form ?days, so they cannot
    be enumerated for deletion)."""
    v = cache.get(CACHE_VERSION_KEY)
    if v is None:
        cache.add(CACHE_VERSION_KEY, 1, None)
        v = cache.get(CACHE_VERSION_KEY) or 1
    return int(v)


def bump_index_cache() -> None:
    try:
        cache.incr(CACHE_VERSION_KEY)
    except ValueError:
        cache.set(CACHE_VERSION_KEY, 2, None)


@contextmanager
def run_lock(tag: str):
    """One index run at a time across the daily task, the 6 PM retry, the
    review apply and the management commands. Yields False when another
    run holds it."""
    if not cache.add(RUN_LOCK, tag, RUN_LOCK_TTL):
        yield False
        return
    try:
        yield True
    finally:
        cache.delete(RUN_LOCK)


def _upsert_event(index: IndexDefinition, day: date, kind: str, **fields) -> IndexEvent:
    """One event per (index, day, kind) for the kinds that are rewritten
    (hold, proposal); no unique constraint backs them, so this never
    raises on a duplicate left by a race."""
    ev = IndexEvent.objects.filter(index=index, date=day, kind=kind).order_by('id').first()
    if ev is None:
        return IndexEvent.objects.create(index=index, date=day, kind=kind, **fields)
    for k, v in fields.items():
        setattr(ev, k, v)
    ev.save()
    return ev


# ---------------------------------------------------------------------------
# Reconstitution
# ---------------------------------------------------------------------------

@dataclass
class Proposal:
    index: IndexDefinition
    reference_date: date
    members: List[dict]
    adds: List[dict]
    drops: List[dict]
    flags: List[dict]
    commodity_changes: List[dict]
    weighting: str
    too_small: bool
    candidates: List[Candidate] = field(default_factory=list)

    def summary(self) -> dict:
        return {
            'index': self.index.code,
            'reference_date': self.reference_date.isoformat(),
            'members': len(self.members),
            'weighting': self.weighting,
            'too_small': self.too_small,
            'adds': [{'company_id': a['company_id'], 'name': a['name'], 'ticker': a['ticker'],
                      'weight': float(a['weight'])} for a in self.adds],
            'drops': self.drops,
            'flags': self.flags,
            'commodity_changes': self.commodity_changes,
        }


def incumbents_by_index(day: date, defs=None) -> Dict[str, Set[int]]:
    defs = defs or ensure_definitions()
    return {d.code: set(basket_on(d, day).values_list('company_id', flat=True)) for d in defs}


def propose(reference_date: date, incumbents: Optional[Dict[str, Set[int]]] = None,
            defs=None, cands: Optional[List[Candidate]] = None) -> Dict[str, Proposal]:
    defs = defs or ensure_definitions()
    master = next(d for d in defs if d.is_master)
    incumbents = incumbents if incumbents is not None else incumbents_by_index(reference_date, defs)
    if cands is None:
        # A frozen incumbent is sized at the price the index uses for it.
        frozen = {r.company_id: Decimal(r.held_price)
                  for r in basket_on(master, reference_date) if r.held_price is not None}
        cands = build_candidates(reference_date, incumbents.get(master.code, set()), held=frozen)
    for c in cands:
        screen(c, reference_date)
    by_id = {c.company_id: c for c in cands}
    eligible = [c for c in cands if c.eligible]
    prev_commodity = dict(basket_on(master, reference_date).values_list('company_id', 'commodity'))

    out = {}
    for idx in defs:
        members_c = eligible if idx.is_master else [c for c in eligible if c.commodity == idx.commodity]
        too_small = len(members_c) < idx.min_members
        weighting = weighting_for(idx, len(members_c))
        mvs = {c.company_id: c.cap for c in members_c}
        if too_small:
            factors = {}
        elif weighting == 'equal':
            factors = equal_factors(mvs)
        else:
            factors = cap_factors(mvs, Decimal(idx.cap_weight))
        total = sum(mvs[k] * factors[k] for k in factors) if factors else ZERO
        members = []
        for c in members_c:
            f = factors.get(c.company_id, ONE)
            members.append({
                'company_id': c.company_id, 'name': c.name, 'ticker': c.ticker, 'exchange': c.exchange,
                'commodity': c.commodity, 'commodity_how': c.commodity_how,
                'shares': c.shares, 'shares_source': c.shares_source,
                'price': c.price, 'cap': c.cap, 'factor': f,
                'weight': (c.cap * f / total) if total else ZERO,
            })
        members.sort(key=lambda m: m['weight'], reverse=True)
        inc = incumbents.get(idx.code, set())
        member_ids = {m['company_id'] for m in members}
        adds = [m for m in members if m['company_id'] not in inc]
        drops = []
        for cid in sorted(inc - member_ids):
            c = by_id.get(cid)
            if c is None:
                reason = 'left the universe'
            elif not c.eligible:
                reason = c.reason
            else:
                reason = f"commodity now {c.commodity or 'unassigned'}"
            name = c.name if c else str(cid)
            drops.append({'company_id': cid, 'name': name, 'reason': reason})
        flags = []
        if idx.is_master:
            for c in cands:
                for fl in c.flags:
                    flags.append({'company_id': c.company_id, 'name': c.name, 'flag': fl})
            for c in eligible:
                if not c.commodity:
                    flags.append({'company_id': c.company_id, 'name': c.name,
                                  'flag': f'no sub-index: commodity {c.commodity_how}'})
        changes = []
        if idx.is_master:
            for c in eligible:
                before = prev_commodity.get(c.company_id)
                if before is not None and before != c.commodity:
                    changes.append({'company_id': c.company_id, 'name': c.name,
                                    'from': before, 'to': c.commodity, 'how': c.commodity_how})
        out[idx.code] = Proposal(idx, reference_date, members, adds, drops, flags, changes,
                                 weighting, too_small, cands if idx.is_master else [])
    return out


def _snapshot_shares(members: List[dict], reference_date: date, source: str):
    for m in members:
        ShareCountSnapshot.objects.get_or_create(
            company_id=m['company_id'], date=reference_date,
            defaults={'shares': m['shares'], 'source': source},
        )


def _rescale(index: IndexDefinition, day: date, old_rows, new_rows, kind: str, detail: dict):
    """Rescale the divisor in force after `day`'s close so the level is
    unchanged by the basket change. Needs the day's IndexValue."""
    value = IndexValue.objects.filter(index=index, date=day).first()
    if value is None:
        raise ValueError(f"{index.code}: no value on {day} to rescale from")
    ids = {r.company_id for r in old_rows} | {r.company_id for r in new_rows}
    closes = closes_as_of(ids, day)
    mv_old = market_value(old_rows, closes)
    mv_new = market_value(new_rows, closes)
    d_old = Decimal(value.divisor_after)
    if mv_old > 0 and mv_new > 0:
        # The basket handed in as `old_rows` must be the one the divisor in
        # force reflects: priced at today's closes (frozen names at their
        # held price) it must reproduce the published level.
        before = mv_old / d_old
        level = Decimal(value.level)
        if abs(before - level) > Decimal('0.00001') * max(level, ONE):
            raise ValueError(f"{index.code} {day}: old basket gives {before}, published level is {level}")
        d_new = _q10(d_old * mv_new / mv_old)
    elif mv_new > 0:
        # The index had no basket (too small); restart at the last level.
        d_new = _q10(mv_new / Decimal(value.level))
    else:
        d_new = d_old
    value.divisor_after = d_new
    value.save(update_fields=['divisor_after', 'updated_at'])
    IndexEvent.objects.create(index=index, date=day, kind=kind, divisor_before=d_old,
                              divisor_after=d_new, level=value.level, detail=detail)
    return d_new


def apply_reconstitution(proposals: Dict[str, Proposal], effective_date: date,
                         snapshot_source: str = 'company') -> None:
    """Close the current spells after `effective_date`, open the new ones
    from the next trading day, snapshot share counts and rescale. A frozen
    name that stays carries its held price into its new spell."""
    start = next_trading_day(effective_date)
    with transaction.atomic():
        for code, p in proposals.items():
            idx = p.index
            # Open spells only: a name removed earlier today already has its
            # effective_to set and its exit reason, and the divisor in force
            # already excludes it.
            old_rows = [r for r in basket_on(idx, effective_date) if r.effective_to is None]
            frozen = {r.company_id: (r.held_price, r.held_since) for r in old_rows if r.held_price is not None}
            member_ids = {m['company_id'] for m in p.members} if not p.too_small else set()
            for r in old_rows:
                r.effective_to = start
                if r.company_id not in member_ids:
                    r.exit_reason = 'reconstitution'
                r.save(update_fields=['effective_to', 'exit_reason'])
            new_rows = []
            if not p.too_small:
                markers = split_markers([m['company_id'] for m in p.members])
                for m in p.members:
                    held_price, held_since = frozen.get(m['company_id'], (None, None))
                    new_rows.append(IndexConstituent(
                        index=idx, company_id=m['company_id'], effective_from=start,
                        shares=m['shares'], cap_factor=_q10(Decimal(m['factor'])),
                        weight=_q6(Decimal(m['weight'])), commodity=m['commodity'],
                        commodity_how=m['commodity_how'], entry_reason='reconstitution',
                        split_markers=[t[0] for t in markers.get(m['company_id'], [])],
                        held_price=held_price, held_since=held_since, weighting=p.weighting,
                    ))
                IndexConstituent.objects.bulk_create(new_rows)
            if idx.is_master:
                # Every candidate whose count passed gets a dated row, so the
                # next review compares against a fresh baseline; a flagged
                # count keeps its old baseline until an admin accepts it.
                _snapshot_shares([{'company_id': c.company_id, 'shares': c.shares}
                                  for c in p.candidates if c.shares and not c.flags],
                                 p.reference_date, snapshot_source)
            detail = p.summary()
            detail['effective_date'] = effective_date.isoformat()
            has_value = IndexValue.objects.filter(index=idx, date=effective_date).exists()
            if has_value and (old_rows or new_rows):
                _rescale(idx, effective_date, old_rows, new_rows, 'reconstitution', detail)
            elif new_rows and not has_value:
                _start_index(idx, effective_date, new_rows, detail)
            else:
                IndexEvent.objects.create(index=idx, date=effective_date, kind='reconstitution',
                                          detail=detail)


def _start_index(index: IndexDefinition, day: date, rows, detail: dict) -> None:
    """An index with no value chain yet (too small until this review)
    anchors on `day` at its last level, or the base value."""
    last = IndexValue.objects.filter(index=index, date__lt=day).order_by('-date').first()
    level = Decimal(last.level) if last else Decimal(index.base_value)
    closes = closes_as_of([r.company_id for r in rows], day)
    mv = market_value(rows, closes)
    if mv <= 0:
        IndexEvent.objects.create(index=index, date=day, kind='reconstitution', detail=detail)
        return
    divisor = _q10(mv / level)
    IndexValue.objects.create(
        index=index, date=day, level=level, divisor=divisor, divisor_after=divisor,
        constituents=len(rows), fresh_weight=ONE, carried=0, status='published',
        note=ANCHOR_NOTE,
    )
    IndexEvent.objects.create(index=index, date=day, kind='reconstitution', divisor_before=None,
                              divisor_after=divisor, level=level, detail=detail)


def set_base(base_date: Optional[date] = None, snapshot_source: str = 'reconstructed') -> Dict[str, Proposal]:
    """Open the first spells on the base date and write the base values."""
    defs = ensure_definitions()
    base_date = base_date or defs[0].base_date
    if not is_trading_day(base_date):
        raise ValueError(f"{base_date} is not a trading day")
    if IndexValue.objects.filter(index__in=defs).exists():
        raise ValueError('index values exist; use index_backfill --reset to start over')
    proposals = propose(base_date, {d.code: set() for d in defs}, defs)
    with transaction.atomic():
        for idx in defs:
            if idx.base_date != base_date:
                idx.base_date = base_date
                idx.save(update_fields=['base_date'])
        for p in proposals.values():
            idx = p.index
            if p.too_small:
                IndexEvent.objects.create(index=idx, date=base_date, kind='base',
                                          detail={'too_small': True, 'members': len(p.members)})
                continue
            markers = split_markers([m['company_id'] for m in p.members])
            rows = [IndexConstituent(
                index=idx, company_id=m['company_id'], effective_from=base_date,
                shares=m['shares'], cap_factor=_q10(Decimal(m['factor'])),
                weight=_q6(Decimal(m['weight'])), commodity=m['commodity'],
                commodity_how=m['commodity_how'], entry_reason='base',
                split_markers=[t[0] for t in markers.get(m['company_id'], [])], weighting=p.weighting,
            ) for m in p.members]
            IndexConstituent.objects.bulk_create(rows)
            if idx.is_master:
                _snapshot_shares([{'company_id': c.company_id, 'shares': c.shares}
                                  for c in p.candidates if c.shares and not c.flags],
                                 base_date, snapshot_source)
            closes = closes_as_of([r.company_id for r in rows], base_date)
            mv = market_value(rows, closes)
            divisor = _q10(mv / Decimal(idx.base_value))
            fresh = sum(Decimal(closes[r.company_id][0]) * r.shares * Decimal(r.cap_factor)
                        for r in rows if closes.get(r.company_id, (None, None))[1] == base_date)
            IndexValue.objects.create(
                index=idx, date=base_date, level=Decimal(idx.base_value), divisor=divisor,
                divisor_after=divisor, day_return=None, constituents=len(rows),
                fresh_weight=(fresh / mv).quantize(Decimal('0.0001')) if mv else ZERO,
                carried=sum(1 for r in rows if closes.get(r.company_id, (None, None))[1] != base_date),
                status='published',
            )
            IndexEvent.objects.create(index=idx, date=base_date, kind='base', divisor_before=None,
                                      divisor_after=divisor, level=Decimal(idx.base_value),
                                      detail=p.summary())
    return proposals


# ---------------------------------------------------------------------------
# Daily calculation
# ---------------------------------------------------------------------------




SplitMarker = Tuple[str, Decimal, Decimal, date]


def split_markers(company_ids: Iterable[int]) -> Dict[int, List[SplitMarker]]:
    """Every split-adjust marker the feed wrote on each company's price
    rows, earliest `through` first: {id: [(marker, A, B, through_date)]},
    A old shares per B new. adjust_price_history replaces the marker on
    the rows it touches, so a company carries more than one only when
    a later restatement reached fewer days than an earlier one."""
    out: Dict[int, Dict[str, SplitMarker]] = {}
    rows = (StockPrice.objects.filter(company_id__in=list(company_ids), source__contains='split-adj')
            .values_list('company_id', 'source').distinct())
    for cid, src in rows:
        m = _SPLIT_RE.search(src or '')
        if not m:
            continue
        out.setdefault(cid, {})[m.group(0)] = (
            m.group(0), Decimal(m.group(1)), Decimal(m.group(2)), date.fromisoformat(m.group(3)))
    return {cid: sorted(ms.values(), key=lambda t: (t[3], t[0])) for cid, ms in out.items()}


def _entered_after(r, through: date) -> bool:
    """Every close the spell has been priced on is dated after `through`,
    so a restatement up to `through` changed none of them: the close it
    entered the divisor at (the base date's for a base spell, the
    effective date's for a review's) post-dates it, and every later close
    in use is later still. False for a spell that entered on a carried
    pre-consolidation close (no print in new-share terms yet, or the feed
    refused them), which the restatement has just multiplied by A/B."""
    entry_day = r.effective_from if r.entry_reason == 'base' else prev_trading_day(r.effective_from)
    close = closes_as_of([r.company_id], entry_day).get(r.company_id)
    return close is not None and close[1] > through


def _count_already_restated(r, a: Decimal, b: Decimal, through: date) -> bool:
    """For a restatement whose period ended before the spell opened: is the
    spell's count already in new-share terms? Only a count read after the
    consolidation took effect can be, and only a company count read after
    it can say so. Judged against the company's count: the spell's count
    as it stands, or that count restated A:B, whichever is the nearer.

    False, which leaves the restatement to be applied as it always was,
    when there is no count to compare with; when the spell's count was
    snapshotted on or before `through` (the consolidation fell between the
    review's reference date and the spell's first day, so the spell took
    the old count); and when the company's count was last read on or
    before `through` (the Saturday refresh had not run since the
    consolidation, and an old count on both sides would look restated).
    Neither date was checked until 2026-11-23."""
    company = r.company
    current = getattr(company, 'shares_outstanding', None)
    if not current or current <= 0 or not r.shares or r.shares <= 0:
        return False
    snap = (ShareCountSnapshot.objects.filter(company_id=r.company_id, date__lte=r.effective_from)
            .order_by('-date').values_list('date', 'shares').first())
    if snap is not None and int(snap[1]) == int(r.shares) and snap[0] <= through:
        return False
    as_of = getattr(company, 'shares_outstanding_as_of', None)
    if as_of is None or as_of <= through:
        return False
    as_it_stands = abs(math.log(float(r.shares) / float(current)))
    restated = abs(math.log(float(Decimal(r.shares) * b / a) / float(current)))
    return as_it_stands < restated


def apply_split_adjustments(index: IndexDefinition, rows, day: date) -> List[dict]:
    """When the feed restates a constituent's price history for a split or
    consolidation after its spell opened ('split-adj A:B to DATE', A old
    shares per B new), the share count on the spell is restated by the
    same ratio. A spell records the marker its history already carried
    when it opened, so a restatement made before then (the whole
    reconstructed period) is never applied to a count that already
    reflects it. Whether the index level needs a divisor adjustment is
    decided by _absorb_restatements from the returned details.

    A restatement made today can also be for a consolidation that predates
    the spell (`through` before the spell's first day): the history was
    simply never restated at the time. The spell then opened on prints in
    new-share terms and, when its count is the exchange's of today rather
    than that count times the ratio, on a count in new terms too. Nothing
    is to be restated; the marker goes on the spell's ledger as one it
    already reflects, which is what a spell opened after the restatement
    records itself, and no event is written. Until 2026-11-22 the count was
    divided regardless: restating Avalon's July 180:1 in November would have
    taken its count of 21 September from 4,642,336 to 25,790 at the next
    run. A frozen spell whose count is in new terms by the same test keeps
    it too: its held price is in old terms, so it is released, returned with
    the count unchanged for _absorb_restatements to absorb the switch from
    the held price to the restated close (until 2026-11-23 its count was
    divided as well, and the name sat at 1/ratio of its weight until the
    next review; code review of that day). Left to the rule above are a count
    that is nearer the exchange's once restated (a consolidation in the
    days before the spell opened, on a count not yet caught up), a count
    not known to have been read after the consolidation
    (_count_already_restated), and a spell that entered on a close dated on
    or before `through` (_entered_after). In that last case the
    restatement multiplied a close the spell was priced on, so keeping the
    count would move the level by the ratio with no event to absorb it and
    leave `verify` differences on the spell's earlier days; dividing it
    keeps both, the name in the terms it entered on until the next
    review."""
    changed = []
    markers = split_markers([r.company_id for r in rows])
    for r in rows:
        for marker, a, b, through in markers.get(r.company_id, []):
            if marker in (r.split_markers or []) or a <= 0 or b <= 0:
                continue
            if r.effective_from > through and r.held_price is not None \
                    and _count_already_restated(r, a, b, through):
                # Frozen on an old-terms price, on a new-terms count: only
                # the price is to switch. The count is not touched, so no
                # share_change event; the release writes its own.
                r.split_markers = list(r.split_markers or []) + [marker]
                r.save(update_fields=['split_markers'])
                changed.append({'company_id': r.company_id, 'name': r.company.name, 'marker': marker,
                                'shares_before': r.shares, 'shares_after': r.shares,
                                'through': through.isoformat(), 'spell_from': r.effective_from.isoformat(),
                                'count_kept': True})
                continue
            if (r.effective_from > through and r.held_price is None
                    and _entered_after(r, through)
                    and _count_already_restated(r, a, b, through)):
                r.split_markers = list(r.split_markers or []) + [marker]
                r.save(update_fields=['split_markers'])
                continue
            before = r.shares
            r.shares = int(round(float(Decimal(before) * b / a)))
            r.split_markers = list(r.split_markers or []) + [marker]
            r.save(update_fields=['shares', 'split_markers'])
            detail = {'company_id': r.company_id, 'name': r.company.name, 'marker': marker,
                      'shares_before': before, 'shares_after': r.shares, 'through': through.isoformat(),
                      'spell_from': r.effective_from.isoformat()}
            IndexEvent.objects.create(index=index, date=day, kind='share_change', detail=detail)
            changed.append(detail)
    return changed


def restate_closed_spells(index: IndexDefinition, day: date) -> List[dict]:
    """A restatement made after a spell closed (Strike Point's three
    reconstructed spells, restated 2026-10-15): the spell's days were
    published on the series the feed has now rewritten and on its count,
    so the count is restated by the same ratio. Each day's value is
    unchanged by that, so no divisor moves; the share_change event keeps
    the count of the time for the spell's days past `through`, which were
    priced in new-share terms. A spell that opened after `through` was
    published in new-share terms throughout and keeps its count. Runs
    every day and finds nothing the second time."""
    closed = list(IndexConstituent.objects.filter(index=index, effective_to__isnull=False)
                  .select_related('company').order_by('effective_from', 'id'))
    markers = split_markers({r.company_id for r in closed}) if closed else {}
    changed = []
    for r in closed:
        for marker, a, b, through in markers.get(r.company_id, []):
            if marker in (r.split_markers or []) or a <= 0 or b <= 0 or r.effective_from > through:
                continue
            before = r.shares
            r.shares = int(round(float(Decimal(before) * b / a)))
            r.split_markers = list(r.split_markers or []) + [marker]
            r.save(update_fields=['shares', 'split_markers'])
            detail = {'company_id': r.company_id, 'name': r.company.name, 'marker': marker,
                      'shares_before': before, 'shares_after': r.shares, 'through': through.isoformat(),
                      'spell_from': r.effective_from.isoformat(), 'spell_to': r.effective_to.isoformat(),
                      'spell_closed': True}
            IndexEvent.objects.create(index=index, date=day, kind='share_change', detail=detail)
            changed.append(detail)
    return changed


def fresh_window_from(index: IndexDefinition, rows, day: date,
                      master_published: Optional[bool] = None) -> Optional[date]:
    """The first day of the freshness window for `day`, or None when the
    strict rule (a close dated that day) applies: the master, a cap-weighted
    basket, and any basket on a day the master did not publish."""
    if index.is_master or not rows or rows[0].weighting != 'equal':
        return None
    # run_day hands the master's status down; a lone recompute of one
    # sub-index reads the master's stored row for the day.
    if master_published is None:
        master_published = IndexValue.objects.filter(index__commodity='', date=day, status='published').exists()
    if not master_published:
        return None
    return last_trading_days(day, FRESH_WINDOW_DAYS)[0]


def calculate_day(index: IndexDefinition, day: date, force: bool = False,
                  master_published: Optional[bool] = None) -> Optional[IndexValue]:
    """The level for `day`. Returns None when the day is not a trading day,
    the index has no base yet, or its basket is empty. A published day is
    left alone unless `force`. Everything the day writes (share
    restatements, the divisor absorption, the spell freezes, the value and
    its events) is one transaction, and every step is idempotent, so a
    re-run reproduces the day."""
    if not is_trading_day(day):
        return None
    prev = IndexValue.objects.filter(index=index, date__lt=day).order_by('-date').first()
    if prev is None:
        return None
    existing = IndexValue.objects.filter(index=index, date=day).first()
    if existing and existing.status == 'published' and not force:
        return existing
    with transaction.atomic():
        rows = list(basket_on(index, day))
        if not rows:
            if force and existing and existing.note == ANCHOR_NOTE:
                _refresh_anchor(index, existing, day)
            return existing if (existing and existing.note == ANCHOR_NOTE) else None
        ids = [r.company_id for r in rows]
        closes = closes_as_of(ids, day)
        prev_closes = closes_as_of(ids, prev.date)
        # A name whose history was replaced after this day (correct_price)
        # is priced as it was published: on its old series. Its actual
        # close is kept for the basket in force after the correction's own
        # day, where the divisor absorbed the switch.
        corrections = _corrections_for(index, day)
        actual_closes = {cid: closes[cid] for cid in corrections if cid in closes}
        _overlay_old_closes(closes, corrections, day)
        _overlay_old_closes(prev_closes, corrections, prev.date)
        # A print the admin accepted after this close (accept_price, dated
        # to the day whose divisor_after it adjusted). The day is reproduced
        # as it was published, the name at its held price, and the switch
        # to the actual close is what divisor_after absorbs below, exactly
        # as the accept did. Without this a forced recompute (the 6 PM
        # retry) froze the name again and overwrote the adjustment.
        # Every day of the freeze is replayed, not only the one the accept
        # adjusted: the spell no longer carries the held price, so the days
        # from `since` to the accept's day price the name at it from the
        # event. On the days before the accept's day the basket in force
        # tomorrow is priced the same way, so divisor_after absorbs the
        # switch only where the accept did.
        accepted: Dict[int, dict] = {}
        for e in IndexEvent.objects.filter(index=index, date__gte=day,
                                           kind__in=['accept', 'correction']).order_by('date'):
            d = e.detail or {}
            since = date.fromisoformat(d['since']) if d.get('since') else None
            if (d.get('company_id') is not None and d.get('held_price') is not None
                    and since is not None and since <= day and d['company_id'] not in accepted):
                accepted[d['company_id']] = {'held_price': Decimal(d['held_price']), 'since': since,
                                             'event_date': e.date}
        replay_prices = {cid: a['held_price'] for cid, a in accepted.items() if a['event_date'] > day}
        adjustments = apply_split_adjustments(index, rows, day)
        restate_closed_spells(index, day)
        _absorb_restatements(index, prev, rows, prev_closes, adjustments, day)
        prev.refresh_from_db(fields=['divisor_after'])
        divisor = Decimal(prev.divisor_after)

        mv = ZERO
        fresh_mv = ZERO
        prev_mv = ZERO
        recon = ZERO
        carried = 0
        held = []
        priced = []
        window_from = fresh_window_from(index, rows, day, master_published)
        for r in rows:
            p, pd, _ = closes.get(r.company_id, (None, None, ''))
            if p is None:
                continue
            p = Decimal(p)
            pp_actual = prev_closes.get(r.company_id, (None, None, ''))[0]
            pp_actual = Decimal(pp_actual) if pp_actual else None
            # An accept whose freeze covers this day is replayed whatever the
            # spell says now (a later freeze can be open). The spell's own
            # freeze applies only from the day it began; a recompute of an
            # earlier day sees the name as it was then.
            acc = accepted.get(r.company_id)
            frozen_now = r.held_price is not None and (r.held_since is None or r.held_since <= day)
            if (acc is None and r.held_price is None and pd == day and pp_actual
                    and (p / pp_actual >= FREEZE_RATIO or p / pp_actual <= ONE / FREEZE_RATIO)):
                r.held_price = pp_actual
                r.held_since = day
                r.save(update_fields=['held_price', 'held_since'])
                frozen_now = True
            if acc is not None:
                price = acc['held_price']
                pp = price if acc['since'] < day else pp_actual
                carried += 1
                held.append({'company_id': r.company_id, 'name': r.company.name, 'close': float(p),
                             'previous': float(price), 'since': acc['since'].isoformat(),
                             'reason': 'frozen through this close; the print was accepted after it'})
            elif frozen_now:
                price = Decimal(r.held_price)
                # The price in use yesterday: the held price when the freeze
                # predates today, else yesterday's actual close.
                pp = price if (r.held_since and r.held_since < day) else pp_actual
                carried += 1
                held.append({'company_id': r.company_id, 'name': r.company.name, 'close': float(p),
                             'previous': float(price),
                             'since': r.held_since.isoformat() if r.held_since else None,
                             'reason': f'{float(p / price):.1f}x the price in use; frozen until the '
                                       'history is restated or the print is accepted'})
            else:
                price = p
                pp = pp_actual
                if pd != day:
                    carried += 1
            shares = _shares_on(r, corrections) or Decimal(r.shares)
            v = price * shares * Decimal(r.cap_factor)
            mv += v
            if pd == day or (window_from is not None and pd is not None and pd >= window_from):
                fresh_mv += v
            if pp:
                pv = pp * shares * Decimal(r.cap_factor)
                prev_mv += pv
                recon += pv * (price / pp - ONE)
            priced.append(r)
        if mv <= 0 or divisor <= 0:
            return None
        level = _q6(mv / divisor)
        prev_level = Decimal(prev.level)
        day_return = _q6(level / prev_level - ONE) if prev_level else None
        fresh_weight = (fresh_mv / mv).quantize(Decimal('0.0001'))
        status, note = 'published', ''
        if fresh_weight < COVERAGE_MIN:
            status, note = 'carried', f'coverage {float(fresh_weight) * 100:.1f}% of weight'
        elif day_return is not None and abs(day_return) >= INDEX_MOVE_MAX:
            status, note = 'held', f'index moved {float(day_return) * 100:.1f}%'
        elif prev_mv > 0 and day_return is not None:
            recon_return = recon / prev_mv
            if abs(recon_return - day_return) > RECONCILE_TOLERANCE * 10:
                status, note = 'held', f'reconciliation {float(recon_return):.6f} vs {float(day_return):.6f}'

        # The divisor in force after the close reflects the basket in force
        # tomorrow (spells closed or opened by today's deletions or review),
        # priced at today's closes. On the first run of a day the two
        # baskets are the same and this is `divisor`; the post-close steps
        # then rescale it. On a forced recompute the spells already
        # changed, so it is recomputed here from the day's full closes.
        tomorrow_rows = list(basket_on(index, next_trading_day(day)))
        closes_next = dict(closes)
        missing = {r.company_id for r in tomorrow_rows} - set(closes_next)
        if missing:
            closes_next.update(closes_as_of(missing, day))
        shares_next = {}
        for cid, corr in corrections.items():
            if corr['event_date'] == day:
                # The correction's own day: the basket in force tomorrow is
                # priced at the new close x the count that correction left
                # (a later one may have changed the spell's count again).
                if cid in actual_closes:
                    closes_next[cid] = actual_closes[cid]
                if corr.get('shares_after'):
                    shares_next[cid] = Decimal(corr['shares_after'])
            else:
                for r in tomorrow_rows:
                    if r.company_id == cid:
                        n = _shares_on(r, corrections)
                        if n is not None:
                            shares_next[cid] = n
        mv_next = market_value(tomorrow_rows, closes_next, prices=replay_prices, shares=shares_next)
        divisor_after = _q10(divisor * mv_next / mv) if mv_next > 0 else divisor
        if (existing and existing.divisor_after != existing.divisor
                and Decimal(existing.divisor_after) != divisor_after):
            IndexEvent.objects.create(
                index=index, date=day, kind='restatement', divisor_before=existing.divisor_after,
                divisor_after=divisor_after, level=level,
                detail={'reason': "divisor after the close recomputed from the day's full closes"})
        value, _ = IndexValue.objects.update_or_create(
            index=index, date=day,
            defaults={
                'level': level, 'divisor': divisor, 'divisor_after': divisor_after,
                'day_return': day_return, 'constituents': len(priced), 'fresh_weight': fresh_weight,
                'carried': carried, 'held_names': held, 'status': status, 'note': note,
            },
        )
        if status != 'published' or held:
            _upsert_event(index, day, 'hold', level=level,
                          detail={'status': status, 'note': note, 'held': held})
        else:
            IndexEvent.objects.filter(index=index, date=day, kind='hold').delete()
    return value


def _refresh_anchor(index: IndexDefinition, anchor: IndexValue, day: date) -> None:
    """A sub-index restarting at a review anchors on the effective date with
    whatever closes the 4:30 PM run had. A forced recompute (the 6 PM
    retry) re-derives the anchor's divisor from the day's full closes."""
    rows = list(basket_on(index, next_trading_day(day)))
    if not rows:
        return
    closes = closes_as_of([r.company_id for r in rows], day)
    mv = market_value(rows, closes)
    if mv <= 0:
        return
    divisor = _q10(mv / Decimal(anchor.level))
    if divisor == Decimal(anchor.divisor_after):
        return
    IndexEvent.objects.create(index=index, date=day, kind='restatement', divisor_before=anchor.divisor_after,
                              divisor_after=divisor, level=anchor.level,
                              detail={'reason': "anchor divisor recomputed from the day's full closes"})
    anchor.divisor = divisor
    anchor.divisor_after = divisor
    anchor.save(update_fields=['divisor', 'divisor_after', 'updated_at'])


def accept_price(company_id: int, note: str = '') -> List[dict]:
    """Admin: the frozen print is real (a takeover bid, a re-rating the
    feed's 5x band could not tell from a consolidation). Every open spell
    of the company switches from its held price to its latest actual close,
    the switch absorbed by the divisor in force, and the freeze ends.

    The event is dated to the day whose divisor_after it adjusted, with the
    held price and its start, so a forced recompute of that day
    (calculate_day) reproduces it instead of freezing the name again."""
    out = []
    today = today_et()
    with transaction.atomic():
        spells = list(IndexConstituent.objects.filter(
            company_id=company_id, effective_to__isnull=True, held_price__isnull=False
        ).select_related('index', 'company'))
        for r in spells:
            latest = IndexValue.objects.filter(index=r.index).order_by('-date').first()
            close = closes_as_of([company_id], latest.date if latest else today).get(company_id)
            if latest is None or close is None:
                continue
            f = Decimal(r.cap_factor)
            held = Decimal(r.held_price)
            delta = (Decimal(close[0]) - held) * Decimal(r.shares) * f
            d_old = Decimal(latest.divisor_after)
            mv_prev = Decimal(latest.level) * d_old
            d_new = _q10(d_old * (mv_prev + delta) / mv_prev) if mv_prev > 0 else d_old
            latest.divisor_after = d_new
            latest.save(update_fields=['divisor_after', 'updated_at'])
            detail = {'company_id': company_id, 'name': r.company.name, 'frozen_at': float(held),
                      'held_price': str(held),
                      'since': r.held_since.isoformat() if r.held_since else None,
                      'accepted_close': float(close[0]), 'close_date': close[1].isoformat(),
                      'accepted_on': today.isoformat(), 'note': note}
            IndexEvent.objects.create(index=r.index, date=latest.date, kind='accept', divisor_before=d_old,
                                      divisor_after=d_new, level=latest.level, detail=detail)
            r.held_price = None
            r.held_since = None
            r.save(update_fields=['held_price', 'held_since'])
            out.append({'index': r.index.code, **detail})
    bump_index_cache()
    return out


def correct_price(company_id: int, old_closes: Dict[date, Decimal], note: str = '',
                  shares: Optional[int] = None) -> List[dict]:
    """Operator: a constituent's price history was replaced, because the
    rows were another listing's prints (Power Metallic carried Critical
    Elements' closes under the wrong ticker, 2026-10-15), and with `shares`
    its count too (the spell had snapshotted the other issuer's). Every open
    spell switches from the value in use on the latest published day (old
    close x old count, a frozen name at its held price) to the actual close
    now stored x the new count, the switch absorbed by the divisor in force,
    so the level does not move on a data fix; a freeze ends. `old_closes`
    is the replaced series ({date: close}, empty for a count-only fix); the
    event keeps it with the old count and, for a frozen name, the held
    price, so a forced recompute or `verify` of an earlier day prices the
    name as it was published (calculate_day and verify replay it).

    Raises ValueError when an open spell cannot be switched (no close on
    the latest published day: the new history must reach it). Dated, like
    an accept, to the day whose divisor_after it adjusted."""
    out = []
    today = today_et()
    series = {d: Decimal(str(p)) for d, p in old_closes.items()
              if d not in TSX_HOLIDAYS and Decimal(str(p)) > 0}
    old_closes_detail = {d.isoformat(): str(p) for d, p in sorted(series.items())}
    with transaction.atomic():
        # Every index the company was ever in: a closed spell's days were
        # published on the old series too, and need the event to replay
        # them; only an open spell has a value in use to switch.
        spells = list(IndexConstituent.objects.filter(company_id=company_id)
                      .select_related('index', 'company').order_by('index_id', '-effective_from'))
        seen = set()
        for r in spells:
            if r.index_id in seen:
                continue
            seen.add(r.index_id)
            latest = IndexValue.objects.filter(index=r.index).order_by('-date').first()
            if latest is None:
                continue
            d_old = Decimal(latest.divisor_after)
            detail = {'company_id': company_id, 'name': r.company.name,
                      'corrected_on': today.isoformat(), 'note': note, 'old_closes': old_closes_detail}
            if r.effective_to is not None:
                # No spell in force: nothing to switch, the event is for the replay.
                IndexEvent.objects.create(index=r.index, date=latest.date, kind='correction',
                                          divisor_before=d_old, divisor_after=d_old, level=latest.level,
                                          detail=dict(detail, spell_closed=r.effective_to.isoformat()))
                out.append({'index': r.index.code, 'date': latest.date.isoformat(), 'old_close': None,
                            'new_close': None, 'divisor_before': str(d_old), 'divisor_after': str(d_old)})
                continue
            new = closes_as_of([company_id], latest.date).get(company_id)
            if new is None:
                raise ValueError(f"{r.index.code}: {r.company.name} has no close on or before "
                                 f"{latest.date}; the history must cover the latest published day "
                                 f"(correction_check says so before anything is written)")
            if r.held_price is not None:
                old = Decimal(r.held_price)
            elif series:
                dates = [d for d in series if d <= latest.date]
                if not dates:
                    raise ValueError(f"{r.index.code}: the replaced series has no close on or before "
                                     f"{latest.date} to switch from")
                old = series[max(dates)]
            else:
                old = Decimal(new[0])      # a count-only correction: the price stands
            shares_before = int(r.shares)
            shares_after = int(shares) if shares else shares_before
            f = Decimal(r.cap_factor)
            delta = (Decimal(new[0]) * shares_after - old * shares_before) * f
            mv_prev = Decimal(latest.level) * d_old
            d_new = _q10(d_old * (mv_prev + delta) / mv_prev) if mv_prev > 0 else d_old
            latest.divisor_after = d_new
            latest.save(update_fields=['divisor_after', 'updated_at'])
            detail.update({'old_close': str(old), 'new_close': str(new[0]), 'close_date': new[1].isoformat(),
                           'shares_before': shares_before, 'shares_after': shares_after,
                           'spell_from': r.effective_from.isoformat() if r.effective_from else None})
            if r.held_price is not None:
                # Replayed like an accept: the day was published at the held price.
                detail.update({'held_price': str(r.held_price),
                               'since': r.held_since.isoformat() if r.held_since else None})
            IndexEvent.objects.create(index=r.index, date=latest.date, kind='correction',
                                      divisor_before=d_old, divisor_after=d_new, level=latest.level,
                                      detail=detail)
            fields = []
            if r.held_price is not None:
                r.held_price = None
                r.held_since = None
                fields += ['held_price', 'held_since']
            if shares_after != shares_before:
                r.shares = shares_after
                fields.append('shares')
            if fields:
                r.save(update_fields=fields)
            out.append({'index': r.index.code, 'date': latest.date.isoformat(), 'old_close': str(old),
                        'new_close': str(new[0]), 'shares_before': shares_before, 'shares_after': shares_after,
                        'divisor_before': str(d_old), 'divisor_after': str(d_new)})
    _CORRECTIONS_CACHE.clear()
    bump_index_cache()
    return out


# Parsed correction events per index: {index_id: ((count, newest id), [entries])}.
# The replaced series is parsed once per process, not on every recomputed
# day of a backfill or verify.
_CORRECTIONS_CACHE: Dict[int, Tuple[tuple, List[dict]]] = {}


def _corrections_for(index: IndexDefinition, day: date) -> Dict[int, dict]:
    """The replaced closes (and old count) of names whose history was
    corrected on or after `day`, first event per company: on those days
    the index was published on the old series and the old count, and a
    recompute must see them. The basket in force after the event's own
    day is priced at the new close x new count, which is the switch its
    divisor absorbed."""
    qs = IndexEvent.objects.filter(index=index, kind='correction')
    # Keyed on the count and the newest id: an event deleted and written
    # again in another process would keep the same count.
    agg = qs.aggregate(n=Count('id'), newest=Max('id'))
    n = (agg['n'], agg['newest'])
    cached = _CORRECTIONS_CACHE.get(index.id)
    if cached is None or cached[0] != n:
        entries = []
        for e in qs.order_by('date', 'id'):
            d = e.detail or {}
            if d.get('company_id') is None:
                continue
            entries.append({
                'company_id': d['company_id'], 'event_date': e.date,
                'closes': {date.fromisoformat(k): Decimal(v) for k, v in (d.get('old_closes') or {}).items()},
                'shares_before': d.get('shares_before'), 'shares_after': d.get('shares_after'),
                'spell_from': date.fromisoformat(d['spell_from']) if d.get('spell_from') else None,
                'held_price': d.get('held_price'), 'since': d.get('since'),
            })
        cached = (n, entries)
        _CORRECTIONS_CACHE[index.id] = cached
    out: Dict[int, dict] = {}
    for entry in cached[1]:
        if entry['event_date'] < day:
            continue
        cid = entry['company_id']
        first = out.get(cid)
        if first is None:
            out[cid] = dict(entry)
        elif entry['event_date'] == first['event_date']:
            # Two corrections the same day (a price fix and a count fix,
            # Power Metallic 2026-10-14, in either order): the day was
            # published on the series and count the first recorded, the
            # replaced series is whichever of them carries one, and the
            # basket in force after the day carries the last's count.
            if not first['closes'] and entry['closes']:
                first['closes'] = entry['closes']
            for key in ('held_price', 'since'):
                if first.get(key) is None and entry.get(key) is not None:
                    first[key] = entry[key]
            if entry.get('shares_after'):
                first['shares_after'] = entry['shares_after']
            if not first.get('shares_before') and entry.get('shares_before'):
                # A price fix written before price-only corrections recorded
                # the count (Power Metallic's, 2026-10-14): the count fix of
                # the same day knows the count the days were published on.
                first['shares_before'] = entry['shares_before']
                if first.get('spell_from') is None:
                    first['spell_from'] = entry['spell_from']
    return out


def _overlay_old_closes(closes: dict, corrections: Dict[int, dict], day: date) -> None:
    """Price corrected names at their replaced close on or before `day`."""
    for cid, corr in corrections.items():
        series = corr['closes']
        dates = [d for d in series if d <= day]
        if dates:
            d = max(dates)
            closes[cid] = (series[d], d, 'correction replay')


def _shares_on(r, corrections: Dict[int, dict]) -> Optional[Decimal]:
    """The count the spell carried on the day the corrections were looked
    up for, when a correction dated on or after it recorded one, else
    None. The earliest later correction's shares_before is the count in
    force whether or not that correction changed it (a price-only fix
    records the count as it was, and a later count-only fix records the
    next). The spell is matched by its start, so the replay holds after
    the spell is retired."""
    corr = corrections.get(r.company_id)
    if corr is None or not corr.get('shares_before'):
        return None
    if corr['spell_from'] is not None and r.effective_from != corr['spell_from']:
        return None
    return Decimal(corr['shares_before'])


def _split_count_then(r, events: List[tuple], close_date: Optional[date],
                      held: bool) -> Optional[Tuple[date, Decimal]]:
    """(event date, count of the time) from the share_change events after
    the day that belong to the spell (matched by spell_from when the
    event names one; the events before the naming are the open spell's).
    Walked in order: the first event whose restatement did not reach the
    day's price (a close past its `through`, or a held price) recorded
    the count the day was published on; an event that restated the
    close too changed nothing about that day, so the next one decides.
    None when every event restated the day's close, or none follows."""
    own = ([e for e in events if e[3] == r.effective_from]
           or [e for e in events if e[3] is None])
    for ev_date, before, through, _ in own:
        if held or through is None or close_date is None or close_date > through:
            return (ev_date, before)
    return None


def _count_in_force(spell_shares, correction: Optional[Tuple[date, Decimal]],
                    split: Optional[Tuple[date, Decimal]]) -> Decimal:
    """The count a day was published on, from the events after it that
    recorded the count they found: a correction (its shares_before) and a
    split restatement whose `through` the day is past (its shares_before).
    Whichever came first after the day knew the count then; with neither,
    the spell's count as it stands."""
    candidates = [c for c in (correction, split) if c is not None]
    if not candidates:
        return Decimal(spell_shares)
    return Decimal(min(candidates, key=lambda c: c[0])[1])


def latest_published_day(company_id: int) -> Dict[str, date]:
    """{index code: latest published day} for each open spell of the company."""
    out = {}
    for r in (IndexConstituent.objects.filter(company_id=company_id, effective_to__isnull=True)
              .select_related('index')):
        latest = IndexValue.objects.filter(index=r.index).order_by('-date').first()
        if latest is not None:
            out[r.index.code] = latest.date
    return out


def correction_check(company_id: int, history_from: Optional[date], history_to: Optional[date]) -> List[str]:
    """Why correct_price could not switch an open spell with a history
    running `history_from`..`history_to`: one line per index whose latest
    published day has no close on or before it in that history (the day
    the switch is valued on). Empty when fine. fix_listing asks before
    deleting anything; correct_price raises on the same condition. A
    history whose last bar is a few sessions old is fine: the switch is
    valued on that bar, as the feed would be."""
    problems = []
    for code, latest in latest_published_day(company_id).items():
        if history_from is None or history_from > latest:
            problems.append(f"{code}: the history ({history_from}..{history_to}) has no close on or before "
                            f"the latest published day {latest}")
    return problems


def pending_reference_date(master: IndexDefinition) -> Optional[date]:
    """The reference date of a stored second-Friday proposal that no review
    has applied yet, else None."""
    ev = IndexEvent.objects.filter(index=master, kind='proposal').order_by('-date', '-id').first()
    if ev is None:
        return None
    applied = IndexEvent.objects.filter(index=master, kind='reconstitution').order_by('-date', '-id').first()
    if applied is not None and applied.date >= ev.date:
        return None
    return ev.date


def accept_count(company_id: int, note: str = '') -> Optional[dict]:
    """Admin: the share count that failed its sanity check is right. The
    snapshot is dated where the flag is judged: the pending review's
    reference date when a proposal is waiting to be applied (the apply
    recomputes from that date, and would otherwise still see the old
    baseline), else today. build_candidates takes an 'accepted' snapshot on
    its date as the baseline, so the flag clears on the admin screen at
    once and at the review."""
    company = Company.objects.filter(pk=company_id, is_deleted=False).first()
    if company is None or not company.shares_outstanding:
        return None
    today = today_et()
    master = next(d for d in ensure_definitions() if d.is_master)
    ref = pending_reference_date(master)
    snap_date = today
    if ref is not None and ref < today:
        # Date it where the apply judges the flag, unless the second-Friday
        # task already wrote the reference date's count there: that row is
        # the count on the reference date and the review sizes on it, so a
        # later accept must not replace it. (On the reference day itself the
        # accept corrects that day's row, which is what an edit that day
        # means.)
        if not ShareCountSnapshot.objects.filter(company=company, date=ref).exists():
            snap_date = ref
    snap, _ = ShareCountSnapshot.objects.update_or_create(
        company=company, date=snap_date,
        defaults={'shares': company.shares_outstanding, 'source': 'accepted'})
    bump_index_cache()
    return {'company_id': company_id, 'name': company.name, 'shares': snap.shares, 'date': snap.date.isoformat()}


def _absorb_restatements(index, prev, rows, prev_closes, adjustments: List[dict], day: date) -> None:
    """A restated share count changes a name's value in use unless the
    previous close in use was restated with it. Two cases need the divisor
    in force after yesterday's close to absorb the difference, so the level
    does not move on a non-market event: a frozen name (held price x old
    count becomes restated previous close x new count, and the freeze
    ends) and a name whose previous close post-dates the restatement (the
    print was already in new-share terms; only the count changed)."""
    delta = ZERO
    released = []
    absorbed = []
    by_id = {r.company_id: r for r in rows}
    # In the order applied: a second marker on the same name the same
    # day starts from the count the first left (its shares_before). A
    # frozen name is released once, valued on the day's final count, and
    # its later adjustments are skipped: the restated previous close is
    # already in the terms of every marker applied, so pricing the release
    # on an intermediate count would leave the level off by the rest.
    final_after = {adj['company_id']: Decimal(adj['shares_after']) for adj in adjustments}
    released_ids = set()
    for adj in adjustments:
        r = by_id.get(adj['company_id'])
        if r is None or r.company_id in released_ids:
            continue
        pp, pd, _ = prev_closes.get(r.company_id, (None, None, ''))
        if pp is None:
            continue
        f = Decimal(r.cap_factor)
        s0, s1 = Decimal(adj['shares_before']), Decimal(adj['shares_after'])
        if r.held_price is not None:
            s_final = final_after[r.company_id]
            before = Decimal(r.held_price) * s0 * f
            after = Decimal(pp) * s_final * f
            released.append({'company_id': r.company_id, 'name': r.company.name,
                             'frozen_at': float(r.held_price), 'restated_close': float(pp),
                             'shares_before': adj['shares_before'], 'shares_after': int(s_final)})
            released_ids.add(r.company_id)
            r.held_price = None
            r.held_since = None
            r.save(update_fields=['held_price', 'held_since'])
        else:
            through = date.fromisoformat(adj['through'])
            if pd <= through:
                continue   # the previous close was restated too: value unchanged
            before = Decimal(pp) * s0 * f
            after = Decimal(pp) * s1 * f
            absorbed.append({'company_id': r.company_id, 'name': r.company.name, 'close': float(pp),
                             'shares_before': adj['shares_before'], 'shares_after': adj['shares_after']})
        delta += after - before
    if not released and not absorbed:
        return
    d_old = Decimal(prev.divisor_after)
    mv_prev = Decimal(prev.level) * d_old
    if mv_prev <= 0 or mv_prev + delta <= 0:
        return
    d_new = _q10(d_old * (mv_prev + delta) / mv_prev)
    prev.divisor_after = d_new
    prev.save(update_fields=['divisor_after', 'updated_at'])
    IndexEvent.objects.create(
        index=index, date=day, kind='restatement', divisor_before=d_old, divisor_after=d_new,
        level=prev.level, detail={'reason': 'share count restated; value in use absorbed by the divisor',
                                  'released': released, 'absorbed': absorbed})


def apply_deletions(index: IndexDefinition, day: date) -> List[dict]:
    """After `day`'s close: remove constituents that left the universe
    (deactivated, deleted, off the three exchanges) and, at a month-end
    close, names with no close for STALE_REMOVE_DAYS trading days."""
    # Open spells only, so a second run of the same day (the 6 PM retry, a
    # forced recompute) finds nothing left to remove and rescales nothing.
    rows = [r for r in basket_on(index, day) if r.effective_to is None]
    if not rows:
        return []
    ids = [r.company_id for r in rows]
    companies = Company.objects.in_bulk(ids)
    closes = closes_as_of(ids, day)
    month_end = is_month_end_trading_day(day)
    removals = []
    for r in rows:
        c = companies.get(r.company_id)
        reason = ''
        if c is None or c.is_deleted or not c.is_active:
            reason = 'deactivated'
        elif c.status != 'public' or c.exchange not in EXCHANGES:
            reason = 'delisted'
        elif month_end:
            pd = closes.get(r.company_id, (None, None, ''))[1]
            if pd is None or trading_days_since(pd, day) >= STALE_REMOVE_DAYS:
                reason = 'stale'
        if reason:
            removals.append((r, reason))
    if not removals:
        return []
    start = next_trading_day(day)
    removed_ids = {r.company_id for r, _ in removals}
    with transaction.atomic():
        for r, reason in removals:
            r.effective_to = start
            r.exit_reason = reason
            r.save(update_fields=['effective_to', 'exit_reason'])
        remaining = [r for r in rows if r.company_id not in removed_ids]
        detail = {'removed': [{'company_id': r.company_id, 'name': r.company.name, 'reason': reason}
                              for r, reason in removals]}
        if IndexValue.objects.filter(index=index, date=day).exists():
            _rescale(index, day, rows, remaining, 'deletion', detail)
        else:
            IndexEvent.objects.create(index=index, date=day, kind='deletion', detail=detail)
    return detail['removed']


def run_day(day: date, force: bool = False, defs=None,
            snapshot_source: str = 'company') -> Dict[str, Optional[IndexValue]]:
    """One trading day for every index: the level, then deletions after the
    close, then a reconstitution if `day` is a review effective date. Takes
    the run lock; a day already being run elsewhere returns nothing."""
    defs = defs or ensure_definitions()
    out = {}
    if not is_trading_day(day):
        return out
    with run_lock(day.isoformat()) as acquired:
        if not acquired:
            logger.warning('Index run for %s skipped: another run holds %s', day, RUN_LOCK)
            return out
        master_published = None
        for idx in defs:
            out[idx.code] = calculate_day(idx, day, force=force, master_published=master_published)
            if idx.is_master:
                master_published = out[idx.code] is not None and out[idx.code].status == 'published'
            apply_deletions(idx, day)
        review = [ref for ref, eff in review_dates(day, day) if eff == day]
        if review and not IndexEvent.objects.filter(index__in=defs, date=day, kind='reconstitution').exists():
            try:
                proposals = propose(review[0], incumbents_by_index(day, defs), defs)
                apply_reconstitution(proposals, day, snapshot_source=snapshot_source)
            except Exception as exc:  # noqa: BLE001 - the levels are published; the review is not
                _review_failed(defs, day, review[0], exc)
    # The post-close steps above may have rescaled divisor_after.
    for v in out.values():
        if v is not None:
            v.refresh_from_db()
    bump_index_cache()
    return out


def _review_failed(defs, day: date, reference_date: date, exc: Exception) -> None:
    """A review that raised after the day's levels committed. Nothing re-runs
    it on its own: review_dates() only matches the effective date, so the
    next daily run walks past it and the quarter would pass on the old
    basket with no trace (audit 2026-10-24). apply_reconstitution is atomic,
    so the baskets are as they were. Record a `review_failed` event on
    every index and mail the operator; the re-run is
    `manage.py index_reconstitute --reference-date R --effective-date E --apply`."""
    logger.exception('[INDEX REVIEW FAILED] reference %s effective %s: %s', reference_date, day, exc)
    detail = {
        'reference_date': reference_date.isoformat(),
        'error': f'{type(exc).__name__}: {exc}'[:500],
    }
    for idx in defs:
        try:
            _upsert_event(idx, day, 'review_failed', detail=detail)
        except Exception:  # noqa: BLE001
            logger.exception('[INDEX REVIEW FAILED] could not record the event on %s', idx.code)
    subject = f'Index review effective {day} not applied'
    body = (
        f"The reconstitution with reference date {reference_date} and effective date {day} "
        f"raised after the day's levels were published:\n\n{detail['error']}\n\n"
        f"The baskets are unchanged (the apply is atomic). Nothing re-runs it; when the "
        f"cause is fixed, run on the server:\n"
        f"  manage.py index_reconstitute --reference-date {reference_date} "
        f"--effective-date {day} --apply\n"
    )
    emailed = False
    try:
        from mcp_servers.stock_price_scraper import _email_admin
        emailed = _email_admin(subject, body)
    except Exception:  # noqa: BLE001
        logger.exception('[INDEX REVIEW FAILED] alert mail failed')
    if not emailed:
        try:
            from django.core.mail import mail_admins
            mail_admins(subject, body, fail_silently=True)
        except Exception:  # noqa: BLE001
            logger.exception('[INDEX REVIEW FAILED] mail_admins failed')


def backfill(start: Optional[date] = None, end: Optional[date] = None, log=None) -> None:
    """Reconstruct the history from `start` (the base date) to `end`."""
    log = log or (lambda s: None)
    defs = ensure_definitions()
    start = start or defs[0].base_date
    end = end or today_et()
    log(f"base on {start}")
    proposals = set_base(start)
    for code, p in proposals.items():
        log(f"  {code}: {len(p.members)} members, {p.weighting}, too_small={p.too_small}")
    day = next_trading_day(start)
    while day <= end:
        values = run_day(day, defs=defs, snapshot_source='reconstructed')
        master = values.get(defs[0].code)
        if master is not None:
            log(f"{day} {defs[0].code} {master.level} {master.status} fresh={master.fresh_weight} carried={master.carried}")
        day = next_trading_day(day)


def verify(index: IndexDefinition) -> List[dict]:
    """Recompute every stored level from its basket and closes with the
    stored divisor, and check the divisor chain. Returns the differences."""
    problems = []
    prev = None
    for v in IndexValue.objects.filter(index=index).order_by('date'):
        if v.note == ANCHOR_NOTE:
            # The anchor row: its basket starts the next trading day.
            prev = v
            continue
        if prev is not None and v.divisor != prev.divisor_after:
            problems.append({'date': v.date.isoformat(), 'problem': 'divisor chain',
                             'stored': str(v.divisor), 'expected': str(prev.divisor_after)})
        rows = list(basket_on(index, v.date))
        closes = closes_as_of([r.company_id for r in rows], v.date)
        corrections = _corrections_for(index, v.date)
        _overlay_old_closes(closes, corrections, v.date)
        held = {h['company_id']: Decimal(str(h['previous'])) for h in (v.held_names or [])}
        # A restatement applied after this day rewrote the closes up to its
        # `through` date and the spell's count together, and the
        # share_change event keeps the count of the time. The count a day
        # was published on goes with the close it was priced on: a close
        # dated on or before `through` was restated, so the restated count
        # pairs with it, on a day past `through` that still carried that
        # close too (Strike Point 2026-10-06..14, no print until the 15th);
        # a later print was already in new-share terms, and a held price
        # is in old terms, so both pair with the count of the time.
        split_events: Dict[int, List[tuple]] = {}
        for e in IndexEvent.objects.filter(index=index, kind='share_change', date__gt=v.date).order_by('date', 'id'):
            d = e.detail or {}
            if d.get('company_id') is None or not d.get('shares_before'):
                continue
            through = date.fromisoformat(d['through']) if d.get('through') else None
            spell_from = date.fromisoformat(d['spell_from']) if d.get('spell_from') else None
            split_events.setdefault(d['company_id'], []).append(
                (e.date, Decimal(d['shares_before']), through, spell_from))
        mv = ZERO
        for r in rows:
            held_p = held.get(r.company_id)
            close = closes.get(r.company_id)
            p = held_p if held_p is not None else (close[0] if close else None)
            if p is None:
                continue
            split = _split_count_then(r, split_events.get(r.company_id, []),
                                      close[1] if close else None, held_p is not None)
            # The count this day was published on: whichever later event
            # (a correction, a split restatement) first recorded the count
            # it found. A correction after a split must not undo the
            # split's record for the days between them.
            corr_count = _shares_on(r, corrections)
            corr = corrections.get(r.company_id)
            correction = (corr['event_date'], corr_count) if corr_count is not None and corr else None
            shares = _count_in_force(r.shares, correction, split)
            mv += Decimal(p) * shares * Decimal(r.cap_factor)
        level = _q6(mv / Decimal(v.divisor)) if v.divisor else None
        if level is not None and abs(level - Decimal(v.level)) > Decimal('0.01'):
            problems.append({'date': v.date.isoformat(), 'problem': 'level',
                             'stored': str(v.level), 'recomputed': str(level)})
        prev = v
    return problems


# ---------------------------------------------------------------------------
# Readers used by the API
# ---------------------------------------------------------------------------

CAP_BANDS = [
    ('under C$5M', ZERO, Decimal(5_000_000)),
    ('C$5M to 25M', Decimal(5_000_000), Decimal(25_000_000)),
    ('C$25M to 50M', Decimal(25_000_000), Decimal(50_000_000)),
    ('C$50M to 100M', Decimal(50_000_000), Decimal(100_000_000)),
    ('C$100M to 250M', Decimal(100_000_000), Decimal(250_000_000)),
    ('C$250M to 500M', Decimal(250_000_000), Decimal(500_000_000)),
    ('over C$500M', Decimal(500_000_000), None),
]


def composition(index: IndexDefinition, day: date) -> dict:
    """How an index is made up on `day`: weight and member count by
    commodity, by exchange and by market-cap band, plus concentration."""
    rows = list(basket_on(index, day))
    ids = [r.company_id for r in rows]
    closes = closes_as_of(ids, day)
    items = []
    for r in rows:
        p = closes.get(r.company_id, (None,))[0]
        if p is None:
            continue
        items.append((r, Decimal(p), Decimal(p) * r.shares * Decimal(r.cap_factor), Decimal(p) * r.shares))
    total = sum(mv for _, _, mv, _ in items)
    if not items or total <= 0:
        return {'as_of': day.isoformat(), 'members': 0, 'by_commodity': [], 'by_exchange': [],
                'by_cap_band': [], 'concentration': None}

    def group(key):
        acc: Dict[str, List[Decimal]] = {}
        for r, p, mv, cap in items:
            acc.setdefault(key(r, cap), []).append(mv)
        return [{'key': k, 'members': len(v), 'weight': float(sum(v) / total)} for k, v in acc.items()]

    def band_of(cap):
        for label, lo, hi in CAP_BANDS:
            if cap >= lo and (hi is None or cap < hi):
                return label
        return CAP_BANDS[-1][0]

    by_commodity = sorted(group(lambda r, cap: r.commodity or 'unassigned'), key=lambda x: -x['weight'])
    by_exchange = sorted(group(lambda r, cap: r.company.exchange), key=lambda x: -x['weight'])
    bands = {b['key']: b for b in group(lambda r, cap: band_of(cap))}
    by_band = [bands.get(label, {'key': label, 'members': 0, 'weight': 0.0}) for label, _, _ in CAP_BANDS]
    weights = sorted((mv / total for _, _, mv, _ in items), reverse=True)
    largest = max(items, key=lambda x: x[2])
    caps = sorted(cap for _, _, _, cap in items)
    concentration = {
        'top1': float(weights[0]), 'top5': float(sum(weights[:5])), 'top10': float(sum(weights[:10])),
        'effective_n': float(ONE / sum(w * w for w in weights)),
        'capped': sum(1 for r, _, _, _ in items if Decimal(r.cap_factor) < ONE),
        'largest': {'company_id': largest[0].company_id, 'name': largest[0].company.name,
                    'weight': float(largest[2] / total)},
        'median_cap': float(caps[len(caps) // 2]), 'total_cap': float(sum(caps)),
    }
    return {'as_of': day.isoformat(), 'members': len(items), 'by_commodity': by_commodity,
            'by_exchange': by_exchange, 'by_cap_band': by_band, 'concentration': concentration}


def _price_on(r, closes: Dict[int, Tuple[Decimal, date, str]], day: date) -> Optional[Decimal]:
    """The price a spell was valued at on `day`: its held price once frozen
    (held_since on or before the day), else the close as of the day."""
    if r.held_price is not None and r.held_since is not None and r.held_since <= day:
        return Decimal(r.held_price)
    p = closes.get(r.company_id, (None,))[0]
    return Decimal(p) if p is not None else None


def contributions(index: IndexDefinition, since: date, until: date, top: int = 5) -> Optional[dict]:
    """
    What moved an index between its level on or before `since` and its level
    on or before `until` (2026-12-02, "what moved the JMI"): the index points
    each member added or took away, summed day by day. A day's contribution
    is shares x cap factor x (price that day - price the day before) / that
    day's divisor, over the members of both days, each priced as the run
    priced it (held price once frozen). On a day with no divisor event the
    contributions sum to the level's change; a reconstitution, deletion or
    correction is no member's move, so `explained_points` and
    `change_points` can differ by what those switched. Spells carry today's
    share counts, so a member restated since is approximate on the days
    before; the page says "about". None when there are not two levels.
    """
    start = IndexValue.objects.filter(index=index, date__lte=since).order_by('-date').first()
    end = IndexValue.objects.filter(index=index, date__lte=until).order_by('-date').first()
    if start is None or end is None or end.date <= start.date:
        return None
    values = [start] + list(IndexValue.objects.filter(index=index, date__gt=start.date, date__lte=end.date)
                            .order_by('date'))
    points: Dict[int, Decimal] = {}
    spells: Dict[int, IndexConstituent] = {}
    for prev, cur in zip(values, values[1:]):
        if not cur.divisor:
            continue
        rows = [r for r in basket_on(index, cur.date) if r.effective_from <= prev.date]
        ids = [r.company_id for r in rows]
        c_cur, c_prev = closes_as_of(ids, cur.date), closes_as_of(ids, prev.date)
        for r in rows:
            a, b = _price_on(r, c_prev, prev.date), _price_on(r, c_cur, cur.date)
            if a is None or b is None:
                continue
            pts = Decimal(r.shares) * Decimal(r.cap_factor) * (b - a) / Decimal(cur.divisor)
            points[r.company_id] = points.get(r.company_id, ZERO) + pts
            spells[r.company_id] = r
    if not points:
        return None
    ids = list(points)
    c_from, c_to = closes_as_of(ids, start.date), closes_as_of(ids, end.date)

    def item(cid: int) -> dict:
        r = spells[cid]
        a, b = c_from.get(cid, (None,))[0], c_to.get(cid, (None,))[0]
        ret = (float(Decimal(b) / Decimal(a) - 1) * 100.0) if a and b and Decimal(a) > 0 else None
        c = r.company
        return {'company_id': cid, 'name': c.name, 'ticker': c.ticker_symbol, 'path': c.profile_path,
                'points': round(float(points[cid]), 2),
                'ret_pct': round(ret, 2) if ret is not None else None}

    ranked = sorted(ids, key=lambda cid: points[cid])
    return {
        'from': start.date.isoformat(), 'to': end.date.isoformat(),
        'level_from': round(float(start.level), 2), 'level_to': round(float(end.level), 2),
        'change_points': round(float(end.level - start.level), 2),
        'explained_points': round(float(sum(points.values())), 2),
        'up': [item(cid) for cid in reversed(ranked) if points[cid] > 0][:top],
        'down': [item(cid) for cid in ranked if points[cid] < 0][:top],
    }


def next_reviews(today: Optional[date] = None, count: int = 4) -> List[dict]:
    """The next review dates, as the calendar the code runs them on."""
    today = today or today_et()
    out = []
    for ref, eff in review_dates(today, today + timedelta(days=460)):
        out.append({'reference': ref.isoformat(), 'effective': eff.isoformat()})
        if len(out) == count:
            break
    return out


def basket_weighting(rows) -> str:
    """The weighting the spells were opened with, read from the spells."""
    rows = list(rows)
    return rows[0].weighting if rows else 'cap'


def constituents_on(index: IndexDefinition, day: date) -> dict:
    """The basket on `day` with prices and weights, largest first. One
    reader for the API, the assistant tools and the reports."""
    rows = list(basket_on(index, day))
    ids = [r.company_id for r in rows]
    closes = closes_as_of(ids, day)
    changes = dict(StockPrice.objects.filter(company_id__in=ids, date=day)
                   .values_list('company_id', 'change_percent'))
    items = []
    total = ZERO
    for r in rows:
        p, pd, _ = closes.get(r.company_id, (None, None, ''))
        if p is None:
            continue
        p = Decimal(p)
        mv = p * r.shares * Decimal(r.cap_factor)
        total += mv
        items.append((r, p, pd, mv))
    out = []
    for r, p, pd, mv in items:
        out.append({
            'row': r, 'company': r.company, 'price': p, 'price_date': pd, 'mv': mv,
            'weight': (mv / total) if total else ZERO,
            'change_percent': changes.get(r.company_id), 'market_cap': p * r.shares,
            'capped': Decimal(r.cap_factor) < ONE,
        })
    out.sort(key=lambda x: x['weight'], reverse=True)
    return {'as_of': day, 'weighting': basket_weighting(rows), 'rows': out}


def index_summary(index: IndexDefinition) -> dict:
    """Latest level and the figures every surface shows beside it. `active`
    is False when the index has no open spells (too small since its last
    review): the latest value then is the last one calculated, not today's."""
    latest = IndexValue.objects.filter(index=index).order_by('-date').first()
    if latest is None:
        return {'latest': None, 'active': False}
    prev = IndexValue.objects.filter(index=index, date__lt=latest.date).order_by('-date').first()
    month = level_on_or_before(index, latest.date - timedelta(days=30))
    rows = list(basket_on(index, latest.date))
    weighting = basket_weighting(rows)
    active = IndexConstituent.objects.filter(index=index, effective_to__isnull=True).exists()
    return {
        'latest': latest, 'active': active, 'members': len(rows) if active else 0,
        'weighting': weighting,
        'small_sample': (not index.is_master) and weighting == 'equal',
        'reconstructed': index.live_from is None or latest.date < index.live_from,
        'day_change': _ratio(latest.level, prev.level if prev else None),
        'month_change': _ratio(latest.level, month.level if month else None),
        'since_base': _ratio(latest.level, index.base_value),
    }


def _ratio(a, b) -> Optional[float]:
    if a is None or b is None or not b:
        return None
    return float(Decimal(a) / Decimal(b) - ONE)


def company_index(company_id: int, defs=None) -> Optional[IndexDefinition]:
    """The sub-index a company belongs to today, else the master if it is a
    member, else None."""
    defs = defs or ensure_definitions()
    today = today_et()
    rows = {r.index_id: r for r in IndexConstituent.objects.filter(
        company_id=company_id, effective_from__lte=today
    ).filter(Q(effective_to__isnull=True) | Q(effective_to__gt=today))}
    if not rows:
        return None
    defs = [d for d in defs if d.is_published]
    for d in defs:
        if not d.is_master and d.id in rows:
            return d
    for d in defs:
        if d.is_master and d.id in rows:
            return d
    return None


def level_on_or_before(index: IndexDefinition, day: date) -> Optional[IndexValue]:
    return IndexValue.objects.filter(index=index, date__lte=day).order_by('-date').first()


def benchmark(company, windows=((30, '1m'), (91, '3m'), (182, '6m')), defs=None) -> Optional[dict]:
    """The company's price return against its index over each window and
    since the base date. None when the company is in no index."""
    defs = defs or ensure_definitions()
    idx = company_index(company.id, defs)
    if idx is None:
        return None
    latest = IndexValue.objects.filter(index=idx).order_by('-date').first()
    if latest is None:
        return None
    end = latest.date
    closes_end = closes_as_of([company.id], end).get(company.id)
    if not closes_end:
        return None
    out = {'index_code': idx.code, 'index_name': idx.name, 'as_of': end.isoformat(),
           'small_sample': False, 'windows': []}
    spans = [(end - timedelta(days=d), label) for d, label in windows] + [(idx.base_date, 'since base')]
    for start, label in spans:
        if start >= end:
            continue
        iv = level_on_or_before(idx, start)
        cv = closes_as_of([company.id], start).get(company.id)
        if iv is None or not cv or iv.date < idx.base_date:
            continue
        out['windows'].append({
            'label': label, 'from': iv.date.isoformat(),
            'company': float(Decimal(closes_end[0]) / Decimal(cv[0]) - ONE),
            'index': float(Decimal(latest.level) / Decimal(iv.level) - ONE),
        })
    rows = list(basket_on(idx, end))
    out['small_sample'] = (not idx.is_master) and basket_weighting(rows) == 'equal'
    out['members'] = len(rows)
    return out
