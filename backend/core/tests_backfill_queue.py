"""
"Run backfill" on /admin/companies (core/views/company_backfill.py,
core/tasks_onboarding.py): one run per company at a time, marked from the
click.

Canuc 457 got six full runs in 40 s on 2026-11-20 (five clicks plus
onboarding's own): the mark of 6b0214ea showed the run as waiting, but only
the button read it, and a second tab or a direct call queued another. Since
2026-11-23 the POST answers 409 while a run is waiting or running.
"""

from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core import tasks_onboarding as onboarding
from core.models import Company

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                      'LOCATION': 'tests-backfill-queue'}}


@override_settings(CACHES=LOCMEM)
class BackfillQueueTests(TestCase):
    def setUp(self):
        cache.clear()
        self.company = Company.objects.create(name='Canuc Resources Corporation', is_active=True,
                                              status='public', ticker_symbol='CDA', exchange='tsxv')
        admin = get_user_model().objects.create_superuser(username='ad', email='ad@x.test', password='x' * 16)
        self.api = APIClient()
        self.api.force_authenticate(admin)
        self.url = f'/api/admin/companies/{self.company.id}/backfill/'

    def post(self):
        return self.api.post(self.url, {}, format='json')

    def test_the_first_click_queues_and_the_second_is_refused(self):
        with mock.patch.object(onboarding.backfill_company_task, 'apply_async',
                               return_value=SimpleNamespace(id='t-1')) as send:
            first = self.post()
            second = self.post()
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()['queued_task'], 't-1')
        self.assertEqual(first.json()['report']['status'], 'waiting')
        self.assertEqual(second.status_code, 409)
        self.assertIn('already waiting', second.json()['error'])
        self.assertEqual(send.call_count, 1)

    def test_a_running_backfill_refuses_another(self):
        cache.set(onboarding.LOCK_KEY.format(self.company.id), timezone.now().isoformat(), 60)
        with mock.patch.object(onboarding.backfill_company_task, 'apply_async') as send:
            r = self.post()
        self.assertEqual(r.status_code, 409)
        self.assertIn('already running', r.json()['error'])
        self.assertFalse(send.called)

    def test_a_stale_waiting_mark_does_not_pin_it(self):
        cache.set(onboarding.CACHE_KEY.format(self.company.id), {
            'company_id': self.company.id, 'status': 'waiting', 'steps': {},
            'started_at': (timezone.now() - timedelta(seconds=onboarding.QUEUED_TTL + 60)).isoformat(),
        }, 3600)
        with mock.patch.object(onboarding.backfill_company_task, 'apply_async',
                               return_value=SimpleNamespace(id='t-2')):
            self.assertEqual(self.post().status_code, 200)

    def test_a_report_left_running_by_a_killed_worker_does_not_pin_it(self):
        cache.set(onboarding.CACHE_KEY.format(self.company.id), {
            'company_id': self.company.id, 'status': 'running', 'steps': {},
            'started_at': (timezone.now() - timedelta(days=2)).isoformat(),
        }, 3600)
        with mock.patch.object(onboarding.backfill_company_task, 'apply_async',
                               return_value=SimpleNamespace(id='t-3')):
            self.assertEqual(self.post().status_code, 200)

    def test_a_failed_enqueue_takes_the_mark_back(self):
        with mock.patch.object(onboarding.backfill_company_task, 'apply_async', side_effect=OSError('broker')):
            with self.assertRaises(OSError):
                self.post()
        self.assertIsNone(onboarding.busy(self.company.id))

    def test_the_run_ends_the_queued_mark(self):
        self.assertTrue(onboarding.mark_queued(self.company.id))
        self.assertEqual(onboarding.busy(self.company.id), 'waiting')
        with mock.patch.object(onboarding, '_run_backfill_locked', return_value={'status': 'done'}):
            onboarding.run_backfill(self.company.id, ['duplicates'])
        self.assertIsNone(cache.get(onboarding.QUEUED_KEY.format(self.company.id)))
