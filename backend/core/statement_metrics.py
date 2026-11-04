"""
Balance-sheet figures stored on FinancialDocument.statement_metrics.

`reports.financial_filings.extract_statement_metrics` reads cash, current
assets and liabilities and the going-concern language from a processed
statement's chunks. That costs ~0.055 s a filing (measured on 40 in
production, 2026-11-04), fine for one profile tab and too slow for an export
of 2,400 filings, so finalize stores the result when a statement is
processed and `manage.py backfill_statement_metrics` fills the rows processed
before this existed. A parser change is a re-run of that command with --all.

Written with QuerySet.update(), not save(): `updated_at` keys the profile
tab's per-document cache, and a backfill should not empty it for every row.
"""

import logging

from django.utils import timezone

logger = logging.getLogger(__name__)

STATEMENT_KINDS = ('annual_fs', 'interim_fs')
AMOUNT_KEYS = ('cash', 'total_current_assets', 'total_current_liabilities', 'working_capital')


def has_balance_sheet(fd) -> bool:
    return fd.doc_kind in STATEMENT_KINDS and 'balance_sheet' in (fd.sections_indexed or [])


def readable(metrics) -> bool:
    """True when the stored figures carry cash or working capital, the test
    the profile tab applies before showing a balance sheet."""
    return bool(metrics) and (metrics.get('cash') is not None or metrics.get('working_capital') is not None)


def store(fd) -> dict:
    """Read and store one filing's figures. Returns what was stored."""
    from core.models import FinancialDocument
    from core.reports.financial_filings import extract_statement_metrics

    metrics = extract_statement_metrics(fd)
    now = timezone.now()
    FinancialDocument.objects.filter(pk=fd.pk).update(statement_metrics=metrics, statement_metrics_at=now)
    fd.statement_metrics, fd.statement_metrics_at = metrics, now
    return metrics


def store_quietly(fd) -> None:
    """For finalize: a parser failure must not fail the filing."""
    if not has_balance_sheet(fd):
        return
    try:
        store(fd)
    except Exception:
        logger.exception('Statement metrics failed for financial document %s', fd.id)
