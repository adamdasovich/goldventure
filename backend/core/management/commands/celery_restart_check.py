"""Say whether the Celery workers can be restarted now, and if not, why.

    manage.py celery_restart_check [--before 2] [--after 5] [--timeout 10]
    manage.py celery_restart_check --at "2026-12-08 11:30" (schedule only)

Exit 0: nothing due and nothing held. Exit 1: a beat entry fires within the
window or a worker holds a task (each named). Exit 2: a worker did not
answer, or the broker could not be reached. Reads only; restarts nothing.
`deploy/safe_celery_restart.sh` calls it. Rules: `core/celery_guard.py`.
"""
import socket
from datetime import datetime, timezone as dt_timezone

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core import celery_guard as guard


class Command(BaseCommand):
    help = 'Whether a Celery restart now would land on a beat task or a running one (reads only).'

    def add_arguments(self, parser):
        parser.add_argument('--before', type=int, default=guard.BEFORE_MIN,
                            help='minutes back a fired entry still counts (default %(default)s)')
        parser.add_argument('--after', type=int, default=guard.AFTER_MIN,
                            help='minutes ahead (default %(default)s)')
        parser.add_argument('--timeout', type=float, default=10.0,
                            help='seconds to wait for the workers to answer')
        parser.add_argument('--at', help='"YYYY-MM-DD HH:MM" Toronto time: read the schedule '
                                         'at that minute and skip the workers')

    def handle(self, *args, **opts):
        if opts['at']:
            try:
                naive = datetime.strptime(opts['at'], '%Y-%m-%d %H:%M')
            except ValueError:
                raise CommandError('--at wants "YYYY-MM-DD HH:MM" (Toronto time)')
            now = naive.replace(tzinfo=guard.TORONTO)
        else:
            now = datetime.now(dt_timezone.utc)
        local = guard.toronto(now)
        utc = now.astimezone(dt_timezone.utc)
        self.stdout.write(f'Toronto time: {local:%a %Y-%m-%d %H:%M:%S %Z} '
                          f'({utc:%H:%M:%S} UTC)')

        due, unchecked, constant = guard.due_entries(settings.CELERY_BEAT_SCHEDULE, now,
                                                     opts['before'], opts['after'])
        problems = [f'beat: {d.describe()}' for d in due]
        for name in unchecked:
            self.stdout.write(f'note: {name} is not a crontab; not placed in time')
        for name, gap in constant:
            self.stdout.write(f'note: {name} fires at least every {gap} min, so it cannot be waited out; '
                              'only a running one stops the restart')

        cannot_tell = False
        if opts['at']:
            self.stdout.write('--at: the workers were not asked')
        else:
            from config.celery import app
            host = socket.gethostname()
            expected = [f'{n}@{host}' for n in guard.WORKER_NODES]
            try:
                insp = app.control.inspect(timeout=opts['timeout'])
                answered = sorted((insp.ping() or {}).keys())
                active, reserved, scheduled = insp.active(), insp.reserved(), insp.scheduled()
            except Exception as exc:  # broker down, connection refused
                self.stdout.write(f'workers: could not ask ({exc.__class__.__name__}: {exc})')
                raise SystemExit(2)
            lines = guard.holdings_lines(expected, answered, active, reserved, scheduled)
            cannot_tell = any('did not answer' in ln for ln in lines)
            problems += [f'workers: {ln}' for ln in lines]
            others = sorted(set(answered) - set(expected))
            if others:
                self.stdout.write('note: other nodes answered: ' + ', '.join(others))

        if not problems:
            self.stdout.write(f'Clear: nothing fires from {opts["before"]} min back to '
                              f'{opts["after"]} min ahead' +
                              ('' if opts['at'] else ', and no worker holds a task') + '.')
            return
        for p in problems:
            self.stdout.write(f'WAIT  {p}')
        raise SystemExit(2 if cannot_tell else 1)
