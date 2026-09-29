"""
Put Company.ticker_symbol back on the bare symbol.

    manage.py normalize_company_tickers            # dry run: every change, plus exchange mismatches
    manage.py normalize_company_tickers --apply    # write, after a JSON backup

The post-onboarding verifier wrote Claude's suggested ticker unchecked. Of its
57 "Fixed ticker" overwrites, about 20 only appended a Yahoo-style suffix
(WLF -> WLF.V, OGC -> OGC.TO), which symbol-keyed lookups -- the price fetch,
TMX insider data -- then miss; two wrote "TSX-V" and one "Unknown". On
2026-09-28, 29 companies carried a suffix and two a lower-case symbol
('nuag', 'ue').

Each value goes through core.claude_validator.normalize_ticker, the check the
verifier now applies. A value that is not a ticker at all becomes blank. The
exchange column is NOT changed: where the suffix disagrees with it (OCG.V
stored with exchange 'tsx') the row is listed for a human to check.

This changes public company records, so review the dry run before --apply.
The backup (backend/data_backups/normalize_company_tickers-<timestamp>.json)
holds every changed row's old and new ticker.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core.claude_validator import normalize_ticker
from core.models import Company


def plan_changes() -> tuple[list[dict], list[dict]]:
    """(ticker changes, exchange mismatches to review) -- nothing is written."""
    changes, mismatches = [], []
    rows = Company.objects.exclude(ticker_symbol='').only(
        'id', 'name', 'ticker_symbol', 'exchange',
    ).order_by('id')
    for c in rows.iterator(chunk_size=500):
        old = c.ticker_symbol or ''
        if re.fullmatch(r'[A-Z][A-Z0-9]{0,5}', old):
            continue
        new, implied_exchange = normalize_ticker(old)
        if new != old:
            changes.append({'id': c.id, 'name': c.name, 'old': old, 'new': new,
                            'exchange': c.exchange})
        if implied_exchange and c.exchange and implied_exchange != c.exchange:
            mismatches.append({'id': c.id, 'name': c.name, 'ticker': old,
                               'exchange': c.exchange, 'suffix_says': implied_exchange})
    return changes, mismatches


class Command(BaseCommand):
    help = "Strip exchange suffixes and junk from company tickers."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='Write the changes (after a JSON backup). Default is a dry run.')

    def handle(self, *args, **opts):
        changes, mismatches = plan_changes()
        for c in changes:
            self.stdout.write(
                f"  {c['id']:>5} {c['name'][:36]:36s} {c['old']!r:>12} -> {c['new'] or '(blank)'}"
            )
        self.stdout.write(f'\n{len(changes)} ticker(s) to change.')
        if mismatches:
            self.stdout.write('\nSuffix and exchange disagree (not changed -- check by hand):')
            for m in mismatches:
                self.stdout.write(
                    f"  {m['id']:>5} {m['name'][:36]:36s} {m['ticker']:>10} "
                    f"exchange={m['exchange']} suffix says {m['suffix_says']}"
                )

        if not opts['apply']:
            self.stdout.write(self.style.NOTICE('Dry run - nothing written. Re-run with --apply.'))
            return
        if not changes:
            return

        folder = Path(settings.BASE_DIR) / 'data_backups'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"normalize_company_tickers-{timezone.now():%Y%m%dT%H%M%S}.json"
        path.write_text(json.dumps(changes, indent=1, ensure_ascii=False), encoding='utf-8')
        self.stdout.write(f'Backup: {path}')

        written = 0
        with transaction.atomic():
            for c in changes:
                # update(), not save(): the old value in the filter skips a row
                # edited since the scan, and no save() side effects run.
                written += Company.objects.filter(id=c['id'], ticker_symbol=c['old']).update(
                    ticker_symbol=c['new']
                )
        self.stdout.write(self.style.SUCCESS(f'{written} ticker(s) updated.'))
