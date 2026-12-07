"""
core/gpu_status.py: the orchestrator's record of DigitalOcean refusing every
GPU size, and what the admin page's Queue tab is told about it.
"""
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from unittest import mock

from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from core import gpu_status
from core.models import DocumentProcessingJob, User

NOW = datetime(2026, 12, 7, 13, 1, 50, tzinfo=timezone.utc)      # 08:01:50 in Toronto


class RefusalCountTests(SimpleTestCase):
    def test_the_first_refusal_starts_the_count(self):
        self.assertEqual(gpu_status.next_refusal(None, None, 0, NOW), (NOW, NOW, 1))

    def test_a_refusal_a_minute_later_is_the_same_outage(self):
        since = NOW - timedelta(minutes=10)
        last = NOW - timedelta(minutes=1)
        self.assertEqual(gpu_status.next_refusal(since, last, 10, NOW), (since, NOW, 11))

    def test_the_pause_after_a_newly_queued_job_does_not_end_the_outage(self):
        # 2026-12-07: refused every minute from 07:51 to 08:27, a job queued
        # at 08:28, nothing asked for the 15-minute settle, refused again at
        # 08:43. One outage, and the count goes on.
        since = datetime(2026, 12, 7, 12, 51, 31, tzinfo=timezone.utc)
        last = datetime(2026, 12, 7, 13, 27, 53, tzinfo=timezone.utc)
        again = datetime(2026, 12, 7, 13, 43, 57, tzinfo=timezone.utc)
        self.assertEqual(gpu_status.next_refusal(since, last, 37, again), (since, again, 38))

    def test_a_refusal_many_hours_after_the_last_is_a_new_outage(self):
        # The queue emptied (or the batch day ended) and the orchestrator
        # stopped asking; the next batch day it is refused again.
        since = NOW - timedelta(hours=50)
        last = NOW - timedelta(hours=46)
        self.assertEqual(gpu_status.next_refusal(since, last, 60, NOW), (NOW, NOW, 1))
        # Exactly at the gap is still the same one.
        last = NOW - gpu_status.OUTAGE_GAP
        self.assertEqual(gpu_status.next_refusal(since, last, 3, NOW), (since, NOW, 4))

    def test_only_an_aware_instant_is_read_back(self):
        self.assertEqual(gpu_status.parse_instant(NOW.isoformat()), NOW)
        for value in (None, '', 'yesterday', 7, '2026-12-07T08:01:50'):   # the last: naive
            self.assertIsNone(gpu_status.parse_instant(value), value)


class NoCapacityReaderTests(SimpleTestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix='.json')
        os.close(fd)
        self.addCleanup(lambda: os.path.exists(self.path) and os.remove(self.path))

    def write(self, **state):
        base = {'droplet_id': None, 'droplet_ip': None, 'created_at': None, 'boot_failures': 0}
        with open(self.path, 'w', encoding='utf-8') as fh:
            json.dump(dict(base, **state), fh)

    def read(self, now=NOW):
        return gpu_status.no_capacity(now=now, path=self.path)

    def refused(self, minutes_ago=0, **extra):
        since = NOW - timedelta(minutes=10)
        last = NOW - timedelta(minutes=minutes_ago)
        self.write(no_capacity_since=since.isoformat(), no_capacity_last=last.isoformat(),
                   no_capacity_attempts=11, **extra)
        return since, last

    def test_refusals_still_going_on_are_reported(self):
        since, last = self.refused()
        self.assertEqual(self.read(), {'since': since.isoformat(), 'last_attempt': last.isoformat(),
                                       'attempts': 11})

    def test_the_line_stays_up_through_the_settle_pause_and_no_longer(self):
        # A newly queued job pauses the asking for 15 minutes: the refusals
        # are still what is holding the queue.
        self.refused(minutes_ago=16)
        self.assertIsNotNone(self.read())
        self.refused(minutes_ago=30)         # FRESH itself still counts
        self.assertIsNotNone(self.read())
        # Nothing is due any more, or the orchestrator stopped: say nothing.
        self.refused(minutes_ago=31)
        self.assertIsNone(self.read())

    def test_a_droplet_on_the_books_means_capacity_was_found(self):
        self.refused(droplet_id='627240335')
        self.assertIsNone(self.read())

    def test_a_state_file_from_before_or_with_no_refusal_says_nothing(self):
        self.write()
        self.assertIsNone(self.read())
        self.write(no_capacity_since=None, no_capacity_last=None, no_capacity_attempts=0)
        self.assertIsNone(self.read())

    def test_a_missing_half_written_or_odd_file_says_nothing(self):
        self.assertIsNone(gpu_status.no_capacity(now=NOW, path=self.path + '.absent'))
        with open(self.path, 'w', encoding='utf-8') as fh:
            fh.write('{"droplet_id": null, "no_capacity_si')            # caught mid-write
        self.assertIsNone(self.read())
        with open(self.path, 'w', encoding='utf-8') as fh:
            fh.write('[1, 2, 3]')
        self.assertIsNone(self.read())
        self.write(no_capacity_since='soon', no_capacity_last='later', no_capacity_attempts='many')
        self.assertIsNone(self.read())


class GpuStatusEndpointTests(TestCase):
    def client_for(self, superuser):
        name = 'owner' if superuser else 'reader'
        user = User.objects.create_user(username=name, email=f'{name}@jmi.test', password='x' * 16,
                                        is_superuser=superuser, is_staff=superuser)
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_the_queue_tab_is_told_of_the_refusals_while_a_job_waits(self):
        said = {'since': '2026-12-07T12:51:31+00:00', 'last_attempt': '2026-12-07T13:01:50+00:00',
                'attempts': 11}
        client = self.client_for(True)
        with mock.patch('core.gpu_status.no_capacity', return_value=said):
            # Nothing pending: the refusals hold nothing up, and nothing is said.
            DocumentProcessingJob.objects.create(url='https://acme.com/done.pdf', status='completed',
                                                 document_type='ni43101')
            r = client.get('/api/document-queue/gpu-status/')
            self.assertEqual((r.status_code, r.data), (200, {'no_capacity': None}))
            DocumentProcessingJob.objects.create(url='https://acme.com/waiting.pdf', status='pending',
                                                 document_type='ni43101')
            r = client.get('/api/document-queue/gpu-status/')
        self.assertEqual((r.status_code, r.data), (200, {'no_capacity': said}))

    def test_with_no_state_file_it_answers_null(self):
        DocumentProcessingJob.objects.create(url='https://acme.com/waiting.pdf', status='pending',
                                             document_type='ni43101')
        with mock.patch('core.gpu_status.STATE_FILE', '/nonexistent/gpu_orchestrator_state.json'):
            r = self.client_for(True).get('/api/document-queue/gpu-status/')
        self.assertEqual((r.status_code, r.data), (200, {'no_capacity': None}))

    def test_only_a_superuser_reads_it(self):
        self.assertEqual(self.client_for(False).get('/api/document-queue/gpu-status/').status_code, 403)
        self.assertIn(APIClient().get('/api/document-queue/gpu-status/').status_code, (401, 403))
