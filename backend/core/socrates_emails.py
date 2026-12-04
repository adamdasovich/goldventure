"""
Ask Socrates in the emails (item 4 of the engagement plan, 2026-11-26).

Three places, each a question with a link that opens /ask-socrates with the
question typed in (never sent: the reader presses Ask, so a link cannot
spend one of the day's questions):

- the Friday Weekly Snapshot: one block under the summary, the full width
  of the page, about the week's first development that has a release behind
  it (`snapshot_block_html`, put in at send time by
  EmailService.send_weekly_industry_report, so the stored report, its PDF
  and the browser view stay as they were). Not after Top Developments,
  where it was first built: the report is two columns, and on a 390px phone
  that put the block 1,905px down in a column about 150px wide; under the
  summary it is 406px down (the owner's call, 2026-11-26);
- the welcome email: Socrates is the first box, above the watchlist, with
  three questions (`welcome_box_html`);
- one note, two days after sign-up, to an account that has not asked
  (`run_first_question_notes`, daily; `manage.py send_first_question_notes`).

Why: in the 28 days to 2026-11-25 every email together brought 19 visits
from 12 people (the Saturday briefing 13, the welcome email 3, the Friday
Snapshot 2 from about 600 sends), and one of the 12 asked Socrates
anything. The Snapshot did not mention him, the welcome email named him
third with a link to an empty box, and 115 of the 177 reader accounts had
never asked.

The fixed questions are the ones asked on production on 2026-11-26 (7 to 12
seconds, one or two tool calls, no web search); FIRST_QUESTION is the same
words as frontend/lib/firstQuestion.ts FIRST_QUESTION_DEFAULT. A new wording
wants the same live check before it is mailed to anyone.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from typing import Callable, Dict, Iterable, List, Optional
from urllib.parse import urlencode

from celery.exceptions import SoftTimeLimitExceeded
from django.utils import timezone
from django.utils.html import escape

logger = logging.getLogger(__name__)

SITE_URL = 'https://juniorminingintelligence.com'

# utm_campaign of each email's Socrates links, set on the link itself:
# email_service.add_utm leaves a URL that already carries utm_ tags, so
# these are told apart from the rest of the same email in GA4.
CAMPAIGN_SNAPSHOT = 'snapshot_socrates'
CAMPAIGN_WELCOME = 'welcome_socrates'
CAMPAIGN_NOTE = 'first_question'

FIRST_QUESTION = 'Which companies had the most net insider buying in the last 90 days?'

# New Found Gold Corp. The dossier link carries the company so the page
# scopes the dialogue to it, which is the path that was tested.
_DOSSIER_COMPANY_ID = 38
WELCOME_QUESTIONS = [
    {'question': 'Which copper juniors in British Columbia have a market cap under C$50 million?',
     'company_id': None},
    {'question': FIRST_QUESTION, 'company_id': None},
    {'question': 'Give me the dossier on New Found Gold Corp: projects, resource, cash, '
                 'financings, insider trades and latest news.',
     'company_id': _DOSSIER_COMPANY_ID},
]

_NUMBER_WORDS = {1: 'one', 2: 'two', 3: 'three', 4: 'four', 5: 'five', 6: 'six',
                 7: 'seven', 8: 'eight', 9: 'nine', 10: 'ten'}


def ask_url(question: str, campaign: str, company_id: Optional[int] = None) -> str:
    """/ask-socrates with `question` typed into the box (and the dialogue
    under `company_id`), tagged as a click from `campaign`. Raw: escape() it
    into an href."""
    params = {'q': question}
    if company_id:
        params['company'] = str(company_id)
    params.update({'utm_source': 'email', 'utm_medium': 'email', 'utm_campaign': campaign})
    return f'{SITE_URL}/ask-socrates?{urlencode(params)}'


def questions_a_day(user) -> str:
    """'three questions a day' for this account, '' when it has no daily
    limit: an email must not state a number the server does not apply."""
    from .entitlements import chat_limit_for
    try:
        limit = chat_limit_for(user)
    except Exception:  # noqa: BLE001 - copy only; the email still goes
        return ''
    if not limit or limit < 0:
        return ''
    word = _NUMBER_WORDS.get(limit, str(limit))
    return f"{word} question{'' if limit == 1 else 's'} a day"


# ---------------------------------------------------------------------------
# The Friday Weekly Snapshot
# ---------------------------------------------------------------------------

# In templates/reports/weekly_industry.html, between the summary and the
# two-column table. A comment, so the PDF and the browser view of the
# stored report show nothing.
SNAPSHOT_MARKER = re.compile(r'<!--\s*socrates-block\s*-->')


def _week_label(week_ending) -> str:
    """'November 20' for the question: a reader who opens Friday's email on
    Monday must not be asking about "this week"."""
    if isinstance(week_ending, str):
        week_ending = date.fromisoformat(week_ending[:10])
    return f'{week_ending:%B} {week_ending.day}'


def weekly_question(snapshot: Optional[dict], week_ending) -> Dict:
    """The Snapshot's question: about the first top development that has a
    release, report or financing behind it, by name and by the week's end
    date. Never the price move: a week's biggest mover is sometimes an
    unrestated consolidation, and the question would put that figure in the
    reader's mouth. No such development: the general first question."""
    for dev in (snapshot or {}).get('top_developments') or []:
        name = ' '.join(str(dev.get('company_name') or '').split())
        title = str((dev.get('catalyst') or {}).get('title') or '').strip()
        if not name or not title:
            continue
        try:
            label = _week_label(week_ending)
        except (TypeError, ValueError):
            break
        company_id = dev.get('company_id')
        return {
            'question': (f'What did {name} announce in the week ending {label}, '
                         f'and what does it change for the company?'),
            'company_id': company_id if isinstance(company_id, int) else None,
            'kind': 'development',
        }
    return {'question': FIRST_QUESTION, 'company_id': None, 'kind': 'default'}


def snapshot_block_html(report, user=None) -> str:
    """The Socrates block for one recipient of the Friday email, in the
    report's own light colours."""
    q = weekly_question(getattr(report, 'data_snapshot', None), report.week_ending)
    href = ask_url(q['question'], CAMPAIGN_SNAPSHOT, q['company_id'])
    heading = 'Ask Socrates about this week' if q['kind'] == 'development' else 'Ask Socrates'
    quota = questions_a_day(user) if user is not None else ''
    quota = f' {quota.capitalize()}, free.' if quota else ''
    return (
        '<div style="background:#faf6ec;border:1px solid #e6d9b8;border-left:3px solid #b8860b;'
        'padding:9px 11px;margin:10px 0 6px 0;font-family:Helvetica,Arial,sans-serif;">'
        '<div style="font-size:11px;font-weight:700;letter-spacing:.06em;'
        f'text-transform:uppercase;color:#8a6508;">{heading}</div>'
        '<div style="font-size:13px;line-height:1.45;color:#1a1a1a;margin-top:5px;">'
        f'&ldquo;{escape(q["question"])}&rdquo;</div>'
        f'<div style="margin-top:8px;"><a href="{escape(href)}" '
        'style="display:inline-block;background:#b8860b;color:#ffffff;font-weight:700;'
        'font-size:13px;text-decoration:none;padding:7px 14px;border-radius:4px;">'
        'Ask Socrates &rarr;</a></div>'
        '<div style="font-size:11px;color:#666666;line-height:1.5;margin-top:6px;">'
        'He answers from the releases and filings on file and shows his sources.'
        f'{quota}</div>'
        '</div>'
    )


def inject_snapshot_block(html: str, block: str) -> str:
    """`html` with the block where the template's marker is. A report stored
    before the marker existed has none and is returned as it is."""
    return SNAPSHOT_MARKER.sub(lambda _m: block, html or '', count=1)


# ---------------------------------------------------------------------------
# The welcome email
# ---------------------------------------------------------------------------

def welcome_box_html(user=None) -> str:
    """Socrates as the welcome email's first box: who he is, and three
    questions, each a link. Built here, not in the template: that file is
    auto-formatted, which mangles a {% for %}."""
    quota = questions_a_day(user) if user is not None else ''
    quota = f' {quota.capitalize()}, free.' if quota else ''
    links = ''.join(
        f'<a href="{escape(ask_url(q["question"], CAMPAIGN_WELCOME, q["company_id"]))}" '
        'style="display:block;border:1px solid #334155;border-radius:8px;padding:10px 14px;'
        'margin:0 0 8px 0;color:#f1f5f9;font-size:14px;line-height:1.5;text-decoration:none;">'
        f'{escape(q["question"])} <span style="color:#d4af37;">&rarr;</span></a>'
        for q in WELCOME_QUESTIONS
    )
    return (
        '<div style="background:#0f172a;border:1px solid #d4af37;border-radius:12px;'
        'padding:18px 20px;margin:0 0 24px 0;">'
        '<div style="color:#d4af37;font-size:15px;font-weight:700;margin-bottom:6px;">'
        'Start with a question for Socrates</div>'
        '<div style="color:#94a3b8;font-size:14px;line-height:1.6;margin-bottom:14px;">'
        'Socrates is the research assistant. He answers in plain English from the filings, '
        'news releases, financings and insider trades on file, and shows his sources.'
        f'{quota} Each of these opens him with the question typed in:</div>'
        f'{links}'
        '</div>'
    )


# ---------------------------------------------------------------------------
# The first-question note
# ---------------------------------------------------------------------------

# WeeklyMailLog.kind of the note; week_ending holds the day it was sent. One
# row per account, ever: the note is sent once.
NOTE_KIND = 'first_question'
# Accounts opened from this day (Toronto) get the note from the daily task.
# Older ones (109 on 2026-11-26) are the owner's one send:
# `manage.py send_first_question_notes --existing --send`.
NOTE_START = date(2026, 11, 27)
# Two days after sign-up; an account the task missed (a day the worker was
# down) is still taken for a week after that, then left alone.
NOTE_AFTER = timedelta(days=2)
NOTE_WINDOW = timedelta(days=9)

NOTE_FROM = 'info@juniorminingintelligence.com'


def note_subject(user) -> str:
    quota = questions_a_day(user)
    if quota:
        return f'You have {quota}. Here is one worth asking.'
    return 'A question worth asking Socrates'


def never_asked(user_ids: Iterable[int]) -> set:
    """The ids among `user_ids` with no Socrates question on any record: the
    lifetime counter, a saved dialogue, or a row of the cost ledger."""
    from .models import SocratesDialogue, SocratesSpend, UserAIUsage

    ids = set(user_ids)
    asked = set(UserAIUsage.objects.filter(user_id__in=ids, total_messages__gt=0)
                .values_list('user_id', flat=True))
    asked |= set(SocratesDialogue.objects.filter(user_id__in=ids)
                 .values_list('user_id', flat=True))
    asked |= set(SocratesSpend.objects.filter(user_id__in=ids, source='chat')
                 .values_list('user_id', flat=True))
    return ids - asked


def note_candidates(now=None, existing: bool = False) -> List:
    """The accounts the note would go to now, oldest first.

    Reader accounts (active, not staff) with an address, whose Friday email
    is still on (an account that unsubscribed from the one email we send by
    default is not sent another), at least two days old, that have never
    asked and were never sent the note. `existing` False: opened on or after
    NOTE_START and within the catch-up window. True: opened before it."""
    from .models import User
    from .models.users import WeeklyMailLog

    now = now or timezone.now()
    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(NOTE_START, datetime.min.time()), tz)
    users = (User.objects.filter(is_active=True, is_staff=False, is_superuser=False,
                                 email_weekly_industry_report_enabled=True,
                                 date_joined__lte=now - NOTE_AFTER)
             .exclude(email='').order_by('date_joined', 'id'))
    if existing:
        users = users.filter(date_joined__lt=start)
    else:
        users = users.filter(date_joined__gte=max(start, now - NOTE_WINDOW))
    users = list(users)
    ids = [u.id for u in users]
    sent = set(WeeklyMailLog.objects.filter(kind=NOTE_KIND, user_id__in=ids)
               .values_list('user_id', flat=True))
    fresh = never_asked(ids)
    return [u for u in users if u.id in fresh and u.id not in sent]


def note_html(user, unsubscribe_url: str, postal_address: str) -> str:
    """The note: who Socrates is in two sentences, one question, one button.
    Dark, inline-styled, as the Saturday briefing and the alerts digest."""
    first_name = (getattr(user, 'first_name', '') or '').strip().split(' ')[0]
    greeting = f'Hi {escape(first_name)},' if first_name else 'Hello,'
    quota = questions_a_day(user)
    opening = (
        f'Your Junior Mining Intelligence account comes with {quota} for Socrates, '
        'the research assistant.'
        if quota else
        'Your Junior Mining Intelligence account comes with Socrates, the research assistant.'
    )
    href = escape(ask_url(FIRST_QUESTION, CAMPAIGN_NOTE))
    answers = escape(
        f'{SITE_URL}/ask-socrates/answers?utm_source=email&utm_medium=email'
        f'&utm_campaign={CAMPAIGN_NOTE}'
    )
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
            {opening} He answers from the filings, news releases, financings and
            insider trades on file, and shows his sources.
          </p>
          <p style="color:#cbd5e1;font-size:15px;line-height:1.6;margin:16px 0 0;">
            Here is one worth asking today:
          </p>
        </td></tr>
        <tr><td style="padding:12px 32px 8px;">
          <div style="background:#0f172a;border:1px solid #d4af37;border-radius:12px;
                      padding:16px 18px;">
            <div style="color:#f1f5f9;font-size:16px;line-height:1.5;">
              &ldquo;{escape(FIRST_QUESTION)}&rdquo;
            </div>
            <div style="margin-top:14px;">
              <a href="{href}"
                 style="display:inline-block;background:#d4af37;color:#0f172a;
                        font-weight:700;font-size:14px;text-decoration:none;
                        padding:12px 28px;border-radius:10px;">
                Ask Socrates &rarr;
              </a>
            </div>
          </div>
        </td></tr>
        <tr><td style="padding:8px 32px 28px;">
          <p style="color:#94a3b8;font-size:14px;line-height:1.6;margin:0;">
            Or <a href="{answers}" style="color:#d4af37;">read answers he has
            already given</a>.
          </p>
        </td></tr>
        <tr><td style="padding:20px 32px;background:#0c1322;
                       border-top:1px solid #1e293b;">
          <p style="color:#64748b;font-size:12px;margin:0;line-height:1.6;">
            You are receiving this because you have a Junior Mining Intelligence
            account. It is sent once.<br>
            <a href="{escape(unsubscribe_url)}" style="color:#94a3b8;">Unsubscribe from all emails</a><br>
            Junior Mining Intelligence &middot; jmi.rocks &middot; {escape(postal_address)}
          </p>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body></html>'''


def note_text(user, unsubscribe_url: str, postal_address: str) -> str:
    """The plain-text part, written out: strip_tags of the HTML would lose
    the one link the note exists for."""
    first_name = (getattr(user, 'first_name', '') or '').strip().split(' ')[0]
    quota = questions_a_day(user)
    opening = (
        f'Your Junior Mining Intelligence account comes with {quota} for Socrates, '
        'the research assistant.'
        if quota else
        'Your Junior Mining Intelligence account comes with Socrates, the research assistant.'
    )
    return (
        f"{'Hi ' + first_name + ',' if first_name else 'Hello,'}\n\n"
        f"{opening} He answers from the filings, news releases, financings and "
        f"insider trades on file, and shows his sources.\n\n"
        f"Here is one worth asking today:\n\n"
        f"  \"{FIRST_QUESTION}\"\n\n"
        f"Ask Socrates: {ask_url(FIRST_QUESTION, CAMPAIGN_NOTE)}\n\n"
        f"Answers he has already given: {SITE_URL}/ask-socrates/answers\n\n"
        f"--\n"
        f"You are receiving this because you have a Junior Mining Intelligence "
        f"account. It is sent once.\n"
        f"Unsubscribe from all emails: {unsubscribe_url}\n"
        f"Junior Mining Intelligence (jmi.rocks), {postal_address}\n"
    )


def run_first_question_notes(apply: bool = False, existing: bool = False,
                             limit: Optional[int] = None,
                             report: Optional[Callable[[str], None]] = None,
                             now=None) -> Dict:
    """
    Find (and with `apply`, send and log) the first-question notes due now.
    `report` gets one line per account; the management command passes its
    stdout. Lines carry the account's id, never its address: the beat run's
    go to journald.
    """
    from .email_service import EmailService
    from .models.users import WeeklyMailLog
    from .trading_calendar import today_et
    from .views.dashboard import all_email_token

    say = report or (lambda line: logger.info('[FIRST QUESTION NOTE] %s', line))
    now = now or timezone.now()
    today = today_et()
    users = note_candidates(now=now, existing=existing)
    due = len(users)
    if limit is not None:
        users = users[:max(0, limit)]

    sent = failed = would_send = 0
    try:
        for user in users:
            line = (f"user {user.id} (joined {timezone.localtime(user.date_joined):%Y-%m-%d}, "
                    f"{user.user_type})")
            if not apply:
                would_send += 1
                say(f"would send to {line}")
                continue
            try:
                unsubscribe_url = (f'{SITE_URL}/api/email/unsubscribe/'
                                   f'?token={all_email_token(user)}')
                if EmailService.send_first_question_note(user, unsubscribe_url):
                    # get_or_create: a redelivered task finds the row and the
                    # candidate list above no longer holds this account.
                    WeeklyMailLog.objects.get_or_create(
                        user=user, kind=NOTE_KIND, week_ending=today)
                    sent += 1
                    say(f"sent to {line}")
                else:
                    failed += 1
                    say(f"NOT sent to {line}")
            except SoftTimeLimitExceeded:
                raise
            except Exception as e:  # noqa: BLE001
                logger.exception("First-question note failed for user %s: %s", user.id, e)
                failed += 1
    except SoftTimeLimitExceeded:
        logger.error(f"First-question notes: soft time limit after sent={sent}; "
                     f"the rest go out on the next run")

    result = {'date': today.isoformat(), 'apply': apply, 'existing': existing,
              'due': due, 'sent': sent, 'would_send': would_send, 'failed': failed}
    logger.info("First-question notes: %s", result)
    return result
