"""OAuth callback for LinkedIn page posting.

The page admin runs `manage.py linkedin_auth`, opens the printed URL, approves
the app, and LinkedIn sends the browser here with a code. The code becomes a
token stored on LinkedInCredential. Nothing here is linked from the site.
"""
import logging

from django.http import HttpResponse, HttpResponseBadRequest
from django.views.decorators.http import require_GET

from core.social import linkedin_client

logger = logging.getLogger(__name__)


def _page(title: str, body: str, status: int = 200) -> HttpResponse:
    html = (
        "<!doctype html><meta charset='utf-8'><title>{t}</title>"
        "<body style='font-family:system-ui;max-width:40rem;margin:4rem auto;line-height:1.5'>"
        "<h1 style='font-size:1.4rem'>{t}</h1><p>{b}</p></body>"
    ).format(t=title, b=body)
    return HttpResponse(html, status=status)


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
