"""
A service company's or dealer's own news or blog posts (core/service_releases.py).

    python manage.py crawl_service_releases --provider 60                  # dry run: what it finds
    python manage.py crawl_service_releases --provider 60 --apply
    python manage.py crawl_service_releases --provider 60 --news-url https://www.example.com/blog --apply
    python manage.py crawl_service_releases --all --apply                  # every published firm with a website

Plain HTTP and the site's feed; --no-browser skips the issuer crawler, the
last fallback, which starts Chromium.
"""

from django.core.management.base import BaseCommand, CommandError

from core.models.services import ServiceProvider
from core.service_releases import DEFAULT_MONTHS, crawl, summary_line


class Command(BaseCommand):
    help = "Store service firms' own news or blog posts (dry run by default)"

    def add_arguments(self, parser):
        parser.add_argument('--provider', type=int, action='append', default=None)
        parser.add_argument('--all', action='store_true')
        parser.add_argument('--months', type=int, default=DEFAULT_MONTHS)
        parser.add_argument('--news-url', default='', help='With one --provider: set its news page first')
        parser.add_argument('--no-browser', action='store_true')
        parser.add_argument('--apply', action='store_true', help='Write (default: dry run)')

    def handle(self, *args, **opts):
        if opts['all']:
            firms = list(ServiceProvider.objects.filter(is_active=True, is_deleted=False,
                                                        status__in=ServiceProvider.PUBLIC_STATUSES)
                         .exclude(website=''))
        elif opts['provider']:
            firms = list(ServiceProvider.objects.filter(id__in=opts['provider'], is_deleted=False))
        else:
            raise CommandError('Give --provider ID or --all')
        if opts['news_url']:
            if len(firms) != 1:
                raise CommandError('--news-url needs exactly one --provider')
            firms[0].news_url = opts['news_url']
            if opts['apply']:
                firms[0].save(update_fields=['news_url', 'updated_at'])
        for p in firms:
            s = crawl(p, months=opts['months'], apply=opts['apply'], browser=not opts['no_browser'])
            self.stdout.write(f'{p.name} (id {p.id}): {summary_line(s)}; news page {s["news_url"] or "none found"}')
            for post in s['posts']:
                self.stdout.write(f"  {post['date'] or '????-??-??'}  {post['chars']:6,} chars  "
                                  f"{post['status']:8} {post['title'][:70]}")
        if not opts['apply']:
            self.stdout.write('Dry run. Re-run with --apply to write.')
