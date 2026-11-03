"""
Open Financings API — public-facing list with tier-based gating.

Free / Explorer users see the first 5 financings in full; rows past that are
returned with sensitive fields redacted (`is_locked: true`). Prospector/Miner
users see every row in full. The redaction happens server-side so $ amounts
and closing dates never leave the server for free users.
"""

import logging
from datetime import timedelta

from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from ..entitlements import PAID_TIERS, resolve_effective_tier
from ..query_guard import guard_query_params
from ..models import Financing


logger = logging.getLogger(__name__)


# This list shows more before locking than the investor tools do.
FREE_PREVIEW_COUNT = 5


def _full_row(financing, participation=None) -> dict:
    # Shared with /closed-financings: one serializer, same keys on both pages.
    from ..serializers import FinancingRowSerializer
    context = {'insider_participation': participation} if participation is not None else {}
    row = FinancingRowSerializer(financing, context=context).data
    row['company_id'] = financing.company_id
    return row


def _locked_row(financing, participation=None) -> dict:
    """A redacted row for free users — only company identity + type leaks."""
    from ..serializers import FinancingRowSerializer
    return FinancingRowSerializer.locked(_full_row(financing, participation))


@api_view(['GET'])
@permission_classes([AllowAny])
@guard_query_params("financing_type", "sort_by", "sort_order", "limit")
def open_financings_list(request):
    """
    GET /api/open-financings/

    Public endpoint. Lists all open (non-closed) financings. Free users get
    the first 5 in full, plus locked stubs for the rest. Paid users get
    everything.

    Query params (only honored for paid users; ignored for explorers so the
    upgrade teaser stays consistent):
      - financing_type
      - sort_by    : announced_date | closing_date | amount | company
      - sort_order : asc | desc (default desc)

    Honored for everyone:
      - limit : 1-50, only the first N rows are built (the dashboard's
        broker panel shows five); total_count still counts them all.
    """
    tier = resolve_effective_tier(request.user)
    is_paid = tier in PAID_TIERS

    queryset = (
        Financing.objects.filter(is_closed=False, is_deleted=False)
        .select_related('company', 'closed_by', 'source_news_flag__news_release')
        .defer('source_news_flag__news_release__search_vector')
        .prefetch_related('structures', 'amendments__source_news_flag__news_release', 'amendments__created_by')
    )

    # Filters are paid-only. For free users we want a stable, predictable
    # preview ordered by recency so the teaser composition doesn't shift.
    if is_paid:
        financing_type_filter = request.query_params.get('financing_type')
        if financing_type_filter:
            queryset = queryset.filter(financing_type=financing_type_filter)

        sort_by = request.query_params.get('sort_by', 'announced_date')
        sort_order = request.query_params.get('sort_order', 'desc')
        sort_mapping = {
            'announced_date': 'announced_date',
            'closing_date': 'closing_date',
            'amount': 'amount_raised_usd',
            'company': 'company__name',
        }
        sort_field = sort_mapping.get(sort_by, 'announced_date')
        if sort_order == 'desc':
            sort_field = f'-{sort_field}'
        queryset = queryset.order_by(sort_field)
    else:
        queryset = queryset.order_by('-announced_date')

    from ..insider_signals import participation_by_financing
    raw_limit = request.query_params.get('limit')
    try:
        limit = max(1, min(int(raw_limit), 50)) if raw_limit else None
    except ValueError:
        limit = None

    # Materialize once: the count, the insider take-up (one query for the
    # whole page) and the rows all read the same list. With a limit only
    # those rows are fetched and the total is a COUNT.
    if limit:
        total_count = queryset.count()
        all_financings = list(queryset[:limit])
    else:
        all_financings = list(queryset)
        total_count = len(all_financings)
    participation = participation_by_financing(all_financings)

    if is_paid:
        rows = [_full_row(f, participation) for f in all_financings]
    else:
        preview = all_financings[:FREE_PREVIEW_COUNT]
        locked = all_financings[FREE_PREVIEW_COUNT:]
        rows = ([_full_row(f, participation) for f in preview]
                + [_locked_row(f, participation) for f in locked])

    financing_types = [
        {'value': ft[0], 'label': ft[1]}
        for ft in Financing.FINANCING_TYPES
    ]

    return Response({
        'count': len(rows),
        'total_count': total_count,
        'locked_count': max(0, total_count - FREE_PREVIEW_COUNT) if not is_paid else 0,
        'user_tier': tier,
        'is_paid': is_paid,
        'preview_count': FREE_PREVIEW_COUNT,
        'results': rows,
        'financing_types': financing_types,
    })
