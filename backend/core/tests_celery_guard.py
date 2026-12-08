"""The restart guard's reading of the beat schedule and of the workers' answers.

No database, no broker: `due_entries` and `holdings_lines` are pure.
"""
from datetime import datetime, timezone as dt_timezone
from io import StringIO
from unittest import mock

from celery.schedules import crontab
from django.conf import settings
from django.core.management import call_command
from django.test import SimpleTestCase

from core import celery_guard as guard

UTC = dt_timezone.utc


def utc(*args):
    return datetime(*args, tzinfo=UTC)


def et(*args):
    return datetime(*args, tzinfo=guard.TORONTO)


def names(due):
    return [d.name for d in due]


class DueEntriesTests(SimpleTestCase):
    every_half_hour = {'finalize': {'task': 'core.x.finalize_task',
                                    'schedule': crontab(minute='*/30')}}

    def test_the_2026_12_08_restart_read_in_utc(self):
        # 16:30:23 UTC was taken for Eastern time: it was 11:30:23 ET, the
        # finalize's own minute.
        due, _, _ = guard.due_entries(self.every_half_hour, utc(2026, 12, 8, 16, 30, 23))
        self.assertEqual(names(due), ['finalize'])
        self.assertEqual(due[0].at.strftime('%H:%M'), '11:30')
        self.assertAlmostEqual(due[0].minutes_from_now, -23 / 60, places=3)
        self.assertIn('fired 0.4 min ago', due[0].describe())

    def test_real_schedule_names_the_financial_finalize_at_1130_et(self):
        due, unchecked, _ = guard.due_entries(settings.CELERY_BEAT_SCHEDULE,
                                           et(2026, 12, 8, 11, 30, 23))
        self.assertIn('finalize-financial-documents', names(due))
        self.assertEqual(unchecked, [])

    def test_every_thirty_minutes_window_edges(self):
        sched = self.every_half_hour
        self.assertEqual(names(guard.due_entries(sched, et(2026, 12, 8, 11, 25, 0))[0]), ['finalize'])
        # 5 min 1 s ahead: outside.
        self.assertEqual(guard.due_entries(sched, et(2026, 12, 8, 11, 24, 59))[0], [])
        # Fired 2 min ago: still counts (may not have reached a worker).
        self.assertEqual(names(guard.due_entries(sched, et(2026, 12, 8, 11, 32, 0))[0]), ['finalize'])
        self.assertEqual(guard.due_entries(sched, et(2026, 12, 8, 11, 32, 1))[0], [])
        self.assertEqual(guard.due_entries(sched, et(2026, 12, 8, 11, 10, 0))[0], [])

    def test_quarter_hour_offsets(self):
        sched = {'circulars': {'task': 't', 'schedule': crontab(minute='15,45')}}
        self.assertEqual(names(guard.due_entries(sched, et(2026, 12, 8, 9, 42))[0]), ['circulars'])
        self.assertEqual(guard.due_entries(sched, et(2026, 12, 8, 9, 30))[0], [])

    def test_hour_and_weekdays(self):
        sched = {'prices': {'task': 't', 'schedule': crontab(hour=16, minute=30,
                                                             day_of_week='mon-fri')}}
        friday = et(2026, 12, 11, 16, 27)
        saturday = et(2026, 12, 12, 16, 27)
        self.assertEqual(names(guard.due_entries(sched, friday)[0]), ['prices'])
        self.assertEqual(guard.due_entries(sched, saturday)[0], [])
        # The same minute in UTC on a Friday: 16:27 UTC is 11:27 ET, not due.
        self.assertEqual(guard.due_entries(sched, utc(2026, 12, 11, 16, 27))[0], [])
        self.assertEqual(names(guard.due_entries(sched, utc(2026, 12, 11, 21, 27))[0]), ['prices'])

    def test_sunday_is_day_zero(self):
        sched = {'flush': {'task': 't', 'schedule': crontab(day_of_week=0, hour=5, minute=10)}}
        self.assertEqual(names(guard.due_entries(sched, et(2026, 12, 13, 5, 8))[0]), ['flush'])
        self.assertEqual(guard.due_entries(sched, et(2026, 12, 14, 5, 8))[0], [])

    def test_day_of_month_and_weekday_both_hold(self):
        # The quarterly apply: the third Friday of Mar/Jun/Sep/Dec only.
        sched = {'apply': {'task': 't', 'schedule': crontab(
            hour=18, minute=45, day_of_week=5, day_of_month='15-21',
            month_of_year='3,6,9,12')}}
        self.assertEqual(names(guard.due_entries(sched, et(2026, 12, 18, 18, 43))[0]), ['apply'])
        self.assertEqual(guard.due_entries(sched, et(2026, 12, 11, 18, 43))[0], [])  # 2nd Friday
        self.assertEqual(guard.due_entries(sched, et(2026, 12, 16, 18, 43))[0], [])  # Wednesday
        self.assertEqual(guard.due_entries(sched, et(2026, 11, 20, 18, 43))[0], [])  # November

    def test_summer_offset(self):
        # 15:28 UTC in July is 11:28 EDT (UTC-4).
        due, _, _ = guard.due_entries(self.every_half_hour, utc(2026, 7, 7, 15, 28))
        self.assertEqual(names(due), ['finalize'])
        self.assertAlmostEqual(due[0].minutes_from_now, 2.0)

    def test_naive_time_refused(self):
        with self.assertRaises(ValueError):
            guard.due_entries(self.every_half_hour, datetime(2026, 12, 8, 11, 30))

    def test_interval_schedule_is_named_unchecked(self):
        from datetime import timedelta
        sched = dict(self.every_half_hour, ping={'task': 't', 'schedule': timedelta(minutes=5)})
        due, unchecked, _ = guard.due_entries(sched, et(2026, 12, 8, 11, 0))
        self.assertEqual(unchecked, ['ping'])

    def test_soonest_first_and_window_arguments(self):
        sched = {'a': {'task': 't', 'schedule': crontab(minute=3)},
                 'b': {'task': 't', 'schedule': crontab(minute=1)}}
        due, _, _ = guard.due_entries(sched, et(2026, 12, 8, 9, 0))
        self.assertEqual(names(due), ['b', 'a'])
        self.assertEqual(names(guard.due_entries(sched, et(2026, 12, 8, 9, 0), after=2)[0]), ['b'])

    def test_an_entry_that_fires_in_every_window_is_not_waited_for(self):
        # The worker health check fires every 5 minutes, so a window of 2
        # back and 5 ahead always holds one: first run on production,
        # 2026-12-08 12:32:33 ET, it was named as due at 12:35.
        sched = {'health': {'task': 't', 'schedule': crontab(minute='*/5')},
                 'quarter': {'task': 't', 'schedule': crontab(minute='*/15')}}
        due, _, constant = guard.due_entries(sched, et(2026, 12, 8, 12, 41))
        self.assertEqual(names(due), ['quarter'])
        self.assertEqual(constant, [('health', 5)])
        self.assertEqual(guard.widest_gap(crontab(minute='15,45')), 30)
        self.assertEqual(guard.widest_gap(crontab(minute=35)), 60)
        # In a narrower window (0 back, 4 ahead) a 5-minute entry can be
        # waited out, so there it is not set aside.
        self.assertEqual(guard.due_entries(sched, et(2026, 12, 8, 12, 41), before=0, after=4)[2], [])

    def test_real_schedule_at_the_first_production_run(self):
        due, _, constant = guard.due_entries(settings.CELERY_BEAT_SCHEDULE, et(2026, 12, 8, 12, 32, 33))
        self.assertEqual(names(due), ['indexnow-sitemap-sweep'])
        self.assertIn('celery-worker-health-check', [c[0] for c in constant])


class HoldingsTests(SimpleTestCase):
    expected = ['default@h', 'scrape@h', 'interactive@h']
    now = utc(2026, 12, 8, 16, 0)

    def test_quiet(self):
        lines = guard.holdings_lines(self.expected, self.expected,
                                     {n: [] for n in self.expected}, {}, {}, self.now)
        self.assertEqual(lines, [])

    def test_missing_worker_and_running_task_named(self):
        active = {'scrape@h': [{'name': 'core.tasks.scrape_company_news_task',
                                'time_start': self.now.timestamp() - 600}]}
        lines = guard.holdings_lines(self.expected, ['default@h', 'scrape@h'],
                                     active, None, None, self.now)
        self.assertIn('interactive@h did not answer: cannot tell what it is running', lines)
        self.assertIn('scrape@h is running scrape_company_news_task, running 10 min', lines)

    def test_reserved_and_countdown_tasks_counted(self):
        reserved = {'scrape@h': [{'name': 'core.tasks.a'}, {'name': 'core.tasks.a'}]}
        scheduled = {'scrape@h': [{'eta': 'x', 'request': {'name': 'core.tasks_news_bodies.fetch'}}]}
        lines = guard.holdings_lines(self.expected, self.expected, {}, reserved, scheduled, self.now)
        self.assertEqual(lines, ['scrape@h holds 2 a reserved (waiting for a slot)',
                                 'scrape@h holds 1 fetch scheduled with a countdown'])


class CommandTests(SimpleTestCase):
    def test_at_reads_the_schedule_only(self):
        out = StringIO()
        with self.assertRaises(SystemExit) as cm:
            call_command('celery_restart_check', at='2026-12-08 11:30', stdout=out)
        self.assertEqual(cm.exception.code, 1)
        text = out.getvalue()
        self.assertIn('Toronto time: Tue 2026-12-08 11:30:00 EST (16:30:00 UTC)', text)
        self.assertIn('WAIT  beat: finalize-financial-documents', text)
        self.assertIn('--at: the workers were not asked', text)

    def test_clear_minute(self):
        out = StringIO()
        quiet = {'x': {'task': 't', 'schedule': crontab(hour=3, minute=0)}}
        with self.settings(CELERY_BEAT_SCHEDULE=quiet):
            call_command('celery_restart_check', at='2026-12-08 11:10', stdout=out)
        self.assertIn('Clear: nothing fires', out.getvalue())

    def test_workers_asked_and_a_silent_one_is_exit_2(self):
        insp = mock.Mock()
        insp.ping.return_value = {'default@box': {'ok': 'pong'}, 'scrape@box': {'ok': 'pong'}}
        insp.active.return_value = {'default@box': [], 'scrape@box': []}
        insp.reserved.return_value = {}
        insp.scheduled.return_value = {}
        quiet = {'x': {'task': 't', 'schedule': crontab(hour=3, minute=0)}}
        out = StringIO()
        with self.settings(CELERY_BEAT_SCHEDULE=quiet), \
                mock.patch('socket.gethostname', return_value='box'), \
                mock.patch('config.celery.app.control.inspect', return_value=insp):
            with self.assertRaises(SystemExit) as cm:
                call_command('celery_restart_check', stdout=out)
        self.assertEqual(cm.exception.code, 2)
        self.assertIn('WAIT  workers: interactive@box did not answer', out.getvalue())
