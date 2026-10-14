"""
Fetch the bodies of releases that have none (core/news_bodies.py).

    manage.py fetch_release_bodies                      # dry run: counts and the head of the list
    manage.py fetch_release_bodies --days 365 --apply   # enqueue them (browser fallback on)
    manage.py fetch_release_bodies --company 123 --apply --sync   # fetch inline, no Celery
    manage.py fetch_release_bodies --status             # outcomes by status for the window

Dry run by default. --sync runs the fetches in this process (useful on the
server for a small set); the browser fallback then needs the browser
dependencies of the scrape worker, so --sync is best with --no-browser.
"""

from collections import Counter

from django.core.management.base import BaseCommand

from core.news_bodies import BODY_STATUS_LABELS, fetch_and_store_body, missing_body_queryset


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
                            help='Retry releases whose last outcome was final (not found, template, unsafe)')
        parser.add_argument('--status', action='store_true', help='Only print outcomes by status for the window')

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
            self.stdout.write(f'  {BODY_STATUS_LABELS.get(st, st):<28} {n}')
        if opts['status']:
            return

        qs = missing_body_queryset(days=opts['days'], company_id=opts['company'], include_final=opts['include_final'])
        candidates = list(qs[:opts['limit']])
        self.stdout.write(f'{qs.count()} without text may be fetched; taking {len(candidates)}')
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
        for i, r in enumerate(candidates):
            fetch_release_body_task.apply_async(
                args=[r.id], kwargs={'allow_browser': allow_browser, 'force': opts['include_final']},
                countdown=i * 4,
            )
        self.stdout.write(f'Enqueued {len(candidates)} fetches on the scrape queue (one every 4 s).')
