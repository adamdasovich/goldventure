"""
Account notification settings: GET/PATCH /api/account/notifications/.

One place for every email a reader can get from the platform: the Saturday
watchlist briefing, the Friday industry report (on by default since
migration 0081) and the daily watchlist alerts digest (migration 0127; both
watchlist emails on by default since migration 0174, 2026-12-08), plus what
the digest carries. The dashboard's two switches and the
one-click unsubscribe links write the same three columns.
"""

import logging
import math

from rest_framework import status as http_status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from ..models import User

logger = logging.getLogger(__name__)

EMAIL_FIELDS = (
    'email_briefing_enabled',
    'email_weekly_industry_report_enabled',
    'email_alerts_enabled',
)
ALERT_BOOL_KEYS = ('news', 'financings', 'insiders', 'documents')
PRICE_MOVE_MIN = 1
PRICE_MOVE_MAX = 100


def _payload(user):
    prefs = user.alert_settings()
    return {
        **{field: getattr(user, field) for field in EMAIL_FIELDS},
        'alert_preferences': {
            **{key: bool(prefs[key]) for key in ALERT_BOOL_KEYS},
            'price_move_pct': prefs['price_move_pct'],
        },
    }


def _clean_price_move(value):
    """(value, error). None switches price alerts off; otherwise a number
    from 1 to 100. A JSON boolean is refused: Python counts True as 1."""
    if value is None:
        return None, None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None, 'Must be a number from 1 to 100, or null for no price alerts.'
    if not math.isfinite(value) or not PRICE_MOVE_MIN <= value <= PRICE_MOVE_MAX:
        return None, f'Must be between {PRICE_MOVE_MIN} and {PRICE_MOVE_MAX}.'
    value = round(float(value), 1)
    return (int(value) if value.is_integer() else value), None


@api_view(['GET', 'PATCH'])
@permission_classes([IsAuthenticated])
def account_notifications(request):
    """
    GET   /api/account/notifications/
    PATCH /api/account/notifications/  (any subset of the GET shape)

    {
      "email_briefing_enabled": bool,
      "email_weekly_industry_report_enabled": bool,
      "email_alerts_enabled": bool,
      "alert_preferences": {"news": bool, "financings": bool,
                            "insiders": bool, "documents": bool,
                            "price_move_pct": number|null}
    }

    alert_preferences is merged into what is stored, so a PATCH of one key
    leaves the others alone. Anything invalid rejects the whole request
    (400, with `errors` per field) rather than saving half of it.
    """
    user = request.user
    if request.method == 'GET':
        return Response(_payload(user))

    data = request.data if isinstance(request.data, dict) else {}
    errors = {}
    updates = {}

    for field in EMAIL_FIELDS:
        if field in data:
            if isinstance(data[field], bool):
                updates[field] = data[field]
            else:
                errors[field] = 'Must be true or false.'

    if 'alert_preferences' in data:
        incoming = data['alert_preferences']
        if not isinstance(incoming, dict):
            errors['alert_preferences'] = 'Must be an object.'
        else:
            # Merged into what the reader has stored, not into the filled-in
            # settings: saving one switch used to write every default too,
            # freezing that reader on today's defaults.
            prefs = dict(user.alert_preferences or {}) if isinstance(user.alert_preferences, dict) else {}
            unknown = set(incoming) - set(ALERT_BOOL_KEYS) - {'price_move_pct'}
            for key in sorted(unknown):
                errors[f'alert_preferences.{key}'] = 'Unknown setting.'
            for key in ALERT_BOOL_KEYS:
                if key in incoming:
                    if isinstance(incoming[key], bool):
                        prefs[key] = incoming[key]
                    else:
                        errors[f'alert_preferences.{key}'] = 'Must be true or false.'
            if 'price_move_pct' in incoming:
                value, error = _clean_price_move(incoming['price_move_pct'])
                if error:
                    errors['alert_preferences.price_move_pct'] = error
                else:
                    prefs['price_move_pct'] = value
            # A value equal to the default is not a choice: leaving it out
            # keeps the reader on the default if the default later changes
            # (the settings page sends every field on each save).
            defaults = user.ALERT_PREFERENCE_DEFAULTS
            updates['alert_preferences'] = {
                k: v for k, v in prefs.items()
                if k in defaults and v != defaults[k]
            }

    if errors:
        return Response(
            {'error': 'Some settings were not valid; nothing was saved.', 'errors': errors},
            status=http_status.HTTP_400_BAD_REQUEST,
        )

    if updates:
        User.objects.filter(pk=user.pk).update(**updates)
        # The request's user object is what the response is built from.
        for field, value in updates.items():
            setattr(user, field, value)
        logger.info("Notification settings for user %s: %s", user.pk, sorted(updates))

    return Response(_payload(user))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def account_notifications_preview(request):
    """
    GET /api/account/notifications/preview/

    What was recorded at the reader's watched companies in the past seven
    days, as counts per company (core/snapshot_watchlist.preview): shown
    beside the email offers so the reader sees their own week first.
    {"watched": n, "active": n, "window_days": 7,
     "companies": [{"company_id", "name", "ticker", "line"}]}
    """
    from ..snapshot_watchlist import preview
    try:
        return Response(preview(request.user))
    except Exception:  # the offer still shows without it
        logger.exception("Email preview failed for user %s", request.user.pk)
        return Response({'error': 'Preview unavailable.'},
                        status=http_status.HTTP_503_SERVICE_UNAVAILABLE)
