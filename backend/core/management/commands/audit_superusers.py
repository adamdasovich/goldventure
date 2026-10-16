"""
List the superuser and staff accounts and flag the ones that should not be.

    manage.py audit_superusers              # the table, flags in the last column
    manage.py audit_superusers --strict     # exit 1 when anything is flagged (for cron or CI)

Flags: a placeholder address (example.com), never logged in, an email
domain outside OWNER_EMAIL_DOMAINS (env, comma-separated; empty means no
domain rule), and superuser without staff (API admin power with no Django
admin access, which is how user 24 sat unnoticed for ten months). The
Monday Socrates quality mail prints the same table.
"""

from django.core.management.base import BaseCommand

from core.socrates_quality import privileged_accounts


class Command(BaseCommand):
    help = 'List superuser/staff accounts with the reasons each one looks wrong'

    def add_arguments(self, parser):
        parser.add_argument('--strict', action='store_true', help='Exit 1 when any account is flagged')

    def handle(self, *args, **opts):
        rows = privileged_accounts()
        flagged = 0
        for r in rows:
            mark = ', '.join(r['flags']) or 'ok'
            flagged += bool(r['flags'])
            self.stdout.write(f"{r['id']:>4} {r['username']:<16} {r['email']:<40} su={int(r['is_superuser'])} "
                              f"staff={int(r['is_staff'])} active={int(r['is_active'])} "
                              f"last_login={r['last_login'] or 'never':<10} {mark}")
        self.stdout.write(f"{len(rows)} privileged account(s), {flagged} flagged")
        if opts['strict'] and flagged:
            raise SystemExit(1)
