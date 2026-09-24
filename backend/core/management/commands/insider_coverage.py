"""
Which listed companies TMX Money does not return insider filings for.

    python manage.py insider_coverage            # the not-covered list, with market
    python manage.py insider_coverage --all      # every listed company and its state
    python manage.py insider_coverage --runs 10  # plus the last runs

TMX Money is symbol-keyed, so an issuer that renamed, changed ticker or
moved boards can come back empty while SEDI has filings. A superuser can set
`symbol_override` on the coverage row (Django admin or the insider-coverage
API) to point it at the right symbol. The same list is served to superusers
at GET /api/admin/insider-pipeline/coverage/.
"""

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import InsiderCoverageState, InsiderFetchRun


class Command(BaseCommand):
    help = 'Insider-activity coverage: listed companies TMX Money returns nothing for'

    def add_arguments(self, parser):
        parser.add_argument('--all', action='store_true', help='Show every listed company')
        parser.add_argument('--runs', type=int, default=0, help='Also show the last N runs')

    def handle(self, *args, **opts):
        from core.tasks_insiders import coverage_report, listed_companies

        report = coverage_report()
        self.stdout.write(self.style.MIGRATE_HEADING(
            f"Listed companies: {report['listed_companies']}  "
            f"never fetched: {report['never_fetched']}"))
        for status, n in sorted(report['by_status'].items()):
            self.stdout.write(f'  {status:<12} {n}')

        def table(title, rows):
            self.stdout.write(self.style.MIGRATE_HEADING(f'{title} ({len(rows)})'))
            if not rows:
                self.stdout.write('  (none)')
                return
            self.stdout.write(f"  {'market':<12} {'ticker':<8} {'tried':<10} {'status':<10} "
                              f"{'last fetch':<11} company")
            for r in rows:
                last = r['last_fetch_at']
                last = timezone.localtime(last).strftime('%Y-%m-%d') if last else '-'
                self.stdout.write(
                    f"  {(r['exchange_label'] or r['exchange'] or '-'):<12} "
                    f"{(r['ticker_symbol'] or '-'):<8} {(r['tmx_symbol'] or '-'):<10} "
                    f"{r['status']:<10} {last:<11} {r['company_name']}")
                if r['last_result']:
                    self.stdout.write(f"{'':>56} {r['last_result'][:110]}")

        table('Not covered by TMX Money', report['not_covered'])
        if report['errors']:
            table('Last request failed', report['errors'])

        if opts['all']:
            states = {s.company_id: s for s in
                      InsiderCoverageState.objects.select_related('company')}
            self.stdout.write(self.style.MIGRATE_HEADING('All listed companies'))
            for c in listed_companies().order_by('exchange', 'name'):
                s = states.get(c.id)
                self.stdout.write(
                    f"  {(c.get_exchange_display() if c.exchange else '-'):<12} "
                    f"{(c.ticker_symbol or '-'):<8} "
                    f"{(s.status if s else 'pending'):<10} "
                    f"{(str(s.filings_count) if s else '-'):>6}  {c.name}")

        if opts['runs']:
            self.stdout.write(self.style.MIGRATE_HEADING(f"Last {opts['runs']} runs"))
            self.stdout.write(f"  {'id':>5} {'started':<17} {'status':<10} {'fetched':>7} "
                              f"{'req':>5} {'new':>5} {'upd':>5} {'cov':>4} {'nodata':>6} {'err':>4}")
            for run in InsiderFetchRun.objects.all()[:opts['runs']]:
                self.stdout.write(
                    f"  {run.id:>5} {timezone.localtime(run.started_at):%Y-%m-%d %H:%M} "
                    f"{run.status:<10} {run.companies_fetched:>7} {run.requests_made:>5} "
                    f"{run.filings_new:>5} {run.filings_updated:>5} {run.companies_covered:>4} "
                    f"{run.companies_no_data:>6} {run.errors:>4}")
