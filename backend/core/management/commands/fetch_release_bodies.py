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

        qs = missing_body_queryset(days=opts['days'], company_id=opts['company'], include_final=opts['include_final'])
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
