"""
The GPU orchestrator's batch rule reads a job's time in the queue from
queued_at, else created_at (2026-12-09). A revived job keeps its first
created_at; read by that, a job requeued months after it was made looked
overdue and started a droplet on a day with no batch.

Also the cloud-init wait's remote check (CloudInitCheckTests), run under
bash with a stand-in `cloud-init`.

gpu_orchestrator.py imports fcntl and opens /var/log/gpu_orchestrator.log at
import; both are stood in here so the rule can run on any machine.
"""

import logging
import sys
from datetime import datetime, timedelta
from types import ModuleType, SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from django.test import TestCase
from django.utils import timezone

from core.models import DocumentProcessingJob

TORONTO = ZoneInfo('America/Toronto')


def orchestrator_module():
    if 'gpu_orchestrator' in sys.modules:
        return sys.modules['gpu_orchestrator']
    fcntl = sys.modules.get('fcntl') or ModuleType('fcntl')
    # Django is set up already (a second setup would configure logging again).
    with (
        mock.patch.dict(sys.modules, {'fcntl': fcntl}),
        mock.patch('django.setup'),
        mock.patch('logging.FileHandler', lambda *a, **k: logging.NullHandler()),
    ):
        import gpu_orchestrator
    return gpu_orchestrator


def clock(day):
    """A datetime class whose now() is `day` (Toronto) for the rule's
    weekday and hour; the job ages are read from Django's own clock."""
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return day.astimezone(tz) if tz else day.replace(tzinfo=None)
    return Clock


TUESDAY = datetime(2026, 12, 8, 21, 0, tzinfo=TORONTO)
WEDNESDAY = datetime(2026, 12, 9, 10, 0, tzinfo=TORONTO)


class BatchRuleTests(TestCase):

    def setUp(self):
        self.gpu = orchestrator_module()
        cls = self.gpu.GPUOrchestrator
        self.rule = SimpleNamespace(
            HEAVY_JOB_TYPES=cls.HEAVY_JOB_TYPES, GPU_BATCH_DAYS=cls.GPU_BATCH_DAYS,
            GPU_BATCH_START_HOUR=cls.GPU_BATCH_START_HOUR,
            GPU_BATCH_SETTLE_MINUTES=cls.GPU_BATCH_SETTLE_MINUTES,
            GPU_BATCH_MIN_PENDING=cls.GPU_BATCH_MIN_PENDING,
            GPU_BATCH_MAX_WAIT_HOURS=cls.GPU_BATCH_MAX_WAIT_HOURS)

    def job(self, created_ago, queued_ago=None, retry_count=0):
        now = timezone.now()
        job = DocumentProcessingJob.objects.create(url='https://acme.com/r.pdf', document_type='ni43101',
                                                   status='pending', retry_count=retry_count)
        DocumentProcessingJob.objects.filter(pk=job.pk).update(
            created_at=now - created_ago,
            queued_at=None if queued_ago is None else now - queued_ago)
        return job

    def reason(self, day):
        pending = DocumentProcessingJob.objects.filter(status='pending').count()
        with mock.patch.object(self.gpu, 'datetime', clock(day)):
            return self.gpu.GPUOrchestrator._batch_reason(self.rule, pending)

    def test_a_new_job_has_queued_at(self):
        job = DocumentProcessingJob.objects.create(url='https://acme.com/n.pdf', document_type='ni43101')
        self.assertIsNotNone(job.queued_at)

    def test_a_revived_job_waits_from_its_revival(self):
        # Made 90 days ago, put back to pending an hour ago, never retried.
        self.job(timedelta(days=90), queued_ago=timedelta(hours=1))
        self.assertIsNone(self.reason(TUESDAY))

    def test_a_row_from_before_the_field_waits_from_its_creation(self):
        self.job(timedelta(hours=50))
        self.assertEqual(self.reason(TUESDAY), 'oldest job has waited 50h')

    def test_a_job_queued_long_ago_is_overdue(self):
        self.job(timedelta(days=90), queued_ago=timedelta(hours=49))
        self.assertEqual(self.reason(TUESDAY), 'oldest job has waited 49h')

    def test_a_retry_rides_with_the_next_batch_day(self):
        self.job(timedelta(days=90), queued_ago=timedelta(hours=60), retry_count=1)
        self.assertIsNone(self.reason(TUESDAY))

    def test_on_a_batch_day_a_revived_job_counts_as_arriving(self):
        self.job(timedelta(days=90), queued_ago=timedelta(minutes=5))
        self.assertIsNone(self.reason(WEDNESDAY))
        DocumentProcessingJob.objects.update(queued_at=timezone.now() - timedelta(minutes=20))
        self.assertEqual(self.reason(WEDNESDAY), 'batch day (Wednesday), 1 pending')


def bash():
    """A bash to run the remote check with, or None (WSL's launcher in
    System32 cannot see this machine's temporary files)."""
    import shutil
    found = shutil.which('bash')
    if not found or 'system32' in found.lower():
        return None
    return found


class CloudInitCheckTests(TestCase):
    """The cloud-init wait reads the status before it tests .ready
    (2026-12-09). The script's last line writes .ready and cloud-init reports
    done a moment later; tested the other way round, a poll that tested the
    file just before it was written and read the status just after done took
    a good boot for a failed one (2026-12-08 04:12, 'done' at 190 s, boot
    failure 1/3; the next boot completed in 206 s)."""

    def remote_command(self):
        gpu = orchestrator_module()
        orchestrator = gpu.GPUOrchestrator.__new__(gpu.GPUOrchestrator)
        orchestrator.gpu_droplet_ip = '159.203.38.52'
        sent = []

        def run(args, **kwargs):
            sent.append(args[-1])
            return SimpleNamespace(stdout='READY\n', returncode=0)

        with (
            mock.patch.object(gpu.subprocess, 'run', run),
            mock.patch.object(gpu.GPUOrchestrator, '_ssh_opts', return_value=[]),
        ):
            self.assertTrue(orchestrator._wait_for_cloud_init(timeout=5))
        return sent[0]

    def answer(self, status, writes_ready=False, ready_already=False):
        """Run the remote check under bash with a stand-in `cloud-init`
        whose status call prints `status` (writing .ready first when
        `writes_ready`: the boot finishing while the status starts)."""
        import os
        import subprocess
        import tempfile
        shell = bash()
        if shell is None:
            self.skipTest('no bash on this machine')
        with tempfile.TemporaryDirectory() as tmp:
            ready = os.path.join(tmp, 'ready').replace(os.sep, '/')
            if ready_already:
                open(ready, 'w').close()
            touch = f'touch "{ready}"; ' if writes_ready else ''
            stub = f'cloud-init() {{ {touch}echo "{status}"; }}; '
            command = self.remote_command().replace('/opt/goldventure/.ready', ready)
            return subprocess.run([shell, '-c', stub + command], capture_output=True, text=True,
                                  timeout=30).stdout.strip()

    def test_the_status_is_read_before_the_file_is_tested(self):
        command = self.remote_command()
        self.assertLess(command.index('cloud-init status'), command.index('test -f /opt/goldventure/.ready'))

    def test_a_boot_finishing_between_the_two_reads_is_ready(self):
        self.assertEqual(self.answer('status: done', writes_ready=True), 'READY')

    def test_the_other_answers(self):
        self.assertEqual(self.answer('status: done', ready_already=True), 'READY')
        self.assertEqual(self.answer('status: done'), 'FAILED status: done')
        self.assertEqual(self.answer('status: error'), 'FAILED status: error')
        self.assertEqual(self.answer('status: running'), 'WAITING')
        self.assertEqual(self.answer('status: degraded running'), 'WAITING')
