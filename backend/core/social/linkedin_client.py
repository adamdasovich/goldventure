"""Post to LinkedIn as the company page.

LinkedIn's model differs from X's in three ways that shape this module:

- The token is a member's, not the app's. An admin of the page signs in once
  (3-legged OAuth) and the app posts as the page with that member's token.
- Tokens expire after 60 days. Refresh tokens are issued only to approved
  partners, so `get_valid_token` refreshes when it can and otherwise the
  weekly health task warns the admin before the token lapses.
- Article posts do not scrape the URL. Title, description and thumbnail are
  supplied in the request; the thumbnail is an image uploaded through the
  Images API, done once and remembered on the credential row.

Docs: Posts API (rest/posts), Images API (rest/images), little text format.
"""
import logging
from datetime import timedelta

import requests
from django.conf import settings
from django.core import signing
from django.utils import timezone

logger = logging.getLogger(__name__)

AUTH_URL = "https://www.linkedin.com/oauth/v2/authorization"
TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"
POSTS_URL = "https://api.linkedin.com/rest/posts"
IMAGES_URL = "https://api.linkedin.com/rest/images"
USERINFO_URL = "https://api.linkedin.com/v2/userinfo"

SCOPES = ["w_organization_social", "r_organization_social"]
STATE_MAX_AGE = 15 * 60
REFRESH_WHEN_LEFT = timedelta(days=7)

# Characters the Posts API treats as markup in `commentary`.
_LITTLE_RESERVED = set('|{}@[]()<>#\\*_~')


class LinkedInNotConfigured(RuntimeError):
    pass


class LinkedInNotAuthorized(RuntimeError):
    """No usable token: never authorised, expired, or refresh failed."""


class LinkedInError(RuntimeError):
    """LinkedIn rejected a request. Message carries status and body."""


def _cfg():
    cid, secret, org = (
        settings.LINKEDIN_CLIENT_ID,
        settings.LINKEDIN_CLIENT_SECRET,
        settings.LINKEDIN_ORGANIZATION_ID,
    )
    if not (cid and secret and org):
        raise LinkedInNotConfigured(
            "LINKEDIN_CLIENT_ID, LINKEDIN_CLIENT_SECRET and LINKEDIN_ORGANIZATION_ID must be set"
        )
    return cid, secret, org


def is_configured() -> bool:
    try:
        _cfg()
        return True
    except LinkedInNotConfigured:
        return False


def organization_urn() -> str:
    return f"urn:li:organization:{_cfg()[2]}"


def redirect_uri() -> str:
    return f"{settings.LINKEDIN_REDIRECT_BASE.rstrip('/')}/api/social/linkedin/callback/"


def escape_little(text: str) -> str:
    """Escape the characters the little text format reserves."""
    return "".join(f"\\{c}" if c in _LITTLE_RESERVED else c for c in text)


# ----------------------------------------------------------------- OAuth

def authorization_url() -> str:
    """URL for the page admin to visit once. State is a signed timestamp."""
    cid, _, _ = _cfg()
    state = signing.dumps({"t": timezone.now().isoformat()}, salt="linkedin-oauth")
    params = {
        "response_type": "code",
        "client_id": cid,
        "redirect_uri": redirect_uri(),
        "state": state,
        "scope": " ".join(SCOPES),
    }
    return requests.Request("GET", AUTH_URL, params=params).prepare().url


def check_state(state: str) -> bool:
    try:
        signing.loads(state, salt="linkedin-oauth", max_age=STATE_MAX_AGE)
        return True
    except signing.BadSignature:
        return False


def _token_request(data: dict) -> dict:
    r = requests.post(TOKEN_URL, data=data, timeout=30,
                      headers={"Content-Type": "application/x-www-form-urlencoded"})
    if not r.ok:
        raise LinkedInError(f"HTTP {r.status_code}: {r.text[:400]}")
    return r.json()


def _store_token(payload: dict, authorized_by: str = ""):
    from core.models import LinkedInCredential

    now = timezone.now()
    previous = LinkedInCredential.current()
    cred = LinkedInCredential(
        access_token=payload["access_token"],
        refresh_token=payload.get("refresh_token", "") or "",
        expires_at=now + timedelta(seconds=int(payload.get("expires_in", 0))),
        refresh_expires_at=(
            now + timedelta(seconds=int(payload["refresh_token_expires_in"]))
            if payload.get("refresh_token_expires_in") else None
        ),
        scope=payload.get("scope", "") or "",
        organization_urn=organization_urn(),
        authorized_by=authorized_by or (previous.authorized_by if previous else ""),
        thumbnail_image_urn=previous.thumbnail_image_urn if previous else "",
    )
    cred.save()
    # Keep one row: the newest.
    LinkedInCredential.objects.exclude(id=cred.id).delete()
    return cred


def exchange_code(code: str):
    """Trade the callback's code for a token and store it. Returns the row."""
    cid, secret, _ = _cfg()
    payload = _token_request({
        "grant_type": "authorization_code",
        "code": code,
        "client_id": cid,
        "client_secret": secret,
        "redirect_uri": redirect_uri(),
    })
    name = ""
    try:
        r = requests.get(USERINFO_URL, timeout=20,
                         headers={"Authorization": f"Bearer {payload['access_token']}"})
        if r.ok:
            name = r.json().get("name", "") or ""
    except requests.RequestException:
        pass
    return _store_token(payload, authorized_by=name)


def refresh(cred):
    cid, secret, _ = _cfg()
    payload = _token_request({
        "grant_type": "refresh_token",
        "refresh_token": cred.refresh_token,
        "client_id": cid,
        "client_secret": secret,
    })
    return _store_token(payload, authorized_by=cred.authorized_by)


def get_valid_credential():
    """The stored credential, refreshed if it is about to lapse and can be."""
    from core.models import LinkedInCredential

    cred = LinkedInCredential.current()
    if cred is None:
        raise LinkedInNotAuthorized("LinkedIn has not been authorised; run manage.py linkedin_auth")
    if cred.seconds_left < REFRESH_WHEN_LEFT.total_seconds() and cred.can_refresh:
        try:
            cred = refresh(cred)
            logger.info("LinkedIn token refreshed; now expires %s", cred.expires_at)
        except LinkedInError as exc:
            logger.warning("LinkedIn token refresh failed: %s", exc)
    if cred.is_expired:
        raise LinkedInNotAuthorized(
            f"LinkedIn token expired {cred.expires_at:%Y-%m-%d}; run manage.py linkedin_auth"
        )
    return cred


# ----------------------------------------------------------------- API

def _headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "LinkedIn-Version": settings.LINKEDIN_API_VERSION,
        "X-Restli-Protocol-Version": "2.0.0",
        "Content-Type": "application/json",
    }


def upload_image(token: str, image_bytes: bytes, content_type: str = "image/png") -> str:
    """Two-step upload; returns the image URN."""
    r = requests.post(
        f"{IMAGES_URL}?action=initializeUpload",
        json={"initializeUploadRequest": {"owner": organization_urn()}},
        headers=_headers(token), timeout=30,
    )
    if not r.ok:
        raise LinkedInError(f"initializeUpload HTTP {r.status_code}: {r.text[:400]}")
    value = r.json()["value"]
    put = requests.put(
        value["uploadUrl"], data=image_bytes, timeout=60,
        headers={"Authorization": f"Bearer {token}", "Content-Type": content_type},
    )
    if put.status_code not in (200, 201):
        raise LinkedInError(f"image PUT HTTP {put.status_code}: {put.text[:200]}")
    return value["image"]


def ensure_thumbnail(cred) -> str:
    """Upload the site card image once; remember the URN on the credential."""
    if cred.thumbnail_image_urn:
        return cred.thumbnail_image_urn
    r = requests.get(settings.LINKEDIN_THUMBNAIL_URL, timeout=30)
    if not r.ok:
        raise LinkedInError(f"thumbnail fetch HTTP {r.status_code}")
    urn = upload_image(cred.access_token, r.content, r.headers.get("Content-Type", "image/png"))
    cred.thumbnail_image_urn = urn
    cred.save(update_fields=["thumbnail_image_urn", "updated_at"])
    return urn


def create_article_post(token: str, commentary: str, url: str, title: str,
                        description: str, thumbnail_urn: str = "") -> str:
    """Create a link post as the page. Returns the post URN."""
    if not commentary.strip():
        raise ValueError("refusing to post empty commentary")
    article = {"source": url, "title": title[:200], "description": description[:250]}
    if thumbnail_urn:
        article["thumbnail"] = thumbnail_urn
    body = {
        "author": organization_urn(),
        "commentary": escape_little(commentary),
        "visibility": "PUBLIC",
        "distribution": {
            "feedDistribution": "MAIN_FEED",
            "targetEntities": [],
            "thirdPartyDistributionChannels": [],
        },
        "content": {"article": article},
        "lifecycleState": "PUBLISHED",
        "isReshareDisabledByAuthor": False,
    }
    r = requests.post(POSTS_URL, json=body, headers=_headers(token), timeout=30)
    if r.status_code != 201:
        logger.error("LinkedIn post failed: HTTP %s %s", r.status_code, r.text[:500])
        raise LinkedInError(f"HTTP {r.status_code}: {r.text[:500]}")
    post_id = r.headers.get("x-restli-id", "")
    logger.info("LinkedIn post created %s", post_id)
    return post_id
