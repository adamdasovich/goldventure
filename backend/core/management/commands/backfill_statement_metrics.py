"""
Store the balance-sheet figures of processed statements (core/statement_metrics.py).

    manage.py backfill_statement_metrics                  # dry run: how many, and the time it will take
    manage.py backfill_statement_metrics --apply          # read every processed statement not yet stored
    manage.py backfill_statement_metrics --all --apply    # re-read all of them (after a parser change)
    manage.py backfill_statement_metrics --company 123 --apply

Dry run by default. Reads chunks from Postgres only (no GPU, no Claude), about
0.055 s a filing: the 2,419 statements of 2026-11-04 take ~2.5 minutes. Writes
only statement_metrics / statement_metrics_at, through update(), so the
profile tab's per-document cache keeps its keys.
"""

import time

from django.core.management.base import BaseCommand

SECONDS_PER_FILING = 0.055


class Command(BaseCommand):
    help = 'Store balance-sheet figures on processed financial statements (dry run unless --apply)'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--all', action='store_true', help='Re-read filings that already have figures')
        parser.add_argument('--company', type=int)

    def handle(self, *args, **opts):
        from core.models import FinancialDocument
        from core.statement_metrics import STATEMENT_KINDS, readable, store

        qs = (FinancialDocument.objects
              .filter(status='processed', doc_kind__in=STATEMENT_KINDS, sections__section_type='balance_sheet')
              .distinct().order_by('id'))
        if opts['company']:
            qs = qs.filter(company_id=opts['company'])
        if not opts['all']:
            qs = qs.filter(statement_metrics__isnull=True)
        ids = list(qs.values_list('id', flat=True))
        self.stdout.write(f'{len(ids)} processed statement(s) to read, '
                          f'~{len(ids) * SECONDS_PER_FILING / 60:.1f} min')
        if not opts['apply']:
            self.stdout.write('Dry run. Re-run with --apply to store the figures.')
            return

        started = time.monotonic()
        stored = figures = failed = 0
        for n, fid in enumerate(ids, 1):
            fd = FinancialDocument.objects.get(pk=fid)
            try:
                metrics = store(fd)
            except Exception as exc:  # one bad filing must not stop the run
                failed += 1
                self.stderr.write(f'  {fid}: {exc!r}')
                continue
            stored += 1
            figures += readable(metrics)
            if n % 100 == 0:
                self.stdout.write(f'  {n}/{len(ids)} ({time.monotonic() - started:.0f} s)')
        self.stdout.write(self.style.SUCCESS(
            f'Stored {stored} ({figures} with cash or working capital), {failed} failed, '
            f'{time.monotonic() - started:.0f} s'))
