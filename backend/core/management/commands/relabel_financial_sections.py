"""
Re-run the section classifier over processed financial documents and write
the new ranges, after a classifier fix. Dry run by default.

    # What would change, over every processed filing
    python manage.py relabel_financial_sections

    # One filing's stored ranges next to the new ones
    python manage.py relabel_financial_sections --show 5896

    # Write it (JSON backup first), then the section metadata in ChromaDB
    python manage.py relabel_financial_sections --apply

The 2026-09-28 classifier fix is what this was written for. Measured over
the 918 processed filings before it shipped: 9,993 of 82,364 chunks change
label in 428 filings. The ones a reader sees:

  * 12 statements whose going-concern paragraph sat in an MD&A range gain
    their 'Material uncertainty related to going concern' auditor range,
    so the weekly report stops publishing no material uncertainty for them
    (the ten in the survey: Aldebaran 1829/1833, Tier One 5896/5904/5913,
    Sirios 5615/5647, Coppernico 2710, 55 North 1075, Axo 2319; plus
    CanAlaska 2461/2462). Apollo Silver 1338 loses a flag CAS 570's
    boilerplate had given it.
  * 17 statements gain a balance-sheet range (cash and working capital
    stop showing dashes: Tier One 5896, North Arrow 4674, Eminent 3019 ...);
    11 MD&As catalogued as statements (Freegold 1272, Nuvau 1407, Tinka
    6037, Corcel 2757-2763 ...) lose the balance sheet that 'Off-Balance
    Sheet Arrangements' gave them and are flagged content_kind_mismatch,
    with Aston Bay 10 (statements catalogued as an MD&A).
  * 5 processed rows are flagged content_audit_failed, status unchanged:
    two Equinox results releases and a transcript (3205, 3206, 3209), an
    Orosur results release (5134), and Honey Badger 6484 — real statements
    whose titles were images and whose old-style chunks carry no newlines,
    so no statement is recognised; a reviewer should clear that one.

What --apply writes, per processed row whose ranges changed:
  * its FinancialDocumentSection rows (replaced), sections_indexed, and the
    section and content review flags (sections_incomplete,
    mostly_unclassified, content_kind_mismatch, content_audit_failed);
  * the section_type of its chunks in ChromaDB, as a metadata-only update:
    nothing is embedded. A chunk the index does not hold yet is left to
    the hourly reconcile, which writes the same metadata.

It never changes a row's status, kind or period, and never touches a
Document or its chunks. A row the content audit would now reject stays
processed and is only flagged content_audit_failed for a reviewer. Do not
use `classify_financial_sections --reprocess` for this relabel: it runs
finalize with the audit, which holds (rejects) those rows, Honey Badger
6484 among them, and re-titles every Document it passes.
--apply writes backend/data_backups/relabel_financial_sections-<ts>.json
first: every changed row's old sections, sections_indexed, review_flags and
needs_review.

Builds a RAGManager for the ChromaDB update, so run it on the server in
the venv, not under the 850M default Celery worker. --no-chroma writes the
database only; run again without it (nothing will have changed, so pass
--reindex-all) to write the metadata.
"""

import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

COMMAND = 'relabel_financial_sections'
SECTION_FLAGS = ('sections_incomplete', 'mostly_unclassified')


def _write_backup(payload) -> Path:
    directory = Path(settings.BASE_DIR) / 'data_backups'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{COMMAND}-{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(payload, indent=1, default=str), encoding='utf-8')
    return path


def _stored_ranges(fd):
    return [{'section_type': s.section_type, 'heading': s.heading,
             'first_chunk_index': s.first_chunk_index, 'last_chunk_index': s.last_chunk_index}
            for s in fd.sections.order_by('order')]


def _has_going_concern_range(ranges) -> bool:
    from core.financial_sections import _GOING_CONCERN_HEADING
    return any(r['section_type'] == 'auditor_report' and _GOING_CONCERN_HEADING.search(r['heading'] or '')
               for r in ranges)


def relabel_plan(fd, chunks):
    """
    (new_ranges, new_flags) for one processed row. Pure apart from reading
    the row: the flags keep everything but the section and content flags,
    which are recomputed from the new ranges.
    """
    from core.financial_quirks import merge_flags, section_flags
    from core.financial_sections import audit_document, classify_chunks

    ranges = classify_chunks(chunks, fd.doc_kind)
    ok, _reason, mismatch = audit_document(fd.doc_kind, [c[2] for c in chunks], ranges)
    content = []
    if not ok:
        content.append('content_audit_failed')
    if mismatch:
        content.append('content_kind_mismatch')
    # content_kind_mismatch is the audit's alone since 2026-12-11 (a cover
    # period the kind cannot have is cover_period_conflict, which is not
    # re-read here and stays), so it is recomputed with the rest.
    kept = [f for f in (fd.review_flags or [])
            if f not in SECTION_FLAGS + ('content_audit_failed', 'content_kind_mismatch')]
    flags = merge_flags(kept, section_flags(fd.doc_kind, ranges, len(chunks)), content)
    return ranges, flags


class Command(BaseCommand):
    help = 'Re-classify the sections of processed financial documents after a classifier fix (dry run by default)'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write the changes (after a JSON backup)')
        parser.add_argument('--financial-id', type=int, action='append',
                            help='FinancialDocument id (repeatable)')
        parser.add_argument('--company-id', type=int)
        parser.add_argument('--limit', type=int, default=5000)
        parser.add_argument('--show', type=int, metavar='FINANCIAL_ID',
                            help="Print one row's stored and new ranges, write nothing")
        parser.add_argument('--no-chroma', action='store_true',
                            help='With --apply: write the database only')
        parser.add_argument('--reindex-all', action='store_true',
                            help='With --apply: rewrite ChromaDB metadata for every selected row, '
                                 'changed or not (after an earlier --no-chroma run)')

    def handle(self, *args, **opts):
        from core.financial_sections import section_map
        from core.models import FinancialDocument, FinancialDocumentSection
        from core.tasks_financials import _chroma_collection, _needs_review, _upsert_chunks, pipeline_config

        if opts.get('show'):
            return self._show(opts['show'])

        qs = (FinancialDocument.objects.filter(status='processed', document__isnull=False)
              .select_related('company', 'document'))
        if opts.get('financial_id'):
            qs = qs.filter(id__in=opts['financial_id'])
        if opts.get('company_id'):
            qs = qs.filter(company_id=opts['company_id'])
        rows = list(qs.order_by('id')[:opts['limit']])
        if not rows:
            raise CommandError('No processed financial documents match')

        transitions = Counter()
        plans = []
        gc_gained, gc_lost, bs_gained, bs_lost, flag_added = [], [], [], [], Counter()
        chunks_changed = 0
        for fd in rows:
            chunks = list(fd.document.chunks.order_by('chunk_index')
                          .values_list('chunk_index', 'section_title', 'text'))
            if not chunks:
                continue
            old = _stored_ranges(fd)
            new, flags = relabel_plan(fd, chunks)
            om, nm = section_map(old), section_map(new)
            moved = [(om.get(i), nm.get(i)) for i, _, _ in chunks if om.get(i) != nm.get(i)]
            same_ranges = [(r['section_type'], r['heading'][:300], r['first_chunk_index'], r['last_chunk_index'])
                           for r in old] == \
                          [(r['section_type'], r['heading'][:300], r['first_chunk_index'], r['last_chunk_index'])
                           for r in new]
            if same_ranges and flags == list(fd.review_flags or []):
                if opts['reindex_all']:
                    plans.append((fd, old, new, flags, False))
                continue
            transitions.update(moved)
            chunks_changed += len(moved)
            if _has_going_concern_range(new) and not _has_going_concern_range(old):
                gc_gained.append(fd.id)
            if _has_going_concern_range(old) and not _has_going_concern_range(new):
                gc_lost.append(fd.id)
            old_types, new_types = set(om.values()), set(nm.values())
            if 'balance_sheet' in new_types - old_types:
                bs_gained.append(fd.id)
            if 'balance_sheet' in old_types - new_types:
                bs_lost.append(fd.id)
            for f in set(flags) - set(fd.review_flags or []):
                flag_added[f] += 1
            plans.append((fd, old, new, flags, True))

        changed = [p for p in plans if p[4]]
        self.stdout.write(self.style.MIGRATE_HEADING(
            f'{len(rows)} processed row(s) read; {len(changed)} would change '
            f'({chunks_changed} chunk label(s))'))
        for (a, b), n in transitions.most_common(15):
            self.stdout.write(f'  {n:>6}  {a or "-"} -> {b or "-"}')
        self.stdout.write(f'  going-concern auditor range gained: {len(gc_gained)} {gc_gained[:30]}')
        self.stdout.write(f'  going-concern auditor range lost:   {len(gc_lost)} {gc_lost[:30]}')
        self.stdout.write(f'  balance-sheet range gained: {len(bs_gained)} {bs_gained[:30]}')
        self.stdout.write(f'  balance-sheet range lost:   {len(bs_lost)} {bs_lost[:30]}')
        for f, n in flag_added.most_common():
            self.stdout.write(f'  flag added: {f} x{n}')

        if not opts['apply']:
            self.stdout.write(self.style.NOTICE('Dry run — pass --apply to write.'))
            return
        if not plans:
            self.stdout.write('Nothing to write.')
            return

        collection = None
        if not opts['no_chroma']:
            collection = _chroma_collection()
            if collection is None:
                raise CommandError('ChromaDB unavailable; nothing written. Retry, or pass --no-chroma.')

        path = _write_backup({
            'command': COMMAND, 'at': datetime.now().isoformat(),
            'rows': [{'financial_document_id': fd.id, 'document_id': fd.document_id,
                      'sections': old, 'sections_indexed': fd.sections_indexed,
                      'review_flags': fd.review_flags, 'needs_review': fd.needs_review}
                     for fd, old, _new, _flags, is_change in plans if is_change],
        })
        self.stdout.write(f'Backup: {path}')

        batch = pipeline_config()['CHROMA_BATCH']
        written = vectors = 0
        for fd, _old, new, flags, is_change in plans:
            if is_change:
                with transaction.atomic():
                    fd.sections.all().delete()
                    FinancialDocumentSection.objects.bulk_create([
                        FinancialDocumentSection(
                            financial_document=fd, section_type=r['section_type'], heading=r['heading'][:300],
                            first_chunk_index=r['first_chunk_index'], last_chunk_index=r['last_chunk_index'],
                            order=i,
                        ) for i, r in enumerate(new)
                    ])
                    fd.sections_indexed = sorted({r['section_type'] for r in new})
                    fd.review_flags = flags
                    fd.needs_review = _needs_review(flags, fd.reviewed_flags)
                    fd.save(update_fields=['sections_indexed', 'review_flags', 'needs_review', 'updated_at'])
                written += 1
            if collection is not None:
                vectors += _upsert_chunks(collection, fd, fd.document, new, batch, embed_missing=False)
        self.stdout.write(self.style.SUCCESS(
            f'{written} row(s) relabelled; {vectors} chunk(s) of section metadata updated in ChromaDB'))

    def _show(self, financial_id):
        from core.models import FinancialDocument

        fd = FinancialDocument.objects.filter(id=financial_id, document__isnull=False) \
            .select_related('company', 'document').first()
        if fd is None:
            raise CommandError(f'No financial document {financial_id} with a linked Document')
        chunks = list(fd.document.chunks.order_by('chunk_index')
                      .values_list('chunk_index', 'section_title', 'text'))
        new, flags = relabel_plan(fd, chunks)
        self.stdout.write(self.style.MIGRATE_HEADING(
            f'{fd.company.name} — {fd.doc_kind} {fd.period_label} (document {fd.document_id}, '
            f'{len(chunks)} chunks, status {fd.status})'))
        for label, ranges in (('stored', _stored_ranges(fd)), ('new', new)):
            self.stdout.write(f'  {label}:')
            for r in ranges:
                self.stdout.write(f"    [{r['first_chunk_index']:>3}-{r['last_chunk_index']:<3}] "
                                  f"{r['section_type']:<18} {r['heading'][:70]}")
        self.stdout.write(f'  flags: {list(fd.review_flags or [])} -> {flags}')
