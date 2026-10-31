"""Tests for the release-type findings of the third 2026-09-30 code review:
B8 (hand edits are final), E3 (catch-up time budget), S6 (the scrape budget
counts calls made), AL2 (repair blanks stale provenance), M3 (conditional
keyword writes) and A7 (--ids).

    DB_NAME=gv_r3_release ./venv/Scripts/python.exe manage.py test core.tests_review3_release_type --noinput

Jev is always mocked (core.jev.ask, or release_type_decisions.assess) and the
resync crawl is patched: no test reaches Jev or the network. Every command
run passes --backup-dir, so nothing lands in backend/data_backups.
"""
import json
import os
import shutil
import tempfile
from datetime import date, timedelta
from io import StringIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from django.contrib import admin
from django.core.management import call_command
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from core import jev
from core import release_type_decisions as rtd
from core.models import Company, NewsRelease
from core.tests_jev_c01 import JEV_ON, FakeJev, response

JEV_BUDGET = dict(JEV_ON['JEV'], RELEASE_TYPE_MAX_CALLS_PER_TASK=2, RELEASE_TYPE_TIME_BUDGET_S=600)


def assessment(rt='drill_results', conf=0.97, rr=0.9):
    return rtd.ReleaseAssessment(release_type=rt, confidence=conf, reports_result=rr,
                                 model='typesafe/jev-1.13-test', input_tokens=100)


class _TmpDirMixin:
    def tmpdir(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        return d


def _mk(company, n, title, source='', **kw):
    return NewsRelease.objects.create(
        company=company, title=title, url=f'https://{company.id}.example.com/n/{n}',
        release_date=kw.pop('release_date', timezone.localtime().date()),
        release_type=kw.pop('release_type', 'other'), release_type_source=source, **kw)


# ============================================================================
# B8: a hand edit is 'manual' and nothing overwrites it
# ============================================================================

class B8AdminTests(TestCase):

    def setUp(self):
        self.company = Company.objects.create(name='Manual Metals Corp.', is_active=True, status='public')
        self.row = _mk(self.company, 1, 'Manual Metals Intersects 12 m of 5 g/t Au',
                       release_type='drill_results', is_material=True)
        self.admin = admin.site._registry[NewsRelease]
        self.request = RequestFactory().post('/admin/core/newsrelease/1/change/')

    def state(self):
        self.row.refresh_from_db()
        return self.row.release_type, self.row.is_material, self.row.release_type_source

    def test_B8_admin_save_model_marks_a_type_change_manual(self):
        self.row.release_type = 'financing'
        self.admin.save_model(self.request, self.row, form=None, change=True)
        self.assertEqual(self.state(), ('financing', True, 'manual'))

    def test_B8_admin_save_model_marks_a_materiality_change_manual(self):
        self.row.is_material = False
        self.admin.save_model(self.request, self.row, form=None, change=True)
        self.assertEqual(self.state(), ('drill_results', False, 'manual'))

    def test_B8_admin_save_model_leaves_the_source_when_neither_changes(self):
        NewsRelease.objects.filter(pk=self.row.pk).update(release_type_source='jev')
        self.row.refresh_from_db()
        self.row.summary = 'edited summary'
        self.admin.save_model(self.request, self.row, form=None, change=True)
        self.assertEqual(self.state(), ('drill_results', True, 'jev'))

    def test_B8_admin_save_model_stores_a_new_row_as_entered(self):
        new = NewsRelease(company=self.company, title='Manual Metals New Row', url='https://m.example.com/new',
                          release_date=date(2026, 1, 1), release_type='corporate')
        self.admin.save_model(self.request, new, form=None, change=False)
        new.refresh_from_db()
        self.assertEqual(new.release_type_source, '')


@override_settings(**JEV_ON)
class B8SkipManualTests(_TmpDirMixin, TestCase):
    """The backfill (so the catch-up), --force, --ids, reclassify, classify and resync all skip 'manual'."""

    def setUp(self):
        jev.reset_client()
        self.addCleanup(jev.reset_client)
        self.dir = self.tmpdir()
        self.company = Company.objects.create(name='Manual Metals Corp.', is_active=True, status='public',
                                              website='https://manualmetals.com/')
        # Hand-corrected drill_results -> financing; the keywords say drill_results.
        self.manual = _mk(self.company, 1, 'Manual Metals Intersects 12 m of 5 g/t Au', 'manual',
                          release_type='financing', is_material=True)
        self.blank = _mk(self.company, 2, 'Manual Metals Closes C$5M Private Placement', '')

    def selected(self, **opts):
        from core.management.commands.jev_release_type_backfill import Command
        base = {'force': False, 'since': None, 'company_id': self.company.id, 'after_id': 0,
                'created_within_days': None, 'ids': None}
        return set(Command()._queryset({**base, **opts}).values_list('id', flat=True))

    def test_B8_backfill_never_selects_a_manual_row(self):
        self.assertEqual(self.selected(), {self.blank.id})
        self.assertEqual(self.selected(created_within_days=14), {self.blank.id})     # the catch-up's window
        self.assertEqual(self.selected(force=True), {self.blank.id})
        self.assertEqual(self.selected(ids=[self.manual.id, self.blank.id]), {self.blank.id})

    def test_B8_catchup_apply_leaves_the_manual_row_alone(self):
        fake = FakeJev(default=response('drill_results', 0.99, 0.95))
        out = StringIO()
        with patch('core.jev.ask', new=fake):
            call_command('jev_release_type_backfill', '--apply', '--company-id', str(self.company.id),
                         '--created-within-days', '14', '--force', '--backup-dir', self.dir, stdout=out)
        self.assertEqual({s['headline'] for s, _, _ in fake.calls}, {self.blank.title})
        self.manual.refresh_from_db()
        self.assertEqual((self.manual.release_type, self.manual.is_material, self.manual.release_type_source),
                         ('financing', True, 'manual'))
        self.blank.refresh_from_db()
        self.assertEqual(self.blank.release_type_source, 'jev')

    def test_B8_reclassify_and_classify_skip_the_manual_row(self):
        out = StringIO()
        call_command('reclassify_release_types', '--apply', '--company-id', str(self.company.id),
                     '--backup-dir', self.dir, stdout=out)
        call_command('classify_news_releases', '--all', stdout=out)
        self.manual.refresh_from_db()
        self.assertEqual((self.manual.release_type, self.manual.is_material, self.manual.release_type_source),
                         ('financing', True, 'manual'))
        self.blank.refresh_from_db()
        self.assertEqual((self.blank.release_type, self.blank.is_material), ('financing', True))

    def test_B8_resync_keeps_a_manual_row_under_a_new_headline(self):
        from core.management.commands.resync_company_releases import resync_fields
        row = SimpleNamespace(release_type_source='manual', title='Old Headline', release_type='financing',
                              is_material=True)
        self.assertEqual(resync_fields(row, 'New Headline', date(2026, 1, 2), 'corporate'),
                         {'title': 'New Headline', 'release_date': date(2026, 1, 2)})

    def test_B8_resync_command_retitles_a_manual_row_without_retyping_it(self):
        crawled = [{'title': 'Manual Metals Grants Options', 'url': self.manual.url, 'date': '2026-05-04'}]
        out = StringIO()
        with patch('core.management.commands.resync_company_releases.crawl', return_value=crawled), \
                patch('core.release_type_decisions.assess') as assess:
            call_command('resync_company_releases', '--company-id', str(self.company.id), '--apply',
                         '--backup-dir', self.dir, stdout=out)
        assess.assert_not_called()
        self.manual.refresh_from_db()
        self.assertEqual((self.manual.title, self.manual.release_date, self.manual.release_type,
                          self.manual.is_material, self.manual.release_type_source),
                         ('Manual Metals Grants Options', date(2026, 5, 4), 'financing', True, 'manual'))
        self.assertRegex(out.getvalue(), r'-> 2026-05-04 financing\s+Manual Metals Grants Options')


# ============================================================================
# E3: the backfill's --time-budget and the catch-up's soft limit
# ============================================================================

@override_settings(**JEV_ON)
class E3TimeBudgetTests(_TmpDirMixin, TestCase):

    def setUp(self):
        jev.reset_client()
        self.addCleanup(jev.reset_client)
        self.dir = self.tmpdir()
        self.company = Company.objects.create(name='Slow Gold Corp.', is_active=True, status='public')
        self.rows = [_mk(self.company, n, f'Slow Gold Reports Drill Results From Hole {n}') for n in range(1, 7)]

    def run_cmd(self, fake, *args):
        out = StringIO()
        with patch('core.jev.ask', new=fake):
            call_command('jev_release_type_backfill', *args, '--company-id', str(self.company.id),
                         '--backup-dir', self.dir, stdout=out, stderr=out)
        return out.getvalue()

    def test_E3_time_budget_stops_between_calls_writes_the_batch_and_reports_the_rest(self):
        from core.management.commands import jev_release_type_backfill as mod
        fake = FakeJev(default=response('drill_results', 0.99, 0.95))
        # The run's clock: t0, then one reading per budget check, plus the
        # per-call timings. Advance it 100 s per call so the third check
        # finds the 250 s budget spent.
        clock = iter(float(x) for x in range(0, 100000, 50))
        with patch.object(mod.time, 'monotonic', side_effect=lambda: next(clock)):
            out = self.run_cmd(fake, '--apply', '--batch', '2', '--time-budget', '250')
        self.assertLess(len(fake.calls), 6)
        self.assertGreaterEqual(len(fake.calls), 1)
        written = NewsRelease.objects.filter(company=self.company, release_type_source='jev').count()
        self.assertEqual(written, len(fake.calls))
        self.assertIn(f'time budget (250 s) spent after {len(fake.calls)} calls', out)
        self.assertIn(f'{6 - len(fake.calls)} rows left for the next run', out)
        self.assertIn('Re-run the same command to continue', out)
        # The next run picks up exactly the rows left.
        again = FakeJev(default=response('drill_results', 0.99, 0.95))
        out = self.run_cmd(again, '--apply')
        self.assertEqual(len(again.calls), 6 - written)
        self.assertEqual(NewsRelease.objects.filter(company=self.company, release_type_source='').count(), 0)

    def test_E3_no_time_budget_by_default(self):
        fake = FakeJev(default=response('drill_results', 0.99, 0.95))
        out = self.run_cmd(fake, '--apply')
        self.assertEqual(len(fake.calls), 6)
        self.assertNotIn('time budget', out)

    def test_E3_soft_limit_writes_the_batch_in_flight_then_propagates(self):
        from celery.exceptions import SoftTimeLimitExceeded
        answers = []

        def slow(state, questions, *, purpose=''):
            answers.append(state['headline'])
            if len(answers) == 4:
                raise SoftTimeLimitExceeded()      # what core.jev.ask re-raises by name
            return response('drill_results', 0.99, 0.95)

        with self.assertRaises(SoftTimeLimitExceeded):
            self.run_cmd(slow, '--apply', '--batch', '5')
        # Batch of 5: three answered before the limit, all three written.
        self.assertEqual(NewsRelease.objects.filter(company=self.company, release_type_source='jev').count(), 3)
        backups = [f for f in os.listdir(self.dir) if f.startswith('jev_release_type_backfill-2')]
        self.assertEqual(len(backups), 1)
        with open(os.path.join(self.dir, backups[0]), encoding='utf-8') as fh:
            self.assertEqual(len(json.load(fh)['rows']), 3)

    def test_E3_catchup_passes_the_time_budget(self):
        from core.tasks import jev_release_type_catchup_task
        with patch('django.core.management.call_command') as cc:
            jev_release_type_catchup_task(days=14, max_calls=300)
        args, kwargs = cc.call_args
        self.assertEqual(args, ('jev_release_type_backfill',))
        self.assertEqual(kwargs['time_budget'], 1500)
        self.assertLess(kwargs['time_budget'], 1740)
        self.assertEqual({k: kwargs[k] for k in ('apply', 'created_within_days', 'limit', 'max_calls', 'batch')},
                         {'apply': True, 'created_within_days': 14, 'limit': 300, 'max_calls': 300, 'batch': 50})

    def test_E3_catchup_soft_limit_returns_a_summary_instead_of_failing(self):
        from celery.exceptions import SoftTimeLimitExceeded
        from core.tasks import jev_release_type_catchup_task

        def limit(*args, **kwargs):
            kwargs['stdout'].write('  batch 1/6 ids 1-50: 50 rows so far (50 asked); 50 written\n')
            raise SoftTimeLimitExceeded()

        with patch('django.core.management.call_command', side_effect=limit), \
                self.assertLogs('core.tasks', level='INFO') as logs:
            result = jev_release_type_catchup_task(days=14, max_calls=300)
        self.assertTrue(result.get('soft_time_limit'))
        self.assertEqual(result['output'], ['batch 1/6 ids 1-50: 50 rows so far (50 asked); 50 written'])
        self.assertTrue(any('[JEV-CATCHUP] soft time limit; rows decided so far were written per batch' in m
                            for m in logs.output))


# ============================================================================
# S6: the scrape budget counts only calls made
# ============================================================================

@override_settings(**JEV_ON)
class S6BudgetUnitTests(SimpleTestCase):

    def setUp(self):
        jev.reset_client()
        self.addCleanup(jev.reset_client)

    def test_S6_allow_counts_nothing_and_charge_counts_one(self):
        b = rtd.JevBudget(max_calls=2, max_seconds=600)
        self.assertEqual([b.allow(), b.allow(), b.allow()], [True, True, True])
        self.assertEqual(b.calls, 0)
        b.charge()
        b.charge()
        self.assertEqual(b.calls, 2)
        self.assertFalse(b.allow())

    def test_S6_budget_not_charged_when_jev_is_off(self):
        b = rtd.JevBudget(max_calls=2, max_seconds=600)
        with override_settings(TYPESAFE_API_KEY=''):
            with self.assertLogs('core.release_type_decisions', level='INFO') as logs:
                self.assertFalse(b.allow())
            self.assertEqual(b.calls, 0)
            self.assertTrue(any('Jev unavailable' in m for m in logs.output))
            self.assertFalse(any('budget spent' in m for m in logs.output))
        self.assertTrue(b.allow())       # enabled again: nothing was spent

    def test_S6_budget_not_charged_while_the_breaker_is_open(self):
        b = rtd.JevBudget(max_calls=2, max_seconds=600)
        for _ in range(jev.BREAKER_FAILURES):
            jev._record_failure()
        self.assertTrue(jev.breaker_open())
        self.assertFalse(b.allow())
        self.assertEqual(b.calls, 0)
        jev.reset_client()               # the breaker closes: the budget is intact
        self.assertTrue(b.allow())

    def test_S6_assess_counted_reports_whether_a_call_went_out(self):
        with patch('core.jev.ask', return_value=response('corporate', 0.99, 0.1)) as ask:
            a, called = rtd.assess_counted('Discovery Reports Q2 Results', 'X')
        self.assertTrue(called)
        self.assertEqual(a.release_type, 'corporate')
        self.assertEqual(ask.call_count, 1)
        with patch('core.jev.ask', return_value=None):
            self.assertEqual(rtd.assess_counted('Discovery Reports Q2 Results', 'X'), (None, True))
        with patch('core.jev.ask') as ask:
            self.assertEqual(rtd.assess_counted('   ', 'X'), (None, False))
            with patch('core.jev.breaker_open', return_value=True):
                self.assertEqual(rtd.assess_counted('Discovery Reports Q2 Results', 'X'), (None, False))
            with override_settings(TYPESAFE_API_KEY=''):
                self.assertEqual(rtd.assess_counted('Discovery Reports Q2 Results', 'X'), (None, False))
        ask.assert_not_called()

    def test_S6_spent_line_is_true(self):
        b = rtd.JevBudget(max_calls=1, max_seconds=600)
        with patch('core.jev.ask', return_value=None):
            release = SimpleNamespace(pk=1, title='Discovery Reports Q2 Results', release_type='other',
                                      is_material=False, release_type_source='', jev_release_type='',
                                      jev_release_type_confidence=None, jev_reports_result=None,
                                      jev_model='', save=lambda **kw: None)
            rtd.classify_created_release(release, 'X', 'corporate', ask_jev=b.allow(), budget=b)
        self.assertEqual(b.calls, 1)     # a failed call was still a call
        with self.assertLogs('core.release_type_decisions', level='INFO') as logs:
            self.assertFalse(b.allow())
        self.assertTrue(any('budget spent (1 calls' in m for m in logs.output))


@override_settings(TYPESAFE_API_KEY='k', JEV=JEV_BUDGET)
class S6ScrapeLoopTests(TestCase):

    def setUp(self):
        jev.reset_client()
        self.addCleanup(jev.reset_client)
        from core import tasks_financing
        # Never queue a (billable) Claude read, an email, or a body fetch:
        # with no broker on the test machine one apply_async blocks ~108 s.
        for target in (patch.object(tasks_financing, 'auto_extraction_enabled', return_value=False),
                       patch('core.notifications.send_financing_flag_notification'),
                       patch('core.tasks_news_bodies.enqueue_body_fetch')):
            target.start()
            self.addCleanup(target.stop)
        self.company = Company.objects.create(name='Budget Gold Corp.', is_active=True, status='public',
                                              website='https://budgetgold.com')
        today = timezone.localtime().date()
        self.items = [
            {'title': f'Budget Gold Reports Drill Results From Hole {n}',
             'url': f'https://budgetgold.com/news/{n}', 'date': (today - timedelta(days=n)).isoformat(),
             'document_type': 'news_release'}
            for n in range(1, 5)
        ]

    def run_task(self, fake):
        from core.tasks import scrape_single_company_news_task
        with patch('core.tasks.crawl_news_releases', new=AsyncMock(return_value=(self.items, None))), \
                patch('core.tasks._maybe_flag_report'), \
                patch('core.chromadb_isolated.process_company_news_isolated',
                      return_value={'success': True, 'result': {}}), \
                patch('core.jev.ask', new=fake), \
                patch('core.tasks._maybe_flag_financing') as flag_fin:
            scrape_single_company_news_task(self.company.id)
        return flag_fin

    def sources(self):
        return sorted(NewsRelease.objects.filter(company=self.company)
                      .values_list('release_type_source', flat=True))

    def test_S6_breaker_open_costs_nothing_and_the_rows_stay_blank(self):
        from core.tasks import _ASK_JEV
        fake = FakeJev(default=response('drill_results', 0.97, 0.9))
        with patch('core.jev.breaker_open', return_value=True), \
                self.assertLogs('core.release_type_decisions', level='INFO') as logs:
            flag_fin = self.run_task(fake)
        self.assertEqual(fake.calls, [])
        self.assertEqual(self.sources(), ['', '', '', ''])
        joined = '\n'.join(logs.output)
        self.assertIn('Jev unavailable', joined)
        self.assertNotIn('budget spent', joined)
        # Nothing was asked, so the flagger keeps its own (gated) call.
        self.assertTrue(all(c.kwargs['assessment'] is _ASK_JEV for c in flag_fin.call_args_list))

    def test_S6_breaker_closing_mid_loop_lets_the_budget_be_used(self):
        # Open for the first two releases, closed for the rest: with a budget
        # of 2 calls, both remaining releases are typed by Jev.
        state = iter([True, True] + [False] * 20)
        fake = FakeJev(default=response('drill_results', 0.97, 0.9))
        with patch('core.jev.breaker_open', side_effect=lambda: next(state)):
            self.run_task(fake)
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(self.sources(), ['', '', 'jev', 'jev'])

    def test_S6_budget_still_caps_calls_made(self):
        from core.tasks import _ASK_JEV
        fake = FakeJev(default=response('drill_results', 0.97, 0.9))
        with self.assertLogs('core.release_type_decisions', level='INFO') as logs:
            flag_fin = self.run_task(fake)
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(self.sources(), ['', '', 'jev', 'jev'])
        self.assertTrue(any('budget spent (2 calls' in m for m in logs.output))
        passed = [c.kwargs['assessment'] for c in flag_fin.call_args_list]
        self.assertEqual(sum(a is _ASK_JEV for a in passed), 2)


# ============================================================================
# AL2: repair blanks stale provenance; keyword commands recompute 'keywords' rows
# ============================================================================

class AL2RepairTests(_TmpDirMixin, TestCase):

    def setUp(self):
        self.dir = self.tmpdir()
        self.company = Company.objects.create(name='Golden Cariboo Resources', is_active=True, status='public')
        # The docstring example: category label and "Read More" glued on.
        self.kw = _mk(self.company, 1, 'FinancingGolden Cariboo Resources Grants OptionsRead More →', 'keywords',
                      release_type='financing', is_material=True, jev_release_type='corporate',
                      jev_release_type_confidence=0.6, jev_reports_result=0.1, jev_model='m')
        self.jev_row = _mk(self.company, 2, 'DrillingGolden Cariboo Intersects 12 m of 5 g/t AuRead More →', 'jev',
                           release_type='drill_results', is_material=True, jev_release_type='drill_results',
                           jev_release_type_confidence=0.99, jev_reports_result=0.9, jev_model='m')
        self.crawler = _mk(self.company, 3, 'FinancingGolden Cariboo Closes PlacementRead More →', 'crawler',
                           release_type='financing', is_material=True)
        self.manual = _mk(self.company, 4, 'CorporateGolden Cariboo Names CFORead More →', 'manual',
                          release_type='management', is_material=False)
        self.clean = _mk(self.company, 5, 'Golden Cariboo Announces AGM Results', 'jev',
                         release_type='corporate', jev_release_type='corporate', jev_release_type_confidence=0.9,
                         jev_model='m')

    def run_cmd(self, *args):
        out = StringIO()
        call_command('repair_release_titles_dates', *args, '--company-id', str(self.company.id),
                     '--backup-dir', self.dir, stdout=out)
        return out.getvalue()

    def prov(self, row):
        row.refresh_from_db()
        return row.release_type_source, row.jev_release_type, row.jev_model

    def test_AL2_repair_blanks_provenance_of_retitled_rows_and_prints_ids(self):
        out = self.run_cmd()
        self.assertIn('Headlines to clean: 4', out)
        self.assertNotIn('jev_release_type_backfill', out)          # dry run: nothing to re-ask yet
        self.assertEqual(self.prov(self.kw), ('keywords', 'corporate', 'm'))

        out = self.run_cmd('--apply')
        self.kw.refresh_from_db()
        self.assertEqual(self.kw.title, 'Golden Cariboo Resources Grants Options')
        self.assertEqual(self.prov(self.kw), ('', '', ''))
        self.assertEqual(self.prov(self.jev_row), ('', '', ''))
        self.assertEqual(self.prov(self.crawler), ('crawler', '', ''))
        self.assertEqual(self.prov(self.manual), ('manual', '', ''))
        self.assertEqual(self.prov(self.clean), ('jev', 'corporate', 'm'))   # headline untouched
        # A keyword-owned type is recomputed from the new headline; Jev-decided
        # rows and rows keeping their provenance keep their type.
        self.kw.refresh_from_db()
        self.assertEqual((self.kw.release_type, self.kw.is_material), ('corporate', False))
        self.jev_row.refresh_from_db()   # a Jev-decided type stays until Jev is asked again
        self.assertEqual((self.jev_row.release_type, self.jev_row.is_material), ('drill_results', True))
        self.crawler.refresh_from_db()
        self.assertEqual(self.crawler.release_type, 'financing')
        self.manual.refresh_from_db()
        self.assertEqual(self.manual.release_type, 'management')
        self.crawler.refresh_from_db()
        self.assertEqual(self.crawler.title, 'Golden Cariboo Closes Placement')
        ids = f'{self.kw.id},{self.jev_row.id}'
        self.assertIn(f'jev_release_type_backfill --apply --ids {ids} --max-calls 2', out)
        # The backup holds the provenance so the write can be undone.
        files = os.listdir(self.dir)
        with open(os.path.join(self.dir, files[0]), encoding='utf-8') as fh:
            rows = {r['id']: r for r in json.load(fh)['rows']}
        self.assertEqual(rows[self.kw.id]['release_type_source'], 'keywords')
        self.assertEqual(rows[self.kw.id]['jev_release_type'], 'corporate')

    def test_AL2_printed_backfill_command_selects_exactly_those_rows(self):
        self.run_cmd('--apply')
        from core.management.commands.jev_release_type_backfill import Command
        opts = {'force': False, 'since': None, 'company_id': None, 'after_id': 0, 'created_within_days': None,
                'ids': f'{self.kw.id},{self.jev_row.id}'}
        self.assertEqual(set(Command()._queryset(opts).values_list('id', flat=True)),
                         {self.kw.id, self.jev_row.id})


class AL2KeywordSelectionTests(_TmpDirMixin, TestCase):

    def setUp(self):
        self.dir = self.tmpdir()
        self.company = Company.objects.create(name='Golden Cariboo Resources', is_active=True, status='public')
        # A 'keywords' row whose stored type no longer matches its headline
        # (the headline was cleaned by the daily scrape after Jev answered).
        self.kw = _mk(self.company, 1, 'Golden Cariboo Resources Grants Options', 'keywords',
                      release_type='financing', is_material=True, jev_release_type='corporate',
                      jev_release_type_confidence=0.6, jev_reports_result=0.1, jev_model='m')
        # A 'keywords' row the keywords type drill_results: Jev's reports_result
        # (below the gate on type, but recorded) keeps it out of hard news,
        # as decide() did; the type-only rule would have put it back.
        self.plan = _mk(self.company, 2, 'Golden Cariboo Intersects 12 m of 5 g/t Au', 'keywords',
                        release_type='other', is_material=False, jev_release_type='resource_update',
                        jev_release_type_confidence=0.7, jev_reports_result=0.05, jev_model='m')
        self.blank = _mk(self.company, 3, 'Golden Cariboo Closes C$5M Private Placement', '',
                         release_type='other', is_material=False)
        self.jev_row = _mk(self.company, 4, 'Golden Cariboo Closes C$8M Bought Deal', 'jev',
                           release_type='corporate', jev_release_type='corporate')
        self.crawler = _mk(self.company, 5, 'Golden Cariboo Closes C$9M Offering', 'crawler',
                           release_type='corporate')
        self.manual = _mk(self.company, 6, 'Golden Cariboo Closes C$10M Offering', 'manual',
                          release_type='corporate')

    def state(self, row):
        row.refresh_from_db()
        return row.release_type, row.is_material, row.release_type_source

    def test_AL2_reclassify_recomputes_blank_and_keywords_rows_only(self):
        out = StringIO()
        call_command('reclassify_release_types', '--apply', '--company-id', str(self.company.id),
                     '--backup-dir', self.dir, stdout=out)
        self.assertEqual(self.state(self.kw), ('corporate', False, 'keywords'))
        self.assertEqual(self.state(self.plan), ('drill_results', False, 'keywords'))
        self.assertEqual(self.state(self.blank), ('financing', True, ''))
        self.assertEqual(self.state(self.jev_row), ('corporate', False, 'jev'))
        self.assertEqual(self.state(self.crawler), ('corporate', False, 'crawler'))
        self.assertEqual(self.state(self.manual), ('corporate', False, 'manual'))
        self.assertIn('Updated 3 releases', out.getvalue())

    def test_AL2_classify_all_recomputes_blank_and_keywords_rows_only(self):
        out = StringIO()
        call_command('classify_news_releases', '--all', stdout=out)
        self.assertEqual(self.state(self.kw), ('corporate', False, 'keywords'))
        self.assertEqual(self.state(self.plan), ('drill_results', False, 'keywords'))
        self.assertEqual(self.state(self.blank), ('financing', True, ''))
        self.assertEqual(self.state(self.jev_row), ('corporate', False, 'jev'))
        self.assertEqual(self.state(self.crawler), ('corporate', False, 'crawler'))
        self.assertEqual(self.state(self.manual), ('corporate', False, 'manual'))
        self.assertIn('updated 3 record(s)', out.getvalue())


# ============================================================================
# M3: keyword commands write only while the row still carries the source read
# ============================================================================

class M3ConditionalWriteTests(_TmpDirMixin, TestCase):

    def setUp(self):
        self.dir = self.tmpdir()
        self.company = Company.objects.create(name='Race Metals Corp.', is_active=True, status='public')
        self.raced = _mk(self.company, 1, 'Race Metals Closes C$5M Private Placement', '',
                         release_type='news_release', is_material=False)
        self.plain = _mk(self.company, 2, 'Race Metals Names New CFO', '',
                         release_type='news_release', is_material=True)

    def state(self, row):
        row.refresh_from_db()
        return row.release_type, row.is_material, row.release_type_source, row.jev_release_type

    def retype_meanwhile(self):
        # The nightly catch-up types the row after the scan and before the write.
        NewsRelease.objects.filter(pk=self.raced.pk).update(
            release_type='corporate', is_material=False, release_type_source='jev',
            jev_release_type='corporate', jev_release_type_confidence=0.98)

    def test_M3_classify_skips_a_row_whose_source_changed_and_counts_it(self):
        from core.management.commands import classify_news_releases as mod
        real = mod.transaction.atomic

        def meanwhile(*args, **kwargs):
            self.retype_meanwhile()
            return real(*args, **kwargs)

        out = StringIO()
        with patch.object(mod.transaction, 'atomic', side_effect=meanwhile):
            call_command('classify_news_releases', stdout=out)
        self.assertEqual(self.state(self.raced), ('corporate', False, 'jev', 'corporate'))
        self.assertEqual(self.state(self.plain), ('management', False, '', ''))
        self.assertIn('updated 1 record(s). 1 changed by something else between read and write', out.getvalue())

    def test_M3_classify_has_no_unconditional_bulk_update(self):
        import inspect
        from core.management.commands import classify_news_releases, reclassify_release_types
        for mod in (classify_news_releases, reclassify_release_types):
            self.assertNotIn('bulk_update(', inspect.getsource(mod))     # the call; comments may name it

    def test_M3_reclassify_skips_a_row_whose_source_changed(self):
        from core.management.commands import reclassify_release_types as mod
        real = mod.write_backup

        def meanwhile(*args, **kwargs):
            self.retype_meanwhile()
            return real(*args, **kwargs)

        out = StringIO()
        with patch.object(mod, 'write_backup', side_effect=meanwhile):
            call_command('reclassify_release_types', '--apply', '--company-id', str(self.company.id),
                         '--backup-dir', self.dir, stdout=out)
        self.assertEqual(self.state(self.raced), ('corporate', False, 'jev', 'corporate'))
        self.assertEqual(self.state(self.plain), ('management', False, '', ''))
        self.assertIn('Updated 1 releases; 1 were changed by something else', out.getvalue())

    def test_M3_reclassify_guards_on_the_source_it_read(self):
        # A 'keywords' row hand-edited to 'manual' between scan and write.
        kw = _mk(self.company, 3, 'Race Metals Grants Options', 'keywords', release_type='financing',
                 is_material=True, jev_release_type='corporate', jev_reports_result=0.1)
        from core.management.commands import reclassify_release_types as mod
        real = mod.write_backup

        def meanwhile(*args, **kwargs):
            NewsRelease.objects.filter(pk=kw.pk).update(release_type_source='manual')
            return real(*args, **kwargs)

        out = StringIO()
        with patch.object(mod, 'write_backup', side_effect=meanwhile):
            call_command('reclassify_release_types', '--apply', '--company-id', str(self.company.id),
                         '--backup-dir', self.dir, stdout=out)
        self.assertEqual(self.state(kw), ('financing', True, 'manual', 'corporate'))
        self.assertIn('Updated 2 releases; 1 were changed by something else', out.getvalue())


# ============================================================================
# A7: --ids on the backfill, and resync's retry hint names exactly its rows
# ============================================================================

@override_settings(**JEV_ON)
class A7IdsTests(_TmpDirMixin, TestCase):

    def setUp(self):
        jev.reset_client()
        self.addCleanup(jev.reset_client)
        self.dir = self.tmpdir()
        self.company = Company.objects.create(name='Ids Metals Corp.', is_active=True, status='public')
        self.history = [_mk(self.company, n, f'Ids Metals Reports Drill Results From Hole {n}', '')
                        for n in range(1, 4)]
        self.jev_row = _mk(self.company, 10, 'Ids Metals Closes Placement', 'jev', release_type='financing',
                           jev_release_type='financing', jev_release_type_confidence=0.99, jev_model='m')
        self.kw = _mk(self.company, 11, 'Ids Metals Grants Options', 'keywords', release_type='corporate',
                      jev_release_type='corporate', jev_release_type_confidence=0.6, jev_model='m')
        self.crawler = _mk(self.company, 12, 'Ids Metals Crawler Typed', 'crawler', release_type='financing')
        self.manual = _mk(self.company, 13, 'Ids Metals Hand Typed', 'manual', release_type='management')

    def selected(self, ids, **opts):
        from core.management.commands.jev_release_type_backfill import Command
        base = {'force': False, 'since': None, 'company_id': None, 'after_id': 0, 'created_within_days': None}
        return set(Command()._queryset({**base, 'ids': ids, **opts}).values_list('id', flat=True))

    def run_cmd(self, fake, *args):
        out = StringIO()
        with patch('core.jev.ask', new=fake):
            call_command('jev_release_type_backfill', *args, '--backup-dir', self.dir, stdout=out, stderr=out)
        return out.getvalue()

    def test_A7_ids_select_the_named_rows_whatever_their_source_except_manual(self):
        named = [self.history[0], self.jev_row, self.kw, self.crawler, self.manual]
        want = {self.history[0].id, self.jev_row.id, self.kw.id, self.crawler.id}
        self.assertEqual(self.selected(','.join(str(r.id) for r in named)), want)
        self.assertEqual(self.selected([r.id for r in named]), want)       # call_command form
        self.assertEqual(self.selected(''), {r.id for r in self.history})  # no ids: the usual selection
        self.assertEqual(self.selected(f'{self.jev_row.id}', force=True), {self.jev_row.id})

    def test_A7_ids_apply_asks_only_those_rows(self):
        fake = FakeJev(default=response('drill_results', 0.99, 0.95))
        out = self.run_cmd(fake, '--apply', '--ids', f'{self.history[1].id},{self.manual.id}', '--max-calls', '2')
        self.assertEqual([s['headline'] for s, _, _ in fake.calls], [self.history[1].title])
        self.assertIn('1 releases selected (--ids: 2 rows named, whatever their source)', out)
        self.history[1].refresh_from_db()
        self.assertEqual(self.history[1].release_type_source, 'jev')
        self.assertEqual(NewsRelease.objects.filter(pk__in=[r.pk for r in self.history],
                                                    release_type_source='').count(), 2)
        self.manual.refresh_from_db()
        self.assertEqual(self.manual.release_type_source, 'manual')

    def test_A7_bad_ids_are_refused(self):
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            self.run_cmd(FakeJev(), '--ids', '1,x')

    def test_A7_resync_retry_hint_names_exactly_the_rows_it_could_not_answer(self):
        from core.management.commands.resync_company_releases import Command
        cmd, out = Command(), StringIO()
        cmd.stdout = out
        a, b, c = self.history
        answers = [None, assessment('financing', 0.95, 0.4), rtd.ReleaseAssessment(model='m', input_tokens=1)]
        with patch('core.release_type_decisions.assess', side_effect=answers):
            cmd._reclassify(self.company, [(a.id, 'Ids Metals Closes C$5M Placement', 'financing'),
                                           (b.id, 'Ids Metals Closes C$6M Placement', 'financing'),
                                           (c.id, 'Ids Metals Closes C$7M Placement', 'financing')])
        text = out.getvalue()
        self.assertIn('1 classified, 2 left on the keyword type', text)
        self.assertIn(f'jev_release_type_backfill --apply --company-id {self.company.id} '
                      f'--ids {a.id},{c.id} --max-calls 2', text)
        # The printed command refuses nothing and re-asks exactly those two,
        # history rows of the same company included in nothing.
        fake = FakeJev(default=response('financing', 0.99, 0.4))
        self.run_cmd(fake, '--apply', '--company-id', str(self.company.id), '--ids', f'{a.id},{c.id}',
                     '--max-calls', '2')
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(NewsRelease.objects.filter(pk__in=[a.pk, c.pk], release_type_source='jev').count(), 2)
