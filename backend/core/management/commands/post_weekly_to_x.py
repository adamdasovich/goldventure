"""Preview or post the weekly industry report to X.

    python manage.py post_weekly_to_x                  # preview latest completed week
    python manage.py post_weekly_to_x --week 2026-09-11
    python manage.py post_weekly_to_x --week 2026-09-11 --post

Dry-run is the default. --post creates a real post (billed by X) and records
its id on the report so the scheduled task will not post the week again.
"""
from datetime import date

from django.core.management.base import BaseCommand, CommandError

from core.models import WeeklyIndustryReport
from core.social.weekly_post import compose_weekly_post
from core.social.x_client import is_configured


class Command(BaseCommand):
    help = "Preview (default) or post the weekly industry report to X."

    def add_arguments(self, parser):
        parser.add_argument("--week", help="week_ending as YYYY-MM-DD; default: latest completed")
        parser.add_argument("--post", action="store_true", help="actually post (default is dry-run)")
        parser.add_argument("--force", action="store_true",
                            help="post even if this week already has an X post id")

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

        text = compose_weekly_post(report.week_ending, report.data_snapshot)
        self.stdout.write(f"week_ending: {report.week_ending}")
        self.stdout.write(f"already posted: {report.x_post_id or 'no'}")
        self.stdout.write(f"configured: {'yes' if is_configured() else 'NO (X_* keys missing)'}")
        self.stdout.write("---")
        self.stdout.write(text)
        self.stdout.write("---")
        self.stdout.write(f"{len(text)} characters (links count as 23 on X)")

        if not opts["post"]:
            self.stdout.write("dry run; add --post to publish")
            return
        if report.x_post_id and not opts["force"]:
            raise CommandError(f"week already posted as {report.x_post_id}; use --force to post again")

        from core.tasks import post_weekly_report_to_x_task

        result = post_weekly_report_to_x_task(report.week_ending.isoformat(), force=opts["force"])
        self.stdout.write(self.style.SUCCESS(f"posted: {result}"))
