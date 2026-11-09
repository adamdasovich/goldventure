"""
GET /api/advertise/: what the /advertise media kit shows. The rate card
(core/advertising.py) and the latest monthly audience snapshot. Public,
cached an hour; the monthly task clears the cache when it writes.
"""

from django.core.cache import cache
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from ..advertising import latest_snapshot, rate_card

CACHE_KEY = 'advertise:page'
CACHE_TTL = 3600


@api_view(['GET'])
@permission_classes([AllowAny])
def advertise_info(request):
    payload = cache.get(CACHE_KEY)
    if payload is None:
        payload = {'rates': rate_card(), 'audience': latest_snapshot()}
        cache.set(CACHE_KEY, payload, CACHE_TTL if payload['audience'] else 300)
    return Response(payload)
