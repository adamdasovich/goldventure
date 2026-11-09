"""
The /advertise media kit's audience figures for a month (core/advertising.py).

    python manage.py refresh_audience_snapshot                 # last full month, printed, not saved
    python manage.py refresh_audience_snapshot --apply
    python manage.py refresh_audience_snapshot --month 2026-10 --apply

Reads /etc/goldventure/ga4.env itself when the GA4 variables are missing,
so it works from a plain shell. The monthly task does the same on the 1st.
"""

from datetime import date, timedelta

from django.core.cache import cache
from django.core.management.base import BaseCommand, CommandError

from core.advertising import build_snapshot, save_snapshot, summary_lines
from core.views.advertising import CACHE_KEY


class Command(BaseCommand):
    help = 'Measure the audience the /advertise page quotes (dry run by default)'

    def add_arguments(self, parser):
        parser.add_argument('--month', default='', help='YYYY-MM; default the last full month')
        parser.add_argument('--apply', action='store_true', help='Save the snapshot')

    def handle(self, *args, **opts):
        start = end = None
        if opts['month']:
            try:
                start = date.fromisoformat(opts['month'] + '-01')
            except ValueError:
                raise CommandError('--month must be YYYY-MM')
            end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        data = build_snapshot(start, end)
        for line in summary_lines(data):
            self.stdout.write(line)
        if opts['apply']:
            save_snapshot(data)
            cache.delete(CACHE_KEY)
            self.stdout.write(self.style.SUCCESS('Saved.'))
        else:
            self.stdout.write('Dry run. Re-run with --apply to save.')
