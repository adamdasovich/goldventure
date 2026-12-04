"""
The reader at the daily cap (item 10 of the engagement plan, 2026-11-27).

Measured on production that day: 10 readers had reached the three-a-day
cap, 7 of them on the day they signed up and in a median of 8 minutes; 2 of
the 10 asked again on a later day. In the 15 days of server logs there were
7 cap days, and on 3 of them the reader sent a fourth question and got a red
error ("Socrates has been handed the hemlock. Try again in a moment."): the
page knew the count only from the answers it had itself received, so a
reload or another surface opened with the box enabled. One reader capped at
00:37 Toronto, was told "He returns after midnight" and came back at 06:34.

What lives here:

- ``resets_at``: the instant the count next turns over, sent with every
  count so the page can say when in the reader's own time and unlock itself;
- the reminder: one email, the morning the questions are back, only to a
  reader who pressed "Email me when I can ask again", carrying the question
  that was kept for them (``SocratesReminder``; ``run_cap_reminders`` is the
  7:30 AM beat task's body and ``manage.py send_cap_reminders`` its dry run).

The count itself is UserAIUsage's (models/community.py); the endpoints are
in views/socrates.py (``socrates/usage/``, ``socrates/reminder/``).
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, time as dtime, timedelta
from typing import Callable, Dict, Optional, Tuple
from urllib.parse import urlencode

from celery.exceptions import SoftTimeLimitExceeded
from django.utils import timezone
from django.utils.html import escape

logger = logging.getLogger(__name__)

# When the morning run mails the day's reminders, Toronto time. The beat
# entry 'socrates-cap-reminders' in settings.py is what runs it; this is
# what the page and the email say, so keep the two in step.
REMINDER_TIME = dtime(7, 30)
CAMPAIGN_REMINDER = 'cap_reminder'
QUESTION_MAX = 500
# A row the run finds this many days after its day is not mailed: "your
# questions are back" two days on is not the note that was asked for.
LATE_DAYS = 2

_CONTROL = re.compile(r'[\x00-\x1f\x7f]+')
_SPACES = re.compile(r'\s+')


def resets_at(now=None) -> datetime:
    """The instant the daily count next turns over: the coming midnight in
    Toronto (settings.TIME_ZONE), the day UserAIUsage.reset_if_new_day
    counts by. Aware, so its ISO form carries the offset."""
    tz = timezone.get_default_timezone()
    local = timezone.localtime(now or timezone.now(), tz)
    return datetime.combine(local.date() + timedelta(days=1), dtime.min, tzinfo=tz)


def at_cap(usage) -> bool:
    """True when `usage` (reset for today) has no question left."""
    return usage.daily_message_limit > 0 and usage.messages_today >= usage.daily_message_limit


def clean_question(text) -> str:
    """The kept question as one line: control characters out, spaces
    collapsed, cut to QUESTION_MAX. It is shown back to its own author and
    typed into their box, never sent to the model from here."""
    if not isinstance(text, str):
        return ''
    return _SPACES.sub(' ', _CONTROL.sub(' ', text)).strip()[:QUESTION_MAX]


def send_time(due_date) -> datetime:
    """When the reminder for `due_date` is mailed."""
    return datetime.combine(due_date, REMINDER_TIME, tzinfo=timezone.get_default_timezone())


def _state(row) -> Dict:
    return {'due_date': row.due_date.isoformat(), 'send_at': send_time(row.due_date).isoformat(),
            'question': row.question}


def reminder_state(user) -> Optional[Dict]:
    """The reminder `user` has asked for and not yet been sent, or None."""
    from .models import SocratesReminder
    from .trading_calendar import today_et

    row = (SocratesReminder.objects
           .filter(user=user, sent_at__isnull=True, outcome='', due_date__gte=today_et())
           .order_by('due_date').first())
    return _state(row) if row else None


def request_reminder(user, question='', dialogue_id=None, company_id=None) -> Tuple[Optional[Dict], Optional[str]]:
    """
    Record that `user` wants the note when their questions are back.
    Returns (state, None) or (None, why not).

    Only at the cap: with a question left there is nothing to wait for.
    Asking again the same day replaces the kept question. The dialogue must
    be the caller's own; the company falls back to the dialogue's.
    """
    from .models import Company, SocratesDialogue, SocratesReminder
    from .trading_calendar import today_et
    from .views.ai_chat import get_or_create_ai_usage

    if not (getattr(user, 'email', '') or '').strip():
        return None, 'Your account has no email address.'
    usage = get_or_create_ai_usage(user)
    usage.reset_if_new_day()
    if not at_cap(usage):
        return None, 'You still have questions left today.'

    dialogue = None
    if dialogue_id:
        try:
            dialogue = SocratesDialogue.objects.filter(pk=int(dialogue_id), user=user).first()
        except (TypeError, ValueError):
            dialogue = None
    company = None
    if company_id:
        try:
            company = Company.objects.filter(pk=int(company_id)).first()
        except (TypeError, ValueError):
            company = None
    if company is None and dialogue is not None:
        company = dialogue.company

    row, _ = SocratesReminder.objects.update_or_create(
        user=user, due_date=today_et() + timedelta(days=1),
        defaults={'question': clean_question(question), 'dialogue': dialogue,
                  'company': company, 'sent_at': None, 'outcome': ''},
    )
    return _state(row), None


def cancel_reminder(user) -> int:
    """Drop the reminders `user` asked for that have not gone out."""
    from .models import SocratesReminder

    deleted, _ = SocratesReminder.objects.filter(user=user, sent_at__isnull=True, outcome='').delete()
    return deleted


# ---------------------------------------------------------------------------
# The email
# ---------------------------------------------------------------------------

def _limit_words(user) -> str:
    """'three questions' for this account, 'questions' when it has no daily
    number an email could state."""
    from .entitlements import chat_limit_for
    from .socrates_emails import _NUMBER_WORDS

    try:
        limit = chat_limit_for(user)
    except Exception:  # noqa: BLE001 - copy only; the email still goes
        limit = 0
    if not limit or limit < 0:
        return 'questions'
    return f"{_NUMBER_WORDS.get(limit, str(limit))} question{'' if limit == 1 else 's'}"


def reminder_url(row) -> str:
    """/ask-socrates on the reader's own dialogue with the kept question
    typed in (never sent: they press Ask). Raw; escape() it into an href."""
    from .socrates_emails import SITE_URL

    params = {}
    if row.dialogue_id:
        params['dialogue'] = str(row.dialogue_id)
    elif row.company_id:
        params['company'] = str(row.company_id)
    if row.question:
        params['q'] = row.question
    params.update({'utm_source': 'email', 'utm_medium': 'email', 'utm_campaign': CAMPAIGN_REMINDER})
    return f'{SITE_URL}/ask-socrates?{urlencode(params)}'


def reminder_subject(row) -> str:
    words = _limit_words(row.user)
    return f'Your {words} for Socrates are back' if words != 'questions' else 'Your questions for Socrates are back'


def _asked_on(row) -> str:
    """The weekday the note was asked for, in Toronto."""
    return timezone.localtime(row.created_at).strftime('%A')


def _opens(row) -> str:
    """What the link opens: the reader's own conversation when the kept
    question belongs to one, the empty page otherwise."""
    return 'your conversation' if row.dialogue_id else 'Ask Socrates'


def reminder_html(row, unsubscribe_url: str, postal_address: str) -> str:
    """The note: why it came, the kept question, one button. Dark and
    inline-styled, as the first-question note."""
    user = row.user
    first_name = (getattr(user, 'first_name', '') or '').strip().split(' ')[0]
    greeting = f'Hi {escape(first_name)},' if first_name else 'Hello,'
    words = _limit_words(user)
    href = escape(reminder_url(row))
    if row.question:
        body = f'''
        <tr><td style="padding:12px 32px 8px;">
          <p style="color:#cbd5e1;font-size:15px;line-height:1.6;margin:0 0 12px;">
            The one that was kept for you:
          </p>
          <div style="background:#0f172a;border:1px solid #d4af37;border-radius:12px;
                      padding:16px 18px;">
            <div style="color:#f1f5f9;font-size:16px;line-height:1.5;">
              &ldquo;{escape(row.question)}&rdquo;
            </div>
            <div style="margin-top:14px;">
              <a href="{href}"
                 style="display:inline-block;background:#d4af37;color:#0f172a;
                        font-weight:700;font-size:14px;text-decoration:none;
                        padding:12px 28px;border-radius:10px;">
                Ask it &rarr;
              </a>
            </div>
          </div>
        </td></tr>
        <tr><td style="padding:8px 32px 28px;">
          <p style="color:#94a3b8;font-size:14px;line-height:1.6;margin:0;">
            The button opens {_opens(row)} with the question in the box.
            Nothing is asked until you press Ask.
          </p>
        </td></tr>'''
    else:
        body = f'''
        <tr><td style="padding:16px 32px 28px;">
          <a href="{href}"
             style="display:inline-block;background:#d4af37;color:#0f172a;
                    font-weight:700;font-size:14px;text-decoration:none;
                    padding:12px 28px;border-radius:10px;">
            Ask Socrates &rarr;
          </a>
        </td></tr>'''
    return f'''<!doctype html>
<html><head><meta charset="utf-8"></head>
<body style="margin:0;background:#0f172a;font-family:system-ui,-apple-system,sans-serif;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
         style="background:#0f172a;padding:32px 16px;">
    <tr><td align="center">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
             style="width:100%;max-width:600px;background:#111827;border:1px solid #1e293b;
                    border-radius:16px;overflow:hidden;">
        <tr><td style="padding:28px 32px 4px;">
          <div style="color:#d4af37;font-size:12px;letter-spacing:2px;
                      text-transform:uppercase;">Junior Mining Intelligence</div>
          <p style="color:#f8fafc;font-size:16px;margin:16px 0 0;">{greeting}</p>
          <p style="color:#cbd5e1;font-size:15px;line-height:1.6;margin:12px 0 0;">
            You asked for this note on {escape(_asked_on(row))}, when you had used
            the day&rsquo;s {escape(words)} for Socrates. They are back.
          </p>
        </td></tr>{body}
        <tr><td style="padding:20px 32px;background:#0c1322;
                       border-top:1px solid #1e293b;">
          <p style="color:#64748b;font-size:12px;margin:0;line-height:1.6;">
            You are receiving this because you asked for it on Junior Mining
            Intelligence. It is sent once.<br>
            <a href="{escape(unsubscribe_url)}" style="color:#94a3b8;">Unsubscribe from all emails</a><br>
            Junior Mining Intelligence &middot; jmi.rocks &middot; {escape(postal_address)}
          </p>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body></html>'''


def reminder_text(row, unsubscribe_url: str, postal_address: str) -> str:
    """The plain-text part, written out so the one link survives."""
    user = row.user
    first_name = (getattr(user, 'first_name', '') or '').strip().split(' ')[0]
    words = _limit_words(user)
    kept = (
        f"The one that was kept for you:\n\n  \"{row.question}\"\n\n"
        f"Ask it: {reminder_url(row)}\n\n"
        f"The link opens {_opens(row)} with the question in the box. "
        f"Nothing is asked until you press Ask.\n\n"
        if row.question else
        f"Ask Socrates: {reminder_url(row)}\n\n"
    )
    return (
        f"{'Hi ' + first_name + ',' if first_name else 'Hello,'}\n\n"
        f"You asked for this note on {_asked_on(row)}, when you had used the "
        f"day's {words} for Socrates. They are back.\n\n"
        f"{kept}"
        f"--\n"
        f"You are receiving this because you asked for it on Junior Mining "
        f"Intelligence. It is sent once.\n"
        f"Unsubscribe from all emails: {unsubscribe_url}\n"
        f"Junior Mining Intelligence (jmi.rocks), {postal_address}\n"
    )


# ---------------------------------------------------------------------------
# The morning run
# ---------------------------------------------------------------------------

def _already_back(row) -> bool:
    """The reader has asked a question on or after the reminder's day: they
    came back by themselves and need no note."""
    from .models import UserAIUsage

    usage = UserAIUsage.objects.filter(user_id=row.user_id).first()
    return bool(usage and usage.last_reset_date >= row.due_date and usage.messages_today > 0)


def run_cap_reminders(apply: bool = False, report: Optional[Callable[[str], None]] = None,
                      now=None) -> Dict:
    """
    Find (and with `apply`, send and mark) the reminders due today or
    yesterday. `report` gets one line per row; lines carry the account's id,
    never its address or its question: the beat run's go to journald.

    A row is claimed with a conditional UPDATE before its email is sent, so a
    redelivered task or a manual run beside the beat cannot mail it twice. A
    send that fails is marked and not tried again: the note is about one
    morning.
    """
    from .email_service import EmailService
    from .models import SocratesReminder
    from .socrates_emails import SITE_URL
    from .views.dashboard import all_email_token

    say = report or (lambda line: logger.info('[CAP REMINDER] %s', line))
    now = now or timezone.now()
    today = timezone.localtime(now).date()  # Toronto's, as due_date is
    rows = list(SocratesReminder.objects
                .filter(sent_at__isnull=True, outcome='', due_date__lte=today)
                .select_related('user', 'dialogue', 'company').order_by('due_date', 'id'))
    counts = {'due': len(rows), 'sent': 0, 'would_send': 0, 'back': 0, 'expired': 0, 'failed': 0}

    def settle(row, outcome, sent_at=None) -> bool:
        """Mark a row that is still pending; False when another run has it."""
        return bool(SocratesReminder.objects.filter(pk=row.pk, sent_at__isnull=True, outcome='')
                    .update(outcome=outcome, sent_at=sent_at))

    try:
        for row in rows:
            user = row.user
            line = f"user {user.id} (asked {timezone.localtime(row.created_at):%Y-%m-%d %H:%M}, due {row.due_date})"
            if (today - row.due_date).days >= LATE_DAYS:
                verdict = 'expired'
            elif not user.is_active or not (user.email or '').strip():
                verdict = 'failed'
            elif _already_back(row):
                verdict = 'back'
            else:
                verdict = 'send'
            if not apply:
                counts['would_send' if verdict == 'send' else verdict] += 1
                say(f"would {'send to' if verdict == 'send' else 'mark ' + verdict + ':'} {line}")
                continue
            if verdict != 'send':
                if settle(row, verdict):
                    counts[verdict] += 1
                    say(f"{verdict}: {line}")
                continue
            if not settle(row, 'sent', sent_at=now):
                continue
            try:
                unsubscribe_url = f'{SITE_URL}/api/email/unsubscribe/?token={all_email_token(user)}'
                ok = EmailService.send_cap_reminder(row, unsubscribe_url)
            except SoftTimeLimitExceeded:
                raise
            except Exception as e:  # noqa: BLE001
                logger.exception("Cap reminder failed for user %s: %s", user.id, e)
                ok = False
            if ok:
                counts['sent'] += 1
                say(f"sent to {line}")
            else:
                SocratesReminder.objects.filter(pk=row.pk).update(outcome='failed', sent_at=None)
                counts['failed'] += 1
                say(f"NOT sent to {line}")
    except SoftTimeLimitExceeded:
        logger.error("Cap reminders: soft time limit after sent=%s; the rest go out on the next run",
                     counts['sent'])

    result = {'date': today.isoformat(), 'apply': apply, **counts}
    logger.info("Cap reminders: %s", result)
    return result
