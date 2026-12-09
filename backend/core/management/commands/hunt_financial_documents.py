"""
Run the financial-document hunt from the shell.

    # The nightly selection (due hunt states, then never-visited), 30 companies
    python manage.py hunt_financial_documents

    # One company, crawl and classify but write nothing
    python manage.py hunt_financial_documents --company-name "1911 Gold" --dry-run

    # Catalogue without creating GPU jobs (a GPU droplet costs ~$1.57/hr)
    python manage.py hunt_financial_documents --company-id 123 --no-queue

    # Create the GPU jobs now, not only on a queue night (Mon/Wed/Fri, the
    # GPU batch days): 10 pending start a droplet on any day
    python manage.py hunt_financial_documents --company-id 123 --queue-now

    # Dispatch to Celery (scrape queue) instead of running in this process
    python manage.py hunt_financial_documents --limit 10 --async

Runs in-process by default so the log is on the terminal; --async hands it to
the scrape worker exactly as the 04:05 beat entry does.
"""

from django.core.management.base import BaseCommand, CommandError

from core.models import Company


class Command(BaseCommand):
    help = 'Crawl company websites for annual reports and quarterly financials'

    def add_arguments(self, parser):
        parser.add_argument('--company-id', type=int, action='append', dest='company_ids')
        parser.add_argument('--company-name', type=str, help='Partial, case-insensitive')
        parser.add_argument('--limit', type=int, help='Companies per run (default from settings)')
        parser.add_argument('--dry-run', action='store_true', help='Crawl and classify, write nothing')
        parser.add_argument('--no-queue', action='store_true', help='Catalogue only, no GPU jobs')
        parser.add_argument('--queue-now', action='store_true',
                            help='Create GPU jobs whatever the day (by default only on a queue night)')
        parser.add_argument('--async', action='store_true', dest='run_async',
                            help='Dispatch to the Celery scrape queue')

    def handle(self, *args, **opts):
        from core.tasks_financials import hunt_financial_documents_task

        company_ids = list(opts.get('company_ids') or [])
        if opts.get('company_name'):
            matches = list(Company.objects.filter(name__icontains=opts['company_name'])
                           .values_list('id', 'name'))
            if not matches:
                raise CommandError(f"No company matches '{opts['company_name']}'")
            if len(matches) > 1:
                raise CommandError("Ambiguous name: " + ', '.join(f'{i}: {n}' for i, n in matches))
            company_ids.append(matches[0][0])

        if opts['no_queue'] and opts['queue_now']:
            raise CommandError('--no-queue and --queue-now contradict each other')
        kwargs = {
            'company_ids': company_ids or None,
            'limit': opts.get('limit') or (len(company_ids) or None),
            'dry_run': opts['dry_run'],
            # None: queue on a queue night only (QUEUE_WEEKDAYS).
            'queue': False if opts['no_queue'] else (True if opts['queue_now'] else None),
        }
        if opts['run_async']:
            result = hunt_financial_documents_task.delay(**kwargs)
            self.stdout.write(self.style.SUCCESS(f"Dispatched task {result.id} to the scrape queue"))
            return

        stats = hunt_financial_documents_task(**kwargs)
        self.stdout.write(self.style.SUCCESS('Done'))
        for key, value in stats.items():
            self.stdout.write(f'  {key:24} {value}')
