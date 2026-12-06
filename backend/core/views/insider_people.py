"""
Insider profile pages: one SEDI insider across every company they filed at.

  GET /api/insiders/people/?days=90&limit=200      the most active insiders
  GET /api/insiders/people/<insider_number>/       one person's record
  GET /api/insiders/people/sitemap/                numbers + last filing, for the sitemap

The pages are public and indexable. Names, companies, relationships and
counts are visible to everyone; dollar figures and the filing list past the
preview are Prospector (free in beta), the same line as the rest of the
feature. Directors and officers file under stable SEDI insider numbers, so
a number is the URL key and a name change keeps the page.
"""

from datetime import timedelta

from django.core.cache import cache
from django.db.models import Count, Max, Min, Q, Sum
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from core.entitlements import FREE_PREVIEW_COUNT, meets_tier, resolve_effective_tier, tier_gated
from core.insider_signals import to_float
from core.models import InsiderFiling
from core.models.insiders import EQUITY_DESIGNATION, PLAUSIBLE_PRICE, PRIVATE_TRADE
from core.serializers.insiders import InsiderFilingSerializer
from core.tasks_insiders import CAD

from .query_params import int_param

MAX_FILINGS = 300


# The same definition of a signal trade as InsiderFilingQuerySet.signal():
# open market, equity shares. Warrants and options traded on the open market
# are not insider buying of the stock.
BUY = Q(category='open_market', amount__gt=0) & EQUITY_DESIGNATION
SELL = Q(category='open_market', amount__lt=0) & EQUITY_DESIGNATION
# A private trade between holders is not a placement (PRIVATE_TRADE); and a
# filed price that is a typo stays out of the dollar sums (PLAUSIBLE_PRICE).
PLACEMENT = Q(category='private', amount__gt=0) & EQUITY_DESIGNATION & ~PRIVATE_TRADE
BUY_VALUE = BUY & CAD & PLAUSIBLE_PRICE
SELL_VALUE = SELL & CAD & PLAUSIBLE_PRICE
# The ranking counts a trade several insiders reported once
# (`distinct_trades()`, core/insider_duplicates.py): Pan American's eleven
# directors each showed C$7.0M bought in Galleon Gold. A person's own page
# keeps every filing the person made (2026-12-06, the owner's choice).
ONCE = Q(duplicate_report=False)


def _latest_names(numbers):
    """{insider_number: name on the most recent filing}."""
    if not numbers:
        return {}
    rows = (InsiderFiling.objects.filter(insider_number__in=list(numbers))
            .order_by('insider_number', '-transaction_date', '-tmx_transaction_id')
            .distinct('insider_number')
            .values_list('insider_number', 'insider_name'))
    return dict(rows)


def _person_rows(qs, once=False):
    """Per insider_number aggregate over a filings queryset. `once` leaves
    the filings marked as a trade another filing stands for out of the
    buy / sell counts and dollars (the people ranking); `filings` still
    counts every filing the person made."""
    buy, sell = (BUY & ONCE, SELL & ONCE) if once else (BUY, SELL)
    buy_value, sell_value = (BUY_VALUE & ONCE, SELL_VALUE & ONCE) if once else (BUY_VALUE, SELL_VALUE)
    return (qs.order_by()
            .values('insider_number')
            .annotate(
                filings=Count('id'),
                companies=Count('company_id', distinct=True),
                buy_count=Count('id', filter=buy),
                sell_count=Count('id', filter=sell),
                buy_value=Sum('market_value', filter=buy_value),
                sell_value=Sum('market_value', filter=sell_value),
                last_date=Max('transaction_date'),
                first_date=Min('transaction_date'),
            ))


@api_view(['GET'])
@permission_classes([AllowAny])
def insider_people_index(request):
    """The most active insiders by open-market buying over the window.

    Names, companies and counts are public (the page is indexable); dollar
    figures past the preview are Prospector. Gated by hand rather than with
    tier_gated, which would also null the counts."""
    days = int_param(request.query_params, 'days', 90, 7, 730)
    limit = int_param(request.query_params, 'limit', 100, 1, 500)
    sort = request.query_params.get('sort') or 'buying'
    if sort not in ('buying', 'selling', 'filings'):
        sort = 'buying'
    entitled = meets_tier(request.user)
    cache_key = f"insider_people_{days}_{limit}_{sort}"
    data = cache.get(cache_key)
    if data is None:
        data = _people_index_data(days, limit, sort)
        cache.set(cache_key, data, 900)
    if entitled:
        return Response({**data, 'user_tier': resolve_effective_tier(request.user)})
    people = []
    for i, row in enumerate(data['people']):
        if i < FREE_PREVIEW_COUNT:
            people.append(row)
        else:
            people.append({**row, 'buy_value': None, 'sell_value': None, 'net_value': None, 'is_locked': True})
    return Response({**data, 'people': people, 'is_locked': True, 'required_tier': 'prospector',
                     'preview_count': FREE_PREVIEW_COUNT,
                     'locked_count': max(0, len(data['people']) - FREE_PREVIEW_COUNT),
                     'user_tier': resolve_effective_tier(request.user)})


def _people_index_data(days, limit, sort):
    since = timezone.localdate() - timedelta(days=days)
    qs = (InsiderFiling.objects.by_people()
          .filter(transaction_date__gte=since, company__is_active=True, company__is_deleted=False)
          .exclude(insider_number=''))
    rows = list(_person_rows(qs, once=True))
    names = _latest_names([r['insider_number'] for r in rows])
    for r in rows:
        r['name'] = names.get(r['insider_number'], '')
        r['buy_value'] = to_float(r['buy_value'] or 0)
        r['sell_value'] = to_float(r['sell_value'] or 0)
        r['net_value'] = r['buy_value'] - r['sell_value']
        r['last_date'] = r['last_date'].isoformat() if r['last_date'] else None
        r['first_date'] = r['first_date'].isoformat() if r['first_date'] else None
    if sort == 'selling':
        rows.sort(key=lambda r: r['sell_value'], reverse=True)
    elif sort == 'filings':
        rows.sort(key=lambda r: r['filings'], reverse=True)
    else:
        rows.sort(key=lambda r: (r['buy_value'], r['buy_count']), reverse=True)
    return {'days': days, 'count': len(rows), 'people': rows[:limit]}


@api_view(['GET'])
@permission_classes([AllowAny])
@tier_gated(stub=('filings',))
def insider_person(request, insider_number):
    """One insider: companies they filed at, totals, and their filings."""
    number = (insider_number or '').strip()
    if not number:
        return Response({'error': 'No filings for that insider'}, status=status.HTTP_404_NOT_FOUND)
    # Filed by a person or holder; the issuer's own number has no page. A
    # duplicate directory row keeps its own copy of the filings (0088), so
    # deleted and inactive companies are left out or they would double up.
    base = (InsiderFiling.objects.by_people()
            .filter(insider_number__iexact=number, company__is_active=True, company__is_deleted=False)
            .select_related('company'))
    latest = base.order_by('-transaction_date', '-tmx_transaction_id').first()
    if latest is None:
        return Response({'error': 'No filings for that insider'}, status=status.HTTP_404_NOT_FOUND)
    number = latest.insider_number
    entitled = meets_tier(request.user)
    limit = int_param(request.query_params, 'limit', 100, 1, MAX_FILINGS)

    # The name on the latest filing leads; earlier spellings are listed.
    names = [latest.insider_name] + [n for n in base.order_by().values_list('insider_name', flat=True).distinct()
                                     if n != latest.insider_name]
    per_company = (base.order_by()
                   .values('company_id', 'company__name', 'company__slug', 'company__ticker_symbol',
                           'company__exchange', 'company__is_active', 'company__is_deleted')
                   .annotate(
                       relationship=Max('relationship'),
                       filings=Count('id'),
                       buy_count=Count('id', filter=BUY),
                       sell_count=Count('id', filter=SELL),
                       placement_count=Count('id', filter=PLACEMENT),
                       buy_value=Sum('market_value', filter=BUY_VALUE),
                       sell_value=Sum('market_value', filter=SELL_VALUE),
                       first_date=Min('transaction_date'),
                       last_date=Max('transaction_date'),
                   ).order_by('-last_date'))
    companies = []
    for r in per_company:
        bv, sv = to_float(r['buy_value'] or 0), to_float(r['sell_value'] or 0)
        companies.append({
            'company_id': r['company_id'], 'company_name': r['company__name'],
            'company_slug': r['company__slug'], 'ticker_symbol': r['company__ticker_symbol'],
            'exchange': r['company__exchange'],
            'listed': bool(r['company__is_active'] and not r['company__is_deleted']),
            'relationship': r['relationship'], 'filings': r['filings'],
            'buy_count': r['buy_count'], 'sell_count': r['sell_count'],
            'placement_count': r['placement_count'],
            'buy_value': bv if entitled else None, 'sell_value': sv if entitled else None,
            'net_value': (bv - sv) if entitled else None,
            'first_date': r['first_date'].isoformat() if r['first_date'] else None,
            'last_date': r['last_date'].isoformat() if r['last_date'] else None,
        })
    totals = base.order_by().aggregate(
        filings=Count('id'),
        buy_count=Count('id', filter=BUY),
        sell_count=Count('id', filter=SELL),
        buy_value=Sum('market_value', filter=BUY_VALUE),
        sell_value=Sum('market_value', filter=SELL_VALUE),
        first_date=Min('transaction_date'), last_date=Max('transaction_date'),
    )
    bv, sv = to_float(totals['buy_value'] or 0), to_float(totals['sell_value'] or 0)
    filings = list(base.with_price_ok().order_by('-transaction_date', '-tmx_transaction_id')[:limit])
    rows = InsiderFilingSerializer(filings, many=True).data
    for row, f in zip(rows, filings):
        row['company_name'] = f.company.name
        row['company_slug'] = f.company.slug
        row['ticker_symbol'] = f.company.ticker_symbol
    return Response({
        'insider_number': number,
        'name': names[0] if names else '',
        'other_names': names[1:],
        'companies': companies,
        'totals': {
            'filings': totals['filings'], 'companies': len(companies),
            'buy_count': totals['buy_count'], 'sell_count': totals['sell_count'],
            'buy_value': bv if entitled else None, 'sell_value': sv if entitled else None,
            'net_value': (bv - sv) if entitled else None,
            'first_date': totals['first_date'].isoformat() if totals['first_date'] else None,
            'last_date': totals['last_date'].isoformat() if totals['last_date'] else None,
        },
        'filings': rows,
        'total_filings': totals['filings'],
        'user_tier': resolve_effective_tier(request.user),
        'source': {'name': 'SEDI via TMX Money', 'url': 'https://www.sedi.ca/'},
    })


@api_view(['GET'])
@permission_classes([AllowAny])
def insider_people_sitemap(request):
    """Insider numbers with at least one open-market filing, newest first."""
    limit = int_param(request.query_params, 'limit', 2000, 1, 5000)
    cached = cache.get(f'insider_people_sitemap_v2_{limit}')
    if cached is not None:
        return Response(cached)
    # `trades` is buy_count + sell_count as insider_person counts them, the
    # figure the page's indexing bar reads (frontend lib/insiderIndexing.ts).
    rows = (InsiderFiling.objects.signal().exclude(insider_number='')
            .filter(company__is_active=True, company__is_deleted=False)
            .order_by().values('insider_number')
            .annotate(last_date=Max('transaction_date'), filings=Count('id'),
                      trades=Count('id', filter=BUY | SELL))
            .order_by('-last_date')[:limit])
    data = {'people': [{'insider_number': r['insider_number'], 'last_date': r['last_date'].isoformat(),
                        'filings': r['filings'], 'trades': r['trades']} for r in rows]}
    cache.set(f'insider_people_sitemap_v2_{limit}', data, 3600)
    return Response(data)
