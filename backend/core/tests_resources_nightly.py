"""The nightly resource extraction and its marker (2026-12-06)."""
import os
from unittest import mock

from django.test import TestCase

from core.management.commands.extract_resources import Command
from core.models import Company, Document, DocumentChunk
from core.tasks_resources import DEFAULT_PER_NIGHT, extract_resources_nightly_task, per_night


def _report(company, title, resource_text=True, kind='ni43101'):
    doc = Document.objects.create(company=company, title=title, document_type=kind, file_url=f'https://x.test/{title}.pdf')
    DocumentChunk.objects.create(document=doc, chunk_index=0, token_count=10,
                                 text=('Measured and Indicated Mineral Resource estimate, 1.2 Mt at 3 g/t gold. '
                                       'Cut-off grade 0.5 g/t.') if resource_text else 'Geology narrative only.')
    return doc


class NightlySelection(TestCase):
    def setUp(self):
        self.co = Company.objects.create(name='Report Test Corp', ticker_symbol='RTC', exchange='tsxv', is_active=True)
        self.old = _report(self.co, 'old')
        self.new = _report(self.co, 'new')
        self.cmd = Command()
        self.cmd.dry_run = False
        self.cmd.model = 'test'

    def _targets(self, **kw):
        return [d.id for d in self.cmd._target_documents({'redo': False, 'limit': 0, **kw})]

    def test_unmarked_newest_first_with_a_limit(self):
        self.assertEqual(self._targets(unmarked=True, newest_first=True), [self.new.id, self.old.id])
        self.assertEqual(self._targets(unmarked=True, newest_first=True, limit=1), [self.new.id])

    def test_a_report_read_is_marked_whether_or_not_it_gave_a_row(self):
        stats = {'resources': 0, 'studies': 0, 'empty': 0, 'failed': 0, 'in_tokens': 0, 'out_tokens': 0}
        with mock.patch.object(Command, '_ask_claude', return_value=({'project_name': None, 'mineral_resources': [],
                                                                       'economic_study': {}}, (10, 5))):
            self.cmd._extract_one(self.old, 'x', stats)
        self.old.refresh_from_db()
        self.assertIsNotNone(self.old.resources_extracted_at)
        self.assertEqual(stats['empty'], 1)
        self.assertEqual(self._targets(unmarked=True), [self.new.id])
        self.assertEqual(self._targets(), [self.old.id, self.new.id])          # the manual run is as before (oldest first)

    def test_a_failed_call_leaves_the_report_unmarked(self):
        stats = {'resources': 0, 'studies': 0, 'empty': 0, 'failed': 0, 'in_tokens': 0, 'out_tokens': 0}
        with mock.patch.object(Command, '_ask_claude', side_effect=ValueError('truncated')):
            with self.assertRaises(ValueError):
                self.cmd._extract_one(self.new, 'x', stats)
        self.new.refresh_from_db()
        self.assertIsNone(self.new.resources_extracted_at)

    def test_a_dry_run_marks_nothing(self):
        self.cmd.dry_run = True
        stats = {'resources': 0, 'studies': 0, 'empty': 0, 'failed': 0, 'in_tokens': 0, 'out_tokens': 0}
        with mock.patch.object(Command, '_ask_claude', return_value=({'mineral_resources': [], 'economic_study': {}}, (1, 1))):
            self.cmd._extract_one(self.new, 'x', stats)
        self.new.refresh_from_db()
        self.assertIsNone(self.new.resources_extracted_at)


class NightlyTask(TestCase):
    def test_the_rate_and_the_switch(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('RESOURCE_EXTRACT_NIGHTLY', None)
            self.assertEqual(per_night(), DEFAULT_PER_NIGHT)
        with mock.patch.dict(os.environ, {'RESOURCE_EXTRACT_NIGHTLY': '5'}):
            self.assertEqual(per_night(), 5)
        with mock.patch.dict(os.environ, {'RESOURCE_EXTRACT_NIGHTLY': 'many'}):
            self.assertEqual(per_night(), DEFAULT_PER_NIGHT)

    def test_the_task_asks_the_command_for_unmarked_newest_first(self):
        with mock.patch('core.tasks_resources.call_command') as call:
            result = extract_resources_nightly_task(limit=3)
        call.assert_called_once_with('extract_resources', unmarked=True, newest_first=True, limit=3, max_cost=6.0)
        self.assertTrue(result['ok'])

    def test_zero_switches_it_off_and_a_failure_raises_nothing(self):
        with mock.patch('core.tasks_resources.call_command') as call:
            self.assertIn('skipped', extract_resources_nightly_task(limit=0))
            call.assert_not_called()
        with mock.patch('core.tasks_resources.call_command', side_effect=RuntimeError('boom')):
            self.assertEqual(extract_resources_nightly_task(limit=2), {'ok': False})


class RunGuards(TestCase):
    def setUp(self):
        self.co = Company.objects.create(name='Guard Test Corp', ticker_symbol='GTC', exchange='tsxv', is_active=True)
        self.docs = [_report(self.co, f'r{i}') for i in range(6)]

    def _run(self, answer, **opts):
        from io import StringIO

        from django.core.management import call_command
        out, err = StringIO(), StringIO()
        with mock.patch.object(Command, '_ask_claude', side_effect=answer), \
                mock.patch('anthropic.Anthropic'):
            call_command('extract_resources', unmarked=True, stdout=out, stderr=err, **opts)
        return out.getvalue(), err.getvalue()

    def test_the_cost_cap_stops_before_the_next_report(self):
        reply = ({'mineral_resources': [], 'economic_study': {}}, (1_000_000, 0))      # US$5 each
        out, _ = self._run(lambda *a, **k: reply, max_cost=6)
        self.assertIn('Stopped at 2/6', out)
        self.assertEqual(Document.objects.filter(resources_extracted_at__isnull=False).count(), 2)

    def test_three_failures_in_a_row_stop_the_run(self):
        def boom(*a, **k):
            raise ValueError('credit balance is too low')
        _, err = self._run(boom)
        self.assertIn('three failures in a row', err)
        self.assertEqual(Document.objects.filter(resources_extracted_at__isnull=False).count(), 0)
