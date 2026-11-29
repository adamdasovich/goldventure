"""
The information-circular pipeline at a glance, and its two hand actions.

    python manage.py circular_pipeline_status                 # catalogue, hunt states, last runs
    python manage.py circular_pipeline_status --company-id 42 # one company's circulars and state
    python manage.py circular_pipeline_status --runs 20       # more run rows

    python manage.py circular_pipeline_status --requeue 88    # queue circular 88 for the GPU again
    python manage.py circular_pipeline_status --reject 88 --reason "proxy form, not the circular"

--requeue and --reject write; everything else only reads.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count
from django.utils import timezone


class Command(BaseCommand):
    help = 'Status of the information-circular pipeline; requeue or reject one circular'

    def add_arguments(self, parser):
        parser.add_argument('--company-id', type=int)
        parser.add_argument('--runs', type=int, default=7)
        parser.add_argument('--requeue', type=int, metavar='CIRCULAR_ID')
        parser.add_argument('--reject', type=int, metavar='CIRCULAR_ID')
        parser.add_argument('--reason', type=str, default='')

    def handle(self, *args, **opts):
        from core.models import CircularHuntState, CircularPipelineRun, InformationCircular
        from core.tasks_circulars import (
            due_hunt_states, is_queue_day, pipeline_config, reject_circular, requeue_circular,
        )

        if opts['requeue'] or opts['reject']:
            circ_id = opts['requeue'] or opts['reject']
            circ = InformationCircular.objects.select_related('company', 'processing_job').filter(
                pk=circ_id).first()
            if circ is None:
                raise CommandError(f'No circular {circ_id}')
            out = requeue_circular(circ) if opts['requeue'] else reject_circular(circ, opts['reason'])
            self.stdout.write(f'{circ.company.name} circular {circ.id}: {out}')
            return

        cfg = pipeline_config()
        now = timezone.now()
        today = timezone.localdate(now)
        w = self.stdout.write
        w(f"Enabled: {cfg['ENABLED']}   queue today: {is_queue_day(today, cfg)} "
          f"(weekdays {cfg['QUEUE_WEEKDAYS']})   due now: {due_hunt_states(now).count()}")

        if opts['company_id']:
            state = CircularHuntState.objects.filter(company_id=opts['company_id']).first()
            if state:
                w(f"\nHunt state: {state.hunt_status}; meeting {state.meeting_month}/{state.meeting_day} "
                  f"({state.meeting_source or 'unknown'}), latest {state.latest_meeting_date}, expected "
                  f"{state.expected_meeting_date}, misses {state.misses}, trigger {state.trigger_release_date}")
                w(f"  next visit {state.next_crawl_at}; page {state.circulars_url or '-'}")
                w(f"  last result: {state.last_result}")
            else:
                w('\nNo hunt state yet (never visited)')
            w('\nCirculars:')
            for c in InformationCircular.objects.filter(company_id=opts['company_id']):
                w(f"  {c.id:6} {c.status:10} {c.meeting_label:34} meeting={c.meeting_date or '-'}"
                  f"{' (text)' if c.meeting_date_from_text else ''} score={c.classification_score} "
                  f"doc={c.document_id or '-'} {c.special_business or ''}")
                w(f"         {c.link_text[:60]!r} {c.source_url[-70:]}")
                if c.error_message:
                    w(f"         {c.error_message[:120]}")
            return

        w('\nCatalogue by status:')
        for row in InformationCircular.objects.values('status').annotate(n=Count('id')).order_by('status'):
            w(f"  {row['status']:12} {row['n']}")
        w('\nHunt states:')
        for row in CircularHuntState.objects.values('hunt_status').annotate(n=Count('id')).order_by('hunt_status'):
            w(f"  {row['hunt_status']:12} {row['n']}")
        w('\nMeeting day learned from:')
        for row in (CircularHuntState.objects.values('meeting_source').annotate(n=Count('id'))
                    .order_by('meeting_source')):
            w(f"  {row['meeting_source'] or 'unknown':12} {row['n']}")

        w(f"\nLast {opts['runs']} run(s):")
        for run in CircularPipelineRun.objects.all()[:opts['runs']]:
            s = run.stats or {}
            w(f"  {run.id:5} {run.started_at:%Y-%m-%d %H:%M} {run.status:18} "
              f"{'dry ' if run.dry_run else ''}{'queue-day ' if run.queue_day else ''}"
              f"crawled={run.companies_crawled}/{run.companies_selected} pages={run.pages_fetched} "
              f"new={run.documents_new} queued={run.documents_queued} archived={run.documents_archived} "
              f"triggered={s.get('triggered', 0)} errors={s.get('errors', 0)} "
              f"mem_min={run.mem_available_min_mb} load_max={run.load1_max} "
              f"waits={run.resource_waits_seconds}s dur={run.duration_seconds}s")
