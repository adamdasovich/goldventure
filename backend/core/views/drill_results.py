"""
GET /api/companies/<id>/drill-results/   (2026-12-10)

"Drill results on file" (core/drill_results.py): the company's releases of
the past four years that report drill results, each with the interval of the
highest grade times width it states. Public, as the releases are; cached per
company and Toronto day (the profile page itself is cached an hour). `rows`
empty when there is nothing to show.
"""
from django.core.cache import cache
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from ..drill_results import section
from ..models import Company
from ..trading_calendar import today_et

CACHE_TTL = 86400


@api_view(['GET'])
@permission_classes([AllowAny])
def company_drill_results(request, company_id):
    company = get_object_or_404(Company, pk=company_id, is_deleted=False, is_active=True)
    day = today_et()
    # The version moves with a reader or rule change in core/drill_results.py
    # (v2: the backlog run of 2026-12-10; v3: oxides with moved or split
    # subscripts, 2026-12-11; v4: widths in feet, lithium in ppm, the same
    # day; v5: diamond drilling and a table's metal, the same day), so a deploy
    # serves the new rows.
    key = f'drill_results:v6:{company.id}:{day.isoformat()}'
    data = cache.get(key)
    if data is None:
        data = section(company, day)
        cache.set(key, data, CACHE_TTL)
    return Response(data)
