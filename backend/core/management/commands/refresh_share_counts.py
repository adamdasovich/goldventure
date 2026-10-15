"""
Check (and with --apply, write) every listed company's share count from the
exchange's own figure. The weekly task runs the same code; see
core/tasks_share_counts.py for the rules.

    python manage.py refresh_share_counts                  # dry run, every listed company
    python manage.py refresh_share_counts --company 201    # one company
    python manage.py refresh_share_counts --apply
"""

from django.core.management.base import BaseCommand

from core.tasks_share_counts import REQUEST_DELAY_S, format_report, refresh_share_counts


class Command(BaseCommand):
    help = "Refresh share counts from the exchange (TMX; Yahoo for ASX/US). Dry run by default."

    def add_arguments(self, parser):
        parser.add_argument('--company', type=int, action='append', default=[],
                            help="Company id. Repeatable.")
        parser.add_argument('--delay', type=float, default=REQUEST_DELAY_S,
                            help=f"Seconds between requests (default {REQUEST_DELAY_S}).")
        parser.add_argument('--apply', action='store_true', help="Write the counts.")

    def handle(self, *args, **opts):
        report = refresh_share_counts(company_ids=opts['company'] or None, apply=opts['apply'],
                                      delay=opts['delay'], log=self.stdout.write)
        self.stdout.write("\n" + format_report(report))
