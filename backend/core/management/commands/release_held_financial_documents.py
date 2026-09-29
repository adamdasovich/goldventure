"""
List the financial documents the finalize content audit has held, and
release the ones a reviewer says are real filings. Dry run by default.

    # What is held, and why
    python manage.py release_held_financial_documents

    # Release two of them: classify, index and mark them processed
    python manage.py release_held_financial_documents --ids 6181 6185 --apply

Since 2026-09-28 the audit holds instead of deleting (tasks_financials.
_hold_document): the row is rejected and flagged content_audit_failed, the
Document, chunks, vectors and job stay. Releasing runs finalize with the
audit skipped, so the row ends processed with its sections in ChromaDB. No
GPU work and no embedding of chunks the index already holds. A held row
that really is not a filing is rejected for good from the admin (reject),
which tears the Document down.

--apply needs explicit --ids (the audit is right about most rows it holds:
results releases, transcripts, NI cards) and writes
backend/data_backups/release_held_financial_documents-<ts>.json first.
"""

import json
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

COMMAND = 'release_held_financial_documents'


def held_rows():
    from django.db.models import Q

    from core.models import FinancialDocument
    from core.tasks_financials import HELD_MESSAGE_PREFIX

    # By flag or by message: a replay that rebuilds review_flags without
    # content_audit_failed (reclassify's catalogue replay did, before it kept
    # CONTENT_REVIEW_FLAGS) would otherwise hide a held row for good.
    return (FinancialDocument.objects
            .filter(status='rejected', document__isnull=False)
            .filter(Q(review_flags__contains=['content_audit_failed'])
                    | Q(error_message__startswith=HELD_MESSAGE_PREFIX))
            .select_related('company', 'document', 'processing_job').order_by('id'))


class Command(BaseCommand):
    help = 'List financial documents held by the content audit; release reviewed ones (dry run by default)'

    def add_arguments(self, parser):
        parser.add_argument('--ids', type=int, nargs='+', help='FinancialDocument ids to release')
        parser.add_argument('--apply', action='store_true', help='Release them (after a JSON backup)')

    def handle(self, *args, **opts):
        from core.tasks_financials import _chroma_collection, _hold_document, finalize_one, pipeline_config

        rows = list(held_rows())
        if opts.get('ids'):
            wanted = set(opts['ids'])
            rows = [r for r in rows if r.id in wanted]
            missing = wanted - {r.id for r in rows}
            if missing:
                self.stdout.write(self.style.WARNING(
                    f'Not held (or no Document linked), skipped: {sorted(missing)}'))
        self.stdout.write(self.style.MIGRATE_HEADING(f'{len(rows)} held row(s)'))
        for r in rows:
            self.stdout.write(f'  #{r.id:<6} {r.company.name[:28]:<28} {r.doc_kind:<12} {r.period_label:<10} '
                              f'{r.error_message[:70]}  {r.source_url[-60:]}')

        if not opts['apply']:
            self.stdout.write(self.style.NOTICE('Dry run — pass --ids ... --apply to release.'))
            return
        if not opts.get('ids'):
            raise CommandError('--apply needs --ids: release only rows a reviewer has read')
        if not rows:
            self.stdout.write('Nothing to release.')
            return
        collection = _chroma_collection()
        if collection is None:
            # finalize would leave a released row 'rejected' with its sections
            # written, where no pass would ever finish it.
            raise CommandError('ChromaDB unavailable; nothing released')

        directory = Path(settings.BASE_DIR) / 'data_backups'
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{COMMAND}-{datetime.now():%Y%m%d-%H%M%S}.json"
        path.write_text(json.dumps({
            'command': COMMAND, 'at': datetime.now().isoformat(),
            'rows': [{'financial_document_id': r.id, 'document_id': r.document_id, 'status': r.status,
                      'error_message': r.error_message, 'review_flags': r.review_flags,
                      'needs_review': r.needs_review, 'sections_indexed': r.sections_indexed,
                      'chunks_count': r.chunks_count, 'fiscal_year': r.fiscal_year,
                      'fiscal_quarter': r.fiscal_quarter, 'period_end': r.period_end,
                      'period_end_inferred': r.period_end_inferred,
                      'document_title': r.document.title, 'document_type': r.document.document_type,
                      'document_date': r.document.document_date}
                     for r in rows],
        }, indent=1, default=str), encoding='utf-8')
        self.stdout.write(f'Backup: {path}')

        cfg = pipeline_config()
        outcomes = {}
        for r in rows:
            tag = finalize_one(r, collection, cfg, audit=False)
            if tag != 'finalized':
                # finalize cleared the flag and rewrote the message but left
                # the row rejected (a Chroma upsert failure, say). Hold it
                # again so the next dry run lists it for another release.
                r.refresh_from_db()
                if r.status == 'rejected':
                    _hold_document(r, f'release did not finish ({tag}); release it again')
            outcomes[tag] = outcomes.get(tag, 0) + 1
            self.stdout.write(f'  #{r.id:<6} {tag}')
        self.stdout.write(self.style.SUCCESS(f'Outcomes: {outcomes}'))
