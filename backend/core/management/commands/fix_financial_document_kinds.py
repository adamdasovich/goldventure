"""
One-off repair of financial-document rows that a replay of the fixed parser
cannot reach on its own (2026-09-28). Dry run by default.

    # What would change
    python manage.py fix_financial_document_kinds

    # Hand fixes, and archive French twins still waiting to be queued
    python manage.py fix_financial_document_kinds --apply

    # Also take processed non-filings and French twins out of the catalogue.
    # Default: unlink (the row is rejected, the Document and its vectors stay,
    # relabelled 'other' and out of the financial search).
    python manage.py fix_financial_document_kinds --apply --reject-processed
    # Or delete their Documents, chunks and vectors, as the content audit does
    python manage.py fix_financial_document_kinds --apply --reject-processed --revert

    # Rewrite the Chroma metadata of documents an earlier --apply changed
    # (if Chroma failed part-way through that run)
    python manage.py fix_financial_document_kinds --apply --reindex

Chroma: every processed Document this run changes has its vector metadata
rewritten after the database write — a metadata-only update, nothing is
re-embedded — so an --apply that touches one refuses to start while Chroma
is down. A hand-fixed row is skipped on the next run and
`reclassify_financial_documents --reindex` never picks it up (its kind no
longer changes), so a metadata write left to an optional flag was never
made: Tinka's annual MD&A stayed indexed as interim_fs.

Run this BEFORE `reclassify_financial_documents --all --apply --reindex`,
which re-kinds everything the link can justify and archives the 'discovered'
non-filings; the hand-fixed rows below carry HAND_FIXED_MARK so that replay
leaves them alone.

Three groups:
  * hand fixes: rows whose link says one thing and whose content another —
    Scottie swapped its 'FS' and 'MDA' links (#1501, #1502), Aston Bay's
    'Download MD&A' serves the annual statements (#10), Tinka's
    'TKMDASep30-2025.pdf' is the annual MD&A (#6037). Matched by company and
    filename, not id alone, so a renumbered or already-fixed row is skipped.
  * French twins (b110): a French-language row with an English row of the
    same kind and period. 'discovered' ones are archived; processed ones
    (Wallbridge #6182, #6186, #6190) only with --reject-processed, and only
    when the English twin is processed too, so the only indexed copy of a
    filing is never the one taken out.
  * processed non-filings (b42/b43): transcripts, a results release, an 8-K,
    a news release — rows the parser now reads as not a filing. Only with
    --reject-processed.

--apply writes backend/data_backups/fix_financial_document_kinds-<ts>.json
first: every row it changes, the Documents it relabels or deletes, and their
sections and job ids.
"""

from collections import defaultdict
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from core.financial_quirks import HAND_FIXED_MARK
from core.management.commands.reclassify_financial_documents import (
    rebuild_sections, reindex_financial, row_snapshot, write_backup,
)
from core.models import Document, FinancialDocument, FinancialHuntState
from core.tasks_financials import KIND_TO_DOCUMENT_TYPE, _revert_document, _unlink_document
from mcp_servers.financial_hunter import classify_candidate

COMMAND = 'fix_financial_document_kinds'
FRENCH_TWIN_REASON = 'French twin of an English filing already catalogued'
NON_FILING_REJECT = 'not a financial filing (parser, 2026-09-28)'
# Title suffixes of the Documents this command unlinks; --reindex finds them
# again by these (the catalogue row no longer points at them).
NON_FILING_TITLE = ' (not a financial filing)'
FRENCH_TWIN_TITLE = ' (French version, not indexed as a filing)'
# Statuses of an English row that make a 'discovered' French row a twin. A
# failed English download is not one: the French may be the only copy.
TWIN_STATUSES = ('discovered', 'queued', 'processed', 'archived')

# (id, company name contains, filename contains, fields to set, why)
HAND_FIXES = [
    (10, 'Aston Bay', 'management_discussions_and_analysis_q4',
     {'doc_kind': 'annual_fs', 'includes_mda': False},
     "the 'Download MD&A' link serves the FY2025 annual statements (all three in its sections)"),
    (1501, 'Scottie', 'interim_md_a_-_february_28-_2026',
     {'doc_kind': 'interim_mda', 'includes_mda': False},
     "Scottie's 'FS' link points at the MD&A (its sections are MD&A)"),
    (1502, 'Scottie', 'interim_fs_-_february_28-_2026',
     {'doc_kind': 'interim_fs', 'includes_mda': False},
     "Scottie's 'MDA' link points at the statements"),
    (6037, 'Tinka', 'TKMDASep30-2025',
     {'doc_kind': 'annual_mda', 'includes_mda': False, 'fiscal_year': 2025, 'fiscal_quarter': 4,
      'period_end': date(2025, 9, 30), 'period_end_inferred': False},
     'the annual MD&A for the September 30, 2025 year-end, linked under an FS heading'),
]


def _same_period(a, b) -> bool:
    if a.period_end and b.period_end:
        return a.period_end == b.period_end
    return bool(a.fiscal_quarter) and (a.fiscal_year, a.fiscal_quarter) == (b.fiscal_year, b.fiscal_quarter)


class Command(BaseCommand):
    help = 'Hand-fix mis-kinded financial documents; archive or reject French twins and non-filings'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write the changes (after a JSON backup)')
        parser.add_argument('--reject-processed', action='store_true',
                            help='With --apply: also take processed non-filings and French twins out')
        parser.add_argument('--revert', action='store_true',
                            help='With --reject-processed: delete their Documents instead of unlinking')
        parser.add_argument('--reindex', action='store_true',
                            help='With --apply: also rewrite the Chroma metadata of documents an earlier '
                                 '--apply already changed (this run\'s changes are always rewritten)')

    def handle(self, *args, **opts):
        if opts['revert'] and not opts['reject_processed']:
            raise CommandError('--revert only applies with --reject-processed')

        # 1. Hand fixes.
        fixes, repair_fixed = [], []
        for fid, company, filename, fields, why in HAND_FIXES:
            fd = FinancialDocument.objects.select_related('company', 'document').filter(id=fid).first()
            if fd is None or company.lower() not in fd.company.name.lower() or filename not in fd.source_url:
                self.stdout.write(f'  hand fix #{fid}: no {company} row with {filename!r}; skipped')
                continue
            changes = {f: (getattr(fd, f), v) for f, v in fields.items() if getattr(fd, f) != v}
            marked = any(str(x).startswith(HAND_FIXED_MARK) for x in fd.classification_reasons or [])
            if not changes and marked:
                # Already fixed. Nothing else ever rewrites its vectors'
                # metadata, so --reindex does it here.
                if opts['reindex'] and fd.status == 'processed' and fd.document_id:
                    repair_fixed.append(fd)
                continue
            fixes.append((fd, fields, why, 'doc_kind' in changes))
            self.stdout.write(f"  hand fix #{fid} {fd.company.name[:30]}: "
                              + (', '.join(f'{f}: {a} -> {b}' for f, (a, b) in changes.items()) or 'mark only')
                              + f' ({why})')

        # 2 and 3. Read every row as the fixed parser does.
        states = {s.company_id: s for s in FinancialHuntState.objects.all()}
        rows = list(FinancialDocument.objects.select_related('company', 'document', 'processing_job')
                    .exclude(status='rejected').order_by('company_id', 'id'))
        by_company = defaultdict(list)
        verdicts = {}
        for r in rows:
            by_company[r.company_id].append(r)
            state = states.get(r.company_id)
            verdicts[r.id] = classify_candidate(
                r.link_text, r.source_url, r.context_text,
                state.fiscal_year_end_month if state else None, state.fiscal_year_end_day if state else None,
                on_financials_page='on a financials page' in ' '.join(r.classification_reasons or []))

        archive, reject = [], []
        hand_fixed_ids = {fd.id for fd, *_ in fixes}
        for company_rows in by_company.values():
            english = [r for r in company_rows if not verdicts[r.id]['is_french']]
            for r in company_rows:
                if r.id in hand_fixed_ids:
                    continue
                v = verdicts[r.id]
                reason = None
                # A processed French row goes only when its English twin is
                # processed too: otherwise it is the filing's only indexed copy.
                twin_statuses = ('processed',) if r.status == 'processed' else TWIN_STATUSES
                if v['kind'] is None or v['is_negative']:
                    reason = f'{NON_FILING_REJECT}: {r.link_text[:60]!r}'
                elif v['is_french'] and any(e.doc_kind == r.doc_kind and _same_period(e, r)
                                            and e.status in twin_statuses for e in english):
                    reason = FRENCH_TWIN_REASON
                if reason is None:
                    continue
                if r.status == 'discovered' and reason == FRENCH_TWIN_REASON:
                    # Non-filings still 'discovered' are archived by
                    # reclassify_financial_documents; twins are not its job.
                    archive.append((r, reason))
                elif r.status == 'processed':
                    reject.append((r, reason))
                elif r.status == 'queued':
                    self.stdout.write(self.style.WARNING(
                        f'  #{r.id} {r.company.name}: queued with a GPU job, left alone ({reason})'))

        for r, reason in archive:
            self.stdout.write(f'  archive #{r.id} {r.company.name[:30]} {r.doc_kind} {r.period_label}: {reason}')
        for r, reason in reject:
            self.stdout.write(f"  {'revert' if opts['revert'] else 'unlink'} #{r.id} {r.company.name[:30]} "
                              f'{r.doc_kind} {r.period_label} (Document {r.document_id}): {reason}')
        self.stdout.write(self.style.MIGRATE_HEADING(
            f'{len(fixes)} hand fix(es), {len(archive)} French twin(s) to archive, '
            f'{len(reject)} processed row(s) to take out'
            + ('' if opts['reject_processed'] else ' (needs --reject-processed)')))
        repair_unlinked = []
        if opts['reindex']:
            # Documents an earlier run unlinked: the row no longer points at
            # them, the title this command gave them does.
            repair_unlinked = list(Document.objects.filter(document_type='other').filter(
                Q(title__endswith=NON_FILING_TITLE) | Q(title__endswith=FRENCH_TWIN_TITLE)))
            self.stdout.write(f'--reindex: {len(repair_fixed)} hand-fixed and {len(repair_unlinked)} unlinked '
                              f'document(s) from earlier runs to rewrite in Chroma')
        if not opts['apply']:
            self.stdout.write(self.style.NOTICE('Dry run — pass --apply to write.'))
            return
        if not opts['reject_processed']:
            reject = []
        if not (fixes or archive or reject or repair_fixed or repair_unlinked):
            self.stdout.write('Nothing to write.')
            return

        # Chroma before anything is written: the metadata of every processed
        # Document changed below is rewritten after the database write, and
        # --revert removes vectors.
        collection = None
        if reject or repair_fixed or repair_unlinked or any(
                fd.status == 'processed' and fd.document_id for fd, *_ in fixes):
            from core.tasks_financials import _chroma_collection
            collection = _chroma_collection()
            if collection is None:
                raise CommandError('ChromaDB unavailable; nothing written. The vector metadata of the '
                                   'documents this run changes is rewritten with it.')

        touched = [fd for fd, *_ in fixes] + [r for r, _ in archive] + [r for r, _ in reject]
        if touched:
            path = write_backup(COMMAND, {
                'rows': [row_snapshot(r) for r in touched],
                'documents': [
                    {'id': r.document.id, 'title': r.document.title, 'document_type': r.document.document_type,
                     'document_date': r.document.document_date, 'file_url': r.document.file_url,
                     'processing_job_id': r.processing_job_id}
                    for r in touched if r.document_id],
                'sections': {r.id: list(r.sections.values('section_type', 'heading', 'first_chunk_index',
                                                          'last_chunk_index', 'order'))
                             for r in touched if r.document_id},
            })
            self.stdout.write(f'Backup written: {path}')

        fin_reindex, unlinked = [], []
        with transaction.atomic():
            for fd, fields, why, kind_changed in fixes:
                for f, v in fields.items():
                    setattr(fd, f, v)
                fd.classification_reasons = list(fd.classification_reasons or []) + [
                    f'{HAND_FIXED_MARK}: {why} ({COMMAND}, 2026-09-28)']
                if kind_changed and fd.status == 'processed' and fd.document_id:
                    rebuild_sections(fd)
                fd.save(update_fields=list(fields) + ['classification_reasons', 'sections_indexed',
                                                      'review_flags', 'needs_review', 'updated_at'])
                if fd.status == 'processed' and fd.document_id:
                    doc = fd.document
                    doc.title = fd.display_title()[:300]
                    doc.document_type = KIND_TO_DOCUMENT_TYPE.get(fd.doc_kind, doc.document_type)
                    if fd.period_end:
                        doc.document_date = fd.period_end
                    doc.save(update_fields=['title', 'document_type', 'document_date', 'updated_at'])
                    fin_reindex.append(fd)
            for r, reason in archive:
                r.status, r.error_message = 'archived', reason
                r.save(update_fields=['status', 'error_message', 'updated_at'])
        # One transaction per rejected row: _revert_document deletes vectors
        # after its own commit, so a failure mid-way leaves earlier rows done
        # and recorded in the backup.
        for r, reason in reject:
            doc = r.document
            if opts['revert']:
                _revert_document(r, reason, collection)
                continue
            _unlink_document(r, reason)
            if doc is not None:
                label = r.link_text or r.source_url.rsplit('/', 1)[-1].split('?')[0]
                doc.document_type = 'other'
                suffix = FRENCH_TWIN_TITLE if reason == FRENCH_TWIN_REASON else NON_FILING_TITLE
                doc.title = label[:300 - len(suffix)] + suffix
                doc.save(update_fields=['title', 'document_type', 'updated_at'])
                unlinked.append(doc)
        self.stdout.write(self.style.SUCCESS(
            f'Applied: {len(fixes)} hand fix(es), {len(archive)} archived, {len(reject)} taken out.'))

        # Always, not only with --reindex: a hand-fixed row is skipped on the
        # next run and reclassify never reindexes it, and an unlinked
        # Document is no longer reachable from its row, so a write left for
        # later was never made. Metadata only; nothing is re-embedded.
        rekinded, blanked = fin_reindex + repair_fixed, unlinked + repair_unlinked
        if not (rekinded or blanked):
            return
        try:
            if rekinded:
                reindex_financial(rekinded, collection)
                self.stdout.write(f'Section metadata rewritten for {len(rekinded)} hand-fixed document(s).')
            if blanked:
                n = self._blank_financial_metadata(blanked, collection)
                self.stdout.write(f'{n} vector(s) of {len(blanked)} unlinked document(s) taken out of '
                                  f'the financial search.')
        except Exception as e:
            raise CommandError(f'Rows are written but the Chroma metadata write failed ({e}); '
                               f'run `{COMMAND} --apply --reindex` to finish it.') from e
        self.stdout.write(self.style.SUCCESS('Chroma metadata rewritten.'))

    def _blank_financial_metadata(self, docs, collection=None) -> int:
        """
        Metadata-only update of an unlinked Document's vectors: its new title
        and type, and doc_kind blanked. update() merges keys and Chroma rejects
        None, so the financial search's {"doc_kind": {"$in": ...}} filter is
        what drops them; the text is not re-embedded.
        """
        from core.chroma_payload import build_document_payload
        from core.models import DocumentChunk
        from core.tasks_financials import _chroma_collection, pipeline_config
        if collection is None:
            collection = _chroma_collection()
        if collection is None:
            raise CommandError('ChromaDB unavailable; rows are updated, run with --reindex again later')
        batch, n = pipeline_config()['CHROMA_BATCH'], 0
        for doc in docs:
            chunks = list(DocumentChunk.objects.filter(document_id=doc.id)
                          .select_related('document', 'document__company').order_by('chunk_index'))
            for start in range(0, len(chunks), batch):
                payload = build_document_payload(chunks[start:start + batch])
                if not payload['ids']:
                    continue
                present = set(collection.get(ids=payload['ids'], include=[])['ids'])
                held = [i for i, cid in enumerate(payload['ids']) if cid in present]
                if held:
                    collection.update(ids=[payload['ids'][i] for i in held],
                                      metadatas=[{**payload['metadatas'][i], 'doc_kind': ''} for i in held])
                    n += len(held)
        return n
