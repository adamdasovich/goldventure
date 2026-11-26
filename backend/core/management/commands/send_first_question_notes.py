"""
The one-time note about Socrates (core/socrates_emails.py), by hand.

Sent once per account, to reader accounts at least two days old that have
never asked Socrates anything and still receive the Friday email.

A dry run by default: prints each account that would get the note (its id,
the day it joined, its role; never its address), sends nothing and logs
nothing. `--send` sends and logs, exactly as the 10:15 AM beat task does.

Without `--existing`: the accounts the daily task takes (opened on or after
socrates_emails.NOTE_START, two to nine days old). With it: every older
account, which the daily task never touches. That is the owner's one send.

Usage:
    python manage.py send_first_question_notes                       # dry run, new accounts
    python manage.py send_first_question_notes --existing            # dry run, the older accounts
    python manage.py send_first_question_notes --existing --send --limit 20
    python manage.py send_first_question_notes --preview /tmp/note.html
"""

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Send the one-time first-question note about Socrates (dry run unless --send)"

    def add_arguments(self, parser):
        parser.add_argument('--send', action='store_true',
                            help='Send the notes and log them in WeeklyMailLog')
        parser.add_argument('--existing', action='store_true',
                            help='The accounts opened before NOTE_START (the one-off send)')
        parser.add_argument('--limit', type=int, default=None,
                            help='At most this many, oldest account first')
        parser.add_argument('--preview', metavar='FILE', default=None,
                            help='Write the note as HTML to FILE for the first account '
                                 'due (or a sample reader when none is) and stop')

    def handle(self, *args, **options):
        from core import socrates_emails

        if options['preview']:
            return self._preview(options['preview'], options['existing'])

        send = options['send']
        which = 'accounts opened before ' if options['existing'] else 'accounts opened from '
        self.stdout.write(
            f"{'Sending' if send else 'Dry run (nothing is sent or logged; --send to send)'}: "
            f"{which}{socrates_emails.NOTE_START.isoformat()}"
        )
        result = socrates_emails.run_first_question_notes(
            apply=send, existing=options['existing'], limit=options['limit'],
            report=self.stdout.write,
        )
        self.stdout.write(self.style.SUCCESS(
            f"{result['date']}: due={result['due']} sent={result['sent']} "
            f"would_send={result['would_send']} failed={result['failed']}"
        ))

    def _preview(self, path, existing):
        import os

        from core import socrates_emails
        from core.models import User

        users = socrates_emails.note_candidates(existing=existing)
        user = users[0] if users else User(first_name='Jane', email='jane@example.com')
        postal = os.getenv('OUTREACH_POSTAL_ADDRESS', '').strip() or '[postal address]'
        html = socrates_emails.note_html(
            user, 'https://juniorminingintelligence.com/api/email/unsubscribe/?token=PREVIEW',
            postal,
        )
        with open(path, 'w', encoding='utf-8') as f:
            f.write(html)
        self.stdout.write(
            f"Subject: {socrates_emails.note_subject(user)}\n"
            f"Wrote {path} ({'an account that is due' if users else 'a sample reader'}); "
            f"nothing was sent."
        )
