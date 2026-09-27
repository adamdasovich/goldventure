"""
Queue catalogued financial documents for the GPU — no crawl — in whatever
slice you choose, with the cost printed before anything is spent.

    # What the newest statements would cost (dry run; default)
    python manage.py queue_financial_documents --kinds statements --period-within-days 120

    # Queue them
    python manage.py queue_financial_documents --kinds statements --period-within-days 120 --apply

    # Every statement from FY2025 on, 500 at most
    python manage.py queue_financial_documents --kinds statements --min-fiscal-year 2025 \
        --limit 500 --apply

The nightly hunt (core.tasks_financials.hunt_financial_documents_task) only
queues documents for the companies it visits that run, and no more than
MAX_QUEUE_PER_COMPANY of them, so a company whose whole filing history was
catalogued on one visit drained a handful a visit. On 2026-09-27 that
left 1,731 rows in 'discovered' — every one of them eligible, none of them
queued. This command queues a chosen slice directly.

It selects and gates exactly as the hunt does: `archive_reason()` decides
eligibility, `_queue_document()` runs the SSRF and file-size gate and creates
(or adopts) the DocumentProcessingJob, and the slice is ordered newest period
first, statements before MD&A. So the documents this queues are the ones the
nightly run would have reached eventually, in the same order.

The GPU orchestrator polls every 60 seconds and will raise a droplet on its
own. Each run is recorded as a FinancialPipelineRun, so it shows up in
`manage.py financial_pipeline_status` beside the nightly ones.

Watch it:
    tail -f /var/log/gpu_orchestrator.log
    python manage.py financial_pipeline_status

Section classification and the ChromaDB upsert happen afterwards in
finalize_financial_documents_task, which runs every 30 minutes on the scrape
queue and takes 200 documents a pass.
"""

from collections import defaultdict
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from core.models import Company, FinancialDocument, FinancialPipelineRun
from core.tasks_financials import (
    _KIND_PRIORITY, MAX_JOB_URL_LENGTH, _queue_document, archive_reason,
    backfill_cutoff_for, pipeline_config,
)

# Measured over the 288 financial documents processed by 2026-09-27: median 13s
# per GPU job (mean 14, p90 24), 91.3 chunks and ~25,600 embedding tokens per
# document. Only ever used to print an estimate.
SECONDS_PER_DOC = 14
CHUNKS_PER_DOC = 91.3
TOKENS_PER_DOC = 25_600
GPU_HOURLY_USD = 1.57

STATEMENT_KINDS = ('annual_fs', 'interim_fs', 'annual_report')
MDA_KINDS = ('annual_mda', 'interim_mda')


class Command(BaseCommand):
    help = 'Queue catalogued financial documents for GPU processing without crawling'

    def add_arguments(self, parser):
        parser.add_argument(
            '--kinds', default='statements',
            help="'statements' (annual/interim FS and annual reports), 'mda', 'all', "
                 "or a comma-separated list of doc_kind values. Default: statements.")
        parser.add_argument('--min-fiscal-year', type=int,
                            help='Only documents of this fiscal year or later')
        parser.add_argument('--period-within-days', type=int,
                            help='Only documents whose period ended within this many days '
                                 '(120 is the window the weekly report shows)')
        parser.add_argument('--company-id', type=int)
        parser.add_argument('--company-name', type=str)
        parser.add_argument('--limit', type=int, default=100,
                            help='Most documents to queue. Default 100.')
        parser.add_argument('--apply', action='store_true',
                            help='Create the jobs. Without it nothing is written.')
        parser.add_argument('--skip-size-check', action='store_true',
                            help='Dry run only: skip the HEAD request per document, so the '
                                 'preview costs no network and reports no sizes')

    # -- selection ---------------------------------------------------------

    def resolve_kinds(self, arg):
        if arg == 'statements':
            return list(STATEMENT_KINDS)
        if arg == 'mda':
            return list(MDA_KINDS)
        if arg == 'all':
            return list(STATEMENT_KINDS) + list(MDA_KINDS)
        kinds = [k.strip() for k in arg.split(',') if k.strip()]
        valid = {k for k, _ in FinancialDocument.DOC_KIND_CHOICES}
        unknown = [k for k in kinds if k not in valid]
        if unknown:
            raise CommandError(f'unknown doc_kind: {", ".join(unknown)}')
        return kinds

    def select(self, opts, cfg, cutoff):
        kinds = self.resolve_kinds(opts['kinds'])
        qs = (FinancialDocument.objects
              .filter(status='discovered', processing_job__isnull=True, doc_kind__in=kinds,
                      company__is_active=True, company__is_deleted=False)
              .select_related('company'))
        if opts.get('company_id'):
            qs = qs.filter(company_id=opts['company_id'])
        if opts.get('company_name'):
            ids = list(Company.objects.filter(name__icontains=opts['company_name'])
                       .values_list('id', flat=True))
            if not ids:
                raise CommandError(f'no company matches {opts["company_name"]!r}')
            qs = qs.filter(company_id__in=ids)
        if opts.get('min_fiscal_year'):
            qs = qs.filter(fiscal_year__gte=opts['min_fiscal_year'])
        if opts.get('period_within_days'):
            floor = timezone.now().date() - timedelta(days=opts["period_within_days"])
            qs = qs.filter(period_end__gte=floor)

        rows, ineligible = [], defaultdict(int)
        for fd in qs:
            reason = archive_reason(fd, cfg, cutoff)
            if reason:
                ineligible[reason] += 1
            else:
                rows.append(fd)
        # Newest period first, statements before MD&A: the hunt's own order, so
        # a capped run takes the same documents this would.
        rows.sort(key=lambda fd: (
            -(fd.fiscal_year or (fd.period_end.year if fd.period_end else 0)),
            -(fd.fiscal_quarter or 0),
            -(fd.period_end.toordinal() if fd.period_end else 0),
            _KIND_PRIORITY.get(fd.doc_kind, 9),
        ))
        return rows, ineligible

    # -- reporting ---------------------------------------------------------

    def estimate(self, n):
        hours = n * SECONDS_PER_DOC / 3600
        self.stdout.write(
            f'  estimated cost: {hours:.2f} GPU-hours (${hours * GPU_HOURLY_USD:.2f} at '
            f'${GPU_HOURLY_USD}/h), {n * CHUNKS_PER_DOC:,.0f} chunks, '
            f'{n * TOKENS_PER_DOC / 1e6:.2f}M embedding tokens')
        if hours > 6:
            self.stdout.write(self.style.WARNING(
                '  NOTE: over the orchestrator\'s 6-hour hard runtime ceiling, so this '
                'will take more than one droplet session'))

    def handle(self, *args, **opts):
        from mcp_servers.financial_hunter import check_financial_candidate

        cfg = pipeline_config()
        cutoff = backfill_cutoff_for(timezone.now().date(), cfg)
        rows, ineligible = self.select(opts, cfg, cutoff)

        self.stdout.write(f'eligible in this slice: {len(rows)}')
        for reason, n in sorted(ineligible.items(), key=lambda kv: -kv[1]):
            self.stdout.write(f'  skipped {n:5d}: {reason}')
        chosen = rows[:opts['limit']]
        if len(rows) > len(chosen):
            self.stdout.write(f'  limit {opts["limit"]} applies; '
                              f'{len(rows) - len(chosen)} left for a later run')
        if not chosen:
            self.stdout.write('nothing to queue')
            return
        self.estimate(len(chosen))

        if not opts['apply']:
            self.stdout.write('\nDRY RUN — nothing queued. Documents in order:')
            for fd in chosen:
                size = ''
                if fd.document_id:
                    size = '  [adopt] already holds a document; no GPU job'
                elif len(fd.canonical_url) > MAX_JOB_URL_LENGTH:
                    # _queue_document archives rather than queues this, so the
                    # preview has to say so or it promises what --apply will
                    # not do.
                    size = (f'  [GATED] URL exceeds the {MAX_JOB_URL_LENGTH}-character '
                            f'job limit; will be archived')
                elif not opts['skip_size_check']:
                    ok, mb, reason = check_financial_candidate(fd.source_url)
                    size = f'  [{"ok" if ok else "GATED"}] {reason}'
                self.stdout.write(
                    f'  {fd.company.name[:32]:32s} {fd.doc_kind:14s} '
                    f'{fd.period_label:10s} period {fd.period_end}{size}')
            self.stdout.write('\nAdd --apply to queue these.')
            return

        run = FinancialPipelineRun.objects.create(
            companies_selected=len({fd.company_id for fd in chosen}),
            stats={'source': 'queue_financial_documents', 'kinds': opts['kinds'],
                   'requested': len(chosen)},
        )
        stats = defaultdict(int)
        try:
            for fd in chosen:
                if fd.document_id:
                    # Already processed, or adopted by hand, with no job of
                    # ours. Queueing it would spend the GPU again and leave a
                    # second Document with a second set of Chroma vectors, so
                    # mark it queued and let finalize classify what is there -
                    # the same branch the hunt takes.
                    fd.status = 'queued'
                    fd.save(update_fields=['status', 'updated_at'])
                    stats['adopted_documents'] += 1
                    self.stdout.write(
                        f'  adopted {fd.company.name[:32]:32s} {fd.doc_kind:14s} '
                        f'{fd.period_label} (document {fd.document_id} already exists)')
                    continue
                if _queue_document(fd, fd.company, run, cfg, stats):
                    self.stdout.write(
                        f'  queued {fd.company.name[:32]:32s} {fd.doc_kind:14s} '
                        f'{fd.period_label}')
            run.status = 'completed'
        except Exception as e:
            run.status = 'failed'
            run.error_message = str(e)[:2000]
            raise
        finally:
            run.finished_at = timezone.now()
            run.stats = dict(run.stats, **dict(stats))
            run.save()

        self.stdout.write(self.style.SUCCESS(
            f'\nqueued {run.documents_queued}, adopted job {stats["adopted_jobs"]}, '
            f'adopted document {stats["adopted_documents"]}, '
            f'gated {stats["gated"]} (run {run.id})'))
        self.stdout.write(
            'The GPU orchestrator polls every 60s and will raise a droplet.\n'
            '  tail -f /var/log/gpu_orchestrator.log\n'
            '  python manage.py financial_pipeline_status\n'
            'Sections and ChromaDB follow in finalize_financial_documents_task '
            '(every 30 min, 200 documents a pass).')
