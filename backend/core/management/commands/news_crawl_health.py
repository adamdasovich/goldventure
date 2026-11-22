"""
Is each company's news crawl still reading its site? (core/news_crawl_health.py)

    manage.py news_crawl_health                    # stored results by verdict, the problems listed
    manage.py news_crawl_health --due              # who the next run would check
    manage.py news_crawl_health --company 314      # check one now, print, store nothing
    manage.py news_crawl_health --company 314 --apply   # ... and store it (repairs as a run would)
    manage.py news_crawl_health --run 12 --apply   # a run by hand

A check runs the news crawler over 12 months (a headless browser; run it as
the service user) and stores no release. Without --apply nothing is written.
"""

from collections import Counter

from django.core.management.base import BaseCommand, CommandError

from core import news_crawl_health as health


class Command(BaseCommand):
    help = "News-crawl health: stored results, or a check (nothing written unless --apply)"

    def add_arguments(self, parser):
        parser.add_argument('--company', type=int)
        parser.add_argument('--due', action='store_true', help='List who the next run would check')
        parser.add_argument('--run', type=int, help='Check the next N companies')
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **opts):
        from core.models import Company, NewsCrawlCheck
        if opts['company']:
            company = Company.objects.filter(pk=opts['company']).first()
            if company is None:
                raise CommandError(f"no company {opts['company']}")
            result = health.check_company(company, save=opts['apply'])
            self._print(company, result)
            if opts['apply']:
                self.stdout.write(f"stored; wide scrape queued: {health.repair(company, result)}")
            return
        if opts['due']:
            for c in health.candidates(opts['run'] or health.PER_RUN):
                self.stdout.write(f"  [{c.id}] {c.name[:40]:40s} newest on file {c._newest}")
            return
        if opts['run']:
            if not opts['apply']:
                raise CommandError('--run stores results and may queue scrapes: add --apply')
            self.stdout.write(str(health.run(opts['run'])))
            return
        checks = NewsCrawlCheck.objects.select_related('company').order_by('verdict', 'company__name')
        self.stdout.write(f"{checks.count()} companies checked: "
                          + ', '.join(f'{v} {n}' for v, n in Counter(c.verdict for c in checks).most_common()))
        for c in checks:
            if c.verdict in health.PROBLEMS:
                self.stdout.write(f"  {c.verdict:8s} [{c.company_id}] {c.company.name[:36]:36s} {c.checked_at:%Y-%m-%d} "
                                  f"items {c.items} dated {c.dated} missing {c.missing} "
                                  f"site {c.newest_on_site or '-'} file {c.newest_on_file or '-'}")

    def _print(self, company, result):
        self.stdout.write(f"[{company.id}] {company.name}: {result['verdict']}")
        self.stdout.write(f"  {result['items']} items, {result['dated']} dated, {result['missing']} not on file; "
                          f"newest on the site {result['newest_on_site']}, on file {result['newest_on_file']}")
        self.stdout.write(f"  read from {result['read_from'] or '-'}")
        for m in result['missing_items']:
            self.stdout.write(f"    {m['date']} {m['title']}")
        if result['note'] and not result['missing_items']:
            self.stdout.write(f"  {result['note']}")
