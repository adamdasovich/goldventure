"""
Calculate the JMI indexes for one trading day (default: today), the same
step the Celery task runs after the 4:30 PM price fetch.

    python manage.py index_calculate
    python manage.py index_calculate --date 2026-10-09
    python manage.py index_calculate --date 2026-10-09 --force   # recompute a published day
    python manage.py index_calculate --status                    # latest level and state per index

Idempotent: a day already published is left alone unless --force. Deletions
after the close and a third-Friday reconstitution run as part of the day.
"""

from datetime import date

from django.core.management.base import BaseCommand

from core.index_calc import ensure_definitions, is_trading_day, run_day, today_et
from core.models import IndexValue


class Command(BaseCommand):
    help = 'Calculate the JMI indexes for one trading day'

    def add_arguments(self, parser):
        parser.add_argument('--date', help='Trading day (default: today)')
        parser.add_argument('--force', action='store_true', help='Recompute even if published')
        parser.add_argument('--status', action='store_true', help='Show the latest value per index')

    def handle(self, *args, **opts):
        defs = ensure_definitions()
        if opts['status']:
            for d in defs:
                v = IndexValue.objects.filter(index=d).order_by('-date').first()
                if v is None:
                    self.stdout.write(f'{d.code:<12} no values')
                    continue
                self.stdout.write(
                    f'{d.code:<12} {v.date} {v.level:>12} {v.status:<9} members={v.constituents} '
                    f'fresh={v.fresh_weight} carried={v.carried} {v.note}')
            return
        day = date.fromisoformat(opts['date']) if opts['date'] else today_et()
        latest = IndexValue.objects.filter(index=defs[0]).order_by('-date').first()
        if opts['force'] and latest and day < latest.date:
            self.stdout.write(self.style.ERROR(
                f'--force on {day} would break the divisor chain: {latest.date} and every day after it '
                f'start from {day}\'s divisor. Recompute from {day} forward with index_backfill --reset, '
                f'or restate through the admin.'))
            return
        if not is_trading_day(day):
            self.stdout.write(self.style.WARNING(f'{day} is not a trading day'))
            return
        values = run_day(day, force=opts['force'], defs=defs)
        for code, v in values.items():
            if v is None:
                self.stdout.write(f'{code:<12} nothing calculated (no base, or empty basket)')
            else:
                self.stdout.write(
                    f'{code:<12} {v.date} {v.level:>12} {v.status:<9} members={v.constituents} '
                    f'fresh={v.fresh_weight} carried={v.carried} {v.note}')
