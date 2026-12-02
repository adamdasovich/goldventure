"""
JWT authentication that also notes the reader's visit (2026-12-02).

`User.last_login` is never written here (registration and the token refresh
do not set it, and Django's password-reset token hashes it), so until this
day nothing said whether an account came back. Every signed-in API request
passes through authentication; the first of each Toronto day stamps
`User.last_seen_at`. A cache key per account and day keeps that to one UPDATE
a day; a cache that is down skips the stamp rather than failing the request.
"""

import logging

from django.core.cache import cache
from django.utils import timezone
from rest_framework_simplejwt.authentication import JWTAuthentication

logger = logging.getLogger(__name__)

# Longer than a day, so the key outlives the day it names.
SEEN_KEY_TTL = 36 * 3600


def note_seen(user) -> bool:
    """Stamp `last_seen_at` once per Toronto day. True when it wrote."""
    from .trading_calendar import today_et

    if not getattr(user, 'pk', None):
        return False
    try:
        if not cache.add(f'seen:{user.pk}:{today_et().isoformat()}', 1, SEEN_KEY_TTL):
            return False
        from .models import User
        User.objects.filter(pk=user.pk).update(last_seen_at=timezone.now())
        return True
    except Exception:  # noqa: BLE001 -- a visit stamp never fails a request
        logger.warning('could not stamp last_seen_at for user %s', user.pk, exc_info=True)
        return False


class SeenJWTAuthentication(JWTAuthentication):
    """simplejwt's JWTAuthentication, plus note_seen() on success."""

    def authenticate(self, request):
        result = super().authenticate(request)
        if result is not None:
            note_seen(result[0])
        return result
