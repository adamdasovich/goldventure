"""
GET /api/companies/<id>/dilution-receipt/   (2026-12-04)

The Dilution Receipt (core/dilution_receipt.py): a company's closed rounds
itemised in today's shares, with the totals. Public, as the company's rounds
already are (`financings/?company=`); cached ten minutes per company and
Toronto day. `reason` in place of the lines when there is no receipt.
"""
from django.core.cache import cache
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from ..dilution_receipt import receipt_data
from ..models import Company
from ..trading_calendar import today_et

CACHE_TTL = 600


@api_view(['GET'])
@permission_classes([AllowAny])
def company_dilution_receipt(request, company_id):
    company = get_object_or_404(Company, pk=company_id, is_deleted=False, is_active=True)
    key = f'dilution_receipt:{company.id}:{today_et().isoformat()}'
    data = cache.get(key)
    if data is None:
        data = receipt_data(company)
        cache.set(key, data, CACHE_TTL)
    return Response(data)
