"""
Repair the URL of releases whose page was 'not found' (core/news_bodies.py).

    manage.py repair_release_urls                   # dry run: which alternates answer
    manage.py repair_release_urls --days 200 --apply   # store the body at the working URL
    manage.py repair_release_urls --company 123 --apply

Most 'not found' rows are the crawl's own mis-resolved links (/<slug> for
/news/<slug>, a bare host that now redirects to www). The dry run fetches
each row's alternates and prints the first that serves the release; --apply
runs fetch_and_store_body, which now repairs the URL itself and stores the
body. Reads only in the dry run; both forms fetch pages.
"""
from collections import Counter

from django.core.management.base import BaseCommand

from core.news_bodies import alternate_urls, fetch_and_store_body


class Command(BaseCommand):
    help = "Find a working URL for 'not found' releases and store their bodies (dry run unless --apply)"

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=200)
        parser.add_argument('--limit', type=int, default=400)
        parser.add_argument('--company', type=int)
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **opts):
        from datetime import timedelta
        from django.utils import timezone
        from core.models import NewsRelease
        from core.financing_extraction import ExtractionError, fetch_release_text
        from mcp_servers.news_content_processor import NewsContentProcessor

        cutoff = timezone.localtime().date() - timedelta(days=opts['days'])
        qs = (NewsRelease.objects.filter(full_text='', body_status='not_found', release_date__gte=cutoff)
              .exclude(url='').select_related('company').order_by('-release_date', '-id'))
        if opts['company']:
            qs = qs.filter(company_id=opts['company'])
        rows = list(qs[:opts['limit']])
        self.stdout.write(f"{qs.count()} 'not found' releases since {cutoff}; taking {len(rows)}")
        if opts['apply']:
            outcomes = Counter()
            for r in rows:
                outcomes[fetch_and_store_body(r, allow_browser=False, count_attempt=False)] += 1
            self.stdout.write('Outcomes: ' + ', '.join(f'{k}={v}' for k, v in sorted(outcomes.items())))
            return
        processor = NewsContentProcessor()
        found = 0
        for r in rows:
            hit = None
            for alt in alternate_urls(r):
                try:
                    text = fetch_release_text(alt)
                except (ExtractionError, Exception):
                    continue
                if processor._body_rejection('news_release', r.id, r.company, r.title, text) is None:
                    hit = alt
                    break
            if hit:
                found += 1
            self.stdout.write(f"  {r.release_date} {r.company.name[:24]:<24} {r.title[:50]:<50} -> {hit or 'no alternate'}")
        self.stdout.write(f'Dry run: {found} of {len(rows)} have a working alternate. Re-run with --apply to store.')
