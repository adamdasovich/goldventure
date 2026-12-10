"""The Unimpressed mark (2026-12-05, the Socrates Personality Layer doc,
section 1; after the first five, 7 of 7): a grey mark on ONE financing's
terms, never on a company, when two or more published triggers hold for the
same round. It states what fired and links the release. The owner's decision
(2026-12-05): the same triggers for every company, paid or not; a company
featured in the Core Shack or holding a company plan is read like any other.

The triggers, each read from the round's terms on file:

1. `discount`: a private placement priced at the maximum discount the
   exchange allows. TSX Venture Policy 1.1 ("Discounted Market Price", as at March 31, 2026) and
   CSE Policy 6, 6.2(2)(a) (as of July 30, 2026) give the same table: 25%
   under a close up to C$0.50, 20% from C$0.51 to C$2.00, 15% above, never
   under C$0.05; the "Market Price" is the last close before the release (or
   a price reservation, which nothing on file records). Read on the
   hard-dollar class (a flow-through premium is the tax deduction), against
   the last close on file before the release day, for TSX-V and CSE listings
   only (the TSX Company Manual was not read). The table is the private
   placement rule (TSX-V Policy 4.1, CSE 6.2): a bought deal or a public
   offering by prospectus is priced by its underwriters and is not read
   (Mayfair's marketed offering of 2026-11-25 had read as one). Read only
   when the announcement is on file (announced before it closed, or still
   open): a round recorded from its closing release carries the closing day
   as its announcement, and the close before it is the wrong close (Targa's
   round of 2026-02-19 was announced on 2026-01-30). Not read where the C$0.05
   minimum binds (a close of C$0.0667 or less): such a price is the floor,
   not the maximum discount. A price more than a point of discount under the
   maximum is not read either: the close used was not the one the exchange
   used (a reservation, an evening release), and nothing says which.
2. `warrant`: a full warrant (or more) per unit with a strike under 25%
   above the unit price; a flow-through unit is measured on the hard-dollar
   price sold beside it, and is not read without one. A full warrant alone
   is not a trigger (240 of the 407 unit classes on file carry one).
3. `raises`: the company's third or later equity raise announced in 12
   months; rounds announced within 7 days of each other are one raise (a
   LIFE offering and its concurrent placement). A round recorded from its
   closing release is dated by its closing, and the detail says "on file",
   not "announced".
4. `count`: one closed round adding more than 30% to the share count before
   it. No history of share counts is stored, so the count before is today's
   count less the shares of this round and of the rounds on file closed
   after it (restated through core/share_terms.py): an upper bound, since
   options, warrants and acquisitions are not subtracted, so the percentage
   is a lower bound and says "or more". The exchange's count can lag a
   closing by weeks, so a round closed within COUNT_LAG_DAYS of the count's
   date is neither read nor subtracted (subtracting one the count does not
   hold yet would understate the count before: Legacy Gold's round of
   2026-12-03 against a TMX count of 2026-12-05). Not read where the Dilution
   Receipt is held (rounds exceeding today's count, or a consolidation a
   release names and no record holds), nor without the count's date.
   Subscription receipts in escrow (`Financing.receipts_in_escrow`) are not
   shares yet: such a round is neither read nor subtracted (2026-12-10).

Not read, and said so in the method: the doc's fifth trigger, broker or
finder warrants above 8% of the securities sold (no field holds them; the 38
release texts that state a percentage give 6% to 8%, none above), and the
signal-to-noise ratio (the doc rules it out).

A round is read only when it has a release behind it and its counts agree
with its amount and price (the Warrant Radar's sanity check). Reading the
first twelve marks against their releases found two rows recorded wrong
(Axo's bought deal twice, Niobay's three classes as one with the wrong
strike), both fixed on 2026-12-05: a mark repeats what the row says, so the
Monday mail lists each new mark for a person to read.

Every word printed is made here (`label`, each trigger's `text` and
`detail`, `release.text`, `tooltip`, `method`); the frontend only draws.
Stored on the round (`Financing.terms_mark`, `terms_mark_version`,
`terms_mark_checked_at`, migration 0170) by `refresh` (hourly,
core/tasks_terms_mark.py); a stored mark of another VERSION is not served.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

VERSION = 1
LABEL = "Socrates has read these terms before."
MIN_TRIGGERS = 2

# Policy 1.1 / CSE Policy 6: (highest close in the band, maximum discount).
DISCOUNT_BANDS = ((Decimal('0.50'), Decimal('0.25')), (Decimal('2.00'), Decimal('0.20')), (None, Decimal('0.15')))
MIN_PRICE = Decimal('0.05')
EXCHANGES = {'tsxv': 'TSX Venture', 'cse': 'The CSE'}
EXCHANGE_POLICY = {'tsxv': 'Policy 1.1', 'cse': 'Policy 6'}
# A price set at the floor is rounded up to a cent or a half cent, or a
# nickel above C$2: within 2% above the floor, or the next half cent.
ROUNDED_UP = Decimal('0.02')
HALF_CENT = Decimal('0.005')
# More than this many points of discount past the maximum: not read.
PAST_MAXIMUM_POINTS = Decimal('1')
CLOSE_MAX_AGE_DAYS = 7

STRIKE_PREMIUM = Decimal('0.25')
RAISES_WINDOW_DAYS = 365
SAME_RAISE_DAYS = 7
RAISE_NTH = 3
COUNT_SHARE = 0.30
COUNT_LAG_DAYS = 30

HARD_DOLLAR = ('wc_shares', 'wc_units')
EQUITY_TYPES = ('private_placement', 'bought_deal', 'rights_offering')
ORDINALS = {3: 'Third', 4: 'Fourth', 5: 'Fifth', 6: 'Sixth', 7: 'Seventh', 8: 'Eighth', 9: 'Ninth', 10: 'Tenth'}
MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September',
          'October', 'November', 'December']
SOURCE_LABELS = {'tmx': 'TMX', 'yahoo': 'Yahoo', 'admin': 'on file', 'filing': 'a filing'}
TYPE_LABELS = {'private_placement': 'Private placement', 'bought_deal': 'Bought deal',
               'rights_offering': 'Rights offering'}

METHOD = [
    "The mark sits on one financing's terms, never on a company. It shows when two or more of "
    "these hold for the same round, each read from the round's terms on file:",
    "A private placement priced at the maximum discount the exchange allows. TSX Venture (Policy "
    "1.1) and the CSE (Policy 6) allow at most 25% under the last close up to C$0.50, 20% from "
    "C$0.51 to C$2.00 and 15% above, never under C$0.05. Read on the hard-dollar price against the "
    "last close on file before the announcement, for TSX Venture and CSE listings, only when the "
    "announcement is on file, and not where the C$0.05 minimum sets the price.",
    "A full warrant per unit with a strike under 25% above the unit price. A full warrant alone "
    "is not a trigger: most unit offerings on file carry one.",
    "The company's third or later equity raise in 12 months, each dated by its announcement (by "
    "its closing where the announcement is not on file). Rounds within 7 days of each other count "
    "as one raise.",
    "One closed round adding more than 30% to the share count before it. The count before is "
    "the exchange's latest count less the shares of this round and the rounds on file closed "
    "after it; shares issued any other way are not subtracted, so the percentage can only be "
    "higher than stated. A round closed within 30 days of that count is not read. Subscription "
    "receipts still in escrow are not shares yet and are left out of this reading.",
    "The same triggers apply to every company, including companies that pay for a placement on "
    "this site.",
    "Not read: broker or finder warrants (the terms on file do not hold them) and the "
    "signal-to-noise ratio.",
]


# ---------------------------------------------------------------- wording

def _long_day(d: date) -> str:
    return f"{MONTHS[d.month - 1]} {d.day}, {d.year}"


def _short_day(d: date, today: date) -> str:
    text = f"{MONTHS[d.month - 1][:3]} {d.day}"
    return text if d.year == today.year else f"{text}, {d.year}"


def _money(price: Decimal) -> str:
    """C$0.28, C$0.125, C$2.65: two decimals, more only when the price has them."""
    value = Decimal(price).normalize()
    exponent = -value.as_tuple().exponent if value.as_tuple().exponent < 0 else 0
    return f"C${value:.{max(2, min(exponent, 4))}f}"


def _pct(x: float) -> str:
    """24.3% / 24% : one decimal, none when it is .0."""
    text = f"{x:.1f}"
    return (text[:-2] if text.endswith('.0') else text) + '%'


def _joined(items: List[str]) -> str:
    if len(items) <= 1:
        return ''.join(items)
    return ', '.join(items[:-1]) + ' and ' + items[-1]


# ---------------------------------------------------------------- triggers

def max_discount(close: Decimal) -> Decimal:
    for top, discount in DISCOUNT_BANDS:
        if top is None or close <= top:
            return discount
    return DISCOUNT_BANDS[-1][1]


def _band_words(close: Decimal) -> str:
    if close <= Decimal('0.50'):
        return "a close of C$0.50 or less"
    if close <= Decimal('2.00'):
        return "a close from C$0.51 to C$2.00"
    return "a close above C$2.00"


def announcement_on_file(fin) -> bool:
    """True when the round's announced date is its announcement's: it was
    announced before it closed, or it is still open."""
    if fin.status != 'closed' or fin.closing_date is None:
        return True
    return fin.announced_date < fin.closing_date


def discount_trigger(fin, exchange: str, hd_price: Optional[Decimal], close_row, consolidated: bool):
    """The discount trigger's dict, or None. `close_row` is (close, day) of
    the last close on file before the announcement."""
    if (fin.financing_type != 'private_placement' or exchange not in EXCHANGES or hd_price is None
            or close_row is None or consolidated or not announcement_on_file(fin)):
        return None
    close, day = close_row
    if close <= 0 or (fin.announced_date - day).days > CLOSE_MAX_AGE_DAYS:
        return None
    md = max_discount(close)
    at_max = close * (1 - md)
    if at_max < MIN_PRICE:
        return None  # the C$0.05 minimum sets the price
    discount = (1 - hd_price / close) * 100
    if discount - md * 100 > PAST_MAXIMUM_POINTS:
        return None  # priced past the maximum: not the close the exchange used
    ceiling = max(at_max * (1 + ROUNDED_UP),
                  (at_max / HALF_CENT).to_integral_value(rounding=ROUND_CEILING) * HALF_CENT)
    if hd_price > ceiling:
        return None
    return {
        'key': 'discount',
        'text': "Priced at the maximum discount.",
        'detail': (f"{_money(hd_price)} against {_money(close)}, the close of {_long_day(day)}, the last on file "
                   f"before the round was announced on {_long_day(fin.announced_date)}: "
                   f"{_pct(float(discount))} under. {EXCHANGES[exchange]} allows at most "
                   f"{_pct(float(md * 100))} under {_band_words(close)} ({EXCHANGE_POLICY[exchange]})."),
        'figures': {'price': str(hd_price), 'close': str(close), 'close_date': day.isoformat(),
                    'discount_pct': round(float(discount), 2), 'max_discount_pct': float(md * 100)},
    }


def warrant_trigger(fin):
    """The warrant trigger's dict, or None: the unit class with the lowest
    strike over its price among those under 25% above."""
    structures = list(fin.structures.all())
    hd_price = min((s.price for s in structures if s.kind in HARD_DOLLAR and s.price), default=None)
    best = None
    for s in structures:
        if not s.is_units or s.warrants_per_unit is None or s.warrants_per_unit < 1:
            continue
        strike = s.warrant_strike_price or fin.warrant_strike_price
        base = s.price if s.kind == 'wc_units' else hd_price
        if not strike or not base or base <= 0:
            continue
        ratio = strike / base
        if ratio < 1 or ratio >= 1 + STRIKE_PREMIUM:
            continue  # under the unit price reads as an error on file; 25% or more is not the trigger
        if best is None or ratio < best[0]:
            best = (ratio, s, strike, base)
    if best is None:
        return None
    ratio, s, strike, base = best
    over = float((ratio - 1) * 100)
    per_unit = s.warrants_per_unit.normalize()
    warrants = 'one warrant' if per_unit == 1 else f'{per_unit:f} warrants'
    head = "Full warrant" if per_unit == 1 else f"{per_unit:f} warrants per unit"
    text = (f"{head} at the unit price." if over == 0 else f"{head} at {_pct(over)} over the unit price.")
    if s.kind == 'wc_units':
        detail = f"Each {_money(s.price)} unit carries {warrants} at {_money(strike)}."
    else:
        detail = (f"Each {_money(s.price)} flow-through unit carries {warrants} at {_money(strike)}, measured "
                  f"on the {_money(base)} hard-dollar price sold beside it.")
    return {
        'key': 'warrant', 'text': text, 'detail': detail,
        'figures': {'unit_price': str(base), 'strike': str(strike), 'warrants_per_unit': str(per_unit),
                    'over_pct': round(over, 2), 'kind': s.kind},
    }


def raises_before(rounds: List, fin) -> List[List]:
    """The company's equity raises announced in the 12 months to `fin`'s
    announcement, `fin` included, oldest first: each a list of the rounds
    announced within SAME_RAISE_DAYS of the raise's first."""
    start = fin.announced_date - timedelta(days=RAISES_WINDOW_DAYS)
    window = sorted((r for r in rounds if start < r.announced_date <= fin.announced_date),
                    key=lambda r: (r.announced_date, r.id))
    raises: List[List] = []
    for r in window:
        if raises and (r.announced_date - raises[-1][0].announced_date).days <= SAME_RAISE_DAYS:
            raises[-1].append(r)
        else:
            raises.append([r])
    return raises


def raises_trigger(fin, raises: List[List], release_of, today: date):
    n = len(raises)
    if n < RAISE_NTH:
        return None
    ordinal = ORDINALS.get(n, f"{n}th")
    days = []
    links = []
    for group in raises:
        first = group[0]
        mine = any(r.id == fin.id for r in group)
        days.append(_long_day(first.announced_date) + (' (this one)' if mine else ''))
        url, _day = release_of(first)
        if url and not mine:
            links.append({'label': f"Release, {_short_day(first.announced_date, today)}", 'url': url})
    return {
        'key': 'raises',
        'text': f"{ordinal} raise in 12 months.",
        'detail': f"Equity raises on file in the 12 months to this one: {_joined(days)}.",
        'links': links,
        'figures': {'raises': n, 'dates': [g[0].announced_date.isoformat() for g in raises]},
    }


def count_trigger(fin, mine: Optional[int], before: Optional[int], company, later: int, others: int):
    """`later` is the shares subtracted from the exchange's count (this
    round's and `others` later rounds')."""
    if fin.status != 'closed' or not mine or not before or before <= 0:
        return None
    share = mine / before
    if share <= COUNT_SHARE:
        return None
    as_of = company.shares_outstanding_as_of
    source = SOURCE_LABELS.get(company.shares_outstanding_source or '', '')
    when = f"{MONTHS[as_of.month - 1]} {as_of.year}" if as_of else ''
    stamp = ', '.join(x for x in (source, when) if x)
    today_count = f"the latest count, {int(company.shares_outstanding):,}" + (f" ({stamp})" if stamp else '')
    rounds = 'this round' if not others else f"this round and {others} later round{'s' if others != 1 else ''} on file"
    return {
        'key': 'count',
        'text': f"Adds {_pct(share * 100)} or more to the share count.",
        'detail': (f"{mine:,} shares issued, against at most {before:,} before the round: {today_count}, "
                   f"less the {later:,} issued by {rounds}."),
        'figures': {'issued': mine, 'before_at_most': before, 'share_pct': round(share * 100, 2)},
    }


# ---------------------------------------------------------------- the reading

def _release_of_factory():
    """release_of(fin) -> (url, date) for the release behind a round: the
    source flag's release, else the round's own address, else a flag that
    names the round."""
    def release_of(fin):
        flag = getattr(fin, 'source_news_flag', None)
        rel = getattr(flag, 'news_release', None) if flag is not None else None
        if rel is not None and (rel.url or '').strip():
            return rel.url.strip(), rel.release_date
        url = (fin.press_release_url or '').strip()
        if url:
            return url, None
        for f in fin.source_flag.all():
            rel = getattr(f, 'news_release', None)
            if rel is not None and (rel.url or '').strip():
                return rel.url.strip(), rel.release_date
        return None, None
    return release_of


def _rounds(company_ids=None, financing_ids=None):
    from core.models import Financing
    qs = (Financing.objects.filter(is_deleted=False, financing_type__in=EQUITY_TYPES)
          .exclude(status='cancelled')
          .select_related('company', 'source_news_flag__news_release')
          .defer('source_news_flag__news_release__search_vector', 'source_news_flag__news_release__full_text')
          .prefetch_related('structures', 'source_flag__news_release'))
    if company_ids is not None:
        qs = qs.filter(company_id__in=list(company_ids))
    if financing_ids is not None:
        company_ids = set(Financing.objects.filter(id__in=list(financing_ids)).values_list('company_id', flat=True))
        qs = qs.filter(company_id__in=company_ids)
    return list(qs)


def _closes_before(rounds) -> Dict[int, tuple]:
    """{financing id: (close, day)} for the last close on file before each
    round's announcement (holiday-stamped copies skipped)."""
    from core.models import StockPrice
    from core.trading_calendar import TSX_HOLIDAYS
    out = {}
    by_company = defaultdict(list)
    for r in rounds:
        by_company[r.company_id].append(r)
    for cid, rs in by_company.items():
        first = min(r.announced_date for r in rs) - timedelta(days=CLOSE_MAX_AGE_DAYS + 7)
        last = max(r.announced_date for r in rs)
        rows = list(StockPrice.objects.filter(company_id=cid, date__gte=first, date__lt=last, close_price__gt=0)
                    .exclude(date__in=TSX_HOLIDAYS).order_by('date').values_list('date', 'close_price'))
        for r in rs:
            prior = [(c, d) for d, c in rows if d < r.announced_date]
            if prior:
                out[r.id] = prior[-1]
    return out


def compute(rounds: Optional[List] = None, today: Optional[date] = None) -> Dict[int, Optional[dict]]:
    """{financing id: mark or None} for every live equity round given (all
    of them by default). A mark is a dict; None is no mark."""
    from core.dilution_receipt import _has_release
    from core.share_terms import consolidations, current_counts, financing_day, unrecorded_consolidation_releases
    from core.trading_calendar import today_et
    from core.views.warrant_radar import _units_look_sane

    today = today or today_et()
    rounds = rounds if rounds is not None else _rounds()
    release_of = _release_of_factory()
    by_company = defaultdict(list)
    for r in rounds:
        by_company[r.company_id].append(r)
    known = consolidations(by_company.keys())
    closes = _closes_before(rounds)

    out: Dict[int, Optional[dict]] = {}
    for cid, rs in by_company.items():
        company = rs[0].company
        exchange = (company.exchange or '').lower()
        marks_known = known.get(cid, [])

        # The count trigger's reading for the company's closed rounds.
        before_of: Dict[int, tuple] = {}
        shares_out = company.shares_outstanding
        # Receipts in escrow are not shares yet: neither read nor subtracted.
        closed = [r for r in rs if r.status == 'closed' and not r.receipts_in_escrow and financing_day(r)]
        if shares_out and closed:
            restated, _k = current_counts(cid, closed)
            as_of = company.shares_outstanding_as_of
            cutoff = as_of - timedelta(days=COUNT_LAG_DAYS) if as_of else None
            in_count = [r for r in closed if cutoff is not None and financing_day(r) <= cutoff]
            held = cutoff is None or sum(restated.get(r.id) or 0 for r in in_count) > shares_out
            if not held:
                first_day = min(financing_day(r) for r in closed)
                held = bool(unrecorded_consolidation_releases(cid, first_day, today))
            if not held:
                for r in in_count:
                    day = financing_day(r)
                    subtracted = [x for x in in_count if financing_day(x) >= day]
                    later = sum(restated.get(x.id) or 0 for x in subtracted)
                    before_of[r.id] = (restated.get(r.id), int(shares_out) - later, later, len(subtracted) - 1)

        for fin in rs:
            if not _has_release(fin) or not _units_look_sane(fin):
                out[fin.id] = None
                continue
            fired = []
            hd_price = min((s.price for s in fin.structures.all() if s.kind in HARD_DOLLAR and s.price),
                           default=None)
            consolidated = any(fin.announced_date <= through for _a, _b, through in marks_known)
            mine, before, later, others = before_of.get(fin.id, (None, None, 0, 0))
            for trigger in (
                discount_trigger(fin, exchange, hd_price, closes.get(fin.id), consolidated),
                warrant_trigger(fin),
                raises_trigger(fin, raises_before(rs, fin), release_of, today),
                count_trigger(fin, mine, before, company, later, others),
            ):
                if trigger:
                    fired.append(trigger)
            if len(fired) < MIN_TRIGGERS:
                out[fin.id] = None
                continue
            url, rel_day = release_of(fin)
            rel_day = rel_day or fin.announced_date
            release = {'url': url, 'date': rel_day.isoformat(),
                       'text': f"Release, {_short_day(rel_day, today)}"}
            kind = TYPE_LABELS.get(fin.financing_type, 'Financing')
            if fin.status == 'closed' and fin.closing_date and not announcement_on_file(fin):
                # Recorded from its closing release: the one day on file is the closing.
                when = f"closed {_long_day(fin.closing_date)}"
            elif fin.status == 'closed' and fin.closing_date:
                when = f"announced {_long_day(fin.announced_date)}, closed {_long_day(fin.closing_date)}"
            else:
                when = f"announced {_long_day(fin.announced_date)}"
            out[fin.id] = {
                'version': VERSION,
                'label': LABEL,
                'round': f"{company.name}: {kind}, {when}",
                'triggers': fired,
                'release': release,
                'tooltip': ' '.join([LABEL] + [t['text'] for t in fired] + [f"[{release['text']}]"]),
                'aria': f"{LABEL} {len(fired)} of the published triggers. Show them.",
                'method': METHOD,
                'computed': today.isoformat(),
            }
    return out


def refresh(apply: bool = True, financing_ids=None) -> dict:
    """Compute every live equity round (or the companies of `financing_ids`)
    and store what changed. Rounds no longer read (deleted, cancelled) lose
    a stored mark. Returns counts."""
    from django.utils import timezone
    from core.models import Financing

    rounds = _rounds(financing_ids=financing_ids)
    marks = compute(rounds)
    now = timezone.now()
    counts = {'rounds': len(rounds), 'marked': sum(1 for m in marks.values() if m), 'changed': 0, 'cleared': 0}
    for fin in rounds:
        mark = marks.get(fin.id)
        if mark:
            # The day the round was first marked, kept across versions (the
            # Monday mail lists the marks of the past seven days).
            mark = dict(mark, since=(fin.terms_mark or {}).get('since') or mark['computed'])
        comparable = dict(mark, computed=None) if mark else None
        stored = dict(fin.terms_mark, computed=None) if fin.terms_mark else None
        if fin.terms_mark_version == VERSION and comparable == stored:
            continue
        counts['changed'] += 1
        if apply:
            Financing.objects.filter(id=fin.id).update(terms_mark=mark, terms_mark_version=VERSION,
                                                       terms_mark_checked_at=now)
    stale = Financing.objects.filter(terms_mark__isnull=False).exclude(id__in=[r.id for r in rounds])
    if financing_ids is not None:
        stale = stale.filter(id__in=list(financing_ids))
    counts['cleared'] = stale.count()
    if apply and counts['cleared']:
        stale.update(terms_mark=None, terms_mark_version=VERSION, terms_mark_checked_at=now)
    return counts


def new_marks(days: int = 7, today: Optional[date] = None) -> List[dict]:
    """The marks first shown in the `days` to `today`, for the Monday mail:
    [{'financing_id', 'company', 'company_id', 'announced', 'tooltip', 'since'}], newest first."""
    from core.models import Financing
    from core.trading_calendar import today_et
    today = today or today_et()
    start = (today - timedelta(days=days)).isoformat()
    out = []
    for fin in (Financing.objects.filter(terms_mark__isnull=False, terms_mark_version=VERSION, is_deleted=False)
                .select_related('company').only('id', 'announced_date', 'terms_mark', 'company__name')):
        since = (fin.terms_mark or {}).get('since') or ''
        if since > start:
            out.append({'financing_id': fin.id, 'company': fin.company.name, 'company_id': fin.company_id,
                        'announced': fin.announced_date.isoformat(), 'tooltip': fin.terms_mark.get('tooltip', ''),
                        'since': since})
    return sorted(out, key=lambda m: (m['since'], m['financing_id']), reverse=True)


def served(fin) -> Optional[dict]:
    """The stored mark when it is of this VERSION, else None."""
    if getattr(fin, 'terms_mark_version', None) != VERSION:
        return None
    return fin.terms_mark or None
