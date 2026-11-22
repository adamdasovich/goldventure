"""
Fetch the bodies of releases that have none (core/news_bodies.py).

    manage.py fetch_release_bodies                      # dry run: counts and the head of the list
    manage.py fetch_release_bodies --days 365 --apply   # enqueue the ones that are due (browser on)
    manage.py fetch_release_bodies --company 123 --apply --sync   # fetch inline, no Celery
    manage.py fetch_release_bodies --status             # outcomes by status for the window
    manage.py fetch_release_bodies --days 365 --include-final --limit 2000 --apply
                                                        # every release without a body, whatever its
                                                        # outcome or attempt count (after a fix to the fetch)

Dry run by default. "Without a body" is no text or a stub under 400
characters. Without --include-final only the rows whose retry is due are
taken (news_bodies.retry_due). --sync runs the fetches in this process
(useful on the server for a small set); the browser sources then need the
browser dependencies of the scrape worker, so run it as the service user.

--drip (with --apply) sends each fetch when it is due and stays running
until the last is sent, instead of queueing them all with a countdown: use
it for any run longer than about 90 minutes. Redis gives a reserved task to
the worker a second time after visibility_timeout (2 h), so a fetch queued
with a longer countdown runs twice. Run it under nohup as the service user:

    nohup runuser -u goldventure -- venv/bin/python manage.py fetch_release_bodies \
        --days 3650 --skip-days 365 --include-final --limit 10000 --gap 15 --drip --apply \
        > /root/body_backfill.log 2>&1 &

--skip-days leaves out the newest days of the window. --skip-checked-hours N
leaves out rows a fetch has looked at in the last N hours: the way to start
a stopped backfill again (a reboot ends a --drip run) without redoing the
rows it had reached.

Enqueued fetches are spaced --gap seconds apart overall (4; use 15 for a
run of hundreds that mostly needs the browser: two browser slots, 20-60 s
a walk, and a task that waits five minutes for a slot reads without one)
and HOST_GAP_S apart per host: Solitario's host banned the droplet for a
burst on 2026-11-14.
"""

from collections import Counter
from urllib.parse import urlparse

from django.core.management.base import BaseCommand

from core.news_bodies import BODY_STATUS_LABELS, fetch_and_store_body, missing_body_queryset

HOST_GAP_S = 20


class Command(BaseCommand):
    help = 'Fetch the text of news releases that have none (dry run unless --apply)'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=30)
        parser.add_argument('--limit', type=int, default=300)
        parser.add_argument('--company', type=int)
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--sync', action='store_true', help='Fetch in this process instead of enqueueing')
        parser.add_argument('--no-browser', action='store_true')
        parser.add_argument('--include-final', action='store_true',
                            help='Every release without a body, whatever its last outcome or attempt count')
        parser.add_argument('--status', action='store_true', help='Only print outcomes by status for the window')
        parser.add_argument('--gap', type=int, default=4, help='Seconds between enqueued fetches (default 4)')
        parser.add_argument('--skip-days', type=int, default=0, help='Leave out releases of the newest N days')
        parser.add_argument('--skip-checked-hours', type=int, default=0,
                            help='Leave out rows a fetch has checked in the last N hours (to resume a run)')
        parser.add_argument('--drip', action='store_true',
                            help='Send each fetch when it is due and keep running (for runs over ~90 minutes)')

    def handle(self, *args, **opts):
        from datetime import timedelta
        from django.utils import timezone
        from django.db.models import Count
        from core.models import NewsRelease

        cutoff = timezone.localtime().date() - timedelta(days=opts['days'])
        window = NewsRelease.objects.filter(release_date__gte=cutoff)
        if opts['company']:
            window = window.filter(company_id=opts['company'])
        total = window.count()
        with_text = window.exclude(full_text='').count()
        by_status = Counter(dict(window.order_by().values_list('body_status').annotate(n=Count('id'))))
        self.stdout.write(f'{total} releases since {cutoff}: {with_text} with text ({100 * with_text // max(total, 1)}%)')
        for st, n in sorted(by_status.items(), key=lambda kv: -kv[1]):
            self.stdout.write(f'  {BODY_STATUS_LABELS.get(st, st):<44} {n}')
        if opts['status']:
            return

        qs = missing_body_queryset(days=opts['days'], company_id=opts['company'], include_final=opts['include_final'],
                                   skip_days=opts['skip_days'])
        if opts['skip_checked_hours']:
            from django.db.models import Q
            since = timezone.now() - timedelta(hours=opts['skip_checked_hours'])
            qs = qs.filter(Q(body_checked_at__isnull=True) | Q(body_checked_at__lt=since))
        candidates = list(qs[:opts['limit']])
        self.stdout.write(f'{qs.count()} without a body may be fetched; taking {len(candidates)}')
        for r in candidates[:15]:
            self.stdout.write(f'  {r.release_date} {r.company.name[:26]:<26} [{r.body_status or "new"} x{r.body_attempts}] {r.title[:60]}')
        if not opts['apply']:
            self.stdout.write('Dry run. Re-run with --apply to fetch.')
            return

        allow_browser = not opts['no_browser']
        if opts['sync']:
            outcomes = Counter()
            for r in candidates:
                outcomes[fetch_and_store_body(r, allow_browser=allow_browser)] += 1
            self.stdout.write('Fetched inline: ' + ', '.join(f'{k}={v}' for k, v in outcomes.items()))
            return

        from core.tasks_news_bodies import fetch_release_body_task
        if opts['drip']:
            return self._drip(candidates, allow_browser, opts['include_final'], opts['gap'], fetch_release_body_task)
        host_next, last = {}, 0
        for i, r in enumerate(candidates):
            host = (urlparse(r.url).hostname or '').lower()
            countdown = max(i * opts['gap'], host_next.get(host, 0))
            host_next[host] = countdown + HOST_GAP_S
            last = max(last, countdown)
            fetch_release_body_task.apply_async(
                args=[r.id], kwargs={'allow_browser': allow_browser, 'force': opts['include_final']},
                countdown=countdown,
            )
        self.stdout.write(f'Enqueued {len(candidates)} fetches on the scrape queue; the last starts in '
                          f'{last // 60} min ({HOST_GAP_S} s apart per host).')

    def _drip(self, candidates, allow_browser, force, gap, task):
        """Send one fetch every `gap` seconds, none to a host inside
        HOST_GAP_S of its last, until all are sent."""
        import time
        from collections import deque
        pending = deque((r.id, (urlparse(r.url).hostname or '').lower()) for r in candidates)
        host_last, sent, started = {}, 0, time.monotonic()
        while pending:
            now = time.monotonic()
            for _ in range(len(pending)):
                release_id, host = pending[0]
                if now - host_last.get(host, -HOST_GAP_S) >= HOST_GAP_S:
                    pending.popleft()
                    task.apply_async(args=[release_id], kwargs={'allow_browser': allow_browser, 'force': force})
                    host_last[host] = now
                    sent += 1
                    if sent % 50 == 0:
                        self.stdout.write(f'sent {sent}, {len(pending)} to go, '
                                          f'{(time.monotonic() - started) / 60:.0f} min')
                        self.stdout.flush()
                    break
                pending.rotate(-1)
            time.sleep(gap)
        self.stdout.write(f'Sent {sent} fetches in {(time.monotonic() - started) / 60:.0f} min.')
