"""
Re-run the classifier over stored catalogue rows — no crawl — after a parser
fix, showing what would change and applying it on request.

    # What the current parser says about every flagged row (diff only)
    python manage.py reclassify_financial_documents

    # One company, all rows, apply the changes
    python manage.py reclassify_financial_documents --company-name "1911 Gold" --all --apply

    # Also push corrected period metadata into ChromaDB for processed rows
    python manage.py reclassify_financial_documents --all --apply --reindex

Every row keeps the three strings the classifier read (link text, URL,
row/heading context), so a fix to mcp_servers/financial_hunter.py can be
replayed over the whole catalogue in seconds. Kind, fiscal year, quarter,
period end and includes_mda are updated; the review flags are recomputed;
a processed row's Document title and date follow. The GPU job is never
touched — a kind change on a queued row is reported, not re-queued.
"""

from collections import defaultdict

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.financial_quirks import (
    candidate_flags, duplicate_period_flags, merge_flags, needs_review, year_end_conflict_flags,
)
from core.models import Company, FinancialDocument, FinancialHuntState
from core.tasks_financials import (
    AUTO_ARCHIVE_PREFIXES, KIND_TO_DOCUMENT_TYPE, archive_reason, backfill_cutoff_for,
    pipeline_config,
)
from django.utils import timezone
from mcp_servers.financial_hunter import classify_candidate

FIELDS = ('doc_kind', 'fiscal_year', 'fiscal_quarter', 'period_end', 'period_end_inferred', 'includes_mda')


class Command(BaseCommand):
    help = 'Replay the financial-document classifier over stored rows after a parser fix'

    def add_arguments(self, parser):
        parser.add_argument('--company-id', type=int)
        parser.add_argument('--company-name', type=str)
        parser.add_argument('--all', action='store_true', help='All rows, not only flagged ones')
        parser.add_argument('--apply', action='store_true', help='Write the changes')
        parser.add_argument('--reindex', action='store_true',
                            help='With --apply: re-upsert processed rows into ChromaDB')
        parser.add_argument('--limit', type=int, default=5000)

    def handle(self, *args, **opts):
        qs = FinancialDocument.objects.select_related('company', 'document')
        if not opts['all']:
            qs = qs.exclude(review_flags=[])
        if opts.get('company_id'):
            qs = qs.filter(company_id=opts['company_id'])
        if opts.get('company_name'):
            ids = list(Company.objects.filter(name__icontains=opts['company_name']).values_list('id', flat=True))
            if not ids:
                raise CommandError(f"No company matches '{opts['company_name']}'")
            qs = qs.filter(company_id__in=ids)
        rows = list(qs.order_by('company_id', 'id')[:opts['limit']])
        if not rows:
            self.stdout.write('Nothing to reclassify.')
            return

        states = {s.company_id: s for s in FinancialHuntState.objects.filter(
            company_id__in={r.company_id for r in rows})}
        by_company = defaultdict(list)
        for r in rows:
            by_company[r.company_id].append(r)

        cfg = pipeline_config()
        cutoff = backfill_cutoff_for(timezone.localdate(), cfg)
        changed, flag_changes, to_reindex = [], 0, []
        status_changes = 0
        dirty = set()
        for company_id, company_rows in by_company.items():
            state = states.get(company_id)
            fye_m = state.fiscal_year_end_month if state else None
            fye_d = state.fiscal_year_end_day if state else None
            for r in company_rows:
                verdict = classify_candidate(
                    r.link_text, r.source_url, r.context_text, fye_m, fye_d,
                    on_financials_page='on a financials page' in ' '.join(r.classification_reasons or []),
                )
                if verdict['kind'] is None:
                    # The parser no longer thinks this is a filing at all.
                    # Say so; do not silently re-kind it.
                    self.stdout.write(self.style.WARNING(
                        f"  #{r.id} {r.company.name}: parser now returns no kind "
                        f"(negative={verdict['is_negative']}) for {r.link_text!r}; left unchanged"))
                    continue
                before = {f: getattr(r, f) for f in FIELDS}
                after = {
                    'doc_kind': verdict['kind'], 'fiscal_year': verdict['fiscal_year'],
                    'fiscal_quarter': verdict['fiscal_quarter'], 'period_end': verdict['period_end'],
                    'period_end_inferred': verdict['period_end_inferred'],
                    'includes_mda': verdict['includes_mda'],
                }
                diffs = {f: (before[f], after[f]) for f in FIELDS if before[f] != after[f]}
                if diffs:
                    changed.append((r, diffs))
                    dirty.add(r.id)
                    for f, (a, b) in diffs.items():
                        setattr(r, f, b)
                    r.classification_score = verdict['score']
                    r.classification_reasons = verdict['score_reasons']
                    self.stdout.write(
                        f"  #{r.id:<6} {r.company.name[:28]:<28} "
                        + ', '.join(f'{f}: {a} -> {b}' for f, (a, b) in diffs.items()))
                # A row archived (or not) on the old reading is re-decided on
                # the new one, so a filing archived as 'fiscal 1911' comes back
                # once it reads as 2021. Human archives (URL too long, size)
                # are left alone.
                reason = archive_reason(r, cfg, cutoff)
                if r.status == 'discovered' and reason:
                    r.status, r.error_message = 'archived', reason
                    status_changes += 1
                    dirty.add(r.id)
                    self.stdout.write(f"  #{r.id:<6} status: discovered -> archived ({reason})")
                elif r.status == 'archived' and not reason \
                        and r.error_message.startswith(AUTO_ARCHIVE_PREFIXES):
                    r.status, r.error_message = 'discovered', ''
                    status_changes += 1
                    dirty.add(r.id)
                    self.stdout.write(f"  #{r.id:<6} status: archived -> discovered (will queue on the next visit)")

            # Flags are a per-company computation (duplicates, year-end).
            per_row = candidate_flags  # alias for readability
            dup = duplicate_period_flags(company_rows)
            conflict = year_end_conflict_flags(company_rows, fye_m)
            for r in company_rows:
                flags = merge_flags(
                    per_row({
                        'kind': r.doc_kind, 'fiscal_year': r.fiscal_year,
                        'fiscal_quarter': r.fiscal_quarter, 'period_end': r.period_end,
                        'period_end_inferred': r.period_end_inferred,
                        'score': r.classification_score, 'score_reasons': r.classification_reasons,
                    }),
                    dup.get(r.id, []), conflict.get(r.id, []),
                    [f for f in (r.review_flags or []) if f in ('sections_incomplete', 'mostly_unclassified')],
                )
                if flags != list(r.review_flags or []):
                    flag_changes += 1
                    dirty.add(r.id)
                    r.review_flags = flags
                    r.needs_review = needs_review(flags)

        self.stdout.write(self.style.MIGRATE_HEADING(
            f'{len(rows)} row(s) replayed: {len(changed)} field change(s), '
            f'{status_changes} status change(s), {flag_changes} flag change(s)'))
        if not opts['apply']:
            self.stdout.write(self.style.NOTICE('Dry run — pass --apply to write.'))
            return

        kind_changed = {r.id for r, diffs in changed if 'doc_kind' in diffs}
        field_changed = {r.id for r, _ in changed}
        with transaction.atomic():
            for r in rows:
                if r.id not in dirty:
                    continue
                r.save(update_fields=list(FIELDS) + [
                    'classification_score', 'classification_reasons', 'review_flags',
                    'needs_review', 'status', 'error_message', 'updated_at'])
                if r.status == 'processed' and r.document_id and r.id in field_changed:
                    doc = r.document
                    doc.title = r.display_title()[:300]
                    doc.document_type = KIND_TO_DOCUMENT_TYPE.get(r.doc_kind, doc.document_type)
                    if r.period_end:
                        doc.document_date = r.period_end
                    doc.save(update_fields=['title', 'document_type', 'document_date', 'updated_at'])
                    to_reindex.append(r)
                if r.status == 'queued' and r.id in kind_changed:
                    self.stdout.write(self.style.WARNING(
                        f"  #{r.id}: kind changed while a GPU job is queued; the job type is unchanged"))
        self.stdout.write(self.style.SUCCESS(f'Applied: {len(dirty)} row(s) written.'))

        if opts['reindex'] and to_reindex:
            from core.chroma_payload import build_document_payload, load_financial_context
            from core.models import DocumentChunk
            from core.tasks_financials import _chroma_collection, pipeline_config
            collection = _chroma_collection()
            if collection is None:
                raise CommandError('ChromaDB unavailable; rows are updated, run --reindex again later')
            batch = pipeline_config()['CHROMA_BATCH']
            fins, sections = load_financial_context([r.document_id for r in to_reindex])
            n = 0
            for r in to_reindex:
                chunks = list(DocumentChunk.objects.filter(document_id=r.document_id)
                              .select_related('document', 'document__company').order_by('chunk_index'))
                for start in range(0, len(chunks), batch):
                    payload = build_document_payload(chunks[start:start + batch], fins, sections)
                    if payload['ids']:
                        collection.upsert(ids=payload['ids'], documents=payload['documents'],
                                          metadatas=payload['metadatas'])
                        n += len(payload['ids'])
            self.stdout.write(self.style.SUCCESS(f'{n} vector(s) re-upserted for {len(to_reindex)} document(s).'))
