"""
Subscriber CSV exports (docs/DATA_EXPORTS.md; the exports are core/data_exports).

    GET  /api/exports/                  the catalog, the caller's access and usage (public)
    GET  /api/exports/<key>/csv/        one export, streamed; filters as query parameters
    GET  /api/exports/history/          the caller's last 50 requests, served or refused
    POST /api/exports/ping/             a browser-side tool export reporting itself
    GET  /api/companies/export/csv/     the old company directory URL, now the company snapshot
    GET  /api/investment-interest/export/<financing_id>/   the old lead-list URL (staff)

Prospector features, open to every signed-in account while BETA_FREE_ACCESS
is on (requires_tier resolves them to Prospector); the gate closes by itself
when the beta ends. A staff export (catalog.STAFF_EXPORTS) is served to staff
and superusers whatever their tier, and is an unknown export to anyone else.
Every request passes core.data_exports.limits.admit, which logs it and
enforces the per-user limits.
"""

import logging
import re
import time

from django.conf import settings
from django.http import StreamingHttpResponse
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from ..data_exports import catalog, limits
from ..data_exports.filters import FilterError, to_json
from ..data_exports.stream import CsvStream
from ..entitlements import meets_tier, requires_tier, upgrade_refusal
from ..models import ExportLog, Financing

logger = logging.getLogger(__name__)

TOOL_SLUG = re.compile(r'^[a-z0-9-]{1,40}$')
HISTORY_ROWS = 50
MAX_PING_ROWS = 1_000_000


@api_view(['GET'])
@permission_classes([AllowAny])
def export_catalog(request):
    """What can be exported, with the filters each export takes. Public, so a
    signed-out visitor sees what an account unlocks."""
    user = request.user
    signed_in = bool(user and user.is_authenticated)
    cfg = settings.EXPORT_LIMITS
    return Response({
        'exports': [e.as_json() for e in catalog.EXPORTS],
        'access': {
            'signed_in': signed_in,
            'allowed': signed_in and meets_tier(user),
            'required_tier': 'prospector',
            'beta': bool(getattr(settings, 'BETA_FREE_ACCESS', False)),
        },
        'limits': {
            'daily_max': cfg['daily_files'], 'monthly_max': cfg['monthly_files'],
            'fulltext_daily_max': cfg['fulltext_daily'], 'burst_per_minute': cfg['burst_per_minute'],
            'fulltext_max_rows': cfg['fulltext_max_rows'],
        },
        'usage': limits.usage_json(user) if signed_in else None,
    })


def _unknown():
    return Response({'error': 'Unknown export.', 'code': 'unknown_export'}, status=status.HTTP_404_NOT_FOUND)


def _serve(request, key, query=None):
    export = catalog.get(key)
    if export is None:
        return _unknown()
    try:
        values, filtered = export.parse(request.query_params if query is None else query)
    except FilterError as exc:
        return Response({'error': str(exc), 'code': 'bad_filter'}, status=status.HTTP_400_BAD_REQUEST)

    log_key = export.log_key(values)
    filters = to_json(values)
    full_text = export.is_full_text(values)
    refusal = limits.admit(request, log_key, filters, filtered, full_text)
    if refusal is not None:
        return refusal

    try:
        log = limits.record(request, log_key, filters, filtered, full_text)
        limits.hold(log)
    except Exception:
        limits.give_back(request.user)
        raise
    started = time.monotonic()
    try:
        header, rows = export.build(values, request.user)
    except Exception:
        logger.exception('Export %s failed before streaming (log %s)', log_key, log.pk)
        limits.finish(log, status='error', detail='failed before the first row',
                      duration_ms=int((time.monotonic() - started) * 1000))
        return Response({'error': 'The export failed. It has been logged and we will look at it.',
                         'code': 'export_failed'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def settle(stream):
        detail = {'abandoned': 'client disconnected', 'error': stream.error,
                  None: 'closed before the first row'}.get(stream.outcome, '')
        limits.finish(log, status='error' if stream.outcome == 'error' else 'ok',
                      rows=stream.rows_out, nbytes=stream.bytes_out,
                      duration_ms=stream.duration_ms, detail=detail)

    response = StreamingHttpResponse(CsvStream(header, rows, settle, started=started),
                                     content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{export.filename(values, filtered)}"'
    response['Cache-Control'] = 'no-store'
    response['X-Export-Id'] = str(log.pk)
    logger.info('Export %s for user %s (log %s, filtered=%s)', log_key, request.user.pk, log.pk, filtered)
    return response


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def export_download(request, key):
    export = catalog.get(key)
    if export is not None and export.audience == 'staff':
        if not limits.exempt(request.user):
            return _unknown()
    elif not meets_tier(request.user):
        return upgrade_refusal(request.user)
    return _serve(request, key)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
@requires_tier('prospector')
def export_companies_csv(request):
    """The company directory's old URL (ExportCompaniesButton), now the
    company snapshot through the same gate."""
    return _serve(request, 'companies')


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def export_investment_interests(request, financing_id):
    """The lead list's old URL, now the staff export. Still answers 403 to
    non-staff and 404 for an unknown financing, as it did."""
    if not limits.exempt(request.user):
        return Response({'error': 'Admin access required', 'code': 'staff_only'},
                        status=status.HTTP_403_FORBIDDEN)
    if not Financing.objects.filter(id=financing_id).exists():
        return Response({'error': 'Financing not found', 'code': 'not_found'},
                        status=status.HTTP_404_NOT_FOUND)
    query = request.query_params.copy()
    query['financing'] = str(financing_id)
    return _serve(request, 'investment-interests', query)


ERROR_DETAIL = 'The export stopped because of an error on our side. It has been logged.'


def _member_detail(log):
    """A refusal's own message; nothing for a download. An error's stored
    detail is the exception's repr, for staff (the dashboard), not members."""
    if log.status == 'error':
        return ERROR_DETAIL
    return '' if log.status in limits.COUNTED else log.detail


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def export_history(request):
    logs = ExportLog.objects.filter(user=request.user).order_by('-started_at')[:HISTORY_ROWS]
    return Response({
        'results': [{
            'id': log.id,
            'export_key': log.export_key,
            'title': catalog.title_for(log.export_key),
            'filters': log.filters,
            'filtered': log.filtered,
            'full_text': log.full_text,
            'rows': log.rows,
            'bytes': log.bytes,
            'status': log.status,
            'status_label': log.get_status_display(),
            'detail': _member_detail(log),
            'started_at': log.started_at,
            'duration_ms': log.duration_ms,
        } for log in logs],
        'usage': limits.usage_json(request.user),
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def export_ping(request):
    """An investor tool's CSV is built in the browser from rows already on
    screen. It reports itself here first so it is logged and counted against
    the daily maximum; the button holds back when this refuses. A ping can be
    skipped, so for tools the maximum is a record, not a wall."""
    tool = str(request.data.get('tool') or '')
    if not TOOL_SLUG.match(tool):
        return Response({'error': 'Unknown tool.', 'code': 'bad_tool'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        rows = max(0, min(int(request.data.get('rows') or 0), MAX_PING_ROWS))
    except (TypeError, ValueError):
        rows = 0
    key = f'tool:{tool}'
    refusal = limits.admit(request, key, lock=False)
    if refusal is not None:
        return refusal
    log = limits.record(request, key, rows=rows, duration_ms=0)
    limits.finish(log, status='ok', rows=rows, release_lock=False)
    return Response({'allowed': True, 'usage': limits.usage_json(request.user)})
