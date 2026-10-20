"""
The share count each company's latest processed filing states, against
the count on file (the exchange's). Reads only; the weekly refresh reports
the same disagreements in its mail (core/share_count_filings.py).

    python manage.py share_count_filings                 # the disagreements
    python manage.py share_count_filings --all           # every company with a figure, with its verdict
    python manage.py share_count_filings --company 201   # one company, whatever it says
    python manage.py share_count_filings --tolerance 0.1

Verdicts: ok (within tolerance), old (the filing is past MAX_FILING_AGE_DAYS,
the count has had time to move), consolidation (a restated consolidation
with the same ratio explains it), disagrees (the mail's list).
"""
from decimal import Decimal

from django.core.management.base import BaseCommand

from core.share_count_filings import (FILING_TOLERANCE, filing_row, filing_share_count, format_disagreement,
                                      judge)
from core.tasks_share_counts import listed_companies
from core.trading_calendar import today_et


class Command(BaseCommand):
    help = "Share counts stated in the latest processed filings, against the counts on file. Reads only."

    def add_arguments(self, parser):
        parser.add_argument('--company', type=int, action='append', default=[], help="Company id. Repeatable.")
        parser.add_argument('--all', action='store_true', help="Show every company with a figure.")
        parser.add_argument('--tolerance', type=Decimal, default=FILING_TOLERANCE,
                            help=f"Report a filing this far from the count on file (default {FILING_TOLERANCE}).")

    def handle(self, *args, **opts):
        w = self.stdout.write
        show_all = opts['all'] or bool(opts['company'])
        today = today_et()
        counts = {}
        for c in listed_companies(opts['company'] or None):
            f = filing_share_count(c)
            if f is None:
                continue
            verdict, ratio, why = judge(c, f, opts['tolerance'], today)
            counts[verdict] = counts.get(verdict, 0) + 1
            if verdict != 'disagrees' and not show_all:
                continue
            w(f"{verdict:13} " + format_disagreement(filing_row(c, f, verdict, ratio, why)))
        total = sum(counts.values())
        w(f"\n{total} companies with a figure in a processed filing: "
          + ", ".join(f"{n} {v}" for v, n in sorted(counts.items())))
