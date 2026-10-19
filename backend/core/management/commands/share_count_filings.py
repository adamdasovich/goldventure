"""
The share count each company's latest processed filing states, against
the count on file (the exchange's). Reads only; the weekly refresh reports
the same disagreements in its mail (core/share_count_filings.py).

    python manage.py share_count_filings                 # the disagreements
    python manage.py share_count_filings --all           # every company with a figure
    python manage.py share_count_filings --company 201   # one company, whatever it says
    python manage.py share_count_filings --tolerance 0.1
"""
from decimal import Decimal

from django.core.management.base import BaseCommand

from core.share_count_filings import FILING_TOLERANCE, filing_share_count, format_disagreement
from core.tasks_share_counts import listed_companies


class Command(BaseCommand):
    help = "Share counts stated in the latest processed filings, against the counts on file. Reads only."

    def add_arguments(self, parser):
        parser.add_argument('--company', type=int, action='append', default=[], help="Company id. Repeatable.")
        parser.add_argument('--all', action='store_true', help="Show agreeing companies too.")
        parser.add_argument('--tolerance', type=Decimal, default=FILING_TOLERANCE,
                            help=f"Report a filing this far from the count on file (default {FILING_TOLERANCE}).")

    def handle(self, *args, **opts):
        w = self.stdout.write
        show_all = opts['all'] or bool(opts['company'])
        with_figure = agree = disagree = 0
        for c in listed_companies(opts['company'] or None):
            f = filing_share_count(c)
            if f is None:
                continue
            with_figure += 1
            ratio = Decimal(f['count']) / Decimal(c.shares_outstanding) if c.shares_outstanding else None
            off = ratio is None or not (1 - opts['tolerance'] < ratio < 1 + opts['tolerance'])
            if off:
                disagree += 1
            else:
                agree += 1
            if not off and not show_all:
                continue
            d = {'company_id': c.id, 'name': c.name, 'ticker': c.ticker_symbol, 'exchange': c.exchange,
                 'ours': c.shares_outstanding or 0, 'ours_source': c.shares_outstanding_source,
                 'ours_as_of': c.shares_outstanding_as_of, 'filing': f['count'], 'as_of': f['as_of'],
                 'period_label': f['period_label'], 'period_end': f['period_end'],
                 'document_id': f['document_id'], 'how': f['how'], 'ratio': ratio or Decimal(0)}
            w(("  " if off else "ok ") + format_disagreement(d))
        w(f"\n{with_figure} companies with a figure in a processed filing: {agree} within "
          f"{opts['tolerance']:.0%}, {disagree} outside")
