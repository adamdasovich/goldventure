"""Preview or post the weekly industry report to the LinkedIn company page.

    python manage.py post_weekly_to_linkedin                  # preview latest completed week
    python manage.py post_weekly_to_linkedin --week 2026-09-11 --post

Dry-run is the default. --post publishes and records the post id on the
report so the scheduled task will not post the week again.
"""
from datetime import date

from django.core.management.base import BaseCommand, CommandError

from core.models import LinkedInCredential, WeeklyIndustryReport
from core.social.weekly_post import linkedin_article, linkedin_commentary


class Command(BaseCommand):
    help = "Preview (default) or post the weekly industry report to LinkedIn."

    def add_arguments(self, parser):
        parser.add_argument("--week", help="week_ending as YYYY-MM-DD; default: latest completed")
        parser.add_argument("--post", action="store_true", help="actually post (default is dry-run)")
        parser.add_argument("--force", action="store_true",
                            help="post even if this week already has a LinkedIn post id")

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

        commentary = linkedin_commentary(report.week_ending, report.data_snapshot)
        article = linkedin_article(report)
        cred = LinkedInCredential.current()
        self.stdout.write(f"week_ending: {report.week_ending}")
        self.stdout.write(f"already posted: {report.linkedin_post_id or 'no'}")
        self.stdout.write("token: " + (
            "none" if cred is None else
            ("EXPIRED" if cred.is_expired else f"ok, {cred.seconds_left / 86400:.0f} days left")))
        self.stdout.write("--- commentary")
        self.stdout.write(commentary)
        self.stdout.write("--- article card")
        self.stdout.write(f"title: {article['title']}")
        self.stdout.write(f"description: {article['description']}")
        self.stdout.write(f"url: {article['url']}")
        self.stdout.write("---")

        if not opts["post"]:
            self.stdout.write("dry run; add --post to publish")
            return
        if report.linkedin_post_id and not opts["force"]:
            raise CommandError(f"week already posted as {report.linkedin_post_id}; use --force to post again")

        from core.tasks import post_weekly_report_to_linkedin_task

        result = post_weekly_report_to_linkedin_task(report.week_ending.isoformat(), force=opts["force"])
        self.stdout.write(self.style.SUCCESS(f"result: {result}"))
