"""
Recompute every stored JMI index level from its basket, closes and stored
divisor, and check the divisor chain. Reports differences; never writes.

    python manage.py index_verify
    python manage.py index_verify --index jmi-gold

A level that differs after a split-adjusted price history is expected (the
feed restated the closes the stored level was computed from); it is
reported so the restatement can be recorded, not hidden.
"""

from django.core.management.base import BaseCommand

from core.index_calc import ensure_definitions, verify


class Command(BaseCommand):
    help = 'Recompute the JMI index history and report differences'

    def add_arguments(self, parser):
        parser.add_argument('--index', help='One index code')

    def handle(self, *args, **opts):
        defs = ensure_definitions()
        if opts['index']:
            defs = [d for d in defs if d.code == opts['index']]
        total = 0
        for d in defs:
            problems = verify(d)
            total += len(problems)
            self.stdout.write(self.style.MIGRATE_HEADING(f'{d.code}: {len(problems)} differences'))
            for p in problems[:50]:
                self.stdout.write(f"  {p['date']} {p['problem']}: {p}")
        if total:
            self.stdout.write(self.style.WARNING(f'{total} differences'))
        else:
            self.stdout.write(self.style.SUCCESS('every stored level reproduces'))
