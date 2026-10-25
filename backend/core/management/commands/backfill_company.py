"""
Fill in everything the platform can for one company, now.

    python manage.py backfill_company --company 432
    python manage.py backfill_company --company 432 --steps share_count,price_history
    python manage.py backfill_company --company 432 --queue     # via Celery instead of inline

The steps and what each does: core/tasks_onboarding.py. The same run is
chained after every onboarding and behind the "Run backfill" button on
/admin/companies, so this command is for a company onboarded before the
chain existed, or a re-run after a ticker was corrected.
"""

from django.core.management.base import BaseCommand, CommandError

from core.tasks_onboarding import STEPS, backfill_company_task, run_backfill


class Command(BaseCommand):
    help = 'Run every per-company backfill step (share count, prices, insiders, flags, hunts, links, summaries)'

    def add_arguments(self, parser):
        parser.add_argument('--company', type=int, required=True, help='Company id')
        parser.add_argument('--steps', default='', help='Comma-separated subset of: ' + ', '.join(STEPS))
        parser.add_argument('--queue', action='store_true',
                            help='Dispatch to the interactive worker instead of running here')

    def handle(self, *args, **opts):
        steps = [s.strip() for s in opts['steps'].split(',') if s.strip()] or None
        if steps:
            unknown = [s for s in steps if s not in STEPS]
            if unknown:
                raise CommandError(f'unknown steps {unknown}; choose from {STEPS}')
        if opts['queue']:
            res = backfill_company_task.apply_async(kwargs={
                'company_id': opts['company'], 'steps': steps, 'wait_for_news': False,
            })
            self.stdout.write(f'queued {res.id}; GET /api/admin/companies/{opts["company"]}/backfill/ for the report')
            return
        report = run_backfill(opts['company'], steps)
        if report.get('error'):
            raise CommandError(report['error'])  # company not found, or another run holds the lock
        for name in report['requested']:
            step = report['steps'].get(name, {})
            self.stdout.write(f"  {name:20} {step.get('status', '-'):8} {step.get('detail', '')}")
        self.stdout.write(self.style.SUCCESS(f"done ({report['started_at']} -> {report['finished_at']})"))
