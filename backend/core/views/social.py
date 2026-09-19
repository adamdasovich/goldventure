"""OAuth callback for LinkedIn page posting.

The page admin runs `manage.py linkedin_auth`, opens the printed URL, approves
the app, and LinkedIn sends the browser here with a code. The code becomes a
token stored on LinkedInCredential. Nothing here is linked from the site.
"""
import logging
from datetime import date

from django.http import HttpResponse, HttpResponseBadRequest
from django.views.decorators.http import require_GET
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core.social import linkedin_client

logger = logging.getLogger(__name__)


def _page(title: str, body: str, status: int = 200) -> HttpResponse:
    html = (
        "<!doctype html><meta charset='utf-8'><title>{t}</title>"
        "<body style='font-family:system-ui;max-width:40rem;margin:4rem auto;line-height:1.5'>"
        "<h1 style='font-size:1.4rem'>{t}</h1><p>{b}</p></body>"
    ).format(t=title, b=body)
    return HttpResponse(html, status=status)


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


@require_GET
def linkedin_oauth_callback(request):
    error = request.GET.get("error")
    if error:
        desc = request.GET.get("error_description", "")
        return _page("LinkedIn authorisation declined", f"{error}: {desc}", status=400)

    state = request.GET.get("state", "")
    code = request.GET.get("code", "")
    if not code or not linkedin_client.check_state(state):
        return HttpResponseBadRequest("missing code or invalid state; run manage.py linkedin_auth again")

    try:
        cred = linkedin_client.exchange_code(code)
    except linkedin_client.LinkedInError as exc:
        logger.error("LinkedIn code exchange failed: %s", exc)
        return _page("LinkedIn authorisation failed", str(exc), status=502)

    who = f" by {cred.authorized_by}" if cred.authorized_by else ""
    refresh_note = (
        f" A refresh token was issued, valid until {cred.refresh_expires_at:%Y-%m-%d}."
        if cred.refresh_token else
        " No refresh token was issued, so this step repeats when the token expires."
    )
    return _page(
        "LinkedIn connected",
        f"The site can now post as {cred.organization_urn}{who}. "
        f"The token expires on {cred.expires_at:%Y-%m-%d}.{refresh_note} "
        "You can close this tab.",
    )
