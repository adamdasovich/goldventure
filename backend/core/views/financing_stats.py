"""
Public financing figures computed from the financing table, for pages that
print them (the flow-through guide since 2026-12-09).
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
