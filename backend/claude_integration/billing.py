"""The out-of-credit Anthropic error, recognised in one place.

On 2026-10-22 the account ran out of prepaid credit at 15:00 ET and every
Claude call came back 400 "Your credit balance is too low". The chat views
learned to name it (and to mail the Socrates report recipients), but the
financing auto-fill, the management reads and the summary batches share
the key and kept failing as ordinary API errors; had the credit run out at
02:00, nobody would have heard until a person asked Socrates. Every
APIStatusError handler now calls `notice(tag, exc)`.

The alert is mailed at most once per ALERT_TTL, and the dedup key is set
only after one delivery succeeded: a key claimed before the attempt
silenced six hours of outage when the recipient list was empty. The
once-only send is core.notifications.mail_recipients_once (shared with the
weekly report's GA4 alert since 2026-11-04).
"""
import logging

logger = logging.getLogger(__name__)

PAUSE_MESSAGE = (
    "Socrates is paused: the platform's AI account is out of credit. "
    "The site owner has been notified; retrying will not help until it is topped up."
)
ALERT_KEY = 'anthropic:billing-alert-sent'
ALERT_TTL = 6 * 3600


def is_billing_error(exc) -> bool:
    """True for the API's out-of-credit rejection (a 400, not a 402)."""
    return getattr(exc, 'status_code', None) == 400 and 'credit balance' in str(exc).lower()


def notice(tag: str, exc, user_id=None) -> bool:
    """Log and alert if `exc` is the out-of-credit error. Returns whether it
    was, so the caller can choose its own message. Never raises."""
    if not is_billing_error(exc):
        return False
    who = f' user {user_id}' if user_id is not None else ''
    logger.error(f"[ANTHROPIC BILLING] {tag}{who}: credit exhausted: {exc}")
    try:
        _alert(tag, exc)
    except Exception:  # noqa: BLE001
        logger.exception('[ANTHROPIC BILLING] alert failed')
    return True


def _alert(tag: str, exc) -> None:
    from core.notifications import mail_recipients_once
    subject = 'Claude calls are failing: the Anthropic account is out of credit'
    text = (
        f"Every Claude call is being refused by the Anthropic API:\n\n{exc}\n\n"
        f"First seen from {tag}. Ask Socrates, company chat, financing auto-fill, "
        "management reads and news summaries all share this key.\n\n"
        "Add credit (or turn on auto-reload) at https://console.anthropic.com/settings/billing\n"
        f"This alert is sent at most once every {ALERT_TTL // 3600} hours."
    )
    mail_recipients_once(ALERT_KEY, ALERT_TTL, subject, text, '[ANTHROPIC BILLING]')
