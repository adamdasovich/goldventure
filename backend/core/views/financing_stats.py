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
