"""
Re-derive `category` on stored insider filings from their TMX type code.

    python manage.py reclassify_insider_filings            # report what would change
    python manage.py reclassify_insider_filings --apply    # write it

Run after changing TMX_TYPE_CATEGORY in mcp_servers/tmx_insider_client.py.
The nightly fetch also re-checks category on each full-window visit, but
that takes up to a week per company; this applies the map at once, with no
request to TMX.
"""

from collections import Counter

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import InsiderFiling
from core.tasks_insiders import invalidate_summary_cache
from mcp_servers.tmx_insider_client import TMX_TYPE_CATEGORY


class Command(BaseCommand):
    help = 'Recompute insider filing categories from TMX type codes'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write the changes')

    def handle(self, *args, **opts):
        changes = Counter()
        pending = []
        now = timezone.now()
        for f in InsiderFiling.objects.only('id', 'tmx_type_code', 'category', 'updated_at').iterator(chunk_size=2000):
            new = TMX_TYPE_CATEGORY.get(f.tmx_type_code, 'other')
            if new != f.category:
                changes[(f.tmx_type_code, f.category, new)] += 1
                f.category = new
                f.updated_at = now
                pending.append(f)
                if opts['apply'] and len(pending) >= 2000:
                    InsiderFiling.objects.bulk_update(pending, ['category', 'updated_at'])
                    pending = []
        if opts['apply'] and pending:
            InsiderFiling.objects.bulk_update(pending, ['category', 'updated_at'])
        total = sum(changes.values())
        if opts['apply'] and total:
            gen = invalidate_summary_cache()
            self.stdout.write(f'Cached company summaries invalidated (generation {gen}).')
        if not total:
            self.stdout.write(self.style.SUCCESS('Every row already matches the map.'))
            return
        self.stdout.write(self.style.MIGRATE_HEADING(
            f"{total} row(s) {'updated' if opts['apply'] else 'would change'}"))
        for (code, old, new), n in sorted(changes.items()):
            self.stdout.write(f'  code {code:>3}: {old:<14} -> {new:<14} {n}')
        if not opts['apply']:
            self.stdout.write('Re-run with --apply to write.')
