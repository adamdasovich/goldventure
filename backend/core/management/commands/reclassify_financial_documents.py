"""
Re-run the classifier over stored catalogue rows — no crawl — after a parser
fix, showing what would change and applying it on request.

    # What the current parser says about every flagged row (diff only)
    python manage.py reclassify_financial_documents

    # One company, all rows, apply the changes
    python manage.py reclassify_financial_documents --company-name "1911 Gold" --all --apply

    # Every row; also rewrite the Chroma metadata of processed rows that did
    # not change (repairs a run whose metadata write failed)
    python manage.py reclassify_financial_documents --all --apply --reindex

A processed row whose kind or period changes always has its Chroma metadata
rewritten after the write (metadata only, nothing re-embedded), so --apply
refuses to start while Chroma is down if any such row would change.

Every row keeps the three strings the classifier read (link text, URL,
row/heading context), so a fix to mcp_servers/financial_hunter.py can be
replayed over the whole catalogue in seconds. Kind, fiscal year, quarter,
period end and includes_mda are updated; the review flags are recomputed;
a processed row's Document title and date follow. The GPU job is never
touched — a kind change on a queued row is reported, not re-queued.

What the link cannot overrule (2026-09-28, after replays kept reverting
fixes):
  * a row the parser now reads as a non-filing (a transcript, an ESTMA
    report) is never re-kinded; a 'discovered' one is archived so the next
    visit does not queue it, anything further along is only reported
    (fix_financial_document_kinds deals with processed ones);
  * a row marked fixed by hand (financial_quirks.HAND_FIXED_MARK), or whose
    period was read from its own cover (read_financial_covers), keeps its
    kind, period and includes_mda;
  * a 'discovered' row that is the same PDF as another row at a second
    address is archived (tasks_financials.archive_same_documents);
  * flags a reviewer cleared (reviewed_flags) do not set needs_review;
  * a processed row keeps the period its own cover names, as finalize read
    it, and is marked as including the MD&A when its sections show one;
  * a processed row whose kind changes gets its sections re-classified for
    the new kind, so the reindex writes current section metadata.
The company's year-end is re-learned from the replayed annual filings and
used for the replay; --apply stores it. A row's stored date counts only
where the link is not its source (a processed cover, a hand fix, a cover
read): Apollo's two posting dates, stored as February period ends, re-taught
February on every replay. Review flags the link cannot recompute (section
flags, finalize's content-audit flags) are kept.

Every row is replayed unless --limit is given, and --limit cuts between
companies, never inside one: duplicate flags and the year-end are
per-company computations.

--apply writes backend/data_backups/reclassify_financial_documents-<ts>.json
first: every row it changes, as it was, with its sections when they are
rebuilt, and every hunt state whose year-end it changes.
"""

import json
from collections import defaultdict
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.financial_quirks import (
    candidate_flags, content_includes_mda, duplicate_period_flags, is_cover_read, is_hand_fixed,
    merge_flags, section_flags, year_end_conflict_flags,
)
from core.models import Company, FinancialDocument, FinancialHuntState
from core.tasks_financials import (
    ANNUAL_CALENDAR_KINDS, AUTO_ARCHIVE_PREFIXES, CONTENT_REVIEW_FLAGS, COVER_FLAGS, KIND_TO_DOCUMENT_TYPE,
    _needs_review, archive_reason, archive_same_documents, backfill_cutoff_for, pipeline_config,
)
from django.db.models import Count
from django.utils import timezone
from mcp_servers.financial_hunter import (
    FiscalCalendar, classify_candidate, learn_fiscal_year_end, parse_period_era,
)

FIELDS = ('doc_kind', 'fiscal_year', 'fiscal_quarter', 'period_end', 'period_end_inferred', 'includes_mda')
SNAPSHOT_FIELDS = FIELDS + ('status', 'error_message', 'classification_score', 'classification_reasons',
                            'review_flags', 'needs_review', 'sections_indexed', 'document_id')
SECTION_FLAGS = ('sections_incomplete', 'mostly_unclassified')
# Flags a replay cannot recompute from the link, so it keeps them: the
# section flags, and finalize's content audit (content_kind_mismatch,
# content_audit_failed), which a replay used to drop, clearing needs_review.
KEPT_FLAGS = SECTION_FLAGS + CONTENT_REVIEW_FLAGS + COVER_FLAGS
# Fields duplicate_period_flags / year_end_conflict_flags read, loaded for the
# company rows a run does not replay.
FLAG_FIELDS = ('id', 'company', 'doc_kind', 'fiscal_year', 'fiscal_quarter', 'period_end',
               'period_end_inferred', 'status', 'error_message', 'canonical_url')
# Archive reason for a 'discovered' row the parser no longer reads as a
# filing. Deliberately not in AUTO_ARCHIVE_PREFIXES: a later replay never
# puts a non-filing back in the queue.
NON_FILING_REASON = 'the parser reads it as a non-filing'


def backup_dir() -> Path:
    return Path(settings.BASE_DIR) / 'data_backups'


def write_backup(command: str, payload) -> Path:
    """JSON copy of what an --apply is about to change."""
    directory = backup_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{command}-{timezone.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(payload, indent=1, default=str), encoding='utf-8')
    return path


def row_snapshot(r) -> dict:
    return {'id': r.id, 'company_id': r.company_id, **{f: getattr(r, f) for f in SNAPSHOT_FIELDS}}


def cover_period(r, calendar):
    """The period a processed document's own cover names, read as finalize reads it."""
    from core.models import DocumentChunk
    texts = (DocumentChunk.objects.filter(document_id=r.document_id)
             .order_by('chunk_index').values_list('text', flat=True)[:3])
    p = parse_period_era(' '.join(t or '' for t in texts)[:4000], calendar)
    return p if p['period_end'] and not p['inferred'] else None


def rebuild_sections(r):
    """Re-classify a processed document's sections for its (new) kind."""
    from core.financial_sections import classify_chunks
    from core.models import DocumentChunk, FinancialDocumentSection
    chunks = list(DocumentChunk.objects.filter(document_id=r.document_id).order_by('chunk_index')
                  .values_list('chunk_index', 'section_title', 'text'))
    ranges = classify_chunks(chunks, r.doc_kind)
    r.sections.all().delete()
    FinancialDocumentSection.objects.bulk_create([
        FinancialDocumentSection(
            financial_document=r, section_type=x['section_type'], heading=x['heading'][:300],
            first_chunk_index=x['first_chunk_index'], last_chunk_index=x['last_chunk_index'], order=i,
        ) for i, x in enumerate(ranges)
    ])
    r.sections_indexed = sorted({x['section_type'] for x in ranges})
    kept = [f for f in (r.review_flags or []) if f not in SECTION_FLAGS]
    r.review_flags = merge_flags(kept, section_flags(r.doc_kind, ranges, len(chunks)))
    r.needs_review = _needs_review(r.review_flags, r.reviewed_flags)


def recheck_content_kind(r) -> bool:
    """A person relabelled this processed row: content_kind_mismatch is
    recomputed from the content audit under its (new) kind, and kept only
    when the audit still reads the other family. Finalize sets the flag from
    the audit and from a cover period the kind cannot have; the relabel puts
    a person's kind and period in place of both readings, so the flag it
    left behind no longer said anything (2026-12-09: 18 hand-fixed rows,
    Domestic Metals FD9040 / FD9042 among them, carried it though the audit
    read no mismatch). Not for the replay, which cannot re-read a cover.
    The cover's own flag (cover_period_conflict, since 2026-12-11) goes for
    the same reason: the person's kind and period answer it. Returns True
    when a flag changed."""
    from core.financial_sections import audit_document, classify_chunks
    from core.models import DocumentChunk
    chunks = list(DocumentChunk.objects.filter(document_id=r.document_id).order_by('chunk_index')
                  .values_list('chunk_index', 'section_title', 'text'))
    if not chunks:
        return False
    _ok, _reason, mismatch = audit_document(r.doc_kind, [c[2] for c in chunks], classify_chunks(chunks, r.doc_kind))
    before = list(r.review_flags or [])
    flags = [f for f in before if f not in ('content_kind_mismatch', 'cover_period_conflict')]
    r.review_flags = merge_flags(flags, ['content_kind_mismatch'] if mismatch else [])
    r.needs_review = _needs_review(r.review_flags, r.reviewed_flags)
    return before != r.review_flags


def keeps_classification(r) -> bool:
    """The link is not this row's source: fixed by hand, read from its cover,
    or re-kinded from its text at finalize (financial_content_decisions)."""
    from core.financial_content_decisions import is_content_kinded
    return (is_hand_fixed(r.classification_reasons) or is_cover_read(r.classification_reasons)
            or is_content_kinded(r.classification_reasons))


class Command(BaseCommand):
    help = 'Replay the financial-document classifier over stored rows after a parser fix'

    def add_arguments(self, parser):
        parser.add_argument('--company-id', type=int)
        parser.add_argument('--company-name', type=str)
        parser.add_argument('--all', action='store_true', help='All rows, not only flagged ones')
        parser.add_argument('--apply', action='store_true', help='Write the changes')
        parser.add_argument('--reindex', action='store_true',
                            help='With --apply: also rewrite the Chroma metadata of processed rows that '
                                 'did not change (changed ones are always rewritten)')
        parser.add_argument('--limit', type=int, default=None,
                            help='Replay whole companies, in id order, up to about this many rows '
                                 '(default: no limit)')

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
        if opts['limit']:
            # Whole companies only. A row slice (the old default of 5,000,
            # against 6,657 rows on 2026-09-28) silently skipped the
            # highest-id companies and replayed the one at the cut in part,
            # so its duplicate and year-end flags and its learned year-end
            # were computed from half its catalogue.
            keep, total, skipped_rows = [], 0, 0
            for c in qs.order_by().values('company_id').annotate(n=Count('id')).order_by('company_id'):
                if skipped_rows or (keep and total + c['n'] > opts['limit']):
                    skipped_rows += c['n']
                    continue
                keep.append(c['company_id'])
                total += c['n']
            if skipped_rows:
                self.stdout.write(self.style.WARNING(
                    f'--limit {opts["limit"]}: {skipped_rows} row(s) of companies after id {keep[-1]} '
                    f'not replayed'))
            qs = qs.filter(company_id__in=keep)
        rows = list(qs.order_by('company_id', 'id'))
        if not rows:
            self.stdout.write('Nothing to reclassify.')
            return

        states = {s.company_id: s for s in FinancialHuntState.objects.filter(
            company_id__in={r.company_id for r in rows})}
        by_company = defaultdict(list)
        for r in rows:
            by_company[r.company_id].append(r)
        # The company rows NOT replayed here (a run over flagged rows only).
        # Their stored annual dates feed the year-end, so it is re-learned
        # from each company's whole catalogue, and they take part in the
        # duplicate flags, so replaying part of a company cannot clear a
        # duplicate its other rows justify. Only replayed rows are written.
        replayed = {r.id for r in rows}
        others = defaultdict(list)
        other_annual = defaultdict(list)
        for o in FinancialDocument.objects.filter(company_id__in=list(by_company)).only(*FLAG_FIELDS):
            if o.id in replayed:
                continue
            others[o.company_id].append(o)
            if (o.status != 'rejected' and o.doc_kind in ANNUAL_CALENDAR_KINDS
                    and o.period_end and not o.period_end_inferred):
                other_annual[o.company_id].append(o.period_end)

        cfg = pipeline_config()
        cutoff = backfill_cutoff_for(timezone.localdate(), cfg)
        changed, flag_changes, to_reindex = [], 0, []
        status_changes = 0
        dirty = set()
        snapshots = {r.id: row_snapshot(r) for r in rows}
        state_changes = []
        non_filings = []
        for company_id, company_rows in by_company.items():
            state = states.get(company_id)
            fye_m = state.fiscal_year_end_month if state else None
            fye_d = state.fiscal_year_end_day if state else None

            calendar = state.fiscal_calendar() if state else FiscalCalendar()

            def replay(cal, company_rows=company_rows):
                return {r.id: classify_candidate(
                    r.link_text, r.source_url, r.context_text, cal.month, cal.day,
                    on_financials_page='on a financials page' in ' '.join(r.classification_reasons or []),
                    calendar=cal,
                ) for r in company_rows}

            verdicts = replay(calendar)
            # The year-end as the hunt would learn it: this reading, plus the
            # stored dates the link did not produce (a processed document's
            # own cover, a hand fix, a cover read). Altius and Gold Terra
            # carried pre-change year-ends.
            annual = [verdicts[r.id]['period_end'] for r in company_rows
                      if r.status != 'rejected' and not verdicts[r.id]['is_negative']
                      and not keeps_classification(r)
                      and verdicts[r.id]['kind'] in ANNUAL_CALENDAR_KINDS
                      and verdicts[r.id]['period_end'] and not verdicts[r.id]['period_end_inferred']]
            annual += [r.period_end for r in company_rows
                       if r.status != 'rejected' and r.doc_kind in ANNUAL_CALENDAR_KINDS
                       and (r.status == 'processed' or keeps_classification(r))
                       and r.period_end and not r.period_end_inferred]
            learned = learn_fiscal_year_end(calendar.learnable(annual + other_annual[company_id]))
            if state is not None and not state.fiscal_year_end_locked and learned[0] \
                    and learned != (fye_m, fye_d):
                self.stdout.write(f"  {company_rows[0].company.name[:40]}: year-end "
                                  f"{fye_m}/{fye_d} -> {learned[0]}/{learned[1]}")
                state_changes.append((state, (fye_m, fye_d)))
                fye_m, fye_d = learned
                state.fiscal_year_end_month, state.fiscal_year_end_day = learned
                calendar = state.fiscal_calendar()
                verdicts = replay(calendar)

            for r in company_rows:
                verdict = verdicts[r.id]
                if verdict['kind'] is None or verdict['is_negative']:
                    # The parser no longer reads this as a filing. Never
                    # re-kind it (a negative row still carries a kind read
                    # off the row, and used to be re-kinded and un-archived);
                    # keep a 'discovered' one out of the next visit's queue.
                    if r.status == 'discovered':
                        r.status = 'archived'
                        r.error_message = f'{NON_FILING_REASON}: {r.link_text[:80]!r}'
                        status_changes += 1
                        dirty.add(r.id)
                        self.stdout.write(f"  #{r.id:<6} status: discovered -> archived "
                                          f"(not a filing: {r.link_text[:50]!r})")
                    elif r.status in ('queued', 'processed', 'failed'):
                        non_filings.append(r)
                        self.stdout.write(self.style.WARNING(
                            f"  #{r.id} {r.company.name}: {r.status}, but the parser reads "
                            f"{r.link_text[:50]!r} as a non-filing; left for fix_financial_document_kinds"))
                    continue
                before = {f: getattr(r, f) for f in FIELDS}
                if keeps_classification(r):
                    after = dict(before)
                else:
                    after = {
                        'doc_kind': verdict['kind'], 'fiscal_year': verdict['fiscal_year'],
                        'fiscal_quarter': verdict['fiscal_quarter'], 'period_end': verdict['period_end'],
                        'period_end_inferred': verdict['period_end_inferred'],
                        'includes_mda': verdict['includes_mda'],
                    }
                    if r.status == 'processed' and r.document_id:
                        # The document's own text outranks the link, as in
                        # finalize: its sections say whether it carries the
                        # MD&A, its cover what period it covers.
                        after['includes_mda'] = after['includes_mda'] or content_includes_mda(
                            after['doc_kind'], r.sections_indexed)
                        if after['period_end'] == before['period_end']:
                            # The same date the cover gave finalize: a link
                            # that can only infer it does not make it inferred
                            # (Altius's 'Q2 2026' rows, 2026-09-29).
                            after['period_end_inferred'] = before['period_end_inferred']
                        if any(after[f] != before[f] for f in ('period_end', 'fiscal_year', 'fiscal_quarter')):
                            p = cover_period(r, calendar)
                            if p:
                                after['period_end'], after['period_end_inferred'] = p['period_end'], False
                                if p['fiscal_year']:
                                    after['fiscal_year'] = p['fiscal_year']
                                if p['fiscal_quarter'] and (p['fiscal_quarter'] == 4) == (
                                        after['doc_kind'] in ANNUAL_CALENDAR_KINDS):
                                    after['fiscal_quarter'] = p['fiscal_quarter']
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

            for r in archive_same_documents(company_rows + others[company_id],
                                            writable={r.id for r in company_rows}):
                status_changes += 1
                dirty.add(r.id)
                self.stdout.write(f"  #{r.id:<6} status: discovered -> archived ({r.error_message})")

            # Flags are a per-company computation (duplicates, year-end).
            per_row = candidate_flags  # alias for readability
            dup = duplicate_period_flags(company_rows + others[company_id])
            conflict = year_end_conflict_flags(company_rows + others[company_id], fye_m,
                                               bool(state and state.fiscal_year_end_locked), calendar=calendar)
            for r in company_rows:
                flags = merge_flags(
                    per_row({
                        'kind': r.doc_kind, 'fiscal_year': r.fiscal_year,
                        'fiscal_quarter': r.fiscal_quarter, 'period_end': r.period_end,
                        'period_end_inferred': r.period_end_inferred,
                        'score': r.classification_score, 'score_reasons': r.classification_reasons,
                    }),
                    dup.get(r.id, []), conflict.get(r.id, []),
                    [f for f in (r.review_flags or []) if f in KEPT_FLAGS],
                )
                if flags != list(r.review_flags or []) or r.needs_review != _needs_review(flags, r.reviewed_flags):
                    flag_changes += 1
                    dirty.add(r.id)
                    r.review_flags = flags
                    r.needs_review = _needs_review(flags, r.reviewed_flags)

        self.stdout.write(self.style.MIGRATE_HEADING(
            f'{len(rows)} row(s) replayed: {len(changed)} field change(s), '
            f'{status_changes} status change(s), {flag_changes} flag change(s), '
            f'{len(state_changes)} year-end change(s), '
            f'{len(non_filings)} queued/processed/failed non-filing(s) left alone'))
        kind_changed = {r.id for r, diffs in changed if 'doc_kind' in diffs}
        field_changed = {r.id for r, _ in changed}
        # --reindex: every processed row replayed, changed or not, so a run
        # whose metadata write failed (or predates the write being automatic)
        # can be finished. A changed row is always rewritten below.
        repair = [r for r in rows if opts['reindex'] and r.status == 'processed' and r.document_id
                  and r.id not in field_changed]
        if opts['reindex']:
            self.stdout.write(f'--reindex: {len(repair)} unchanged processed document(s) to rewrite in Chroma')
        if not opts['apply']:
            self.stdout.write(self.style.NOTICE('Dry run — pass --apply to write.'))
            return
        if not dirty and not state_changes and not repair:
            self.stdout.write('Nothing to write.')
            return

        # Chroma before anything is written. A processed row whose kind or
        # period changes has its vector metadata rewritten after the write;
        # left to --reindex, a plain --apply re-kinded it in the database
        # only, and no later replay reached it (its fields no longer change).
        collection = None
        if repair or any(r.status == 'processed' and r.document_id and r.id in field_changed for r in rows):
            from core.tasks_financials import _chroma_collection
            collection = _chroma_collection()
            if collection is None:
                raise CommandError('ChromaDB unavailable; nothing written. The vector metadata of the '
                                   'processed documents this run changes is rewritten with it.')

        rebuild = {r.id for r in rows
                   if r.id in kind_changed and r.status == 'processed' and r.document_id}
        if dirty or state_changes:
            path = write_backup('reclassify_financial_documents', {
                'rows': [snapshots[r.id] for r in rows if r.id in dirty],
                'documents': [
                    {'id': r.document.id, 'title': r.document.title,
                     'document_type': r.document.document_type, 'document_date': r.document.document_date}
                    for r in rows if r.id in field_changed and r.status == 'processed' and r.document_id],
                'sections': {r.id: list(r.sections.values('section_type', 'heading', 'first_chunk_index',
                                                          'last_chunk_index', 'order'))
                             for r in rows if r.id in rebuild},
                'hunt_states': [{'company_id': s.company_id, 'fiscal_year_end_month': m,
                                 'fiscal_year_end_day': d} for s, (m, d) in state_changes],
            })
            self.stdout.write(f'Backup written: {path}')
        with transaction.atomic():
            for s, _ in state_changes:
                s.save(update_fields=['fiscal_year_end_month', 'fiscal_year_end_day', 'updated_at'])
            for r in rows:
                if r.id not in dirty:
                    continue
                if r.id in rebuild:
                    # Sections were classified for the old kind (an MD&A
                    # read as statements finds no MD&A overview); the
                    # reindex below would otherwise write that stale metadata.
                    rebuild_sections(r)
                r.save(update_fields=list(FIELDS) + [
                    'classification_score', 'classification_reasons', 'review_flags',
                    'needs_review', 'status', 'error_message', 'sections_indexed', 'updated_at'])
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

        if to_reindex or repair:
            try:
                reindex_financial(to_reindex + repair, collection)
            except Exception as e:
                raise CommandError(f'Rows are written but the Chroma metadata write failed ({e}); run '
                                   f'this command again with --apply --reindex to finish it.') from e
            self.stdout.write(self.style.SUCCESS(
                f'Section metadata rewritten for {len(to_reindex) + len(repair)} document(s).'))


def reindex_financial(fds, collection=None):
    """
    Rewrite the Chroma metadata of processed rows from their stored sections,
    through finalize's own writer: metadata-only updates for chunks already
    indexed. Upserting the text instead re-embedded every chunk through Voyage.
    """
    from core.tasks_financials import _chroma_collection, _upsert_chunks
    if collection is None:
        collection = _chroma_collection()
    if collection is None:
        raise CommandError('ChromaDB unavailable; rows are updated, run --reindex again later')
    batch = pipeline_config()['CHROMA_BATCH']
    for r in fds:
        ranges = list(r.sections.values('section_type', 'first_chunk_index', 'last_chunk_index'))
        # A chunk the index does not hold yet is left to the hourly
        # reconcile, which reads the same section metadata: a relabel
        # embeds nothing.
        _upsert_chunks(collection, r, r.document, ranges, batch, embed_missing=False)
