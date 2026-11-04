"""
Superuser dashboard for the data exports (docs/DATA_EXPORTS.md §4; the
numbers are core/data_exports/dashboard.py).

    GET    /api/admin/exports/summary/?days=30          activity, live, exports, users, flags, resources
    GET    /api/admin/exports/logs/?q=&export=&...      the log, filtered, 50 a page
    POST   /api/admin/exports/suspensions/              {user_id, until?, reason} stop a user's exports
    DELETE /api/admin/exports/suspensions/<user_id>/    lift it
"""

from django.contrib.auth import get_user_model
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from ..data_exports import dashboard
from ..models import ExportSuspension

PAGE_SIZE = 50
MAX_PAGE_SIZE = 200


def _forbidden():
    return Response({'error': 'Superuser access required'}, status=status.HTTP_403_FORBIDDEN)


def _int(raw, default, low, high):
    try:
        return max(low, min(high, int(raw)))
    except (TypeError, ValueError):
        return default


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def admin_exports_summary(request):
    if not request.user.is_superuser:
        return _forbidden()
    return Response(dashboard.summary(_int(request.query_params.get('days'), 30, 1, 365)))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def admin_exports_logs(request):
    if not request.user.is_superuser:
        return _forbidden()
    try:
        qs = dashboard.search_logs(request.query_params)
    except ValueError as exc:
        return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    size = _int(request.query_params.get('page_size'), PAGE_SIZE, 1, MAX_PAGE_SIZE)
    total = qs.count()
    pages = max(1, -(-total // size))
    page = _int(request.query_params.get('page'), 1, 1, pages)
    rows = qs[(page - 1) * size: page * size]
    return Response({'count': total, 'page': page, 'pages': pages, 'page_size': size,
                     'results': [dashboard.log_json(log) for log in rows]})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def admin_export_suspend(request):
    """Suspend one user's exports until `until` (ISO date-time, read as
    Toronto time when it has no offset) or until lifted (no `until`)."""
    if not request.user.is_superuser:
        return _forbidden()
    target = get_user_model().objects.filter(pk=request.data.get('user_id')).first()
    if target is None:
        return Response({'error': 'No such user.'}, status=status.HTTP_404_NOT_FOUND)
    if target.is_staff or target.is_superuser:
        return Response({'error': 'Staff and superusers are not limited, so there is nothing to suspend.'},
                        status=status.HTTP_400_BAD_REQUEST)
    until = None
    raw = (request.data.get('until') or '').strip() if isinstance(request.data.get('until'), str) else ''
    if raw:
        until = parse_datetime(raw)
        if until is None:
            return Response({'error': 'until: expected a date and time.'}, status=status.HTTP_400_BAD_REQUEST)
        if timezone.is_naive(until):
            until = timezone.make_aware(until, timezone.get_default_timezone())
        if until <= timezone.now():
            return Response({'error': 'until: that time has passed.'}, status=status.HTTP_400_BAD_REQUEST)
    suspension, _ = ExportSuspension.objects.update_or_create(
        user=target,
        defaults={'until': until, 'reason': str(request.data.get('reason') or '')[:2000],
                  'created_by': request.user})
    return Response(dashboard.suspension_json(suspension), status=status.HTTP_201_CREATED)


@api_view(['DELETE'])
@permission_classes([IsAuthenticated])
def admin_export_lift(request, user_id):
    if not request.user.is_superuser:
        return _forbidden()
    deleted, _ = ExportSuspension.objects.filter(user_id=user_id).delete()
    if not deleted:
        return Response({'error': 'That user has no suspension.'}, status=status.HTTP_404_NOT_FOUND)
    return Response(status=status.HTTP_204_NO_CONTENT)
