"""
Apply a reviewer's decisions on financial-document rows from a JSON file:
relabel, reject, mark reviewed, and set (and lock) a company's year-end,
with the previous year-end and the last period end filed under it when the
company changed year-end ("previous_month", "previous_day", "changed_after").
Dry run by default.

    python manage.py apply_financial_decisions decisions.json
    python manage.py apply_financial_decisions decisions.json --apply

The file (2026-09-29, the first review of the queue):

    {"year_ends": [
        {"company_id": 57, "company": "Tudor Gold", "month": 12, "day": 31, "lock": true,
         "why": "changed from March 31 to December 31 in 2025"}],
     "rows": [
        {"id": 886, "company": "ATEX", "action": "relabel",
         "fields": {"doc_kind": "interim_fs", "fiscal_year": 2025, "fiscal_quarter": 3,
                    "period_end": "2025-09-30", "period_end_inferred": false},
         "reviewed": ["year_end_conflict"], "why": "cover: three and twelve months ended ..."},
        {"id": 941, "company": "Grizzly", "action": "reject", "why": "same text as #945"},
        {"id": 2912, "company": "Emerita", "action": "mark_reviewed",
         "reviewed": ["sections_incomplete"], "why": "..."}]}

Every row is matched by id AND a company-name fragment, so a stale file
cannot touch a renumbered row. A relabel carries financial_quirks.
HAND_FIXED_MARK, so later replays keep it; a processed row that changes kind
has its sections re-classified, and every processed row relabelled has its
content_kind_mismatch recomputed from the content audit under its kind
(recheck_content_kind, 2026-12-09) and its Document title and date and its
Chroma metadata rewritten (metadata only, nothing re-embedded), as
fix_financial_document_kinds does. A reject goes
through the superuser reject, which tears a processed row's Document down.
'reviewed' flags join the row's reviewed_flags: they stop asking for review
through every later recompute. A year-end with "lock" is kept by the hunt and
the replay instead of re-learned.

Run `reclassify_financial_documents --all --apply` afterwards: it recomputes
every row's flags with the new year-ends. --apply writes
backend/data_backups/apply_financial_decisions-<ts>.json first.
"""

import json
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from core.financial_quirks import HAND_FIXED_MARK, merge_flags
from core.management.commands.reclassify_financial_documents import (
    rebuild_sections, recheck_content_kind, reindex_financial, row_snapshot, write_backup,
)
from core.models import FinancialDocument, FinancialHuntState
from core.tasks_financials import KIND_TO_DOCUMENT_TYPE, _needs_review, reject_financial_document

COMMAND = 'apply_financial_decisions'
RELABEL_FIELDS = ('doc_kind', 'fiscal_year', 'fiscal_quarter', 'period_end', 'period_end_inferred', 'includes_mda')
ACTIONS = ('relabel', 'reject', 'mark_reviewed')


def _field_value(name, value):
    return date.fromisoformat(value) if name == 'period_end' and value else value


class Command(BaseCommand):
    help = 'Apply reviewed decisions (relabel / reject / mark reviewed / year-end) to financial documents'

    def add_arguments(self, parser):
        parser.add_argument('path', help='JSON decisions file')
        parser.add_argument('--apply', action='store_true', help='Write the changes (after a JSON backup)')

    def handle(self, *args, **opts):
        with open(opts['path'], encoding='utf-8') as fh:
            decisions = json.load(fh)
        year_ends = self._plan_year_ends(decisions.get('year_ends') or [])
        rows = self._plan_rows(decisions.get('rows') or [])
        counts = {a: sum(1 for _, d in rows if d['action'] == a) for a in ACTIONS}
        self.stdout.write(self.style.MIGRATE_HEADING(
            f"{len(year_ends)} year-end(s), {counts['relabel']} relabel(s), {counts['reject']} reject(s), "
            f"{counts['mark_reviewed']} mark(s) reviewed"))
        if not opts['apply']:
            self.stdout.write(self.style.NOTICE('Dry run — pass --apply to write.'))
            return
        if not (year_ends or rows):
            self.stdout.write('Nothing to write.')
            return

        collection = None
        if any(fd.status == 'processed' and fd.document_id and d['action'] in ('relabel', 'reject')
               for fd, d in rows):
            from core.tasks_financials import _chroma_collection
            collection = _chroma_collection()
            if collection is None:
                raise CommandError('ChromaDB unavailable; nothing written. Processed rows this file '
                                   'relabels or rejects have their vectors updated with them.')

        path = write_backup(COMMAND, {
            'rows': [row_snapshot(fd) | {'reviewed_flags': fd.reviewed_flags} for fd, _ in rows],
            'documents': [{'id': fd.document.id, 'title': fd.document.title,
                           'document_type': fd.document.document_type, 'document_date': fd.document.document_date}
                          for fd, _ in rows if fd.document_id],
            'hunt_states': [{'company_id': s.company_id, 'fiscal_year_end_month': s.fiscal_year_end_month,
                             'fiscal_year_end_day': s.fiscal_year_end_day,
                             'fiscal_year_end_locked': s.fiscal_year_end_locked,
                             'previous_fiscal_year_end_month': s.previous_fiscal_year_end_month,
                             'previous_fiscal_year_end_day': s.previous_fiscal_year_end_day,
                             'fiscal_year_end_changed_after': s.fiscal_year_end_changed_after}
                            for s, _ in year_ends],
        })
        self.stdout.write(f'Backup written: {path}')

        today = timezone.localdate().isoformat()
        reindex = []
        with transaction.atomic():
            for state, d in year_ends:
                state.fiscal_year_end_month, state.fiscal_year_end_day = d['month'], d['day']
                if 'lock' in d:
                    # Only an explicit "lock": true/false changes the lock; an
                    # entry that just corrects the date must not silently
                    # unlock a year-end a human locked earlier.
                    state.fiscal_year_end_locked = bool(d['lock'])
                if 'previous_month' in d:
                    state.previous_fiscal_year_end_month = d['previous_month']
                    state.previous_fiscal_year_end_day = d.get('previous_day')
                    state.fiscal_year_end_changed_after = _field_value('period_end', d.get('changed_after'))
                state.notes = (state.notes + '\n' if state.notes else '') + \
                    f"{today}: year-end {d['month']}/{d['day']}{' (locked)' if d.get('lock') else ''}" \
                    + (f", {d['previous_month']}/{d.get('previous_day')} until {d.get('changed_after')}"
                       if d.get('previous_month') else '') + f": {d['why']}"
                state.save(update_fields=['fiscal_year_end_month', 'fiscal_year_end_day', 'fiscal_year_end_locked',
                                          'previous_fiscal_year_end_month', 'previous_fiscal_year_end_day',
                                          'fiscal_year_end_changed_after', 'notes', 'updated_at'])
            for fd, d in rows:
                if d['action'] == 'reject':
                    continue
                if d['action'] == 'relabel':
                    kind_changed = d['fields'].get('doc_kind', fd.doc_kind) != fd.doc_kind
                    for f, v in d['fields'].items():
                        setattr(fd, f, _field_value(f, v))
                    fd.classification_reasons = list(fd.classification_reasons or []) + [
                        f"{HAND_FIXED_MARK}: {d['why']} ({COMMAND}, {today})"]
                    if kind_changed and fd.status == 'processed' and fd.document_id:
                        rebuild_sections(fd)
                    if fd.status == 'processed' and fd.document_id:
                        recheck_content_kind(fd)
                        doc = fd.document
                        doc.title = fd.display_title()[:300]
                        doc.document_type = KIND_TO_DOCUMENT_TYPE.get(fd.doc_kind, doc.document_type)
                        if fd.period_end:
                            doc.document_date = fd.period_end
                        doc.save(update_fields=['title', 'document_type', 'document_date', 'updated_at'])
                        reindex.append(fd)
                fd.reviewed_flags = merge_flags(fd.reviewed_flags, d.get('reviewed') or [])
                fd.needs_review = _needs_review(fd.review_flags, fd.reviewed_flags)
                fd.save(update_fields=list(RELABEL_FIELDS) + [
                    'classification_reasons', 'sections_indexed', 'review_flags', 'needs_review',
                    'reviewed_flags', 'updated_at'])
        # Rejects outside the transaction: the superuser reject deletes vectors
        # after its own commit, one row at a time.
        for fd, d in rows:
            if d['action'] == 'reject':
                reject_financial_document(fd, f"{d['why']} ({COMMAND}, {today})")
        self.stdout.write(self.style.SUCCESS(
            f"Applied: {len(year_ends)} year-end(s), {len(rows)} row decision(s)."))
        if reindex:
            try:
                reindex_financial(reindex, collection)
            except Exception as e:
                raise CommandError(f'Rows are written but the Chroma metadata write failed ({e}); run '
                                   f'reclassify_financial_documents --all --apply --reindex to finish it.') from e
            self.stdout.write(self.style.SUCCESS(f'Chroma metadata rewritten for {len(reindex)} document(s).'))
        self.stdout.write('Now run: manage.py reclassify_financial_documents --all --apply')

    def _plan_year_ends(self, entries):
        plans = []
        for d in entries:
            state = FinancialHuntState.objects.select_related('company').filter(company_id=d['company_id']).first()
            if state is None or d['company'].lower() not in state.company.name.lower():
                self.stdout.write(self.style.WARNING(
                    f"  year-end: no hunt state for company {d['company_id']} ({d['company']}); skipped"))
                continue
            plans.append((state, d))
            self.stdout.write(f"  year-end {state.company.name[:30]}: "
                              f"{state.fiscal_year_end_month}/{state.fiscal_year_end_day} -> {d['month']}/{d['day']}"
                              f"{' locked' if d.get('lock') else ''}"
                              + (f", previously {d['previous_month']}/{d.get('previous_day')} until "
                                 f"{d.get('changed_after')}" if d.get('previous_month') else '')
                              + f" ({d['why']})")
        return plans

    def _plan_rows(self, entries):
        plans = []
        for d in entries:
            if d.get('action') not in ACTIONS:
                raise CommandError(f"row {d.get('id')}: unknown action {d.get('action')!r}")
            fd = (FinancialDocument.objects.select_related('company', 'document', 'processing_job')
                  .filter(id=d['id']).first())
            if fd is None or d['company'].lower() not in fd.company.name.lower():
                self.stdout.write(self.style.WARNING(f"  #{d['id']}: no {d['company']} row; skipped"))
                continue
            if fd.status == 'rejected':
                self.stdout.write(f"  #{d['id']} {fd.company.name[:30]}: already rejected; skipped")
                continue
            bad = set(d.get('fields') or {}) - set(RELABEL_FIELDS)
            if bad:
                raise CommandError(f"row {d['id']}: fields not allowed: {sorted(bad)}")
            plans.append((fd, d))
            what = {
                'relabel': lambda: ', '.join(f"{f}: {getattr(fd, f)} -> {_field_value(f, v)}"
                                             for f, v in d['fields'].items()
                                             if getattr(fd, f) != _field_value(f, v)) or 'mark only',
                'reject': lambda: f'reject ({fd.status})',
                'mark_reviewed': lambda: 'mark reviewed',
            }[d['action']]()
            reviewed = f" | reviewed: {', '.join(d['reviewed'])}" if d.get('reviewed') else ''
            self.stdout.write(f"  #{fd.id:<6} {fd.company.name[:28]:<28} {what}{reviewed} ({d['why']})")
        return plans
