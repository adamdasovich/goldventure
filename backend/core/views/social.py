"""Superuser helpers for the social posts composed from the weekly report:
the Bullboard snippets and the Reddit post.
"""
import logging
from datetime import date

from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response


logger = logging.getLogger(__name__)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def admin_bullboard_snippets(request):
    """Bullboard snippets for a week, for the superuser dashboard button.

    GET /api/admin/bullboard-snippets/?week=YYYY-MM-DD&limit=15&site=stockhouse|ceoca
    Defaults to the latest completed weekly report. Returns markdown text;
    nothing is posted anywhere (see core/social/bullboard.py).
    """
    if not request.user.is_superuser:
        return Response({'error': 'Superuser access required'}, status=status.HTTP_403_FORBIDDEN)

    from core.models import WeeklyIndustryReport
    from core.social.bullboard import build_bullboard_snippets

    week = (request.query_params.get('week') or '').strip()
    site = (request.query_params.get('site') or 'stockhouse').strip().lower()
    if site not in ('stockhouse', 'ceoca'):
        return Response({'error': 'site must be stockhouse or ceoca'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        limit = max(1, min(int(request.query_params.get('limit') or 15), 40))
    except ValueError:
        limit = 15

    qs = WeeklyIndustryReport.objects.filter(status='completed')
    if week:
        try:
            qs = qs.filter(week_ending=date.fromisoformat(week))
        except ValueError:
            return Response({'error': 'week must be YYYY-MM-DD'}, status=status.HTTP_400_BAD_REQUEST)
    report = qs.order_by('-week_ending').first()
    if not report:
        return Response({'error': 'no completed weekly report for that week'}, status=status.HTTP_404_NOT_FOUND)

    return Response({
        'week_ending': report.week_ending.isoformat(),
        'report_url': f"https://juniorminingintelligence.com/reports/weekly/{report.week_ending.isoformat()}",
        'site': site,
        'markdown': build_bullboard_snippets(report, limit=limit, site=site),
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def admin_reddit_post(request):
    """Reddit text post (title, body, comment) for a week, for the dashboard.

    GET /api/admin/reddit-post/?week=YYYY-MM-DD
    Posts nothing; a person pastes it (see core/social/reddit_post.py).
    """
    if not request.user.is_superuser:
        return Response({'error': 'Superuser access required'}, status=status.HTTP_403_FORBIDDEN)

    from core.models import WeeklyIndustryReport
    from core.social.reddit_post import build_reddit_post

    week = (request.query_params.get('week') or '').strip()
    qs = WeeklyIndustryReport.objects.filter(status='completed')
    if week:
        try:
            qs = qs.filter(week_ending=date.fromisoformat(week))
        except ValueError:
            return Response({'error': 'week must be YYYY-MM-DD'}, status=status.HTTP_400_BAD_REQUEST)
    report = qs.order_by('-week_ending').first()
    if not report:
        return Response({'error': 'no completed weekly report for that week'}, status=status.HTTP_404_NOT_FOUND)

    return Response({'week_ending': report.week_ending.isoformat(), **build_reddit_post(report)})
