"""
Read a catalogued filing's period from its own first pages, for rows whose
link cannot say (2026-09-29). Dry run by default.

    # What the covers say, for the live rows in the review queue
    python manage.py read_financial_covers
    python manage.py read_financial_covers --apply
    # Particular rows, whatever their flags
    python manage.py read_financial_covers --ids 6511 6512 --apply

Kirkland Lake's Wix site links every filing as 'FS' or 'MD&A' with a hashed
file name; Lahontan's are numbered uploads under a year heading that lists
all four quarters; K2 has 'sedardoc4920805-1.pdf'. The link carries no
period, or one period for several files, and no parser fix can read what is
not there. The PDF's first page names it: 'Condensed Interim Consolidated
Financial Statements for the three and six months ended June 30, 2026'.

Each target PDF is downloaded (SSRF-checked on every redirect, at most
MAX_COVER_MB) and the text layer of its first COVER_PAGES pages read with
pypdf: no OCR, no layout pass, nothing sent to the GPU. The text goes
through the same parse_period finalize applies to a processed document's
cover, and only a stated period end counts, never an inferred one. The kind
follows the cover where its title names the MD&A and the row says
statements, or the reverse (a combined file keeps its kind); annual versus
interim follows the cover's 'year ended' / 'months ended'. A company with no
year-end learns it from an annual cover, as finalize does.

A row read this way carries financial_quirks.COVER_READ_MARK, and a replay
keeps its kind and period as it keeps a hand fix. With --apply, every
company touched is then replayed (`reclassify_financial_documents
--company-id N --all --apply`): its flags are recomputed and each row is
re-decided archived or discovered for its new period.

Targets by default: live rows in the review queue (not processed or queued,
whose GPU text already outranks the link) with period_unknown,
quarter_unknown, duplicate_period or year_end_conflict, statements or MD&A
only. --apply writes backend/data_backups/read_financial_covers-<ts>.json
first.
"""

import io
import time
from collections import defaultdict
from typing import Dict, Optional, Tuple
from urllib.parse import urljoin

import requests
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core.financial_quirks import (
    COVER_READ_MARK, FS_KINDS, MDA_KINDS, is_cover_read, is_hand_fixed,
)
from core.management.commands.reclassify_financial_documents import row_snapshot, write_backup
from core.models import FinancialDocument, FinancialHuntState
from core.tasks_financials import ANNUAL_CALENDAR_KINDS
from mcp_servers.financial_hunter import (
    _KIND_FS, _KIND_MDA, FiscalCalendar, learn_fiscal_year_end, parse_period, parse_period_era,
)
from mcp_servers.report_hunter import is_safe_candidate_url

COMMAND = 'read_financial_covers'
MAX_COVER_MB = 40
COVER_PAGES = 2
COVER_CHARS = 4000
# Where a cover names the document. An MD&A's first paragraph goes on to
# mention 'the financial statements', so only the earlier of the two names
# counts, and only this far in.
TITLE_CHARS = 600
TARGET_FLAGS = ('period_unknown', 'quarter_unknown', 'duplicate_period', 'year_end_conflict')
FIELDS = ('doc_kind', 'fiscal_year', 'fiscal_quarter', 'period_end', 'period_end_inferred')
MAX_REDIRECTS = 5
HEADERS = {'User-Agent': 'Mozilla/5.0 (compatible; GoldVentureBot/1.0)'}
# Between downloads: most targets of one run sit on a handful of company sites.
DELAY_S = 0.5


def fetch_pdf(url: str, timeout: int = 30) -> Tuple[Optional[bytes], str]:
    """(bytes, '') or (None, why). Redirects followed by hand, each hop SSRF-checked."""
    current = url
    for _hop in range(MAX_REDIRECTS + 1):
        if not is_safe_candidate_url(current):
            return None, 'unsafe URL (private host or blocked scheme)'
        try:
            resp = requests.get(current, timeout=timeout, allow_redirects=False, stream=True,
                                headers=HEADERS)
        except Exception as e:
            return None, f'fetch failed: {type(e).__name__}'
        with resp:
            if resp.status_code in (301, 302, 303, 307, 308):
                location = resp.headers.get('Location')
                if not location:
                    return None, 'redirect without a Location'
                current = urljoin(current, location)
                continue
            if resp.status_code != 200:
                return None, f'HTTP {resp.status_code}'
            buf, limit = io.BytesIO(), MAX_COVER_MB * 1024 * 1024
            try:
                for chunk in resp.iter_content(65536):
                    buf.write(chunk)
                    if buf.tell() > limit:
                        return None, f'larger than {MAX_COVER_MB}MB'
            except Exception as e:
                return None, f'download failed: {type(e).__name__}'
            data = buf.getvalue()
            if b'%PDF' not in data[:1024]:
                return None, 'not a PDF'
            return data, ''
    return None, 'too many redirects'


def cover_text(data: bytes) -> str:
    """The text layer of the first COVER_PAGES pages, whitespace collapsed; '' when there is none."""
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    text = ' '.join((page.extract_text() or '') for page in reader.pages[:COVER_PAGES])
    return ' '.join(text.split())[:COVER_CHARS]


def cover_text_plumber(data: bytes) -> str:
    """
    The same pages through pdfplumber, for a cover pypdf spaces badly: K2's
    'For the year ended Decemb er 31, 20 20' names no date.
    """
    import pdfplumber
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        text = ' '.join((page.extract_text() or '') for page in pdf.pages[:COVER_PAGES])
    return ' '.join(text.split())[:COVER_CHARS]


def read_cover(text: str, fd, calendar) -> Optional[Dict]:
    """The row's fields as the cover states them, or None when it states no period end."""
    if fd.doc_kind not in FS_KINDS | MDA_KINDS:
        return None
    p = parse_period_era(text, calendar)
    if not p['period_end'] or p['inferred']:
        return None
    family = 'fs' if fd.doc_kind in FS_KINDS else 'mda'
    if not fd.includes_mda:
        title = text[:TITLE_CHARS]
        fs, mda = _KIND_FS.search(title), _KIND_MDA.search(title)
        if fs and (not mda or fs.start() < mda.start()):
            family = 'fs'
        elif mda:
            family = 'mda'
    quarter = p['fiscal_quarter']
    annual = quarter == 4 if quarter else fd.doc_kind in ANNUAL_CALENDAR_KINDS
    return {
        'doc_kind': f"{'annual' if annual else 'interim'}_{family}",
        'fiscal_year': p['fiscal_year'],
        'fiscal_quarter': quarter or (4 if annual else None),
        'period_end': p['period_end'],
        'period_end_inferred': False,
    }


class Command(BaseCommand):
    help = "Read catalogued filings' periods from their first pages (pypdf text layer, no GPU)"

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write, then replay each company touched')
        parser.add_argument('--ids', type=int, nargs='+', help='These rows, whatever their flags')
        parser.add_argument('--include-archived', action='store_true',
                            help='Also archived rows with the target flags')
        parser.add_argument('--limit', type=int, default=None)

    def handle(self, *args, **opts):
        rows = self._targets(opts)
        if not rows:
            self.stdout.write('No rows to read.')
            return
        self.stdout.write(f'{len(rows)} row(s) to read.')
        states = {s.company_id: s for s in FinancialHuntState.objects.filter(
            company_id__in={r.company_id for r in rows})}

        texts = {}
        for i, fd in enumerate(rows):
            if i:
                time.sleep(DELAY_S)
            data, why = fetch_pdf(fd.canonical_url or fd.source_url)
            if data is None:
                self.stdout.write(f'  #{fd.id:<6} {fd.company.name[:28]:<28} unreadable: {why}')
                continue
            try:
                texts[fd.id] = cover_text(data)
            except Exception as e:
                texts[fd.id] = ''
                self.stdout.write(f'  #{fd.id:<6} {fd.company.name[:28]:<28} pypdf failed: {type(e).__name__}')
            if not parse_period(texts[fd.id])['period_end']:
                try:
                    alt = cover_text_plumber(data)
                    if parse_period(alt)['period_end']:
                        texts[fd.id] = alt
                except Exception:
                    pass
            if not texts[fd.id]:
                self.stdout.write(f'  #{fd.id:<6} {fd.company.name[:28]:<28} no text layer (a scan)')

        by_company = defaultdict(list)
        for fd in rows:
            if texts.get(fd.id):
                by_company[fd.company_id].append(fd)

        changes, learned = [], []
        for company_id, company_rows in by_company.items():
            state = states.get(company_id)
            calendar = state.fiscal_calendar() if state else FiscalCalendar()
            if state is not None and not calendar.month and not state.fiscal_year_end_locked:
                annual = [c['period_end'] for c in (read_cover(texts[fd.id], fd, FiscalCalendar())
                                                    for fd in company_rows)
                          if c and c['doc_kind'] in ANNUAL_CALENDAR_KINDS]
                if annual:
                    fye = learn_fiscal_year_end(annual)
                    learned.append((state, fye))
                    calendar = FiscalCalendar(*fye)
                    self.stdout.write(f'  {company_rows[0].company.name[:40]}: year-end learned from the '
                                      f'covers as {fye[0]}/{fye[1]}')
            for fd in company_rows:
                after = read_cover(texts[fd.id], fd, calendar)
                if after is None:
                    self.stdout.write(f'  #{fd.id:<6} {fd.company.name[:28]:<28} no period end on the cover: '
                                      f'{texts[fd.id][:90]!r}')
                    continue
                before = {f: getattr(fd, f) for f in FIELDS}
                diffs = {f: (before[f], after[f]) for f in FIELDS if before[f] != after[f]}
                changes.append((fd, after))
                self.stdout.write(
                    f'  #{fd.id:<6} {fd.company.name[:28]:<28} '
                    + (', '.join(f'{f}: {a} -> {b}' for f, (a, b) in diffs.items()) or 'confirmed as catalogued')
                    + f'  | {texts[fd.id][:70]!r}')

        self.stdout.write(self.style.MIGRATE_HEADING(
            f'{len(texts)} of {len(rows)} cover(s) read; {len(changes)} with a stated period; '
            f'{len(learned)} year-end(s) learned'))
        if not opts['apply']:
            self.stdout.write(self.style.NOTICE('Dry run — pass --apply to write.'))
            return
        if not changes and not learned:
            return

        path = write_backup(COMMAND, {
            'rows': [row_snapshot(fd) for fd, _ in changes],
            'hunt_states': [{'company_id': s.company_id, 'fiscal_year_end_month': s.fiscal_year_end_month,
                             'fiscal_year_end_day': s.fiscal_year_end_day} for s, _ in learned],
        })
        self.stdout.write(f'Backup written: {path}')
        today = timezone.localdate().isoformat()
        with transaction.atomic():
            for state, (m, d) in learned:
                state.fiscal_year_end_month, state.fiscal_year_end_day = m, d
                state.save(update_fields=['fiscal_year_end_month', 'fiscal_year_end_day', 'updated_at'])
            for fd, after in changes:
                for f, v in after.items():
                    setattr(fd, f, v)
                fd.classification_reasons = list(fd.classification_reasons or []) + [
                    f"{COVER_READ_MARK}: {after['period_end'].isoformat()} ({COMMAND}, {today})"]
                fd.save(update_fields=list(FIELDS) + ['classification_reasons', 'updated_at'])
        self.stdout.write(self.style.SUCCESS(f'Applied: {len(changes)} row(s) written.'))

        # Flags, and archived versus discovered, for the new periods.
        for company_id in sorted({fd.company_id for fd, _ in changes}):
            call_command('reclassify_financial_documents', '--company-id', str(company_id), '--all', '--apply',
                         stdout=self.stdout)

    def _targets(self, opts):
        qs = FinancialDocument.objects.select_related('company').order_by('company_id', 'id')
        if opts.get('ids'):
            # Never a processed or queued row: finalize reads its cover from
            # the GPU text, and a relabel there must also rebuild its
            # sections, its Document and its Chroma metadata
            # (apply_financial_decisions does all three; this command none).
            wanted = list(qs.filter(id__in=opts['ids']))
            for fd in wanted:
                if fd.status in ('processed', 'queued', 'rejected'):
                    self.stdout.write(f'  #{fd.id} is {fd.status}; not read here'
                                      + (' (relabel it with apply_financial_decisions)'
                                         if fd.status == 'processed' else ''))
            rows = [fd for fd in wanted if fd.status not in ('processed', 'queued', 'rejected')]
        else:
            if opts['include_archived']:
                base = qs.filter(needs_review=True).exclude(status__in=('processed', 'queued', 'rejected'))
            else:
                base = qs.filter(id__in=FinancialDocument.review_queue().values('id')) \
                    .exclude(status__in=('processed', 'queued'))
            rows = [fd for fd in base.filter(doc_kind__in=sorted(FS_KINDS | MDA_KINDS))
                    if set(fd.review_flags or []) & set(TARGET_FLAGS) - set(fd.reviewed_flags or [])]
        kept = []
        for fd in rows:
            if is_hand_fixed(fd.classification_reasons) or is_cover_read(fd.classification_reasons):
                if opts.get('ids'):
                    self.stdout.write(f'  #{fd.id} was {"fixed by hand" if is_hand_fixed(fd.classification_reasons) else "read from its cover"} '
                                      f'already; not read again (relabel it with apply_financial_decisions)')
                continue
            kept.append(fd)
        return kept[:opts['limit']] if opts.get('limit') else kept
