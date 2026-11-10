"""
GET /api/advertise/: what the /advertise media kit shows. The rate card
(core/advertising.py, prices from the AdvertisingRates row) and the latest
monthly audience snapshot. Public, cached an hour; the monthly task and a
rate change clear the cache.

GET / PATCH /api/admin/advertise/rates/ (superuser): the rate card's
prices, the make-good threshold, the list-rate traffic level and the
directory's founding listing price. A save applies to the next request.
"""

from django.core.cache import cache
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from ..advertising import latest_snapshot, rate_card, validate_rates
from ..permissions import IsSuperUser

CACHE_KEY = 'advertise:page'
CACHE_TTL = 3600


@api_view(['GET'])
@permission_classes([AllowAny])
def advertise_info(request):
    from ..models import AdvertisingRates

    payload = cache.get(CACHE_KEY)
    if payload is None:
        payload = {'rates': rate_card(AdvertisingRates.load()), 'audience': latest_snapshot()}
        cache.set(CACHE_KEY, payload, CACHE_TTL if payload['audience'] else 300)
    return Response(payload)


def _rates_payload(row):
    return {
        'rates': rate_card(row),
        'defaults': rate_card(None),
        'updated_at': row.updated_at.isoformat() if row.updated_at else None,
        'updated_by': getattr(row.updated_by, 'username', None),
    }


@api_view(['GET', 'PATCH'])
@permission_classes([IsSuperUser])
def admin_advertise_rates(request):
    from ..models import AdvertisingRates

    row = AdvertisingRates.load()
    if request.method == 'GET':
        return Response(_rates_payload(row))

    changes, errors = validate_rates(request.data or {}, rate_card(row))
    if errors:
        return Response({'errors': errors}, status=status.HTTP_400_BAD_REQUEST)
    for field, value in changes.items():
        setattr(row, field, value)
    row.updated_by = request.user
    row.save()
    cache.delete(CACHE_KEY)
    return Response(_rates_payload(row))
