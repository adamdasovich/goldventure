"""
The monthly financing report (core/financing_month.py): count a month's
closed rounds and, with --apply, store the snapshot the page shows at
/reports/financings/<YYYY-MM>.

    manage.py financing_month_report                      # dry run for last month: figures, checks, the press note
    manage.py financing_month_report --month 2026-11      # dry run for a month
    manage.py financing_month_report --month 2026-11 --apply           # freeze it (kept if already on file)
    manage.py financing_month_report --month 2026-11 --apply --force   # count again, stamped as a revision
    manage.py financing_month_report --month 2026-11 --unpublish       # take the page down

A dry run writes nothing. The beat task stores each month on the month's
first trading day (tasks_financing_month); this is for a month before the
task existed, a revision, or a look ahead. Nothing here sends the press
note: it is printed as a draft.
"""

import json

from django.core.management.base import BaseCommand, CommandError

from core import financing_month as fm
from core.trading_calendar import today_et


class Command(BaseCommand):
    help = "Build, store or revise a month's financing report."

    def add_arguments(self, parser):
        parser.add_argument('--month', help='YYYY-MM (default: last month)')
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--force', action='store_true', help='with --apply: count again over a stored report')
        parser.add_argument('--unpublish', action='store_true')
        parser.add_argument('--json', action='store_true', help='print the whole snapshot')

    def handle(self, *args, **opts):
        today = today_et()
        try:
            year, month = fm.parse_month(opts['month']) if opts.get('month') else fm.previous_month(today.year, today.month)
        except ValueError as exc:
            raise CommandError(str(exc))
        key = fm.month_key(year, month)
        if (year, month) >= (today.year, today.month) and not opts['unpublish']:
            raise CommandError(f'{key} is not over yet: a report counts a whole month.')

        if opts['unpublish']:
            from core.models import MonthlyFinancingReport
            n, _ = MonthlyFinancingReport.objects.filter(month=fm.month_bounds(year, month)[0]).delete()
            self.stdout.write(f'{key}: {"taken down" if n else "nothing on file"}')
            self._revalidate(key)
            return

        if opts['apply']:
            report, created = fm.store(year, month, today=today, force=opts['force'])
            figures, checks = report.data, report.checks or {}
            state = 'stored' if created else ('counted again' if opts['force'] else 'already on file, kept')
        else:
            figures, checks = fm.build(year, month, today=today)
            state = 'dry run, nothing written'

        self.stdout.write(f'{key}: {state}')
        self.stdout.write(fm.title(figures))
        for line in fm.summary_lines(figures):
            self.stdout.write(f'  {line}')
        self.stdout.write('checks: ' + json.dumps(checks, indent=1))
        if opts['json']:
            self.stdout.write(json.dumps(figures, indent=1))
        note = fm.press_note(figures, fm.page_url(year, month))
        self.stdout.write('\nPress note (a draft; not sent):')
        self.stdout.write(f"Subject: {note['subject']}")
        self.stdout.write(note['body'])
        if opts['apply']:
            self._revalidate(key)

    def _revalidate(self, key: str):
        from core import frontend_cache
        out = frontend_cache.revalidate(['/reports/financings', f'/reports/financings/{key}'])
        self.stdout.write(frontend_cache.summary({**out, 'companies': 0, 'paths': 2}))
