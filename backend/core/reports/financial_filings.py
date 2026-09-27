"""
Financial filings for the weekly industry report.

The financial-document pipeline (core/tasks_financials.py, live 2026-09-23)
catalogues every company's annual and interim statements and MD&A, processes
the recent ones on the GPU, and classifies their chunks into statement and
MD&A sections. This module turns that into three things the Friday report
can show:

  filed    the current-period filings first seen in the window: which
           company filed what, for which period, with the cash position,
           working capital and any going-concern language read straight
           out of the processed statement.
  due      companies whose next filing deadline under NI 51-102 falls within
           30 days of the anchor (venture issuers: 120 days after year-end,
           60 days after quarter-end), and those already past it.
  coverage how many companies the hunt reaches, so the reader knows what
           "none filed" means.

Extraction is deliberately plain regex over the classified sections rather
than a model call: a balance sheet is a table whose first numeric column is
the current period, and auditors use fixed language ("material uncertainty
... significant doubt") when they doubt the going concern. Anything the
regexes cannot read is left null, never guessed.

"Filed this week" uses discovered_at, which is when the hunter first saw the
document, not the regulatory filing date (the catalogue does not carry one).
The period filter keeps the initial crawl of a company from dumping years of
history into one week: only statements whose period ended within 120 days of
the anchor count, which is the longest NI 51-102 allows between period end
and filing.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime, time, timedelta
from typing import Any

from django.utils import timezone

from core.models import (
    DocumentChunk,
    FinancialDocument,
    FinancialDocumentSection,
    FinancialHuntState,
)

CURRENT_PERIOD_DAYS = 120       # NI 51-102 annual deadline for venture issuers
DUE_HORIZON_DAYS = 30
FILED_STATUSES = ('discovered', 'queued', 'processed')
# December year-ends cluster the deadlines, so one week can owe a filing for
# a large share of the companies hunted. The page shows this many and says
# how many more there are.
DUE_LIST_CAP = 25

# Labels may carry a note reference: "Cash (Note 3)", "Cash and cash
# equivalents (Note 12)".
_NOTE_REF = r'(?:\s*\([^)|]*\))?'
_ROW_LABELS = {
    'cash': re.compile(r'^\|\s*cash(?:\s+and\s+cash\s+equivalents|\s+and\s+equivalents)?' + _NOTE_REF + r'\s*\|', re.I),
    'total_current_assets': re.compile(r'^\|\s*total\s+current\s+assets' + _NOTE_REF + r'\s*\|', re.I),
    'total_current_liabilities': re.compile(r'^\|\s*total\s+current\s+liabilities' + _NOTE_REF + r'\s*\|', re.I),
}
# "1,234,567", "(1,234)", "$ 1,234", "1,234 $" — Docling keeps the currency
# sign in the cell on either side of the amount.
_NUMBER_CELL = re.compile(r'^\(?\s*\$?\s*([\d]{1,3}(?:,\d{3})+|\d+)\s*\$?\s*\)?$')
_SIGN_ONLY_CELL = re.compile(r'^\$?$')
# A note-reference column: "5", "14", or several notes on one row, "4, 7".
# Tested before _NUMBER_CELL, because "4, 7" carries a comma and would
# otherwise read as a thousands separator.
_NOTE_CELL = re.compile(r'^\d{1,2}(?:\s*,\s*\d{1,2})*$')
_THOUSANDS = re.compile(r'in\s+thousands|thousands\s+of|\(000s?\)|000\'s|\$\s*000', re.I)
_CURRENCY = re.compile(r'\b(canadian|united\s+states|u\.?s\.?|australian)\s+dollars', re.I)
_MATERIAL_UNCERTAINTY = re.compile(r'material\s+uncertaint(?:y|ies)', re.I)
_GOING_CONCERN = re.compile(r'going\s+concern', re.I)


def _first_number(cells: list[str]) -> float | None:
    """The current period's amount from a balance-sheet row. Parentheses
    mean negative.

    Statements that give the note reference its own column put a bare one-
    or two-digit integer ahead of the money:

        | Cash and cash equivalents | 5 | $ 56,390,654 | $ 31,702,286 |

    The amount is the first figure that is not note-shaped. Preferring the
    first money-shaped cell instead would read the prior period whenever
    the current one carries no thousands separator. Reading the note number
    as the balance published cash of $5 for a company holding $56.4M, and
    $14 for one holding $984K, until 2026-09-27.
    """
    figures: list[tuple[float, bool]] = []  # (value, is_note_reference)
    complete = True
    for cell in cells:
        cell = cell.strip()
        if _SIGN_ONLY_CELL.match(cell):
            continue  # empty, or a lone currency sign in its own column
        if _NOTE_CELL.match(cell):
            figures.append((float(cell.split(',')[0].strip()), True))
            continue
        m = _NUMBER_CELL.match(cell)
        if not m:
            complete = False
            break  # a non-numeric cell ends the row's run of figures
        value = float(m.group(1).replace(',', ''))
        figures.append((-value if cell.startswith('(') else value, False))

    for value, is_note in figures:
        if not is_note:
            return value

    # Nothing but note-shaped figures. If every cell parsed and there is
    # exactly one, the row simply holds a small amount, so take it. If the
    # scan stopped early, the figure is far more likely to be a note beside
    # an unreadable amount than the amount itself, and a dash on the page
    # beats a wrong number.
    if complete and len(figures) == 1:
        return figures[0][0]
    return None


def _section_chunks(fd: FinancialDocument, section_type: str, limit: int = 4,
                    lead_in: int = 0) -> list[str]:
    """Text of the first `limit` chunks of each section of the given type,
    plus `lead_in` chunks before it (the "expressed in thousands" line often
    sits on the cover page just ahead of the classified range)."""
    if not fd.document_id:
        return []
    sections = FinancialDocumentSection.objects.filter(
        financial_document=fd, section_type=section_type,
    ).order_by('order')
    texts: list[str] = []
    for s in sections:
        first = max(0, s.first_chunk_index - lead_in)
        last = min(s.last_chunk_index, s.first_chunk_index + limit - 1)
        texts.extend(
            DocumentChunk.objects
            .filter(document_id=fd.document_id, chunk_index__gte=first, chunk_index__lte=last)
            .order_by('chunk_index')
            .values_list('text', flat=True)
        )
    return texts


def _lead_in_chunks(fd: FinancialDocument, section_type: str, n: int) -> list[str]:
    """The n chunks immediately before the first section of the given type."""
    if not fd.document_id:
        return []
    first = (
        FinancialDocumentSection.objects
        .filter(financial_document=fd, section_type=section_type)
        .order_by('order').values_list('first_chunk_index', flat=True).first()
    )
    if first is None or first == 0:
        return []
    return list(
        DocumentChunk.objects
        .filter(document_id=fd.document_id, chunk_index__gte=max(0, first - n), chunk_index__lt=first)
        .order_by('chunk_index').values_list('text', flat=True)
    )


def extract_statement_metrics(fd: FinancialDocument) -> dict[str, Any]:
    """
    Cash, current assets and liabilities from the balance sheet (first
    numeric column = current period), working capital derived, plus whether
    the auditor's report or the notes carry the material-uncertainty
    going-concern language. Nulls where nothing readable.
    """
    out: dict[str, Any] = {
        'cash': None, 'total_current_assets': None, 'total_current_liabilities': None,
        'working_capital': None, 'currency': None, 'in_thousands': False,
        'material_uncertainty': None,
    }
    balance = _section_chunks(fd, 'balance_sheet')
    if balance:
        text = '\n'.join(balance)
        # The scale and currency line ("expressed in thousands of Canadian
        # dollars") can be on the cover a few chunks before the classified
        # range, in the statement heading, or in the table header: scan the
        # lead-in chunks in full and the statement up to its first rows.
        first_row = text.find('\n|')
        header = '\n'.join(_lead_in_chunks(fd, 'balance_sheet', 3)) + '\n' + (
            text if first_row < 0 else text[: first_row + 400]
        )
        out['in_thousands'] = bool(_THOUSANDS.search(header))
        cur = _CURRENCY.search(header)
        if cur:
            word = cur.group(1).lower()
            out['currency'] = 'CAD' if word.startswith('can') else 'AUD' if word.startswith('aus') else 'USD'
        for line in text.split('\n'):
            for key, pattern in _ROW_LABELS.items():
                if out[key] is None and pattern.match(line):
                    cells = line.split('|')[2:]
                    value = _first_number(cells)
                    if value is not None:
                        out[key] = value * 1000 if out['in_thousands'] else value
        if out['total_current_assets'] is not None and out['total_current_liabilities'] is not None:
            out['working_capital'] = out['total_current_assets'] - out['total_current_liabilities']

    audit_text = '\n'.join(_section_chunks(fd, 'auditor_report', limit=3) + _section_chunks(fd, 'notes', limit=3))
    if audit_text:
        out['material_uncertainty'] = bool(
            _MATERIAL_UNCERTAINTY.search(audit_text) and _GOING_CONCERN.search(audit_text)
        )
    return out


def _aware(d: date, end_of_day: bool = False) -> datetime:
    return timezone.make_aware(datetime.combine(d, time.max if end_of_day else time.min))


def get_financial_filings(week_ending: date, window_days: int = 7) -> dict[str, Any]:
    start = week_ending - timedelta(days=window_days)
    period_floor = week_ending - timedelta(days=CURRENT_PERIOD_DAYS)

    qs = (
        FinancialDocument.objects
        .filter(discovered_at__gt=_aware(start, end_of_day=True),
                discovered_at__lte=_aware(week_ending, end_of_day=True),
                status__in=FILED_STATUSES,
                period_end__gte=period_floor,
                company__is_active=True, company__is_deleted=False)
        .select_related('company')
        .order_by('company__name', '-period_end', 'doc_kind')
    )

    # One row per (company, period): the statements and the MD&A for a
    # quarter are one filing to the reader. Balance-sheet figures come from
    # whichever document of the pair carries a balance sheet.
    grouped: dict[tuple[int, str], dict[str, Any]] = {}
    by_kind: Counter = Counter()
    flagged: set[tuple[int, str]] = set()
    metric_keys = (
        'cash', 'total_current_assets', 'total_current_liabilities',
        'working_capital', 'currency', 'material_uncertainty',
    )
    for fd in qs:
        c = fd.company
        key = (fd.company_id, fd.period_end.isoformat() if fd.period_end else '')
        row = grouped.get(key)
        if row is None:
            row = grouped[key] = {
                'company_id': fd.company_id,
                'company_name': c.name,
                'ticker': c.ticker_symbol,
                'slug': c.slug,
                'fiscal_year': fd.fiscal_year,
                'fiscal_quarter': fd.fiscal_quarter,
                'period_end': key[1] or None,
                'discovered_at': fd.discovered_at.date().isoformat(),
                'filings': [],
                **{k: None for k in metric_keys},
            }
        by_kind[fd.doc_kind] += 1
        row['filings'].append({
            'financial_document_id': fd.id,
            'doc_kind': fd.doc_kind,
            'includes_mda': fd.includes_mda,
            'status': fd.status,
            'url': fd.canonical_url or fd.source_url,
        })
        if fd.status == 'processed':
            metrics = extract_statement_metrics(fd)
            for k in metric_keys:
                if k == 'material_uncertainty':
                    continue
                if row[k] is None and metrics.get(k) is not None:
                    row[k] = metrics[k]
            # Going concern is OR across the pair, not first-non-null: a
            # False read from the statements must not mask a True from the
            # MD&A, which would leave the counter above the pills shown.
            if metrics.get('material_uncertainty') is not None:
                row['material_uncertainty'] = bool(
                    row['material_uncertainty'] or metrics['material_uncertainty']
                )
            if metrics.get('material_uncertainty'):
                flagged.add(key)
    filed = list(grouped.values())
    companies = {r['company_id'] for r in filed}

    prior4_count = FinancialDocument.objects.filter(
        discovered_at__gt=_aware(start - timedelta(days=28), end_of_day=True),
        discovered_at__lte=_aware(start, end_of_day=True),
        status__in=FILED_STATUSES,
        period_end__gte=start - timedelta(days=CURRENT_PERIOD_DAYS),
        company__is_active=True, company__is_deleted=False,
    ).count()

    due: list[dict[str, Any]] = []
    overdue = 0
    hs_qs = (
        FinancialHuntState.objects
        .filter(awaiting_deadline__isnull=False, hunt_status='active',
                company__is_active=True, company__is_deleted=False)
        .select_related('company')
        .order_by('awaiting_deadline')
    )
    # The catalogue is the truth about what has been filed; the hunt state's
    # latest_period_end can lag it by a run (1911 Gold sat "overdue" for the
    # quarter whose statements were already processed).
    latest_catalogued: dict[int, date] = {}
    for company_id, period_end in (
        FinancialDocument.objects
        .exclude(status='rejected').filter(period_end__isnull=False)
        .values_list('company_id', 'period_end')
    ):
        if period_end > latest_catalogued.get(company_id, date.min):
            latest_catalogued[company_id] = period_end
    for hs in hs_qs:
        latest = max(
            hs.latest_period_end or date.min,
            latest_catalogued.get(hs.company_id, date.min),
        )
        if hs.awaiting_period_end and latest >= hs.awaiting_period_end:
            continue  # already filed
        if hs.awaiting_deadline < week_ending:
            overdue += 1
            days_left = (hs.awaiting_deadline - week_ending).days
        elif hs.awaiting_deadline <= week_ending + timedelta(days=DUE_HORIZON_DAYS):
            days_left = (hs.awaiting_deadline - week_ending).days
        else:
            continue
        c = hs.company
        due.append({
            'company_id': c.id,
            'company_name': c.name,
            'ticker': c.ticker_symbol,
            'slug': c.slug,
            'period_end': hs.awaiting_period_end.isoformat() if hs.awaiting_period_end else None,
            'deadline': hs.awaiting_deadline.isoformat(),
            'days_left': days_left,
            'overdue': days_left < 0,
            'is_annual': bool(
                hs.awaiting_period_end and hs.fiscal_year_end_month
                and hs.awaiting_period_end.month == hs.fiscal_year_end_month
            ),
        })

    return {
        'count': len(filed),
        'documents': sum(by_kind.values()),
        'companies': len(companies),
        'by_kind': dict(by_kind),
        'material_uncertainty_count': len(flagged),
        'prior4_weekly_avg': round(prior4_count / 4, 1),
        'items': filed,
        'due': due[:DUE_LIST_CAP],
        'due_total': len(due),
        'overdue_count': overdue,
        # Counted over the same companies the lists above can draw from, so
        # "N companies tracked" cannot exceed what the reader could ever see.
        'coverage': {
            'companies_hunted': FinancialHuntState.objects.filter(
                hunt_status='active',
                company__is_active=True, company__is_deleted=False,
            ).count(),
            'documents_catalogued': FinancialDocument.objects.exclude(status='rejected').filter(
                company__is_active=True, company__is_deleted=False,
            ).count(),
            'documents_processed': FinancialDocument.objects.filter(
                status='processed',
                company__is_active=True, company__is_deleted=False,
            ).count(),
        },
    }
