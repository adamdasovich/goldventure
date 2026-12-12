"""
Read the site's A/B tests (core/ab_tests.py; the tests themselves are in
frontend/lib/experiments.ts). Read-only: nothing is stored or sent.

    python manage.py ab_readout                 # every test
    python manage.py ab_readout --test prof1
    python manage.py ab_readout --today 2027-01-08

Per arm: visitors exposed and visitors who reached the goal (GA4 totalUsers
of `ab_exposure_<id>_<arm>` / `ab_goal_<id>_<arm>`, crawler countries and
screens left out), and accounts opened from the start by the arm their
browser was in (User.ab_arms, readers only); then P(B > A) for the goal rate
and the sign-up rate. Reads /etc/goldventure/ga4.env itself when the GA4
variables are missing, as refresh_audience_snapshot does.

Run it as root on the server (`venv/bin/python manage.py ab_readout`): the
GA4 key is under /etc/goldventure, which the service user cannot open
(2026-12-11), and the readout writes nothing.
"""

from datetime import date

from django.core.management.base import BaseCommand, CommandError

from core.ab_tests import TESTS, ga4_events, lines, readout, signups, window
from core.trading_calendar import today_et


class Command(BaseCommand):
    help = 'Read the A/B tests: exposures, goals, sign-ups and P(B > A) per test (read-only)'

    def add_arguments(self, parser):
        parser.add_argument('--test', default='', help=f"one of {', '.join(TESTS)}; default every test")
        parser.add_argument('--today', default='', help='YYYY-MM-DD; default today in Toronto')

    def handle(self, *args, **opts):
        if opts['test'] and opts['test'] not in TESTS:
            raise CommandError(f"--test must be one of {', '.join(TESTS)}")
        try:
            today = date.fromisoformat(opts['today']) if opts['today'] else today_et()
        except ValueError:
            raise CommandError('--today must be YYYY-MM-DD')
        tests = [TESTS[opts['test']]] if opts['test'] else list(TESTS.values())

        ga4_cache = {}
        for i, test in enumerate(tests):
            first, last = window(test, today)
            if last < first:
                ga4 = {'events': {}}
            else:
                key = (first, last)
                if key not in ga4_cache:
                    ga4_cache[key] = ga4_events(first, last)
                ga4 = ga4_cache[key]
            if i:
                self.stdout.write('')
            for line in lines(readout(test, today, ga4, signups(test, today))):
                self.stdout.write(line)
