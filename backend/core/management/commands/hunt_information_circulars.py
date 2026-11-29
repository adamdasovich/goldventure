"""
Run the information-circular hunt from the shell. A dry run by default.

    # The nightly selection, crawled and classified, nothing written
    python manage.py hunt_information_circulars

    # One company, dry run
    python manage.py hunt_information_circulars --company-name "1911 Gold"

    # Write the catalogue and the schedule; GPU jobs only on a queue day
    # (CIRCULAR_PIPELINE['QUEUE_WEEKDAYS'], the GPU batch days)
    python manage.py hunt_information_circulars --company-id 123 --apply

    # Also queue the catalogued backlog for the GPU today, whatever the day.
    # A pending queue of 10 or more starts a droplet (~$1.57/hr) at once.
    python manage.py hunt_information_circulars --company-id 123 --apply --queue-now

    # Dispatch to Celery (scrape queue) instead of running in this process
    python manage.py hunt_information_circulars --limit 10 --apply --async

Runs in-process by default so the log is on the terminal. An explicit
--company-id / --company-name run ignores CIRCULAR_PIPELINE['ENABLED'].
"""

from django.core.management.base import BaseCommand, CommandError

from core.models import Company


class Command(BaseCommand):
    help = 'Crawl company websites for management information circulars (dry run by default)'

    def add_arguments(self, parser):
        parser.add_argument('--company-id', type=int, action='append', dest='company_ids')
        parser.add_argument('--company-name', type=str, help='Partial, case-insensitive')
        parser.add_argument('--limit', type=int, help='Companies per run (default from settings)')
        parser.add_argument('--apply', action='store_true',
                            help='Write the catalogue and the schedule (default: dry run)')
        parser.add_argument('--queue-now', action='store_true',
                            help='With --apply: queue the backlog for the GPU whatever the day')
        parser.add_argument('--no-queue', action='store_true',
                            help='With --apply: never create GPU jobs, even on a queue day')
        parser.add_argument('--async', action='store_true', dest='run_async',
                            help='Dispatch to the Celery scrape queue')

    def handle(self, *args, **opts):
        from core.tasks_circulars import hunt_information_circulars_task

        if opts['queue_now'] and opts['no_queue']:
            raise CommandError('--queue-now and --no-queue contradict each other')
        if (opts['queue_now'] or opts['no_queue']) and not opts['apply']:
            raise CommandError('--queue-now / --no-queue need --apply')

        company_ids = list(opts.get('company_ids') or [])
        if opts.get('company_name'):
            matches = list(Company.objects.filter(name__icontains=opts['company_name'])
                           .values_list('id', 'name'))
            if not matches:
                raise CommandError(f"No company matches '{opts['company_name']}'")
            if len(matches) > 1:
                raise CommandError('Ambiguous name: ' + ', '.join(f'{i}: {n}' for i, n in matches))
            company_ids.append(matches[0][0])

        queue = None
        if opts['queue_now']:
            queue = True
        elif opts['no_queue']:
            queue = False
        kwargs = {
            'company_ids': company_ids or None,
            'limit': opts.get('limit') or (len(company_ids) or None),
            'dry_run': not opts['apply'],
            'queue': queue,
        }
        if opts['run_async']:
            result = hunt_information_circulars_task.delay(**kwargs)
            self.stdout.write(self.style.SUCCESS(f'Dispatched task {result.id} to the scrape queue'))
            return

        stats = hunt_information_circulars_task(**kwargs)
        self.stdout.write(self.style.SUCCESS('Done' + ('' if opts['apply'] else ' (dry run, nothing written)')))
        for key, value in (stats or {}).items():
            self.stdout.write(f'  {key:24} {value}')
