"""
One-off: announce the free open beta to all existing users.

Renders core/templates/beta_announcement_email.html and sends it from the
monitored info@ inbox (it invites replies). Idempotent within one run via
--dry-run first; there is no per-user sent stamp, so DO NOT re-run a completed
send — use --limit to resume a partial one from where it stopped (users are
processed in id order) together with --start-after.

New registrations don't need this: while BETA_FREE_ACCESS is on they get the
beta variant of the welcome email instead. See BETA_MODE.md.

Usage:
    python manage.py send_beta_announcement --dry-run
    python manage.py send_beta_announcement
    python manage.py send_beta_announcement --start-after 123   # resume
"""

import time

from django.core.management.base import BaseCommand
from django.db.models import Q

from core.models import User


class Command(BaseCommand):
    help = 'Send the free-beta announcement email to all existing users'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='List recipients without sending',
        )
        parser.add_argument(
            '--limit',
            type=int,
            default=None,
            help='Only process the first N eligible users',
        )
        parser.add_argument(
            '--start-after',
            type=int,
            default=None,
            help='Skip users with id <= this (resume a partial send)',
        )
        parser.add_argument(
            '--sleep',
            type=float,
            default=0.6,
            help='Seconds to pause between sends (SendGrid rate limiting)',
        )

    def handle(self, *args, **options):
        from django.template.loader import render_to_string
        from django.utils.html import strip_tags

        from core.email_service import EmailService, _get_sendgrid_api_key

        dry_run = options['dry_run']
        limit = options['limit']
        start_after = options['start_after']
        sleep_s = options['sleep']

        qs = (
            User.objects
            .filter(is_active=True)
            .exclude(Q(email__isnull=True) | Q(email__exact=''))
            .order_by('id')
        )
        if start_after:
            qs = qs.filter(id__gt=start_after)
        if limit:
            qs = qs[:limit]

        total = qs.count()
        self.stdout.write(f"{total} recipient(s) (active, has email).")

        if dry_run:
            for u in qs:
                self.stdout.write(f"  [dry-run] {u.id}  {u.email}")
            self.stdout.write(self.style.WARNING("Dry run — nothing sent."))
            return

        if not EmailService.is_configured():
            self.stderr.write("Email is not configured; aborting.")
            return

        from sendgrid import SendGridAPIClient
        from sendgrid.helpers.mail import (
            Content, Email, HtmlContent, Mail, To,
        )

        subject = (
            "Junior Mining Intelligence is in open beta — "
            "and it's completely free"
        )

        sent = failed = 0
        for u in qs.iterator():
            first_name = (u.first_name or '').strip()
            greeting = f"Hi {first_name}," if first_name else "Hi there,"
            try:
                html_content = render_to_string(
                    'beta_announcement_email.html', {'greeting': greeting}
                )
                message = Mail(
                    from_email=Email(
                        'info@juniorminingintelligence.com',
                        'Junior Mining Intelligence',
                    ),
                    to_emails=To(u.email),
                    subject=subject,
                    plain_text_content=Content(
                        "text/plain", strip_tags(html_content)
                    ),
                    html_content=HtmlContent(html_content),
                )
                sg = SendGridAPIClient(_get_sendgrid_api_key())
                response = sg.send(message)
                ok = response.status_code < 300
            except Exception as e:  # noqa: BLE001 — keep the batch going
                ok = False
                self.stderr.write(f"  ERROR {u.id} {u.email}: {e}")

            if ok:
                sent += 1
                self.stdout.write(self.style.SUCCESS(f"  sent -> {u.email}"))
            else:
                failed += 1
                self.stdout.write(self.style.ERROR(f"  FAILED -> {u.email}"))

            if sleep_s:
                time.sleep(sleep_s)

        self.stdout.write(
            self.style.SUCCESS(f"Done. Sent: {sent}, failed: {failed}.")
        )
        if failed:
            self.stdout.write(
                "To resume, note the last successful id above and re-run "
                "with --start-after <id>."
            )
