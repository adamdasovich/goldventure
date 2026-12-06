"""
Warrant Overhang Radar.

Every junior placement issues warrants, and the terms sit buried in individual
press releases, so nobody tracks the resulting overhang in aggregate. The
Financing table already carries the strike, the expiry and the units issued for
151 live tranches across 115 companies — enough to answer the questions an
investor actually has:

  * How much cash lands in treasury if these warrants get exercised?
  * How many shares hit the market when they do?
  * What does the stock have to reach before any of that happens?
  * When does the overhang expire, and how much of it at once?

Placements are sold as units of one share plus a whole or a *fraction* of a
warrant. Each unit class of a round (FinancingStructure) records its own
warrants per unit, strike and expiry, and each is a tranche here. Until
2026-11-28 every round was counted at an assumed half a warrant per unit and
priced at its first class's strike: 222 of the 302 live unit classes carry a
full warrant, so their warrants and proceeds read half what they are. The
assumed coverage (the caller can set it) now applies only to a round with no
structure rows or a class with no ratio stored. Warrant-derived figures stay
labelled estimates: exercise is the holder's choice.
"""

from django.core.cache import cache
from django.utils import timezone

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from ..entitlements import tier_gated

from ..models import Financing, StockPrice

# The ratio assumed where a round's record has none (no structure rows, or a
# unit class without warrants_per_unit).
DEFAULT_WARRANT_COVERAGE = 0.5

# Cap the tranche list on the sector-wide view so the payload stays sane.
SECTOR_TRANCHE_LIMIT = 200

# A financing's units issued should be about amount raised / price per unit.
# Records that disagree badly are parse errors, not unusual deals — one
# Coyote Copper row had units 101x its implied value, which on its own
# accounted for more than half the sector's estimated warrant proceeds. Since
# every figure here is a multiple of units issued, one bad row is enough to
# make the whole view wrong, so they are excluded and counted.
UNITS_TOLERANCE_LOW = 0.8
UNITS_TOLERANCE_HIGH = 1.25


def _count_fits(count, amount, price):
    """Whether `count` is about amount / price. True when any of the three is
    missing: nothing to check against, so let it through rather than drop
    real data."""
    count, amount, price = int(count or 0), float(amount or 0), float(price or 0)
    if price <= 0 or amount <= 0 or count <= 0:
        return True
    return UNITS_TOLERANCE_LOW <= count / (amount / price) <= UNITS_TOLERANCE_HIGH


def _units_look_sane(fin):
    """False when units issued contradicts amount raised / price per unit.

    A round sold in two classes (units beside flow-through shares, say) has
    two prices and two counts, so each class is checked against its own
    amount. Until 2026-11-27 the round's whole amount was divided by its
    first class's price and compared with that class's count alone, which
    read every two-class round as a parse error and left it off the radar.
    A round with no structure rows is checked on its flat columns."""
    structures = list(fin.structures.all())
    if structures:
        return all(_count_fits(s.securities_count, s.amount, s.price) for s in structures)
    return _count_fits(fin.shares_issued, fin.amount_raised_usd, fin.price_per_share)


def _latest_prices(company_ids):
    """Most recent close per company, as {company_id: row}."""
    prices = {}
    for row in (
        StockPrice.objects
        .filter(company_id__in=company_ids)
        .order_by('company_id', '-date')
        .values('company_id', 'close_price', 'currency', 'date')
    ):
        prices.setdefault(row['company_id'], row)
    return prices


def _warrant_classes(fin, coverage, today):
    """[(key, units, ratio, ratio_on_file, strike, expiry)] for the round: one
    per unit class with units on file (FinancingStructure), each with its own
    warrants per unit, strike and expiry, falling back to the round's flat
    columns and to `coverage`; or one for the whole round when it has no unit
    class (its flat columns). A class whose warrants have expired is left out."""
    classes = [s for s in fin.structures.all() if s.is_units and s.securities_count]
    if not classes:
        return [(str(fin.id), int(fin.warrant_units or 0), coverage, False,
                 fin.warrant_strike_price, fin.warrant_expiry_date)]
    out = []
    for s in classes:
        strike = s.warrant_strike_price or fin.warrant_strike_price
        expiry = s.warrant_expiry_date or fin.warrant_expiry_date
        if strike is None or expiry is None or expiry < today:
            continue
        on_file = s.warrants_per_unit is not None and s.warrants_per_unit > 0
        ratio = float(s.warrants_per_unit) if on_file else coverage
        key = str(fin.id) if len(classes) == 1 else f'{fin.id}-{s.id}'
        out.append((key, int(s.securities_count), ratio, on_file, strike, expiry))
    return out


def live_warrant_terms(fin, today):
    """[(strike, expiry)] for each class of the round whose warrants have not
    expired on `today`, earliest expiry first: every unit class with its own
    expiry (the round's flat column where the class has none), or the flat
    columns for a round with no unit class. For the Dilution Tracker and
    Socrates' dilution history, whose "active warrant tranches" read the flat
    columns until 2026-12-05: the round's first unit class alone, so a round
    of two classes counted as one tranche (43 live rounds that day; the radar
    lists each class) and a round whose first class had lapsed would have
    read as expired with a later class live. Unlike _warrant_classes it asks
    for no unit count or strike: it says whether warrants are outstanding,
    not what they are worth."""
    units = [s for s in fin.structures.all() if s.is_units]
    if not units:
        if fin.has_warrants and fin.warrant_expiry_date and fin.warrant_expiry_date >= today:
            return [(fin.warrant_strike_price, fin.warrant_expiry_date)]
        return []
    live = []
    for s in units:
        expiry = s.warrant_expiry_date or fin.warrant_expiry_date
        if expiry and expiry >= today:
            live.append((s.warrant_strike_price or fin.warrant_strike_price, expiry))
    return sorted(live, key=lambda t: t[1])


def _build_tranches(financings, coverage, today):
    """Expand financings into priced warrant tranches against the latest close:
    one per unit class (_warrant_classes)."""
    from core.insider_signals import participation_by_financing, participation_json
    # Insider take-up of each round, one query for the whole set.
    participation = participation_by_financing(financings)
    prices = _latest_prices([f.company_id for f in financings])
    tranches = []

    for fin in financings:
        for key, units, ratio, ratio_on_file, strike_value, expiry in _warrant_classes(fin, coverage, today):
            tranches.append(_tranche(fin, key, units, ratio, ratio_on_file, float(strike_value), expiry,
                                     prices.get(fin.company_id), participation, today))
    return tranches


def _tranche(fin, key, units, ratio, ratio_on_file, strike, expiry, price_row, participation, today):
    """One priced warrant tranche: a unit class of `fin` (or the whole round)."""
    from core.insider_signals import participation_json
    warrants = int(units * ratio)
    price = float(price_row['close_price']) if price_row else None
    in_the_money = bool(price and price > strike)
    shares_out = fin.company.shares_outstanding
    return {
        # financing_id is no longer unique: a round with two unit classes is
        # two tranches. The page keys its rows on this.
        'tranche_key': key,
        'financing_id': fin.id,
        'insider_participation': participation_json(participation.get(fin.id)),
        'company_id': fin.company_id,
        'company_name': fin.company.name,
        'ticker': fin.company.ticker_symbol,
        'exchange': fin.company.exchange,
        'financing_type': fin.financing_type,
        'announced_date': fin.announced_date.isoformat(),
        'expiry_date': expiry.isoformat(),
        'days_to_expiry': (expiry - today).days,
        'strike_price': round(strike, 4),
        'current_price': round(price, 4) if price else None,
        'price_currency': price_row['currency'] if price_row else None,
        'in_the_money': in_the_money,
        # How far the stock still has to travel to make this exercisable.
        'pct_to_strike': (
            round((strike - price) / price * 100, 1)
            if price and price > 0 and not in_the_money else None
        ),
        'units_issued': units,
        'warrants_per_unit': ratio,
        'ratio_on_file': ratio_on_file,
        'est_warrants': warrants,
        # Cash to treasury on exercise, in the strike's own currency.
        'est_proceeds': round(warrants * strike, 2),
        'est_dilution_pct': (
            round(warrants / shares_out * 100, 2)
            if shares_out and warrants else None
        ),
    }


def _expiry_wall(tranches):
    """Group the overhang by the calendar quarter it expires in."""
    buckets = {}
    for t in tranches:
        year, month = int(t['expiry_date'][:4]), int(t['expiry_date'][5:7])
        key = f"{year}-Q{(month - 1) // 3 + 1}"
        bucket = buckets.setdefault(key, {
            'quarter': key,
            'tranches': 0,
            'company_ids': set(),
            'est_warrants': 0,
            'est_proceeds': 0.0,
            'in_the_money': 0,
        })
        bucket['tranches'] += 1
        bucket['company_ids'].add(t['company_id'])
        bucket['est_warrants'] += t['est_warrants']
        bucket['est_proceeds'] += t['est_proceeds']
        if t['in_the_money']:
            bucket['in_the_money'] += 1

    wall = []
    for bucket in buckets.values():
        bucket['companies'] = len(bucket.pop('company_ids'))
        bucket['est_proceeds'] = round(bucket['est_proceeds'], 2)
        wall.append(bucket)
    return sorted(wall, key=lambda b: b['quarter'])


def _roll_up_companies(tranches):
    """One row per company, so the sector view is scannable."""
    by_company = {}

    for t in tranches:
        entry = by_company.get(t['company_id'])
        if entry is None:
            entry = by_company[t['company_id']] = {
                'company_id': t['company_id'],
                'company_name': t['company_name'],
                'ticker': t['ticker'],
                'exchange': t['exchange'],
                'current_price': t['current_price'],
                'price_currency': t['price_currency'],
                'tranches': 0,
                'in_the_money_tranches': 0,
                'est_warrants': 0,
                'est_proceeds_if_all_exercised': 0.0,
                'est_proceeds_in_the_money': 0.0,
                'est_dilution_pct': 0.0,
                'next_expiry': t['expiry_date'],
                'lowest_strike': t['strike_price'],
                'highest_strike': t['strike_price'],
            }

        entry['tranches'] += 1
        entry['est_warrants'] += t['est_warrants']
        entry['est_proceeds_if_all_exercised'] += t['est_proceeds']
        if t['in_the_money']:
            entry['in_the_money_tranches'] += 1
            entry['est_proceeds_in_the_money'] += t['est_proceeds']
        if t['est_dilution_pct']:
            entry['est_dilution_pct'] += t['est_dilution_pct']
        entry['next_expiry'] = min(entry['next_expiry'], t['expiry_date'])
        entry['lowest_strike'] = min(entry['lowest_strike'], t['strike_price'])
        entry['highest_strike'] = max(entry['highest_strike'], t['strike_price'])

    companies = []
    for entry in by_company.values():
        entry['est_proceeds_if_all_exercised'] = round(entry['est_proceeds_if_all_exercised'], 2)
        entry['est_proceeds_in_the_money'] = round(entry['est_proceeds_in_the_money'], 2)
        entry['est_dilution_pct'] = round(entry['est_dilution_pct'], 2) or None
        # What the stock must reach for this company's entire live warrant book
        # to be exercisable — i.e. fully funded without another placement.
        entry['fully_funded_price'] = entry['highest_strike']
        entry['pct_to_fully_funded'] = (
            round((entry['highest_strike'] - entry['current_price'])
                  / entry['current_price'] * 100, 1)
            if entry['current_price'] else None
        )
        companies.append(entry)

    companies.sort(key=lambda c: c['est_proceeds_if_all_exercised'], reverse=True)
    return companies


@api_view(['GET'])
@permission_classes([AllowAny])
# Was Miner-only, which was the entire difference between Miner and Prospector.
# Miner is retired; this is a Prospector tool now, like every other one.
@tier_gated(stub=('companies', 'tranches'), truncate=('expiry_wall',))
def warrant_radar(request):
    """
    Live warrant overhang, sector-wide or for one company.

    GET /api/tools/warrant-radar/?company_id=&coverage=0.5
    """
    try:
        coverage = float(request.GET.get('coverage', DEFAULT_WARRANT_COVERAGE))
    except (TypeError, ValueError):
        coverage = DEFAULT_WARRANT_COVERAGE
    coverage = min(max(coverage, 0.0), 1.0)

    company_id = request.GET.get('company_id', '').strip()

    # Keyed on the two parameters the view reads, not the raw query string
    # (2026-10-24: any unknown parameter made a fresh key and a recompute).
    cache_key = f"warrant_radar_{coverage}_{company_id if company_id.isdigit() else ''}"
    cached = cache.get(cache_key)
    if cached:
        return Response(cached)

    today = timezone.now().date()
    queryset = Financing.objects.filter(
        has_warrants=True,
        warrant_strike_price__isnull=False,
        warrant_expiry_date__gte=today,
        shares_issued__isnull=False,
        is_deleted=False,
        company__is_active=True,
    ).select_related('company').prefetch_related('structures')

    if company_id.isdigit():
        queryset = queryset.filter(company_id=int(company_id))

    all_financings = list(queryset)
    financings = [f for f in all_financings if _units_look_sane(f)]
    excluded = len(all_financings) - len(financings)

    tranches = _build_tranches(financings, coverage, today)
    tranches.sort(key=lambda t: t['expiry_date'])

    in_the_money = [t for t in tranches if t['in_the_money']]
    assumed = sum(1 for t in tranches if not t['ratio_on_file'])

    data = {
        'summary': {
            'live_tranches': len(tranches),
            'companies': len({t['company_id'] for t in tranches}),
            'est_warrants': sum(t['est_warrants'] for t in tranches),
            'in_the_money_tranches': len(in_the_money),
            'out_of_money_tranches': len(tranches) - len(in_the_money),
            'est_proceeds_if_all_exercised': round(sum(t['est_proceeds'] for t in tranches), 2),
            'est_proceeds_in_the_money': round(sum(t['est_proceeds'] for t in in_the_money), 2),
            'next_expiry': tranches[0]['expiry_date'] if tranches else None,
            'excluded_implausible': excluded,
            'tranches_ratio_on_file': len(tranches) - assumed,
            'tranches_ratio_assumed': assumed,
        },
        'expiry_wall': _expiry_wall(tranches),
        'companies': _roll_up_companies(tranches),
        'tranches': tranches if company_id.isdigit() else tranches[:SECTOR_TRANCHE_LIMIT],
        'tranches_truncated': (
            not company_id.isdigit() and len(tranches) > SECTOR_TRANCHE_LIMIT
        ),
        'assumptions': {
            'warrant_coverage': coverage,
            'warrants': (
                f"Warrant counts use each unit class's own warrants per unit, strike and "
                f"expiry from the financing record ({len(tranches) - assumed} of "
                f"{len(tranches)} tranches); "
                + (f"the other {assumed} assume {coverage:g} warrant per unit, which the "
                   "coverage setting changes. " if assumed else "the coverage setting applies "
                   "only to a round whose ratio is not on file. ")
                + "Proceeds and dilution are what full exercise would bring: holders "
                "exercise only when it pays."
            ),
            'currency': (
                "Strikes and proceeds are in the currency of the original "
                "financing — usually CAD — and are compared against a close "
                "from the same exchange. They are not converted to USD."
            ),
            'excluded': (
                f"{excluded} financing(s) excluded because units issued "
                "contradicts amount raised divided by price per unit by more "
                "than 25%, which indicates a parse error rather than an "
                "unusual deal."
            ),
        },
    }

    cache.set(cache_key, data, 900)
    return Response(data)
