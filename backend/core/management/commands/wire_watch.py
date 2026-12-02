"""
Wire releases not on file (core/wire_watch.py): TMX Money's headlines for every
active TSX / TSX-V / CSE company, less what is on file and what is noise.

A dry run by default: prints the report (about 8 minutes for every company,
one TMX request each, 1.2 s apart). `--send` mails it to the report
recipients, as the Monday 6:30 AM ET beat task does.

Usage:
    python manage.py wire_watch                       # last 7 days ending 2 days ago
    python manage.py wire_watch --days 30 --lag 2
    python manage.py wire_watch --company 76 --company 151
    python manage.py wire_watch --send
"""

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "List wire releases not on file (dry run unless --send)"

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=7, help='Days in the window (default 7)')
        parser.add_argument('--lag', type=int, default=2, help='The window ends this many days ago (default 2)')
        parser.add_argument('--company', type=int, action='append', default=[], metavar='ID',
                            help='Only this company (repeatable)')
        parser.add_argument('--send', action='store_true', help='Mail the report to the report recipients')

    def handle(self, *args, **options):
        from core import wire_watch

        result = wire_watch.run(days=options['days'], lag=options['lag'],
                                company_ids=options['company'] or None, report=self.stdout.write)
        subject, text, _html = wire_watch.render(result)
        self.stdout.write(text)
        self.stdout.write(f"stats: {result['stats']}")
        if options['send']:
            n = wire_watch.send(result)
            self.stdout.write(self.style.SUCCESS(f'Mailed to {n} recipient(s).'))
        else:
            self.stdout.write('Dry run: nothing mailed (--send to mail).')
