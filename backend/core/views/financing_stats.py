"""
Public figures computed from the platform's tables, for the guides that
print them (2026-12-09): the flow-through guide's rounds and the NI 43-101
guide's technical reports.
"""

from django.core.cache import cache
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from core.trading_calendar import today_et

CACHE_SECONDS = 6 * 3600


@api_view(['GET'])
@permission_classes([AllowAny])
def flow_through_summary(request):
    """GET /api/financing-stats/flow-through/: the 12 months to today, as
    core/flow_through_stats.summary() reads them. Cached per Toronto day."""
    from core.flow_through_stats import summary

    today = today_et()
    key = f'financing_stats:flow_through:v1:{today.isoformat()}'
    data = cache.get(key)
    if data is None:
        data = summary(today)
        cache.set(key, data, CACHE_SECONDS)
    return Response(data)


@api_view(['GET'])
@permission_classes([AllowAny])
def life_summary(request):
    """GET /api/financing-stats/life/: LIFE rounds of the 12 months to
    today, as core/life_stats.summary() reads them. Cached per Toronto day."""
    from core.life_stats import summary

    today = today_et()
    key = f'financing_stats:life:v1:{today.isoformat()}'
    data = cache.get(key)
    if data is None:
        data = summary(today)
        cache.set(key, data, CACHE_SECONDS)
    return Response(data)


@api_view(['GET'])
@permission_classes([AllowAny])
def us_listing_summary(request):
    """GET /api/listing-stats/us/: Canadian-listed companies on file by the
    US market they name (core/listing_stats.us_summary). Cached per Toronto
    day: the symbols are read weekly."""
    from core.listing_stats import us_summary

    key = f'listing_stats:us:v1:{today_et().isoformat()}'
    data = cache.get(key)
    if data is None:
        data = us_summary()
        cache.set(key, data, CACHE_SECONDS)
    return Response(data)


@api_view(['GET'])
@permission_classes([AllowAny])
def asx_listing_companies(request):
    """GET /api/listing-stats/asx/: the ASX-listed companies on file
    (core/listing_stats.asx_companies). Cached per Toronto day."""
    from core.listing_stats import asx_companies

    key = f'listing_stats:asx:v1:{today_et().isoformat()}'
    data = cache.get(key)
    if data is None:
        data = asx_companies()
        cache.set(key, data, CACHE_SECONDS)
    return Response(data)


@api_view(['GET'])
@permission_classes([AllowAny])
def technical_reports_summary(request):
    """GET /api/report-stats/technical-reports/: NI 43-101 reports and PEAs
    on file, as core/technical_report_stats.summary() reads them. Cached per
    Toronto day."""
    from core.technical_report_stats import summary

    today = today_et()
    key = f'report_stats:technical:v1:{today.isoformat()}'
    data = cache.get(key)
    if data is None:
        data = summary(today)
        cache.set(key, data, CACHE_SECONDS)
    return Response(data)


@api_view(['GET'])
@permission_classes([AllowAny])
def commodity_summary(request):
    """GET /api/commodity-stats/?commodity=gold,au&metal=gold: a commodity
    page's figures (core/commodity_stats.py). `commodity` is the facet's
    list as the companies endpoint takes it; `metal` (gold, silver, copper)
    adds the largest resources; `exchange` (tsx, tsxv, cse, asx) keeps the
    companies listed there. Cached an hour per list and Toronto day."""
    from core.commodity_stats import EXCHANGES, METALS_WITH_CONTAINED, summary

    raw = request.query_params.get('commodity', '')
    values = sorted({v.strip().lower() for v in raw.split(',') if v.strip()})
    if not values or len(values) > 20 or any(len(v) > 30 for v in values):
        return Response({'error': 'commodity: one to twenty values'}, status=400)
    metal = request.query_params.get('metal', '').strip().lower()
    if metal and metal not in METALS_WITH_CONTAINED:
        metal = ''
    exchange = request.query_params.get('exchange', '').strip().lower()
    if exchange and exchange not in EXCHANGES:
        return Response({'error': 'exchange: tsx, tsxv, cse or asx'}, status=400)
    today = today_et()
    key = f"commodity_stats:v3:{','.join(values)}:{metal}:{exchange}:{today.isoformat()}"
    data = cache.get(key)
    if data is None:
        data = summary(values, metal, today, exchange)
        cache.set(key, data, 3600)
    return Response(data)
