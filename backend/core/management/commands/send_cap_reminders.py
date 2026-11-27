"""
The reminder a reader at the daily cap asked for (core/socrates_cap.py), by
hand: "your questions are back", with the question that was kept for them.

A dry run by default: prints each reminder that is due (the account's id,
when it was asked for and its day; never an address or a question), sends
nothing and marks nothing. `--send` does what the 7:30 AM beat task does.

Usage:
    python manage.py send_cap_reminders                     # dry run
    python manage.py send_cap_reminders --send
    python manage.py send_cap_reminders --preview /tmp/reminder.html
"""

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Send the reminders readers at the daily cap asked for (dry run unless --send)"

    def add_arguments(self, parser):
        parser.add_argument('--send', action='store_true',
                            help='Send the reminders that are due and mark them')
        parser.add_argument('--preview', metavar='FILE', default=None,
                            help='Write a sample reminder as HTML to FILE and stop')

    def handle(self, *args, **options):
        from core import socrates_cap

        if options['preview']:
            return self._preview(options['preview'])

        send = options['send']
        self.stdout.write(
            'Sending the reminders that are due' if send
            else 'Dry run (nothing is sent or marked; --send to send)'
        )
        result = socrates_cap.run_cap_reminders(apply=send, report=self.stdout.write)
        self.stdout.write(self.style.SUCCESS(
            f"{result['date']}: due={result['due']} sent={result['sent']} "
            f"would_send={result['would_send']} back={result['back']} "
            f"expired={result['expired']} failed={result['failed']}"
        ))

    def _preview(self, path):
        import os
        from datetime import timedelta

        from django.utils import timezone

        from core import socrates_cap
        from core.models import SocratesReminder, User

        # Never saved: a sample row for the picture.
        row = SocratesReminder(
            user=User(first_name='Jane', email='jane@example.com'),
            due_date=timezone.localdate(),
            question='Who was the lead agent on the largest of those rounds?',
        )
        row.created_at = timezone.now() - timedelta(days=1)
        postal = os.getenv('OUTREACH_POSTAL_ADDRESS', '').strip() or '[postal address]'
        html = socrates_cap.reminder_html(
            row, 'https://juniorminingintelligence.com/api/email/unsubscribe/?token=PREVIEW',
            postal,
        )
        with open(path, 'w', encoding='utf-8') as f:
            f.write(html)
        self.stdout.write(
            f"Subject: {socrates_cap.reminder_subject(row)}\n"
            f"Wrote {path} (a sample reader); nothing was sent."
        )
