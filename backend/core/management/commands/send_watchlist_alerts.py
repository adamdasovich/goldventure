"""
Today's daily watchlist alerts digest (core/tasks_alerts.py), by hand.

A dry run by default: prints each reader who would get a digest and what is
in it, sends nothing and logs nothing. `--apply` sends and logs, exactly as
the 6:15 PM beat task does, so a reader already mailed today is skipped and
the 6:15 PM run skips anyone this one mailed.

Usage:
    python manage.py send_watchlist_alerts
    python manage.py send_watchlist_alerts --user 42
    python manage.py send_watchlist_alerts --apply
"""

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Build today's watchlist alerts digests (dry run unless --apply)"

    def add_arguments(self, parser):
        # A dry run is what happens without --apply. --dry-run is accepted
        # so that typing it does what it says; it changes nothing, and it
        # cannot be combined with --apply.
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument('--dry-run', action='store_true',
                          help='Print who would get what; send nothing (the default anyway)')
        mode.add_argument('--apply', action='store_true',
                          help='Send the digests and log them in WeeklyMailLog')
        parser.add_argument('--user', type=int, default=None,
                            help='Only this user id')

    def handle(self, *args, **options):
        from core.tasks_alerts import run_alerts

        apply = options['apply']
        self.stdout.write(
            "Sending today's watchlist alerts" if apply
            else "Dry run: nothing is sent or logged (--apply to send)"
        )
        result = run_alerts(apply=apply, user_id=options['user'], report=self.stdout.write)
        self.stdout.write(self.style.SUCCESS(
            f"{result['date']}: sent={result['sent']} would_send={result['would_send']} "
            f"nothing_new={result['skipped_nothing_new']} failed={result['failed']} "
            f"already_sent_today={result['already_sent']}"
        ))
