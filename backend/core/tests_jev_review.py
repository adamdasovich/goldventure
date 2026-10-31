"""Tests for the fixes from the 2026-09-29 code review of the Jev code.

    DB_NAME=goldventure_jev_review ./venv/Scripts/python.exe manage.py test core.tests_jev_review --noinput

core.jev.ask is always mocked: no test reaches Jev or the network.
"""
from datetime import timedelta
from io import StringIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from core import jev
from core import release_type_decisions as rtd
from core.models import Company, Document, DocumentChunk, NewsRelease
from core.tests_jev_c01 import JEV_ON, FakeJev, response

JEV_BUDGET = dict(JEV_ON['JEV'], RELEASE_TYPE_MAX_CALLS_PER_TASK=2, RELEASE_TYPE_TIME_BUDGET_S=600)


def assessment(rt='drill_results', conf=0.97, rr=0.9):
    return rtd.ReleaseAssessment(release_type=rt, confidence=conf, reports_result=rr,
                                 model='typesafe/jev-1.13-test', input_tokens=100)


# ============================================================================
# Finding 3: Jev unavailable leaves the source blank, so the row is re-asked
# ============================================================================

@override_settings(**JEV_ON)
class UnavailableSourceTests(SimpleTestCase):

    def test_no_answer_stores_blank_source_and_type_only_materiality(self):
        d = rtd.decide(None, 'drill_results')
        self.assertEqual((d.release_type, d.source, d.is_material), ('drill_results', '', True))

    def test_below_the_gate_is_still_keywords(self):
        d = rtd.decide(assessment('corporate', 0.5, 0.1), 'drill_results')
        self.assertEqual(d.source, 'keywords')
        self.assertFalse(d.is_material)   # reports_result 0.1 still decides materiality

    def test_answered_row_is_jev(self):
        self.assertEqual(rtd.decide(assessment(), 'other').source, 'jev')


# ============================================================================
# Finding 6: per-task Jev budget
# ============================================================================

@override_settings(**JEV_ON)
class JevBudgetTests(SimpleTestCase):

    def setUp(self):
        jev.reset_client()
        self.addCleanup(jev.reset_client)

    def test_call_cap(self):
        # allow() checks and counts nothing; only charge() spends (review 3, S6).
        b = rtd.JevBudget(max_calls=2, max_seconds=600)
        self.assertEqual([b.allow(), b.allow(), b.allow()], [True, True, True])
        self.assertEqual(b.calls, 0)
        seen = []
        for _ in range(4):
            seen.append(b.allow())
            if seen[-1]:
                b.charge()
        self.assertEqual(seen, [True, True, False, False])
        self.assertEqual(b.calls, 2)

    @override_settings(TYPESAFE_API_KEY='')
    def test_unavailable_jev_is_not_charged(self):
        jev.reset_client()
        b = rtd.JevBudget(max_calls=2, max_seconds=600)
        self.assertFalse(b.allow())
        self.assertEqual(b.calls, 0)

    def test_time_budget(self):
        # time.monotonic is one module object, so the patch below would also
        # feed jev.breaker_open(); keep the breaker out of the sequence.
        with patch('core.release_type_decisions.jev.breaker_open', return_value=False), \
             patch('core.release_type_decisions.time.monotonic', side_effect=[0.0, 1.0, 500.0, 600.0, 600.0]):
            b = rtd.JevBudget(max_calls=100, max_seconds=240)
            self.assertTrue(b.allow())
            self.assertFalse(b.allow())

    @override_settings(JEV={'RELEASE_TYPE_MAX_CALLS_PER_TASK': 7, 'RELEASE_TYPE_TIME_BUDGET_S': 12})
    def test_defaults_come_from_settings(self):
        b = rtd.JevBudget()
        self.assertEqual((b.max_calls, b.max_seconds), (7, 12.0))


@override_settings(TYPESAFE_API_KEY='k', JEV=JEV_BUDGET)
class ScrapeBudgetTests(TestCase):
    """Past the budget: keyword type, blank source, and the flagger's own call."""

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

    def test_budget_caps_calls_and_leaves_the_rest_for_the_catchup(self):
        from core.tasks import _ASK_JEV, scrape_single_company_news_task
        fake = FakeJev(default=response('drill_results', 0.97, 0.9))
        with patch('core.tasks.crawl_news_releases', new=AsyncMock(return_value=(self.items, None))), \
                patch('core.tasks._maybe_flag_report'), \
                patch('core.chromadb_isolated.process_company_news_isolated',
                      return_value={'success': True, 'result': {}}), \
                patch('core.jev.ask', new=fake), \
                patch('core.tasks._maybe_flag_financing') as flag_fin:
            scrape_single_company_news_task(self.company.id)
        self.assertEqual(len(fake.calls), 2)
        sources = sorted(NewsRelease.objects.filter(company=self.company)
                         .values_list('release_type_source', flat=True))
        self.assertEqual(sources, ['', '', 'jev', 'jev'])
        passed = [c.kwargs['assessment'] for c in flag_fin.call_args_list]
        self.assertEqual(len(passed), 4)
        self.assertEqual(sum(a is _ASK_JEV for a in passed), 2)   # over the budget: flagger asks itself
        self.assertEqual(sum(a is not _ASK_JEV and a is not None for a in passed), 2)


# ============================================================================
# Finding 1: resync keeps a classified row's decision on a date-only fix
# ============================================================================

class ResyncFieldsTests(SimpleTestCase):

    def row(self, source, title='Old Headline', rt='drill_results', material=False):
        return SimpleNamespace(release_type_source=source, title=title, release_type=rt,
                               is_material=material)

    def test_unclassified_row_is_retyped_as_before(self):
        from core.management.commands.resync_company_releases import resync_fields
        f = resync_fields(self.row(''), 'New Headline', '2026-01-02', 'financing')
        self.assertEqual((f['release_type'], f['is_material']), ('financing', True))
        self.assertNotIn('release_type_source', f)

    def test_jev_row_date_only_keeps_type_and_materiality(self):
        from core.management.commands.resync_company_releases import resync_fields
        f = resync_fields(self.row('jev'), 'Old Headline', '2026-01-02', 'drill_results')
        self.assertEqual(f, {'title': 'Old Headline', 'release_date': '2026-01-02'})

    def test_jev_row_with_new_headline_goes_back_to_the_catchup(self):
        from core.management.commands.resync_company_releases import resync_fields
        f = resync_fields(self.row('jev'), 'New Headline', '2026-01-02', 'corporate')
        self.assertEqual((f['release_type'], f['is_material'], f['release_type_source']),
                         ('corporate', False, ''))
        self.assertIsNone(f['jev_release_type_confidence'])
        self.assertEqual(f['jev_release_type'], '')


@override_settings(**JEV_ON)
class ResyncReaskTests(TestCase):
    """A classified row whose headline resync changes is re-asked at once."""

    def setUp(self):
        self.company = Company.objects.create(name='Resync Metals Corp.', is_active=True, status='public')
        self.row = NewsRelease.objects.create(
            company=self.company, title='Resync Metals Commences Drilling', url='https://r.com/1',
            release_type='corporate', is_material=False, release_date=timezone.localtime().date(),
            release_type_source='', jev_release_type='')

    def reclassify(self, answer):
        from core.management.commands.resync_company_releases import Command
        cmd, out = Command(), StringIO()
        cmd.stdout = out
        with patch('core.release_type_decisions.assess', return_value=answer):
            cmd._reclassify(self.company, [(self.row.id, 'Resync Metals Closes C$5M Placement', 'financing')])
        self.row.refresh_from_db()
        return out.getvalue()

    def test_answered_row_gets_jev_provenance_again(self):
        out = self.reclassify(assessment('financing', 0.95, 0.4))
        self.assertEqual((self.row.release_type, self.row.release_type_source, self.row.is_material),
                         ('financing', 'jev', True))
        self.assertIn('1 classified, 0 left', out)

    def test_unanswered_row_stays_blank_and_prints_the_retry(self):
        out = self.reclassify(None)
        self.assertEqual(self.row.release_type_source, '')
        self.assertIn('jev_release_type_backfill --apply --company-id', out)


# ============================================================================
# Finding 2: bulk keyword commands leave every classified row alone
# ============================================================================

class BulkCommandTests(TestCase):

    def setUp(self):
        company = Company.objects.create(name='Bulk Metals Corp.', is_active=True, status='public')
        today = timezone.localtime().date()
        mk = lambda n, source: NewsRelease.objects.create(  # noqa: E731
            company=company, title='Bulk Metals Commences Drill Program at Hilltop', url=f'https://b.com/{n}',
            release_type='drill_results', is_material=False, release_date=today, release_type_source=source)
        self.jev_row, self.kw_row, self.blank_row = mk(1, 'jev'), mk(2, 'keywords'), mk(3, '')
        self.crawler_row, self.manual_row = mk(4, 'crawler'), mk(5, 'manual')

    # Since review 3 (AL2) a 'keywords' row is the keyword classifier's own
    # result and is recomputed with the '' rows; jev, crawler and manual rows
    # are left alone.
    def test_reclassify_release_types_touches_only_unclassified_rows(self):
        call_command('reclassify_release_types', '--apply', '--backup-dir', self._tmp(), stdout=StringIO())
        for row in (self.jev_row, self.crawler_row, self.manual_row):
            row.refresh_from_db()
            self.assertEqual((row.release_type, row.is_material), ('drill_results', False))
        for row in (self.kw_row, self.blank_row):
            row.refresh_from_db()
            self.assertNotEqual((row.release_type, row.is_material), ('drill_results', False))  # re-derived

    def test_classify_news_releases_touches_only_unclassified_rows(self):
        ids = [self.jev_row.id, self.kw_row.id, self.blank_row.id, self.crawler_row.id, self.manual_row.id]
        NewsRelease.objects.filter(id__in=ids).update(release_type='news_release')
        call_command('classify_news_releases', stdout=StringIO())
        types = dict(NewsRelease.objects.filter(id__in=ids).values_list('id', 'release_type'))
        self.assertEqual(types[self.jev_row.id], 'news_release')
        self.assertEqual(types[self.crawler_row.id], 'news_release')
        self.assertEqual(types[self.manual_row.id], 'news_release')
        self.assertNotEqual(types[self.kw_row.id], 'news_release')
        self.assertNotEqual(types[self.blank_row.id], 'news_release')

    def _tmp(self):
        import tempfile
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__('shutil').rmtree(d, ignore_errors=True))
        return d


# ============================================================================
# Nightly catch-up and the backfill's --created-within-days
# ============================================================================

@override_settings(**JEV_ON)
class CatchupTests(TestCase):

    def test_disabled_jev_skips(self):
        from core.tasks import jev_release_type_catchup_task
        with override_settings(TYPESAFE_API_KEY=''), patch('django.core.management.call_command') as cc:
            self.assertEqual(jev_release_type_catchup_task(), {'skipped': 'jev disabled'})
        cc.assert_not_called()

    def test_runs_the_backfill_over_recent_rows(self):
        from core.tasks import jev_release_type_catchup_task
        with patch('django.core.management.call_command') as cc:
            jev_release_type_catchup_task(days=14, max_calls=300)
        args, kwargs = cc.call_args
        self.assertEqual(args, ('jev_release_type_backfill',))
        self.assertEqual({k: kwargs[k] for k in ('apply', 'created_within_days', 'limit', 'max_calls')},
                         {'apply': True, 'created_within_days': 14, 'limit': 300, 'max_calls': 300})

    def test_created_within_days_filters_on_storage_time(self):
        from core.management.commands.jev_release_type_backfill import Command
        company = Company.objects.create(name='Old Rows Ltd.', is_active=True, status='public')
        today = timezone.localtime().date()
        new = NewsRelease.objects.create(company=company, title='New Row', url='https://o.com/1',
                                         release_type='other', release_date=today)
        old = NewsRelease.objects.create(company=company, title='Old Row', url='https://o.com/2',
                                         release_type='other', release_date=today)
        NewsRelease.objects.filter(id=old.id).update(created_at=timezone.now() - timedelta(days=30))
        opts = {'force': False, 'since': None, 'company_id': company.id, 'after_id': 0,
                'created_within_days': 14}
        self.assertEqual(list(Command()._queryset(opts).values_list('id', flat=True)), [new.id])


# ============================================================================
# Finding 5: the morning audit's Jev time budget
# ============================================================================

class AuditTimeBudgetTests(TestCase):

    def setUp(self):
        jev.reset_client()
        company = Company.objects.create(name='Audit Gold Corp', status='public', is_active=True,
                                         website='https://auditgold.com')
        self.docs = []
        for i in range(3):
            doc = Document.objects.create(company=company, title=f'Report {i}', document_type='ni43101',
                                          file_url=f'https://auditgold.com/reports/r{i}.pdf')
            DocumentChunk.objects.bulk_create([
                DocumentChunk(document=doc, chunk_index=k, text='Technical report text. ' * 20, token_count=100)
                for k in range(5)])
            self.docs.append(doc)

    @override_settings(TYPESAFE_API_KEY='k', JEV={'ENABLED': True, 'TECH_DOC_TIME_BUDGET_S': 0})
    def test_spent_budget_skips_jev_but_every_document_is_checked(self):
        from core.tasks import verify_overnight_technical_ingestions_task
        with patch('core.tasks._jev_document_kind') as jdk:
            result = verify_overnight_technical_ingestions_task(hours=26)
        jdk.assert_not_called()
        self.assertEqual(result['checked'], 3)
        self.assertEqual({v['action'] for v in result['jev']}, {'none'})

    @override_settings(TYPESAFE_API_KEY='k', JEV={'ENABLED': True, 'TECH_DOC_TIME_BUDGET_S': 150})
    def test_within_budget_jev_is_asked_for_each_document(self):
        from core.tasks import verify_overnight_technical_ingestions_task
        from core.tech_doc_decisions import TechDocVerdict
        with patch('core.tasks._jev_document_kind', return_value=(None, TechDocVerdict('none', 'x'))) as jdk:
            verify_overnight_technical_ingestions_task(hours=26)
        self.assertEqual(jdk.call_count, 3)
