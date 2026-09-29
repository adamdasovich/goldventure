"""
List the financial documents the old finalize content audit deleted, and
queue chosen ones for the GPU again. Dry run by default.

    # What the audit reverted, and why
    python manage.py requeue_audit_reverted_financials

    # Queue two of them for a fresh GPU run
    python manage.py requeue_audit_reverted_financials --ids 1580 9 --apply

Before 2026-09-28 a failed audit went through _revert_document: the job was
cancelled (barring the URL from auto-queueing), and the Document, chunks and
vectors were deleted. The audit read English only and took prose mentions
for evidence, so it also destroyed real filings — Wallbridge's French
statements (6181, 6185, 6189) and, by the look of their links, Altius 1580
(AMC-FS-2025-Q1.pdf) and Aston Bay 9 (financial_statements_q4_2025.pdf).
On 2026-09-28 it had reverted 18 rows; most were right to go (NI cards,
ESTMA reports, results releases, an offering document).

Nothing is left to restore, so the only way back is another GPU run:
--apply calls requeue_financial_document() for each id, which re-opens the
cancelled job; the GPU orchestrator picks it up (a droplet at ~$1.57/hr if
none is running) and finalize — which now holds rather than deletes —
classifies the result. --apply needs explicit --ids and writes
backend/data_backups/requeue_audit_reverted_financials-<ts>.json first.

A French twin of an English filing already catalogued (Wallbridge) is a
duplicate period; queue it only if the French text itself is wanted.
"""

import json
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

COMMAND = 'requeue_audit_reverted_financials'
AUDIT_REVERT_PREFIX = 'Reverted by the financial pipeline: the document '


def reverted_rows():
    """Rows the content audit tore down; a superuser rejection says 'was rejected by'."""
    from core.models import FinancialDocument
    rows = (FinancialDocument.objects
            .filter(status='rejected', document__isnull=True, processing_job__status='cancelled')
            .select_related('company', 'processing_job').order_by('id'))
    return [r for r in rows
            if (r.processing_job.error_message or '').startswith(AUDIT_REVERT_PREFIX)
            and 'was rejected by' not in (r.processing_job.error_message or '')]


class Command(BaseCommand):
    help = 'List rows the old content audit deleted; queue chosen ones for the GPU again (dry run by default)'

    def add_arguments(self, parser):
        parser.add_argument('--ids', type=int, nargs='+', help='FinancialDocument ids to queue')
        parser.add_argument('--apply', action='store_true', help='Queue them (after a JSON backup)')

    def handle(self, *args, **opts):
        from core.tasks_financials import requeue_financial_document

        rows = reverted_rows()
        if opts.get('ids'):
            wanted = set(opts['ids'])
            rows = [r for r in rows if r.id in wanted]
            missing = wanted - {r.id for r in rows}
            if missing:
                self.stdout.write(self.style.WARNING(f'Not an audit revert, skipped: {sorted(missing)}'))
        self.stdout.write(self.style.MIGRATE_HEADING(f'{len(rows)} row(s) reverted by the content audit'))
        for r in rows:
            self.stdout.write(f'  #{r.id:<6} {r.company.name[:28]:<28} {r.doc_kind:<12} {r.period_label:<10} '
                              f'{r.error_message[:60]}  {r.source_url[-60:]}')

        if not opts['apply']:
            self.stdout.write(self.style.NOTICE(
                'Dry run — pass --ids ... --apply to queue (each one is a GPU job).'))
            return
        if not opts.get('ids'):
            raise CommandError('--apply needs --ids: queue only rows a reviewer has chosen')
        if not rows:
            self.stdout.write('Nothing to queue.')
            return

        directory = Path(settings.BASE_DIR) / 'data_backups'
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{COMMAND}-{datetime.now():%Y%m%d-%H%M%S}.json"
        path.write_text(json.dumps({
            'command': COMMAND, 'at': datetime.now().isoformat(),
            'rows': [{'financial_document_id': r.id, 'status': r.status, 'error_message': r.error_message,
                      'queued_at': r.queued_at, 'processing_job_id': r.processing_job_id,
                      'job_status': r.processing_job.status, 'job_error_message': r.processing_job.error_message}
                     for r in rows],
        }, indent=1, default=str), encoding='utf-8')
        self.stdout.write(f'Backup: {path}')

        for r in rows:
            result = requeue_financial_document(r)
            self.stdout.write(f'  #{r.id:<6} {result}')
        self.stdout.write(self.style.SUCCESS(f'{len(rows)} row(s) queued for the GPU'))
