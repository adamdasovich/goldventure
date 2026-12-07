"""Post to X (Twitter) as the site's own account.

Uses OAuth 1.0a user context with the app's Access Token, which belongs to
the account that created the app (@JuniorMini82636). No login flow, no
refresh: the four keys in .env are the whole credential.

X's API is pay-per-use. A post containing a link is billed at a higher rate
than a plain one (about $0.20 vs $0.015 in September 2026), so nothing here
posts more than it is asked to, and callers must make their own idempotency
guarantee (see post_weekly_report_to_x_task, which records the post id on
the report row before it would ever post again).
"""
import logging
import re

from django.conf import settings

logger = logging.getLogger(__name__)

POST_URL = "https://api.x.com/2/tweets"
MAX_POST_CHARS = 280
# X shortens every link to t.co and counts it as 23 characters, whatever
# its own length. The composers already count that way; until 2026-12-07
# this guard counted the raw text, and the first Monday index post (its
# link carries four utm parameters) was refused here at 317 characters.
X_LINK_CHARS = 23
_LINK_RE = re.compile(r"https?://\S+")


def x_length(text: str) -> int:
    """The length X counts: each link as 23 characters."""
    return len(_LINK_RE.sub("x" * X_LINK_CHARS, text or ""))


class XNotConfigured(RuntimeError):
    """The four X_* settings are not all present."""


class XPostError(RuntimeError):
    """X rejected the post. Message carries the status and body."""


def _credentials() -> tuple[str, str, str, str]:
    keys = (
        settings.X_API_KEY,
        settings.X_API_SECRET,
        settings.X_ACCESS_TOKEN,
        settings.X_ACCESS_TOKEN_SECRET,
    )
    if not all(keys):
        raise XNotConfigured(
            "X_API_KEY, X_API_SECRET, X_ACCESS_TOKEN and X_ACCESS_TOKEN_SECRET "
            "must all be set in the environment"
        )
    return keys


def is_configured() -> bool:
    try:
        _credentials()
        return True
    except XNotConfigured:
        return False


def post_to_x(text: str, reply_to: str = None) -> dict:
    """Create one post. Returns {'id': ..., 'text': ...} from X on success.
    With `reply_to` (a post id) it is a reply to that post: the Phrase of
    the Week goes under the Friday post (2026-12-05).

    Raises XNotConfigured when keys are missing and XPostError on any
    non-2xx response, so a Celery caller can decide whether to retry.
    """
    if not text or not text.strip():
        raise ValueError("refusing to post empty text")
    if x_length(text) > MAX_POST_CHARS:
        raise ValueError(f"post is {x_length(text)} characters as X counts them; the limit is {MAX_POST_CHARS}")

    from requests_oauthlib import OAuth1Session

    api_key, api_secret, token, token_secret = _credentials()
    session = OAuth1Session(api_key, api_secret, token, token_secret)
    payload = {"text": text}
    if reply_to:
        payload["reply"] = {"in_reply_to_tweet_id": str(reply_to)}
    response = session.post(POST_URL, json=payload, timeout=30)

    if not response.ok:
        body = response.text[:500]
        logger.error("X post failed: HTTP %s %s", response.status_code, body)
        raise XPostError(f"HTTP {response.status_code}: {body}")

    data = response.json().get("data") or {}
    logger.info("X post created id=%s", data.get("id"))
    return data
