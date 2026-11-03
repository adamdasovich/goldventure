"""
"Ask this every Saturday" by hand (core/tasks_socrates.py).

    manage.py run_recurring_socrates                    # dry run: what would be asked, quota, cost
    manage.py run_recurring_socrates --dialogue 123     # dry run for one dialogue
    manage.py run_recurring_socrates --apply            # ask them now, in this process (billable)
    manage.py run_recurring_socrates --dialogue 123 --apply

Dry run by default, and the dry run never calls the model. --apply runs the
same function the Saturday 6:00 AM beat task runs, synchronously: the same
week idempotency (a dialogue already asked this Toronto week is skipped),
the same daily cap per owner, the same 50-minute budget. Run it as the
service user so nothing it writes is root-owned:
`runuser -u goldventure -- venv/bin/python manage.py run_recurring_socrates`.
"""

from datetime import timedelta

from django.core.management.base import BaseCommand

# List price of the assistant's model (claude-sonnet-5) per million tokens,
# input and output. SocratesTurn.input_tokens counts every prompt token,
# cache reads (a tenth of this price) and writes (a quarter more) included,
# so the estimate is a rough figure, not a bill.
PRICE_PER_MTOK = (2.0, 10.0)
TOKEN_HISTORY_DAYS = 30


def _message_limit(user, usage, chat_limit_for):
    """The daily message limit try_reserve_message will enforce for `user`,
    worked out as views.ai_chat.get_or_create_ai_usage sets it, without
    writing: the subscription's limit, else the free tier's, except that a
    superuser without a subscription keeps the usage row's own limit (or
    the model default for a new row). 0 means unlimited."""
    from core.models import PlatformSubscription, UserAIUsage

    sub = PlatformSubscription.objects.filter(user=user).first()
    if sub is not None:
        return sub.daily_chat_limit
    if not user.is_superuser:
        return chat_limit_for(user)
    if usage is not None:
        return usage.daily_message_limit
    return UserAIUsage._meta.get_field('daily_message_limit').default


class Command(BaseCommand):
    help = 'Ask the recurring Socrates questions due this week (dry run unless --apply)'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Ask them now (calls the model; billable)')
        parser.add_argument('--dialogue', type=int, help='Only this dialogue id')
        parser.add_argument('--limit', type=int, help='At most this many dialogues (cap 200)')

    def handle(self, *args, **opts):
        from core.tasks_socrates import (
            MAX_RECURRING_PER_RUN, RECURRING_RUN_BUDGET_S, due_recurring_dialogues,
            recurring_week_start, run_recurring_questions,
        )

        limit = min(opts['limit'] or MAX_RECURRING_PER_RUN, MAX_RECURRING_PER_RUN)
        week_start = recurring_week_start()
        due = due_recurring_dialogues(limit=limit, dialogue_id=opts['dialogue'], week_start=week_start)
        self.stdout.write(f'Week of {week_start.date().isoformat()}: {len(due)} recurring dialogue(s) not yet '
                          f'asked this week (cap {limit}, budget {RECURRING_RUN_BUDGET_S // 60} min).')

        if opts['apply']:
            if not due:
                self.stdout.write('Nothing to ask.')
                return
            result = run_recurring_questions(limit=limit, dialogue_id=opts['dialogue'])
            self.stdout.write(f"Done in {result['seconds']} s: {result['outcomes'] or 'no outcomes'}; "
                              f"{result['not_reached']} not reached"
                              + (f"; stopped: {result['stopped']}" if result['stopped'] else ''))
            return

        self._dry_run(due)

    def _dry_run(self, due):
        from collections import defaultdict

        from django.db.models import Avg
        from django.utils import timezone

        from core.entitlements import chat_limit_for
        from core.models import SocratesTurn, UserAIUsage
        from core.tasks_socrates import first_question

        if not due:
            return
        since = timezone.now() - timedelta(days=TOKEN_HISTORY_DAYS)
        avg = (SocratesTurn.objects
               .filter(role='assistant', created_at__gte=since, input_tokens__isnull=False)
               .aggregate(i=Avg('input_tokens'), o=Avg('output_tokens')))
        avg_in, avg_out = avg['i'], avg['o'] or 0

        # Today's counters, read without reserving or creating anything. The
        # beat run sees Saturday's counters, which reset at midnight Toronto.
        today = timezone.localdate()
        left = {}
        for d in due:
            u = d.user
            if u.pk in left:
                continue
            usage = UserAIUsage.objects.filter(user=u).first()
            used = usage.messages_today if usage and usage.last_reset_date >= today else 0
            limit = _message_limit(u, usage, chat_limit_for)
            left[u.pk] = (None if limit == 0 else max(0, limit - used), limit, used)

        taken = defaultdict(int)
        would_run = 0
        tokens_in = tokens_out = 0
        unknown_cost = 0
        for d in due:
            u = d.user
            remaining, limit, used = left[u.pk]
            fits = remaining is None or taken[u.pk] < remaining
            if fits:
                taken[u.pk] += 1
                would_run += 1
                last = (SocratesTurn.objects.filter(dialogue=d, role='assistant', input_tokens__isnull=False)
                        .order_by('-id').values('input_tokens', 'output_tokens').first())
                if last:
                    tokens_in += last['input_tokens'] or 0
                    tokens_out += last['output_tokens'] or 0
                elif avg_in is not None:
                    tokens_in += avg_in
                    tokens_out += avg_out
                else:
                    unknown_cost += 1
            quota = ('unlimited' if remaining is None
                     else f'{used}/{limit} used today, {remaining} left')
            question = first_question(d) or '(no question)'
            self.stdout.write(
                f"  #{d.pk:<6} {u.username[:20]:<20} "
                f"{(d.company.name if d.company_id else 'unscoped')[:24]:<24} "
                f"last run {d.recurring_last_run_at.date().isoformat() if d.recurring_last_run_at else 'never':<10} "
                f"[{quota}]{'' if fits else ' SKIP: no question left'}\n"
                f"          Q: {question[:110]}"
            )

        cost = tokens_in * PRICE_PER_MTOK[0] / 1e6 + tokens_out * PRICE_PER_MTOK[1] / 1e6
        self.stdout.write(
            f'{would_run} of {len(due)} would be asked on today\'s quota. '
            f'Estimated ~{int(tokens_in):,} prompt / ~{int(tokens_out):,} output tokens, ~${cost:.2f} '
            f'(each dialogue\'s last answer, else the {TOKEN_HISTORY_DAYS}-day average; every prompt token '
            f'at the uncached price, so cache reads make the real figure lower).'
            + (f' {unknown_cost} with no token history to estimate from.' if unknown_cost else '')
        )
        self.stdout.write('Dry run. Re-run with --apply to ask them now.')
