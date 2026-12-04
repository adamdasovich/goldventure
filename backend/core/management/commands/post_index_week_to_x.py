"""Preview or post the week's "what moved the Junior Mining Index" to X.

    python manage.py post_index_week_to_x            # preview, nothing sent
    python manage.py post_index_week_to_x --post     # post it now

Dry-run is the default. --post creates a real post (billed by X, about
US$0.20 with its link) and records it (XPost, kind jmi_week, keyed by the
last close covered), so the Monday task does not post the same close again.
The Monday task itself posts only while X_INDEX_AUTOPOST_ENABLED is on.
"""
from django.core.management.base import BaseCommand, CommandError

from core.models import XPost
from core.social.index_post import KIND, compose_index_post, index_url, visible_length, week_data
from core.social.x_client import is_configured


class Command(BaseCommand):
    help = "Preview (default) or post what moved the Junior Mining Index over the week."

    def add_arguments(self, parser):
        parser.add_argument("--post", action="store_true", help="actually post (default is dry-run)")
        parser.add_argument("--force", action="store_true",
                            help="post even if this close already has an X post id")

    def handle(self, *args, **opts):
        data = week_data()
        if data.get("reason"):
            raise CommandError(f"nothing to post: {data}")
        text = compose_index_post(data)
        row = XPost.objects.filter(kind=KIND, key=data["key"]).first()
        self.stdout.write(f"covers: {data['from']} to {data['to']}")
        self.stdout.write(f"already posted: {(row and row.x_post_id) or 'no'}")
        self.stdout.write(f"configured: {'yes' if is_configured() else 'NO (X_* keys missing)'}")
        self.stdout.write("---")
        self.stdout.write(text)
        self.stdout.write("---")
        self.stdout.write(f"{visible_length(text, index_url(data['code'], data['to']))} characters as X counts them")

        if not opts["post"]:
            self.stdout.write("dry run; add --post to publish")
            return
        if row and row.x_post_id and not opts["force"]:
            raise CommandError(f"this close is already posted as {row.x_post_id}; use --force to post again")

        from core.tasks_indexes import post_index_week_to_x_task

        result = post_index_week_to_x_task(force=opts["force"])
        self.stdout.write(self.style.SUCCESS(f"posted: {result}"))
