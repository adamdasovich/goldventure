"""
Re-derive `category` on stored insider filings from their TMX type code.

    python manage.py reclassify_insider_filings            # report what would change
    python manage.py reclassify_insider_filings --apply    # write it

Run after changing TMX_TYPE_CATEGORY in mcp_servers/tmx_insider_client.py.
The nightly fetch re-checks category too, but only on rows TMX still
returns, so filings older than the visit window would never pick up a map
change on their own. `fetch_insider_filings_task` therefore calls the same
routine at the end of a full sweep, and this command applies it on demand.

The work is done in SQL (core.tasks_insiders.reclassify_stored_filings), so
the dry run costs what the write does and neither grows with the table. It
used to hold every changed row in memory, including when only reporting.
"""

from django.core.management.base import BaseCommand

from core.tasks_insiders import reclassify_stored_filings


class Command(BaseCommand):
    help = 'Recompute insider filing categories from TMX type codes'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write the changes')

    def handle(self, *args, **opts):
        result = reclassify_stored_filings(apply=opts['apply'])
        total = result['total']

        if not total:
            self.stdout.write(self.style.SUCCESS('Every row already matches the map.'))
            return

        self.stdout.write(self.style.MIGRATE_HEADING(
            f"{total} row(s) {'updated' if opts['apply'] else 'would change'}"))
        for (code, category), n in sorted(
            result['changes'].items(), key=lambda kv: (kv[0][0] is None, kv[0][0] or 0),
        ):
            label = 'unmapped' if code is None else f'code {code:>3}'
            self.stdout.write(f'  {label}: -> {category:<14} {n}')

        if result['cache_generation'] is not None:
            self.stdout.write(
                f"Cached company summaries invalidated (generation {result['cache_generation']})."
            )
        if not opts['apply']:
            self.stdout.write('Re-run with --apply to write.')
