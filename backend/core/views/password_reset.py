"""
Forgot-password flow.

POST /api/auth/password-reset/           {email}
POST /api/auth/password-reset/confirm/   {uid, token, password}

Tokens are Django's built-in PasswordResetTokenGenerator: signed with the
project secret, carry a timestamp checked against PASSWORD_RESET_TIMEOUT
(1 hour here — config/settings.py), and embed a hash of the user's current
password hash and last_login, so a link dies the moment it is used or the
user logs in. No table, no migration, nothing to clean up.

The request endpoint answers identically whether or not the address has an
account. The only signal that differs is the email itself, which only the
address's owner sees — so this cannot be used to check who has an account.
"""

import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle

from ..email_service import EmailService

logger = logging.getLogger(__name__)

User = get_user_model()

# Same wording every time. Never say "no account with that email".
REQUEST_ACCEPTED_MESSAGE = (
    "If an account exists for that email address, a reset link is on its way. "
    "Check your inbox (and spam folder) — the link is valid for one hour."
)

INVALID_LINK_MESSAGE = (
    "This reset link is invalid or has expired. Request a new one from the "
    "login screen."
)


class PasswordResetThrottle(AnonRateThrottle):
    """Per-IP cap on reset emails — rate lives in DEFAULT_THROTTLE_RATES."""

    scope = 'password_reset'


class PasswordResetConfirmThrottle(AnonRateThrottle):
    """Separate, looser bucket for the confirm step. Sharing one bucket with
    the request endpoint meant a couple of weak-password rejections locked the
    person out of asking for a new link for an hour."""

    scope = 'password_reset_confirm'


def _site_url():
    return getattr(settings, 'SITE_URL', 'https://juniorminingintelligence.com').rstrip('/')


def build_reset_url(user):
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    return f"{_site_url()}/reset-password?uid={uid}&token={token}"


def _user_for_uid(uidb64):
    try:
        pk = force_str(urlsafe_base64_decode(uidb64))
        return User.objects.get(pk=pk, is_active=True)
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        return None


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([PasswordResetThrottle])
def request_password_reset(request):
    """Email a reset link to every active account on this address."""
    email = (request.data.get('email') or '').strip()
    if not email or '@' not in email:
        return Response(
            {'error': 'Enter the email address on your account.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    # Email is not unique on the User model, so this is a filter, not a get.
    # In practice it is one row; if it is several, each gets its own link.
    users = User.objects.filter(email__iexact=email, is_active=True)
    for user in users:
        try:
            sent = EmailService.send_password_reset(user, build_reset_url(user))
            if not sent:
                logger.error("Password reset email NOT sent for user %s", user.pk)
        except Exception:
            # Logged, not surfaced — surfacing it would reveal the account exists.
            logger.exception("Password reset email failed for user %s", user.pk)

    if not users:
        logger.info("Password reset requested for unknown email (not revealed to caller)")

    return Response({'message': REQUEST_ACCEPTED_MESSAGE}, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([PasswordResetConfirmThrottle])
def confirm_password_reset(request):
    """Validate uid+token and set the new password."""
    uidb64 = request.data.get('uid') or ''
    token = request.data.get('token') or ''
    password = request.data.get('password') or ''

    user = _user_for_uid(uidb64)
    if user is None or not default_token_generator.check_token(user, token):
        return Response(
            {'error': INVALID_LINK_MESSAGE, 'code': 'invalid_token'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if not password:
        return Response(
            {'error': 'Enter a new password.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    # Same validators as registration (12+ chars, not common, not numeric,
    # not too similar to the username/email).
    try:
        validate_password(password, user=user)
    except DjangoValidationError as e:
        return Response(
            {'error': ' '.join(e.messages)},
            status=status.HTTP_400_BAD_REQUEST,
        )

    user.set_password(password)
    user.save(update_fields=['password'])
    logger.info("Password reset completed for user %s", user.pk)

    return Response(
        {'message': 'Your password has been changed. You can log in now.'},
        status=status.HTTP_200_OK,
    )
