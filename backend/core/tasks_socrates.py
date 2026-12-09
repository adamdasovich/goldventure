"""Ask Socrates on a schedule.

- Weekly quality report (core/socrates_quality.py): Monday 7:30 AM ET on the
  default queue, mailed to the superusers and written to the log.
- Recurring questions ("Ask this every Saturday"): Saturday 6:00 AM ET on the
  scrape queue, each recurring dialogue's first question asked again so the
  8:00 AM Saturday briefing email can carry the answer. See
  run_recurring_socrates_questions_task.
"""

from __future__ import annotations

import logging
import time
from collections import Counter
from datetime import datetime, timedelta
from datetime import time as dtime
from typing import Dict, List, Optional

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded

logger = logging.getLogger(__name__)

# The user turn of a scheduled re-ask carries this mode (SocratesTurn.mode),
# so the email, the Agora (mode='' only) and the page can tell it apart from
# a question the reader typed.
RECURRING_MODE = 'recurring'
# Safety cap per run. At ~30 s an answer, more than ~100 do not fit the
# budget below, which stops the run in time.
MAX_RECURRING_PER_RUN = 200
# Wall clock for the questions of one run: 6:00 + 50 min ends before the
# 7:00 AM company-news scrape takes the same scrape queue, and well before
# the 8:00 AM Saturday briefing email reads the answers. What is left over
# is not asked (and not charged) this week; the oldest-run dialogues go
# first next time.
RECURRING_RUN_BUDGET_S = 50 * 60
# And a fixed end for the beat run, whenever it got a worker: ten minutes
# before the 8:00 AM Saturday email reads the answers.
RECURRING_DEADLINE = dtime(7, 50)
# Provider errors in a row (busy, rate limit) before the run stops: the
# rest would fail the same way, and each was a reserved question given back.
MAX_CONSECUTIVE_API_ERRORS = 3
# The Claude client for a re-ask: a timeout per request (one tool round) and
# one retry, instead of the SDK's 10 minutes and two. A round may run to the
# answer ceiling, client_optimized.ANSWER_MAX_TOKENS (16,000 since
# 2026-11-22, thinking and text together), and a blocking request arrives
# whole: ~230 s at the ~70 tokens a second measured on 2026-10-01
# (management_extraction.API_TIMEOUT_S is sized the same way). Until
# 2026-11-23 this was 90 s, sized for the old 2,000-token ceiling, and a long
# re-ask timed out twice, was billed twice and counted towards the stop
# above. A hung API now costs at most two timeouts, ten minutes, a dialogue:
# the stop above comes within the 50-minute budget, and a dialogue begun
# just before the 7:50 deadline has ended by 8:00. Keep it at or above
# ANSWER_MAX_TOKENS / 70 (tests_socrates_answer_ceiling checks).
# web_tools: no web search on an unattended re-ask, even when
# SOCRATES_WEB_TOOLS is on (client_optimized.WEB_TOOLS): a scheduled run
# would spend search fees with no reader there to want them.
# source: labels the cost row (core/socrates_costs.py) as a re-ask.
RECURRING_REQUEST_TIMEOUT_S = 300.0
RECURRING_CLIENT_OPTIONS = {'timeout': RECURRING_REQUEST_TIMEOUT_S, 'max_retries': 1, 'web_tools': False,
                            'source': 'recurring'}


@shared_task(queue='default', soft_time_limit=60, time_limit=90, ignore_result=True)
def label_socrates_turn_task(turn_id: int) -> str:
    """Jev's reading of a saved answer (core.socrates_quality.jev_answer_labels,
    2026-12-08): stored on the turn, and `negative` set from its outcome.
    Queued on commit by the save; a turn already labelled is left alone."""
    from core.models import SocratesTurn
    from core.socrates_quality import jev_answer_labels, negative_from
    turn = SocratesTurn.objects.filter(id=turn_id, role='assistant', jev_labels__isnull=True).first()
    if turn is None:
        return 'skipped'
    question = (SocratesTurn.objects.filter(dialogue_id=turn.dialogue_id, role='user', created_at__lte=turn.created_at)
                .order_by('-created_at', '-id').values_list('content', flat=True).first() or '')
    labels = jev_answer_labels(question, turn.content or '')
    if labels is None:
        return 'no answer'
    SocratesTurn.objects.filter(id=turn.id, jev_labels__isnull=True).update(
        jev_labels=labels, negative=negative_from(labels, turn.content or ''))
    return labels['outcome']


@shared_task(queue='default', soft_time_limit=300, time_limit=360)
def socrates_quality_report_task(days: int = 7, send: bool = True) -> dict:
    from core.notifications import _deliver
    from core.socrates_quality import quality_stats, render_report, report_recipients

    stats = quality_stats(days=days)
    text = render_report(stats)
    logger.info('[SOCRATES QUALITY]\n%s', text)
    sent = []
    if send:
        # The growth reading of the day, kept (core/growth_cohorts.record):
        # the returning-watchers count cannot be worked out later.
        from core.growth_cohorts import record as record_growth
        record_growth(stats.get('growth'))
        subject = (f"Ask Socrates: {stats['answers']} answers, {stats['negative_answers']} negative, "
                   f"{stats['avg_duration_ms'] / 1000:.0f} s average")
        week = (stats.get('costs') or {}).get('last_7_days')
        if week:
            subject += f", ${week['cost']:.2f} (web ${week['web_cost']:.2f})"
        html = '<pre style="font: 13px/1.4 monospace">' + text.replace('<', '&lt;') + '</pre>'
        for email in report_recipients():
            try:
                _deliver(subject, text, html, email)
                sent.append(email)
            except Exception:  # noqa: BLE001
                logger.exception('[SOCRATES QUALITY] could not mail %s', email)
    return {'answers': stats['answers'], 'negative': stats['negative_answers'], 'sent': sent}


# --------------------------------------------------------------------------
# Recurring questions ("Ask this every Saturday")
# --------------------------------------------------------------------------

class _BillingPaused(Exception):
    """The Anthropic account is out of credit: every further question would
    fail the same way, so the run stops (claude_integration.billing has
    already logged it and mailed the alert)."""


def recurring_week_start(now: Optional[datetime] = None) -> datetime:
    """Monday 00:00 in Toronto (settings.TIME_ZONE) of the current week, as
    an aware datetime. A dialogue whose recurring_last_run_at is at or after
    it has had this week's question. ``now`` is for tests."""
    from django.utils import timezone

    from core.trading_calendar import today_et
    tz = timezone.get_default_timezone()
    today = timezone.localtime(now, tz).date() if now else today_et()
    monday = today - timedelta(days=today.weekday())
    return datetime.combine(monday, dtime.min, tzinfo=tz)


def due_recurring_dialogues(limit: int = MAX_RECURRING_PER_RUN, dialogue_id: Optional[int] = None,
                            week_start: Optional[datetime] = None) -> list:
    """Recurring dialogues of active users not yet asked this week, the
    longest-waiting first (never run, then oldest run), at most ``limit``."""
    from django.db.models import F, Q

    from core.models import SocratesDialogue
    week_start = week_start or recurring_week_start()
    qs = (SocratesDialogue.objects
          # A published dialogue too, since 2026-11-23: its public page shows
          # the turns up to `published_at`, so the re-ask's answer is the
          # reader's and stays off the page (core/socrates_publishing.py).
          .filter(recurring_weekly=True, user__is_active=True)
          .filter(Q(recurring_last_run_at__isnull=True) | Q(recurring_last_run_at__lt=week_start))
          .select_related('user', 'company')
          .order_by(F('recurring_last_run_at').asc(nulls_first=True), 'id'))
    if dialogue_id:
        qs = qs.filter(pk=dialogue_id)
    return list(qs[:max(0, min(int(limit), MAX_RECURRING_PER_RUN))])


def first_question(dialogue) -> Optional[str]:
    """The question a recurring dialogue asks again: its first user turn."""
    turn = (dialogue.turns.filter(role='user').exclude(mode='cross_examine')
            .order_by('id').values_list('content', flat=True).first())
    return turn.strip() if turn and turn.strip() else None


def ask_recurring(dialogue, week_start: datetime) -> str:
    """
    Ask one recurring dialogue's first question again and append the
    exchange to it. Returns the outcome: 'answered', 'unsaved' (answered
    and charged, but the turns could not be saved), 'taken' (another run
    claimed it, or the owner switched it off), 'no_question', 'refused'
    (the stored question fails today's length or injection check), 'cap'
    (the owner's questions for the day are used), 'api_error', 'error'.
    Raises _BillingPaused when the account is out of credit.

    The dialogue is claimed for the week (recurring_last_run_at) before the
    model is called, with a conditional UPDATE, so two runs (the beat and a
    manual --apply, or a redelivery after a restart) cannot both ask it.
    A question that produced no answer gives the claim back, and
    answer_question gives back the reserved question; one cut by the task's
    soft time limit keeps the claim, its requests being billed already.
    """
    import anthropic
    from django.db.models import Q
    from django.utils import timezone

    from claude_integration import billing
    from core.models import SocratesDialogue
    from core.views.ai_chat import (
        MAX_CHAT_MESSAGE_CHARS, AnsweredButNotSaved, StoppedAfterAnswer, answer_question,
        get_or_create_ai_usage,
    )
    from mcp_servers.data_filter import check_prompt_injection

    question = first_question(dialogue)
    if not question:
        return 'no_question'
    # The question passed these checks when it was typed; the patterns may
    # have grown since, and a scheduled run must not be the way around them.
    if len(question) > MAX_CHAT_MESSAGE_CHARS or not check_prompt_injection(question)[0]:
        return 'refused'

    claimed_at = timezone.now()
    previous = dialogue.recurring_last_run_at
    claimed = (SocratesDialogue.objects
               .filter(pk=dialogue.pk, recurring_weekly=True)
               .filter(Q(recurring_last_run_at__isnull=True) | Q(recurring_last_run_at__lt=week_start))
               .update(recurring_last_run_at=claimed_at))
    if not claimed:
        return 'taken'

    def unclaim():
        SocratesDialogue.objects.filter(pk=dialogue.pk, recurring_last_run_at=claimed_at).update(
            recurring_last_run_at=previous)

    user = dialogue.user
    # Counted like a question the owner typed: one of the day's messages,
    # taken atomically; a day already used up is skipped, not overdrawn.
    usage = get_or_create_ai_usage(user)
    reserved, _limit_error = usage.try_reserve_message()
    if not reserved:
        unclaim()
        return 'cap'

    tag = f'socrates_recurring[{dialogue.pk}]'
    try:
        result = answer_question(
            user, question, usage=usage, company=dialogue.company, log_tag=tag,
            options={'mode': RECURRING_MODE, 'dialogue_id': dialogue.pk, 'save': True},
            client_options=RECURRING_CLIENT_OPTIONS,
        )
    except AnsweredButNotSaved:
        # The claim stays: the model answered and the question was charged,
        # and asking again (the next run, a manual --apply) would charge it
        # a second time.
        logger.exception('[SOCRATES RECURRING] dialogue %s: answered but not saved', dialogue.pk)
        return 'unsaved'
    except StoppedAfterAnswer:
        # The soft limit fired while the answer was being saved: the model
        # call is billed, so the claim stays for the same reason as above.
        logger.warning('[SOCRATES RECURRING] dialogue %s: soft time limit after the answer; not asked again',
                       dialogue.pk)
        raise
    except SoftTimeLimitExceeded:
        # The claim stays (2026-11-28): the soft limit fired while the answer
        # was underway, so its requests so far are billed, and giving the
        # week back let a manual --apply or a redelivery the same week ask
        # and bill the whole answer again. The dialogue misses this week's
        # answer instead; the run's summary line says it stopped here.
        logger.warning('[SOCRATES RECURRING] dialogue %s: soft time limit during the answer; '
                       'kept for the week, not asked again', dialogue.pk)
        raise
    except anthropic.APIStatusError as e:
        unclaim()
        if billing.notice(tag, e, user_id=user.pk):
            raise _BillingPaused() from e
        logger.warning('[SOCRATES RECURRING] dialogue %s: API error %s', dialogue.pk, e.status_code)
        return 'api_error'
    except anthropic.APIConnectionError as e:
        # Network failures and timeouts (APITimeoutError is a subclass):
        # counted as API errors so an outage trips the run's stop after
        # MAX_CONSECUTIVE_API_ERRORS instead of grinding through the list.
        unclaim()
        logger.warning('[SOCRATES RECURRING] dialogue %s: connection error %s', dialogue.pk, type(e).__name__)
        return 'api_error'
    except Exception:  # noqa: BLE001
        unclaim()
        logger.exception('[SOCRATES RECURRING] dialogue %s failed', dialogue.pk)
        return 'error'

    if not result.get('dialogue'):
        # The claim stays: the question was answered and charged, and
        # asking again would charge it twice.
        logger.warning('[SOCRATES RECURRING] dialogue %s: answered but the turns were not saved', dialogue.pk)
        return 'unsaved'
    return 'answered'


def last_saturday_start() -> datetime:
    """00:00 Toronto on the most recent Saturday (today if it is one), the
    day the weekly re-ask runs and the briefing email goes out."""
    from django.utils import timezone

    from core.trading_calendar import today_et
    today = today_et()
    saturday = today - timedelta(days=(today.weekday() - 5) % 7)
    return datetime.combine(saturday, dtime.min, tzinfo=timezone.get_default_timezone())


def recurring_deadline() -> datetime:
    """Today's RECURRING_DEADLINE in Toronto, as an aware datetime."""
    from django.utils import timezone

    from core.trading_calendar import today_et
    tz = timezone.get_default_timezone()
    return datetime.combine(today_et(), RECURRING_DEADLINE, tzinfo=tz)


def run_recurring_questions(limit: int = MAX_RECURRING_PER_RUN, dialogue_id: Optional[int] = None,
                            budget_s: float = RECURRING_RUN_BUDGET_S,
                            deadline: Optional[datetime] = None) -> Dict:
    """Ask every due recurring dialogue once, in series, within the budget
    and before ``deadline`` (the beat run passes 7:50 AM; a manual run has
    none). Stops on the billing pause, on MAX_CONSECUTIVE_API_ERRORS
    provider errors in a row, on the time budget, the deadline or the
    task's soft time limit. Writes one summary line to the log and returns
    the counts."""
    from django.utils import timezone

    started = time.monotonic()
    week_start = recurring_week_start()
    due = due_recurring_dialogues(limit=limit, dialogue_id=dialogue_id, week_start=week_start)
    counts: Counter = Counter()
    stopped = ''
    api_errors_in_row = 0
    asked = 0
    for dialogue in due:
        if time.monotonic() - started > budget_s:
            stopped = 'time budget'
            break
        if deadline is not None and timezone.now() >= deadline:
            stopped = f'past the {deadline.strftime("%H:%M")} deadline'
            break
        asked += 1
        try:
            outcome = ask_recurring(dialogue, week_start)
        except _BillingPaused:
            counts['billing_paused'] += 1
            stopped = 'billing paused'
            break
        except SoftTimeLimitExceeded:
            stopped = 'soft time limit'
            break
        counts[outcome] += 1
        api_errors_in_row = api_errors_in_row + 1 if outcome == 'api_error' else 0
        if api_errors_in_row >= MAX_CONSECUTIVE_API_ERRORS:
            stopped = f'{api_errors_in_row} API errors in a row'
            break
    not_reached = len(due) - asked
    elapsed = time.monotonic() - started
    logger.info(
        '[SOCRATES RECURRING] week of %s: %d due, %d answered, %s; %d not reached%s; %.0f s',
        week_start.date().isoformat(), len(due), counts['answered'],
        ', '.join(f'{k} {v}' for k, v in sorted(counts.items()) if k != 'answered') or 'no other outcomes',
        not_reached, f' (stopped: {stopped})' if stopped else '', elapsed,
    )
    return {'week_start': week_start.isoformat(), 'due': len(due), 'outcomes': dict(counts),
            'not_reached': not_reached, 'stopped': stopped or None, 'seconds': round(elapsed)}


@shared_task(queue='scrape', soft_time_limit=RECURRING_RUN_BUDGET_S + 600,
             time_limit=RECURRING_RUN_BUDGET_S + 900)
def run_recurring_socrates_questions_task(limit: int = MAX_RECURRING_PER_RUN) -> Dict:
    """
    "Ask this every Saturday": Saturday 6:00 AM ET (CELERY_BEAT_SCHEDULE), two
    hours before the 8:00 AM watchlist briefing email.

    For each SocratesDialogue with recurring_weekly=True whose owner is
    active and which has not run this Toronto week: its first user question
    is asked again through the chat's own pipeline (core.views.ai_chat.
    answer_question: the same tools, sources, company scope and quota),
    counted as one of that day's questions (skipped if the day's cap is
    used), and the exchange is appended to the dialogue. Idempotent per week
    (recurring_last_run_at).

    On the scrape queue, not default with the quality report: an answer can
    build the RAG manager (documents_search, people_search_person; ~780 MB
    with the torch import), which does not fit under celery-worker's 850M
    MemoryMax. The scrape worker already carries that import.

    Contract with the Saturday briefing email (read with recurring_answers()):
    the re-ask is a user turn with mode RECURRING_MODE ('recurring') and the
    answer is the assistant turn right after it, with the answer text (the
    follow-up line removed) in ``content``, the Evidence rows in
    ``sources``, the follow-up question in ``follow_up``, and an ordinary
    ``created_at``. A dialogue answered this week has both turns created at
    or after recurring_week_start() (Monday 00:00 Toronto). A dialogue the
    run did not reach, or whose owner had no question left, has none.

    The run stops at RECURRING_DEADLINE (7:50 AM) whenever it started: the
    scrape queue can still be busy with the night's hunts at 6:00, and an
    answer finished after the 8:00 AM email would not be mailed that week.
    """
    return run_recurring_questions(limit=limit, deadline=recurring_deadline())


def recurring_answers(user, since: Optional[datetime] = None) -> List[Dict]:
    """
    This week's recurring answers for one user, for the Saturday email: one
    row per recurring dialogue answered since ``since`` (default: 00:00 on
    the most recent Saturday, Toronto, today included). A briefing re-run
    later in the week still finds that Saturday's answers (a since-Monday
    window lost them), and an answer from an earlier Saturday is never
    mailed again as this week's when this week's re-ask was skipped (a
    rolling seven days did that). The newest re-ask's answer; a turn the
    reader typed in the same dialogue is not mistaken for it: the answer is
    the assistant turn that follows the 'recurring' user turn. An answer the
    model never wrote (blank, or the client's "I ran out of room" stand-in)
    is left out, as a blank one always was.
    """
    from core.models import SocratesDialogue
    from core.socrates_publishing import answer_unwritten
    since = since or last_saturday_start()
    rows = []
    for d in (SocratesDialogue.objects.filter(user=user, recurring_weekly=True)
              .select_related('company').order_by('id')):
        asked = (d.turns.filter(role='user', mode=RECURRING_MODE, created_at__gte=since)
                 .order_by('-id').first())
        if asked is None:
            continue
        answer = d.turns.filter(role='assistant', id__gt=asked.id).order_by('id').first()
        if answer is None or answer_unwritten(answer):
            continue
        rows.append({
            'dialogue_id': d.pk,
            'title': d.title,
            'company': d.company.name if d.company_id else None,
            'question': asked.content,
            'answer': answer.content,
            'follow_up': answer.follow_up or None,
            'sources': answer.sources or [],
            'partial': answer.partial,
            'answered_at': answer.created_at,
            'url': f'/ask-socrates?dialogue={d.pk}',
        })
    return rows


# ---------------------------------------------------------------------------
# The first-question note (core/socrates_emails.py)
# ---------------------------------------------------------------------------

@shared_task(queue='default', soft_time_limit=540, time_limit=600)
def send_first_question_notes_task() -> Dict:
    """Beat, 10:15 AM ET daily, `default` queue: the one-time note about
    Socrates to accounts opened two days ago that have not asked him
    anything. A handful a week; each send is logged, so a redelivery mails
    nobody twice. Accounts older than socrates_emails.NOTE_START are not
    this task's: `manage.py send_first_question_notes --existing`."""
    from core.socrates_emails import run_first_question_notes
    return run_first_question_notes(apply=True)


# ---------------------------------------------------------------------------
# The reminder a reader at the cap asks for (core/socrates_cap.py)
# ---------------------------------------------------------------------------

@shared_task(queue='default', soft_time_limit=540, time_limit=600)
def send_cap_reminders_task() -> Dict:
    """Beat, 7:30 AM ET daily, `default` queue: "your questions are back",
    to each reader who pressed "Email me when I can ask again" the day
    before, with the question that was kept for them. One or two a week at
    the traffic of November 2026. A row is claimed before its email is
    sent, so a redelivery mails nobody twice; a reader who has already
    asked that morning gets nothing."""
    from core.socrates_cap import run_cap_reminders
    return run_cap_reminders(apply=True)
