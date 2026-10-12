"""
Reconstruct the JMI index history from stored closes.

    python manage.py index_backfill                      # base date to today
    python manage.py index_backfill --to 2026-06-30
    python manage.py index_backfill --reset              # wipe every index table first

Refuses to run when index values already exist unless --reset is given:
a backfill rewrites the whole series, and a live index is restated through
the admin, not by recomputing it. Share counts in the reconstructed period
are today's (the database has no dated counts before the first snapshot);
the snapshots it writes are marked 'reconstructed'.
"""

from datetime import date

from django.core.management.base import BaseCommand, CommandError

from core.index_calc import backfill, ensure_definitions
from core.models import IndexConstituent, IndexEvent, IndexValue, ShareCountSnapshot


class Command(BaseCommand):
    help = 'Reconstruct the JMI index history from stored closes'

    def add_arguments(self, parser):
        parser.add_argument('--from', dest='start', help='Base date (default: the index base date)')
        parser.add_argument('--to', dest='end', help='Last day (default: today)')
        parser.add_argument('--reset', action='store_true',
                            help='Delete every index value, spell, event and reconstructed snapshot first')

    def handle(self, *args, **opts):
        defs = ensure_definitions()
        start = date.fromisoformat(opts['start']) if opts['start'] else None
        end = date.fromisoformat(opts['end']) if opts['end'] else None
        if opts['reset']:
            n = IndexValue.objects.filter(index__in=defs).delete()[0]
            m = IndexConstituent.objects.filter(index__in=defs).delete()[0]
            e = IndexEvent.objects.filter(index__in=defs).delete()[0]
            s = ShareCountSnapshot.objects.filter(source='reconstructed').delete()[0]
            self.stdout.write(f'reset: {n} values, {m} spells, {e} events, {s} reconstructed snapshots deleted')
        elif IndexValue.objects.filter(index__in=defs).exists():
            raise CommandError('index values exist; pass --reset to rebuild the history')
        backfill(start, end, log=lambda s: self.stdout.write(s))
        for d in defs:
            latest = IndexValue.objects.filter(index=d).order_by('-date').first()
            if latest:
                self.stdout.write(self.style.SUCCESS(
                    f'{d.code}: {latest.date} level {latest.level} ({latest.constituents} members)'))
            else:
                self.stdout.write(self.style.WARNING(f'{d.code}: no values (too few members?)'))
