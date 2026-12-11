"""
Insider-activity signals for the surfaces outside the insider pages: the
company directory, the daily briefing, the weekly report, the investor
tools, the financing pages, the CSV export and the assistant.

Everything here is a grouped query over InsiderFiling for a SET of companies
(never one query per company) and returns plain dicts of Decimals / dates
that DRF, the report renderer and JSON all accept.

Definitions match core/tasks_insiders.py: a "signal" trade is an open-market
trade of equity shares; a "placement" is an insider taking up a financing;
dollar figures are Canadian dollars only, with other currencies counted in
`foreign_count`.
"""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Dict, Iterable, List, Optional

from django.db.models import BooleanField, Count, ExpressionWrapper, F, Max, Q, Sum, Window
from django.db.models.functions import RowNumber
from django.utils import timezone

from .models import Financing, InsiderFiling
from .models.insiders import PLAUSIBLE_PRICE, PRIVATE_TRADE, PRIVATE_TRADE_CODE
from .tasks_insiders import CAD

ZERO = Decimal('0')
DEFAULT_WINDOW_DAYS = 90
# How far a placement filing may sit from the round it belongs to. Insiders
# file within five days of the closing, which can trail the announcement by
# months; the announcement itself is the earliest an allocation exists.
PLACEMENT_BEFORE_DAYS = 7
PLACEMENT_AFTER_DAYS = 45
PLACEMENT_MAX_SPAN_DAYS = 150
# A filing priced within this band of the round's price is that round's.
PLACEMENT_PRICE_TOLERANCE = Decimal('0.15')


def to_float(v):
    """Decimal -> float, everything else untouched. The one JSON coercion."""
    return float(v) if isinstance(v, Decimal) else v


_f = to_float


def format_cad(value) -> str:
    """C$1.2M / C$340K / C$850 — the one CAD formatter for report text."""
    v = float(value or 0)
    sign = '−' if v < 0 else ''
    v = abs(v)
    if v >= 1e6:
        return f'{sign}C${v / 1e6:,.1f}M'
    if v >= 1e3:
        return f'{sign}C${v / 1e3:,.0f}K'
    return f'{sign}C${v:,.0f}'


def participation_json(p: Optional[Dict]) -> Optional[Dict]:
    """A participation_by_financing entry as an API row shows it."""
    if not p:
        return None
    return {
        'value': _f(p['value']), 'units': _f(p['units']), 'insiders': p['insiders'],
        'filings': p['filings'], 'share_of_round': _f(p['share_of_round']),
        'foreign_count': p['foreign_count'],
        'first_date': p['first_date'].isoformat(), 'last_date': p['last_date'].isoformat(),
    }


def activity_json(a: Optional[Dict]) -> Optional[Dict]:
    """A net_by_company entry with floats and ISO dates."""
    if not a:
        return None
    out = {k: _f(v) for k, v in a.items()}
    out['last_trade'] = a['last_trade'].isoformat() if a.get('last_trade') else None
    return out


def filing_json(f: Dict) -> Dict:
    """A compact() row with floats and ISO dates."""
    out = {k: _f(v) for k, v in f.items()}
    out['date'] = f['date'].isoformat() if f.get('date') else None
    out['filing_date'] = f['filing_date'].isoformat() if f.get('filing_date') else None
    return out


def _direction(net: Decimal, buys: int, sells: int) -> Optional[str]:
    """By CAD net when there is one; by trade counts when the dollars are
    all foreign (a US-priced line) or cancel out."""
    if not buys and not sells:
        return None
    if net > 0:
        return 'buying'
    if net < 0:
        return 'selling'
    if buys and not sells:
        return 'buying'
    if sells and not buys:
        return 'selling'
    return 'mixed'


def net_by_company(company_ids: Iterable[int], days: int = DEFAULT_WINDOW_DAYS,
                   today: Optional[date] = None) -> Dict[int, Dict]:
    """
    Open-market buying vs selling per company over the trailing window, one
    query. Companies with no signal trades in the window are absent.

    {company_id: {'days', 'buy_count', 'sell_count', 'buy_value', 'sell_value',
                  'net_value', 'insiders', 'foreign_count', 'last_trade',
                  'direction': 'buying' | 'selling' | 'mixed'}}
    """
    ids = list(company_ids)
    if not ids:
        return {}
    today = today or timezone.localdate()
    since = today - timedelta(days=days)
    rows = (InsiderFiling.objects.signal()
            .filter(company_id__in=ids, transaction_date__gte=since)
            .order_by()
            .values('company_id')
            .annotate(
                buy_count=Count('id', filter=Q(amount__gt=0)),
                sell_count=Count('id', filter=Q(amount__lt=0)),
                buy_value=Sum('market_value', filter=Q(amount__gt=0) & CAD),
                sell_value=Sum('market_value', filter=Q(amount__lt=0) & CAD),
                insiders=Count('insider_number', distinct=True),
                foreign_count=Count('id', filter=~CAD),
                last_trade=Max('transaction_date'),
            ))
    out = {}
    for r in rows:
        bv = r['buy_value'] or ZERO
        sv = r['sell_value'] or ZERO
        net = bv - sv
        out[r['company_id']] = {
            'days': days,
            'buy_count': r['buy_count'], 'sell_count': r['sell_count'],
            'buy_value': bv, 'sell_value': sv, 'net_value': net,
            'insiders': r['insiders'], 'foreign_count': r['foreign_count'],
            'last_trade': r['last_trade'],
            'direction': _direction(net, r['buy_count'], r['sell_count']),
        }
    return out


def attach_insider_activity(companies: Iterable, days: int = DEFAULT_WINDOW_DAYS) -> None:
    """Set `_insider_activity` on each Company object (None when quiet)."""
    companies = list(companies)
    by_id = net_by_company([c.id for c in companies], days=days)
    from .models import InsiderCoverageState
    scores = dict(InsiderCoverageState.objects.filter(company_id__in=[c.id for c in companies])
                  .values_list('company_id', 'conviction_score'))
    for c in companies:
        a = by_id.get(c.id)
        if a is not None:
            a['conviction_score'] = scores.get(c.id)
        c._insider_activity = a


def compact(f: InsiderFiling) -> Dict:
    """A filing as the briefing, tools and assistant show it."""
    return {
        'id': f.id,
        'company_id': f.company_id,
        'date': f.transaction_date,
        'filing_date': f.filing_date,
        'insider': f.insider_name,
        'relationship': f.relationship,
        'category': f.category,
        # Bought or sold privately from another holder (PRIVATE_TRADE_CODE),
        # not a placement although its category is 'private'.
        'private_trade': f.tmx_type_code == PRIVATE_TRADE_CODE,
        'transaction_type': f.transaction_type,
        'security': f.security_designation,
        'units': f.amount,
        'unit_price': f.unit_price,
        'currency': f.price_currency or 'CAD',
        # None for a filed price that is a typo (PLAUSIBLE_PRICE, marked by
        # filings_in_window): the briefing and the tools add these values up.
        'value': f.market_value if getattr(f, 'price_ok', True) is not False else None,
        'is_buy': f.amount > 0,
    }


def filings_in_window(company_ids: Iterable[int], start: date, end: date,
                      categories: Iterable[str] = ('open_market', 'private'),
                      equity_only: bool = True, per_company: int = 20) -> Dict[int, List[Dict]]:
    """
    Filings dated inside [start, end] per company, newest first, capped per
    company. {company_id: [compact(...)]}; companies with none are absent.
    """
    ids = list(company_ids)
    if not ids:
        return {}
    qs = _window_qs(ids, start, end, categories, equity_only)
    # Newest `per_company` rows per company, cut in the database: a window
    # rank rather than fetching every filing for the whole directory.
    ranked = (qs.annotate(price_ok=ExpressionWrapper(PLAUSIBLE_PRICE, output_field=BooleanField()))
              .annotate(rank=Window(RowNumber(), partition_by=[F('company_id')],
                                      order_by=[F('transaction_date').desc(), F('tmx_transaction_id').desc()]))
              .filter(rank__lte=per_company)
              .order_by('-transaction_date', '-tmx_transaction_id'))
    out: Dict[int, List[Dict]] = defaultdict(list)
    for f in ranked:
        out[f.company_id].append(compact(f))
    return dict(out)


def _window_qs(ids, start, end, categories, equity_only):
    cats = list(categories)
    # One row per trade: the briefing lists and sums these (insider_duplicates).
    qs = InsiderFiling.objects.filter(company_id__in=ids, transaction_date__gte=start,
                                      transaction_date__lte=end, category__in=cats).distinct_trades()
    if 'private' in cats:
        # A "placement" is an insider ACQUIRING under a prospectus, an
        # exemption or privately; a private disposition is a sale.
        qs = qs.filter(~Q(category='private') | Q(amount__gt=0))
    if equity_only:
        qs = qs.common_shares()
    return qs


def counts_in_window(company_ids: Iterable[int], start: date, end: date,
                     categories: Iterable[str] = ('open_market', 'private'),
                     equity_only: bool = True) -> Dict[int, Dict]:
    """Uncapped per-company counts for the same selection as filings_in_window."""
    ids = list(company_ids)
    if not ids:
        return {}
    rows = (_window_qs(ids, start, end, categories, equity_only)
            .order_by().values('company_id')
            .annotate(count=Count('id'),
                      buys=Count('id', filter=Q(category='open_market', amount__gt=0)),
                      sells=Count('id', filter=Q(category='open_market', amount__lt=0)),
                      placements=Count('id', filter=Q(category='private') & ~PRIVATE_TRADE),
                      # Values over the same uncapped selection. A caller
                      # that counts here but sums the capped row list can
                      # call a company a net buyer on a partial total that
                      # contradicts the counts beside it.
                      buy_value=Sum('market_value', filter=Q(
                          category='open_market', amount__gt=0) & CAD & PLAUSIBLE_PRICE),
                      sell_value=Sum('market_value', filter=Q(
                          category='open_market', amount__lt=0) & CAD & PLAUSIBLE_PRICE)))
    return {r['company_id']: {'count': r['count'], 'buys': r['buys'], 'sells': r['sells'],
                              'placements': r['placements'],
                              'buy_value': to_float(r['buy_value'] or 0),
                              'sell_value': to_float(r['sell_value'] or 0)} for r in rows}


def _round_window(fin: Financing):
    start = fin.announced_date - timedelta(days=PLACEMENT_BEFORE_DAYS)
    close = fin.closing_date or (fin.announced_date + timedelta(days=PLACEMENT_MAX_SPAN_DAYS))
    end = min(close + timedelta(days=PLACEMENT_AFTER_DAYS),
              fin.announced_date + timedelta(days=PLACEMENT_MAX_SPAN_DAYS + PLACEMENT_AFTER_DAYS))
    return start, end


def _round_prices(fin: Financing) -> List[Decimal]:
    """Every price the round sold at: its flat price and each class's
    (2026-12-11). A round of two classes sells them at two prices, the
    flow-through class usually at a premium, and an insider's filing carries
    the price of the class it bought: Sitka's C$83.3M (#629) sold AngloGold
    flat shares at C$0.95 and flow-through shares at C$1.35, and the C$1.35
    filing, compared with C$0.95 alone, read as a C$35.5M purchase from
    another holder. Reads `structures` through the prefetch cache when the
    caller has one."""
    prices = []
    if fin.price_per_share:
        prices.append(Decimal(fin.price_per_share))
    for s in fin.structures.all():
        if s.price and s.price > 0 and Decimal(s.price) not in prices:
            prices.append(Decimal(s.price))
    return prices


def _gap_to(prices: List[Decimal], unit_price):
    """A filing's relative distance to the nearest of a round's prices, or
    None when either side has no price."""
    if not unit_price or not prices:
        return None
    return min(abs(Decimal(unit_price) - p) / p for p in prices)


def _price_matches(fin: Financing, unit_price) -> bool:
    gap = _gap_to(_round_prices(fin), unit_price)
    if gap is None:
        return True   # nothing to compare: date decides
    return gap <= PLACEMENT_PRICE_TOLERANCE


def private_trades_matching_rounds(company_id: int, since: date, until: date) -> set:
    """Ids of the company's private trades between holders (PRIVATE_TRADE)
    dated in [since, until] that fall inside one of its rounds' windows at
    the round's price, as the Insider Placement Tracker matches them: such a
    trade is taken as the insider's take-up of that round (a placement filed
    under the private code), the rest as private purchases."""
    trades = list(InsiderFiling.objects.placements(private_trades=True).filter(PRIVATE_TRADE)
                  .filter(company_id=company_id, transaction_date__gte=since, transaction_date__lte=until)
                  .only('id', 'transaction_date', 'unit_price'))
    if not trades:
        return set()
    earliest = since - timedelta(days=PLACEMENT_MAX_SPAN_DAYS + PLACEMENT_AFTER_DAYS)
    fins = list(Financing.objects.filter(company_id=company_id, is_deleted=False,
                                         announced_date__gte=earliest, announced_date__lte=until)
                .prefetch_related('structures'))
    out = set()
    for f in trades:
        for fin in fins:
            start, end = _round_window(fin)
            if start <= f.transaction_date <= end and _price_matches(fin, f.unit_price):
                out.add(f.id)
                break
    return out


def participation_by_financing(financings: Iterable[Financing]) -> Dict[int, Dict]:
    """
    Insider take-up per round: placement filings (an insider acquiring
    equity under a prospectus, a prospectus exemption or privately) for the
    round's company, dated from a week before the announcement to 45 days
    after the closing, and priced within 15% of the round when both prices
    are known. One query for the whole set.

    {financing_id: {'value', 'units', 'insiders', 'filings', 'share_of_round',
                    'foreign_count'}} — rounds with no take-up are absent.
    """
    fins = [f for f in financings if f.announced_date]
    if not fins:
        return {}
    company_ids = {f.company_id for f in fins}
    lo = min(_round_window(f)[0] for f in fins)
    hi = max(_round_window(f)[1] for f in fins)
    filings = list(InsiderFiling.objects.placements(private_trades=True)
                   .filter(company_id__in=company_ids, transaction_date__gte=lo, transaction_date__lte=hi)
                   .order_by('transaction_date'))
    # Each filing is one round's take-up (2026-11-28). Rounds of one company
    # whose windows overlap each claimed the same filings: Generation
    # Mining's C$89.2M was the take-up of four rounds (June 17 and 22,
    # September 14 and 21) and the first four places of the ranking. A filing
    # goes to the round whose price it is nearest, then the round whose close
    # (or announcement) is nearest its date, chosen among every live round of
    # the company, so the answer does not depend on the rounds passed in.
    span = timedelta(days=PLACEMENT_MAX_SPAN_DAYS + PLACEMENT_AFTER_DAYS)
    rivals = [f for f in Financing.objects.filter(company_id__in=company_ids, is_deleted=False,
                                                    announced_date__gte=lo - span, announced_date__lte=hi)
              .prefetch_related('structures')
              if f.announced_date]
    candidates = {f.id: f for f in rivals}
    for f in fins:
        # The prefetched instance is kept: each round's class prices are
        # read once, not once per filing.
        candidates.setdefault(f.id, f)
    prices = {fid: _round_prices(fin) for fid, fin in candidates.items()}
    by_round: Dict[int, List[InsiderFiling]] = defaultdict(list)
    for filing in filings:
        claims = []
        for fin in candidates.values():
            if fin.company_id != filing.company_id:
                continue
            start, end = _round_window(fin)
            gap = _gap_to(prices[fin.id], filing.unit_price)
            if start <= filing.transaction_date <= end and (gap is None or gap <= PLACEMENT_PRICE_TOLERANCE):
                if gap is None:
                    gap = Decimal(10)   # a known price match beats an unknown one
                day = fin.closing_date or fin.announced_date
                claims.append((gap, abs((filing.transaction_date - day).days), -fin.id, fin.id))
        if claims:
            by_round[min(claims)[3]].append(filing)

    out: Dict[int, Dict] = {}
    for fin in fins:
        matched = by_round.get(fin.id, [])
        if not matched:
            continue
        value = sum((f.market_value or ZERO) for f in matched if (f.price_currency or 'CAD') == 'CAD')
        units = sum(f.amount for f in matched)
        foreign = sum(1 for f in matched if (f.price_currency or 'CAD') != 'CAD')
        insiders = len({f.insider_number for f in matched})
        share = None
        if fin.amount_raised_usd and fin.amount_raised_usd > 0 and value:
            share = (Decimal(value) / Decimal(fin.amount_raised_usd)).quantize(Decimal('0.001'))
            if share > 1:
                share = Decimal('1')
        out[fin.id] = {
            'value': value, 'units': units, 'insiders': insiders, 'filings': len(matched),
            'share_of_round': share, 'foreign_count': foreign,
            'first_date': matched[0].transaction_date, 'last_date': matched[-1].transaction_date,
        }
    return out


def cluster_buys(since_days: int = 30, window_days: int = 10, min_insiders: int = 2,
                 today: Optional[date] = None, company_ids: Optional[Iterable[int]] = None) -> List[Dict]:
    """
    Companies where `min_insiders` distinct insiders bought on the open
    market within any `window_days` span that ends inside the last
    `since_days`. Biggest cluster value first. `company_ids` narrows the
    scan in the database.
    """
    today = today or timezone.localdate()
    since = today - timedelta(days=since_days + window_days)
    buys = (InsiderFiling.objects.signal()
            .filter(amount__gt=0, transaction_date__gte=since,
                    company__is_active=True, company__is_deleted=False)
            .select_related('company')
            .order_by('company_id', 'transaction_date'))
    if company_ids is not None:
        buys = buys.filter(company_id__in=list(company_ids))
    by_company: Dict[int, List[InsiderFiling]] = defaultdict(list)
    for f in buys:
        by_company[f.company_id].append(f)
    out = []
    cutoff = today - timedelta(days=since_days)
    for cid, rows in by_company.items():
        best = None
        for i, first in enumerate(rows):
            end = first.transaction_date + timedelta(days=window_days)
            span = [r for r in rows[i:] if r.transaction_date <= end]
            people = {r.insider_number for r in span}
            if len(people) < min_insiders or span[-1].transaction_date < cutoff:
                continue
            value = sum((r.market_value or ZERO) for r in span if (r.price_currency or 'CAD') == 'CAD')
            if best is None or value > best['value']:
                best = {
                    'company_id': cid, 'company_name': rows[0].company.name,
                    'company_slug': rows[0].company.slug, 'ticker_symbol': rows[0].company.ticker_symbol,
                    'exchange': rows[0].company.exchange,
                    'insiders': len(people), 'filings': len(span), 'value': value,
                    'foreign_count': sum(1 for r in span if (r.price_currency or 'CAD') != 'CAD'),
                    'first_date': span[0].transaction_date, 'last_date': span[-1].transaction_date,
                    'names': sorted({r.insider_name for r in span})[:6],
                }
        if best:
            out.append(best)
    out.sort(key=lambda r: (r['value'], r['insiders']), reverse=True)
    return out


def cluster_json(c: Optional[Dict]) -> Optional[Dict]:
    if not c:
        return None
    out = {k: to_float(v) for k, v in c.items()}
    out['first_date'] = c['first_date'].isoformat()
    out['last_date'] = c['last_date'].isoformat()
    return out


def cluster_for_companies(company_ids: Iterable[int], since_days: int = 30, window_days: int = 10,
                          min_insiders: int = 2, today: Optional[date] = None) -> Dict[int, Dict]:
    """cluster_buys() restricted to a set of companies, keyed by company id."""
    ids = set(company_ids)
    if not ids:
        return {}
    return {c['company_id']: c
            for c in cluster_buys(since_days, window_days, min_insiders, today, company_ids=ids)}


def top_movers(start: date, end: date, limit: int = 8) -> Dict[str, List[Dict]]:
    """Net buyers and sellers between two dates, for the weekly report."""
    rows = (InsiderFiling.objects.signal()
            .filter(transaction_date__gte=start, transaction_date__lte=end,
                    company__is_active=True, company__is_deleted=False)
            .order_by()
            .values('company_id', 'company__name', 'company__slug', 'company__ticker_symbol', 'company__exchange')
            .annotate(
                buy_count=Count('id', filter=Q(amount__gt=0)),
                sell_count=Count('id', filter=Q(amount__lt=0)),
                buy_value=Sum('market_value', filter=Q(amount__gt=0) & CAD),
                sell_value=Sum('market_value', filter=Q(amount__lt=0) & CAD),
                insiders=Count('insider_number', distinct=True),
            ))
    items = []
    for r in rows:
        bv, sv = r['buy_value'] or ZERO, r['sell_value'] or ZERO
        items.append({
            'company_id': r['company_id'], 'company_name': r['company__name'],
            'company_slug': r['company__slug'], 'ticker_symbol': r['company__ticker_symbol'],
            'exchange': r['company__exchange'],
            'buy_count': r['buy_count'], 'sell_count': r['sell_count'],
            'buy_value': bv, 'sell_value': sv, 'net_value': bv - sv, 'insiders': r['insiders'],
        })
    buyers = sorted((i for i in items if i['net_value'] > 0), key=lambda i: i['net_value'], reverse=True)
    sellers = sorted((i for i in items if i['net_value'] < 0), key=lambda i: i['net_value'])
    return {'buyers': buyers[:limit], 'sellers': sellers[:limit], 'companies_active': len(items),
            'buyer_count': len(buyers), 'seller_count': len(sellers)}
