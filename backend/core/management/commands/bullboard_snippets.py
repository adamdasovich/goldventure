"""Company-specific Bullboard snippets for the companies that featured in a
weekly industry report. Posts nothing; see core/social/bullboard.py.

    python manage.py bullboard_snippets                    # latest completed week
    python manage.py bullboard_snippets --week 2026-09-11 --limit 12
    python manage.py bullboard_snippets --out /tmp/bullboards.md
    python manage.py bullboard_snippets --site ceoca       # CEO.CA form: bare $TICKER, no links

The same text is available from the superuser dashboard's
"Bullboard snippets" button.
"""
from datetime import date

from django.core.management.base import BaseCommand, CommandError

from core.models import WeeklyIndustryReport
from core.social.bullboard import build_bullboard_snippets


class Command(BaseCommand):
    help = "Print per-company Bullboard snippets for a week's featured companies. Posts nothing."

    def add_arguments(self, parser):
        parser.add_argument("--week", help="week_ending as YYYY-MM-DD; default: latest completed")
        parser.add_argument("--limit", type=int, default=15, help="max companies (default 15)")
        parser.add_argument("--site", choices=["stockhouse", "ceoca"], default="stockhouse",
                            help="which forum to format for (default stockhouse)")
        parser.add_argument("--out", help="also write the snippets to this file")

    def handle(self, *args, **opts):
        if opts["week"]:
            try:
                wk = date.fromisoformat(opts["week"])
            except ValueError:
                raise CommandError("--week must be YYYY-MM-DD")
            report = WeeklyIndustryReport.objects.filter(week_ending=wk, status="completed").first()
        else:
            report = WeeklyIndustryReport.objects.filter(status="completed").order_by("-week_ending").first()
        if not report:
            raise CommandError("no completed weekly report for that week")

        text = build_bullboard_snippets(report, limit=opts["limit"], site=opts["site"])
        self.stdout.write(text)
        if opts["out"]:
            with open(opts["out"], "w", encoding="utf-8") as fh:
                fh.write(text)
            self.stdout.write(self.style.SUCCESS(f"written to {opts['out']}"))
