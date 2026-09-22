"""
One-screen status of the financial-document pipeline.

    python manage.py financial_pipeline_status
    python manage.py financial_pipeline_status --runs 20 --failures 30

Shows the catalogue by status and kind, hunt states and how many are due,
GPU jobs by status, the latest runs with their resource readings, the live
host readings against the configured floors, and the most recent failures.
The same data is served to superusers at GET /api/admin/financial-pipeline/.
"""

from django.core.management.base import BaseCommand
from django.db.models import Count
from django.utils import timezone

from core.models import (
    FINANCIAL_JOB_TYPES,
    DocumentProcessingJob,
    FinancialDocument,
    FinancialHuntState,
    FinancialPipelineRun,
)


class Command(BaseCommand):
    help = 'Status of the financial-document pipeline'

    def add_arguments(self, parser):
        parser.add_argument('--runs', type=int, default=7)
        parser.add_argument('--failures', type=int, default=10)

    def _table(self, title, pairs):
        self.stdout.write(self.style.MIGRATE_HEADING(title))
        if not pairs:
            self.stdout.write('  (none)')
        for k, v in pairs:
            self.stdout.write(f'  {str(k):<28} {v}')

    def handle(self, *args, **opts):
        from core.resource_guard import check_headroom, snapshot
        from core.tasks_financials import pipeline_config

        now = timezone.now()
        self._table('Catalogue by status', sorted(
            FinancialDocument.objects.values_list('status').annotate(n=Count('id'))))
        self._table('Processed by kind', sorted(
            FinancialDocument.objects.filter(status='processed')
            .values_list('doc_kind').annotate(n=Count('id'))))
        companies = FinancialDocument.objects.filter(status='processed').values('company').distinct().count()
        self.stdout.write(f'  companies with processed filings: {companies}')

        self._table('Hunt states', sorted(
            FinancialHuntState.objects.values_list('hunt_status').annotate(n=Count('id'))))
        due = FinancialHuntState.objects.filter(next_crawl_at__lte=now).exclude(hunt_status='disabled').count()
        self.stdout.write(f'  due now: {due}')

        self._table('GPU jobs (financial types)', sorted(
            DocumentProcessingJob.objects
            .filter(document_type__in=FINANCIAL_JOB_TYPES)
            .values_list('status').annotate(n=Count('id'))))

        self.stdout.write(self.style.MIGRATE_HEADING(f'Last {opts["runs"]} runs'))
        self.stdout.write(f'  {"id":>5} {"started":<17} {"status":<18} {"crawl":>5} {"new":>4} '
                          f'{"queued":>6} {"minfree":>8} {"load":>5} {"psi":>5} {"wait":>5} {"secs":>5}')
        for run in FinancialPipelineRun.objects.all()[:opts['runs']]:
            self.stdout.write(
                f'  {run.id:>5} {timezone.localtime(run.started_at):%Y-%m-%d %H:%M} '
                f'{run.status:<18} {run.companies_crawled:>5} {run.documents_new:>4} '
                f'{run.documents_queued:>6} {str(run.mem_available_min_mb):>8} '
                f'{str(run.load1_max):>5} {str(run.memory_psi_max):>5} '
                f'{run.resource_waits_seconds:>5} {str(run.duration_seconds):>5}'
            )

        cfg = pipeline_config()
        snap = snapshot()
        ok, reason = check_headroom(snap)
        self._table('Host now', [
            ('mem_available_mb', f"{snap['mem_available_mb']} (floor {cfg['MIN_FREE_MEMORY_MB']})"),
            ('load1 / cpus', f"{snap['load1']} / {snap['cpu_count']} (max {cfg['MAX_LOAD_PER_CPU']} per cpu)"),
            ('memory psi some/avg60', f"{snap['memory_psi_some_avg60']} (max {cfg['MAX_MEMORY_PSI_SOME_AVG60']})"),
            ('swap_used_mb', snap['swap_used_mb']),
            ('headroom', f'{ok}: {reason}'),
        ])

        flagged = FinancialDocument.objects.filter(needs_review=True).count()
        counts = {}
        for flags in FinancialDocument.objects.exclude(review_flags=[]).values_list('review_flags', flat=True):
            for f in flags or []:
                counts[f] = counts.get(f, 0) + 1
        self._table(f'Quirks: {flagged} row(s) need review (manage.py financial_quirks)',
                    sorted(counts.items(), key=lambda kv: -kv[1]))

        self.stdout.write(self.style.MIGRATE_HEADING(f'Last {opts["failures"]} failures / rejections'))
        rows = (FinancialDocument.objects.filter(status__in=['failed', 'rejected'])
                .select_related('company').order_by('-updated_at')[:opts['failures']])
        for fd in rows:
            self.stdout.write(f'  {fd.id:>6} {fd.status:<9} {fd.company.name[:28]:<28} '
                              f'{fd.doc_kind:<12} {fd.period_label:<10} {fd.error_message[:60]}')
        if not rows:
            self.stdout.write('  (none)')
