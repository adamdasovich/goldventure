"""Tests for roadmap c01: Jev release-type classification of every new release.

    DB_NAME=goldventure_jev_c01 ./venv/Scripts/python.exe manage.py test core.tests_jev_c01 --noinput

core.jev.ask is always mocked: no test reaches Jev or the network. Headlines
are production rows from the 2026-09-28 calibration.
"""
from datetime import timedelta
from io import StringIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone

from core import jev
from core.models import Company, NewsRelease, NewsReleaseFlag

JEV_ON = dict(TYPESAFE_API_KEY='k', JEV={
    'ENABLED': True, 'FINANCING_FLAG_THRESHOLD': 0.60, 'FINANCING_SUPPRESS_THRESHOLD': 0.20,
    'RELEASE_TYPE_MIN_CONFIDENCE': 0.75, 'REPORTS_RESULT_THRESHOLD': 0.50,
})


def response(rt='drill_results', conf=0.97, rr=0.9, p_fin=0.03, fin_type='none', stage='none',
             model='typesafe/jev-1.13-test', tokens=1700, drop=(), mc=0.1):
    answers = {
        'is_financing': SimpleNamespace(noul=p_fin),
        'financing_type': SimpleNamespace(choice=fin_type, confidence=0.9),
        'stage': SimpleNamespace(choice=stage, confidence=0.8),
        'release_type': SimpleNamespace(choice=rt, confidence=conf, probabilities={rt: conf}),
        'reports_result': SimpleNamespace(noul=rr),
        'management_change': SimpleNamespace(noul=mc),
    }
    for key in drop:
        answers.pop(key)
    return SimpleNamespace(answers=answers, model=model, usage=SimpleNamespace(input_tokens=tokens))


class FakeJev:
    """Stands in for core.jev.ask: one canned response per headline, every call recorded."""

    def __init__(self, by_headline=None, default=None):
        self.by_headline = by_headline or {}
        self.default = default
        self.calls = []

    def __call__(self, state, questions, *, purpose=''):
        self.calls.append((state, sorted(questions), purpose))
        return self.by_headline.get(state['headline'], self.default)


@override_settings(**JEV_ON)
class Base(TestCase):
    def setUp(self):
        jev.reset_client()
        self.addCleanup(jev.reset_client)
        from core import tasks_financing
        # A new flag must not queue a (billable) Claude read or send email,
        # and a created release must not queue its body fetch: with no
        # broker on the test machine one apply_async blocks ~108 s on
        # reconnects, which spent the JevBudget's 240 s clock before the
        # third release and failed the onboarding test for environmental
        # reasons (2026-10-31). Every scrape and storage path enqueues one,
        # so the guard sits here rather than in one test's run helper.
        for target in (patch.object(tasks_financing, 'auto_extraction_enabled', return_value=False),
                       patch('core.notifications.send_financing_flag_notification'),
                       patch('core.tasks_news_bodies.enqueue_body_fetch')):
            target.start()
            self.addCleanup(target.stop)
        self.company = Company.objects.create(name='Discovery Silver Corp.', is_active=True,
                                              status='public', website='https://discoverysilver.com')
        self.today = timezone.localtime().date()


# ============================================================================
# decide(): thresholds, fallback, materiality
# ============================================================================

class DecideTests(Base):
    def a(self, rt, conf, rr, **kw):
        from core.release_type_decisions import ReleaseAssessment
        return ReleaseAssessment(model='m', input_tokens=1, release_type=rt, confidence=conf,
                                 reports_result=rr, **kw)

    def test_confident_answer_is_stored_and_plans_are_not_material(self):
        from core.release_type_decisions import decide
        d = decide(self.a('drill_results', 0.99, 0.05), 'corporate')
        self.assertEqual((d.release_type, d.is_material, d.source), ('drill_results', False, 'jev'))
        d = decide(self.a('drill_results', 0.99, 0.93), 'other')
        self.assertEqual((d.release_type, d.is_material), ('drill_results', True))

    def test_below_the_gate_keeps_the_keyword_type(self):
        # Honey Badger's conference notice: study_results at 0.51 in the probe.
        from core.release_type_decisions import decide
        d = decide(self.a('study_results', 0.51, 0.06), 'corporate')
        self.assertEqual((d.release_type, d.is_material, d.source), ('corporate', False, 'keywords'))

    def test_gate_is_inclusive_and_read_from_settings(self):
        from core.release_type_decisions import decide
        self.assertEqual(decide(self.a('financing', 0.75, 0.2), 'other').source, 'jev')
        # Kuya's arguable resource_update at 0.73 falls back to the keywords.
        self.assertEqual(decide(self.a('resource_update', 0.73, 0.9), 'drill_results').release_type,
                         'drill_results')
        with override_settings(JEV={**JEV_ON['JEV'], 'RELEASE_TYPE_MIN_CONFIDENCE': 1.01}):
            self.assertEqual(decide(self.a('financing', 1.0, 0.2), 'other').release_type, 'other')

    def test_keyword_fallback_still_uses_reports_result(self):
        from core.release_type_decisions import decide
        d = decide(self.a('resource_update', 0.6, 0.1), 'drill_results')
        self.assertEqual((d.release_type, d.is_material), ('drill_results', False))

    def test_jev_unavailable_is_todays_rule(self):
        from core.news_classification import is_material_release_type
        from core.release_type_decisions import decide
        for kw in ('drill_results', 'financing', 'corporate', 'other'):
            d = decide(None, kw)
            # Blank source: no model saw the row, so the catch-up re-asks it.
            self.assertEqual((d.release_type, d.is_material, d.source),
                             (kw, is_material_release_type(kw), ''))

    def test_crawler_type_wins(self):
        from core.release_type_decisions import decide
        d = decide(self.a('financing', 0.99, 0.9), 'other', crawler_type='management')
        self.assertEqual((d.release_type, d.source, d.is_material), ('management', 'crawler', False))

    def test_financing_and_acquisition_are_material_whatever_reports_result_says(self):
        from core.release_type_decisions import derive_is_material
        self.assertTrue(derive_is_material('financing', 0.01))
        self.assertTrue(derive_is_material('acquisition', 0.01))
        self.assertFalse(derive_is_material('corporate', 0.99))
        self.assertFalse(derive_is_material('management', None))
        self.assertTrue(derive_is_material('study_results', None))
        self.assertTrue(derive_is_material('study_results', 0.50))
        self.assertFalse(derive_is_material('study_results', 0.49))


# ============================================================================
# assess(): one call, five questions, parts parsed independently
# ============================================================================

class AssessTests(Base):
    def test_one_call_with_all_six_questions(self):
        from core.release_type_decisions import assess
        fake = FakeJev(default=response('financing', 0.99, 0.2, p_fin=0.97, fin_type='private_placement',
                                        stage='new'))
        with patch('core.jev.ask', new=fake):
            a = assess('  Discovery Announces C$15 Million Private Placement ', 'Discovery Silver Corp.')
        self.assertEqual(len(fake.calls), 1)
        state, keys, purpose = fake.calls[0]
        self.assertEqual(state, {'company': 'Discovery Silver Corp.',
                                 'headline': 'Discovery Announces C$15 Million Private Placement'})
        # The further questions of core/release_signals.py ride the same call (2026-12-08).
        self.assertEqual(keys, ['financing_step', 'financing_type', 'is_financing', 'item_kind', 'listing_change',
                                'management_change', 'name_or_symbol_change', 'release_type', 'report_kind',
                                'report_status', 'reports_result', 'share_consolidation', 'stage', 'taken_over'])
        self.assertEqual(purpose, 'release_type')
        self.assertEqual((a.release_type, a.confidence, a.reports_result, a.input_tokens),
                         ('financing', 0.99, 0.2, 1700))
        self.assertEqual(a.management_change, 0.1)
        self.assertEqual((a.financing.probability, a.financing.financing_type, a.financing.stage),
                         (0.97, 'private_placement', 'new'))

    def test_question_text_carries_the_taxonomy_defaults(self):
        from core.release_type_decisions import RELEASE_TYPES, RELEASE_TYPE_INSTRUCTIONS
        from core.news_classification import VALID_RELEASE_TYPES
        self.assertEqual(set(RELEASE_TYPES), set(VALID_RELEASE_TYPES))
        self.assertIn('leads with', RELEASE_TYPE_INSTRUCTIONS)
        self.assertIn('recap of a past year or quarter is corporate', RELEASE_TYPE_INSTRUCTIONS)
        self.assertIn('government grants', RELEASE_TYPES['corporate'])
        self.assertIn('production results', RELEASE_TYPES['corporate'])
        self.assertIn('start, expansion, completion or plan', RELEASE_TYPES['drill_results'])
        self.assertIn('warrant', RELEASE_TYPES['financing'])

    @override_settings(TYPESAFE_API_KEY='')
    def test_disabled_makes_no_call(self):
        from core.release_type_decisions import assess
        with patch('core.jev.ask') as ask:
            self.assertIsNone(assess('Discovery Reports Q2 Results', 'Discovery Silver Corp.'))
        ask.assert_not_called()

    def test_breaker_open_makes_no_call(self):
        from core.release_type_decisions import assess
        with patch('core.jev.breaker_open', return_value=True), patch('core.jev.ask') as ask:
            self.assertIsNone(assess('Discovery Reports Q2 Results', 'Discovery Silver Corp.'))
        ask.assert_not_called()

    def test_failed_call_is_none(self):
        from core.release_type_decisions import assess
        with patch('core.jev.ask', return_value=None):
            self.assertIsNone(assess('Discovery Reports Q2 Results', 'X'))

    def test_unreadable_release_part_keeps_the_financing_part(self):
        from core.release_type_decisions import assess
        with patch('core.jev.ask', return_value=response(p_fin=0.95, drop=('reports_result',))):
            a = assess('Closes Placement', 'X')
        self.assertEqual(a.release_type, '')
        self.assertEqual(a.financing.probability, 0.95)
        with patch('core.jev.ask', return_value=response('bogus_type')):
            self.assertEqual(assess('Closes Placement', 'X').release_type, '')

    def test_unreadable_financing_part_keeps_the_release_part(self):
        from core.release_type_decisions import assess
        with patch('core.jev.ask', return_value=response('management', 0.99, 0.1, drop=('stage',))):
            a = assess('Discovery Announces Management Changes', 'X')
        self.assertIsNone(a.financing)
        self.assertEqual(a.release_type, 'management')

    def test_financing_assess_still_parses_its_own_call(self):
        # parse_response was lifted out of financing_decisions.assess.
        from core.financing_decisions import assess
        with patch('core.jev.ask', return_value=response(p_fin=0.88, fin_type='bought_deal', stage='update')):
            a = assess('Announces Upsized Bought Deal', company_name='X')
        self.assertEqual((a.probability, a.financing_type, a.stage), (0.88, 'bought_deal', 'update'))


# ============================================================================
# _maybe_flag_financing: the shared assessment behaves exactly like its own call
# ============================================================================

class FlagWithSharedAssessmentTests(Base):
    def release(self, title, days_ago=1, url=None):
        return NewsRelease.objects.create(
            company=self.company, title=title, release_type='other',
            release_date=self.today - timedelta(days=days_ago),
            url=url or f'https://discoverysilver.com/news/{abs(hash(title))}')

    def test_same_decisions_as_the_financing_only_call(self):
        # decide() sees the same FinancingAssessment either way, so every
        # threshold case must land the same: flag / source / no flag.
        from core.financing_decisions import FinancingAssessment
        from core.tasks import _maybe_flag_financing
        cases = [
            ('Discovery Closes Private Placement', 0.95),       # keyword + high p: both
            ('Discovery Announces Warrant Exercise Proceeds', 0.35),  # keyword + unsure: keywords
            ('Discovery Announces Warrant Expiry Extension', 0.05),   # keyword + low p: suppressed
            ('Discovery Receives C$8.0 Million', 0.91),          # no keyword + high p: jev
            ('Discovery Reports Q2 Results', 0.02),              # nothing
        ]
        for title, p in cases:
            fa = FinancingAssessment(probability=p, financing_type='none', type_confidence=0.9,
                                     model='m', input_tokens=1)
            with self.subTest(title=title):
                own = self.release(title, url=f'https://discoverysilver.com/own/{p}')
                with patch('core.financing_decisions.assess', return_value=fa):
                    flag_own = _maybe_flag_financing(own, self.company, title, own.url, own.release_date, False)
                shared = self.release(title, url=f'https://discoverysilver.com/shared/{p}', days_ago=2)
                with patch('core.financing_decisions.assess') as assess:
                    flag_shared = _maybe_flag_financing(shared, self.company, title, shared.url,
                                                        shared.release_date, False, assessment=fa)
                assess.assert_not_called()
                self.assertEqual(flag_own is None, flag_shared is None)
                if flag_own is not None:
                    self.assertEqual(flag_own.detection_source, flag_shared.detection_source)
                    self.assertEqual(flag_shared.jev_probability, p)

    def test_none_means_keywords_only(self):
        from core.tasks import _maybe_flag_financing
        rel = self.release('Discovery Closes Private Placement')
        with patch('core.financing_decisions.assess') as assess:
            flag = _maybe_flag_financing(rel, self.company, rel.title, rel.url, rel.release_date, False,
                                         assessment=None)
        assess.assert_not_called()
        self.assertEqual(flag.detection_source, 'keywords')
        self.assertIsNone(flag.jev_probability)

    def test_no_argument_still_asks(self):
        from core.tasks import _maybe_flag_financing
        rel = self.release('Discovery Closes Private Placement')
        with patch('core.jev.ask', return_value=response(p_fin=0.97)) as ask:
            flag = _maybe_flag_financing(rel, self.company, rel.title, rel.url, rel.release_date, False)
        self.assertEqual(ask.call_count, 1)
        self.assertEqual(flag.detection_source, 'both')

    def test_a_flag_found_late_sends_no_email(self):
        from core.financing_decisions import FinancingAssessment
        from core.tasks import _maybe_flag_financing
        fa = FinancingAssessment(probability=0.99, financing_type='private_placement', type_confidence=0.9,
                                 model='m', input_tokens=1)
        recent, late = self.release('Discovery Closes Bought Deal', days_ago=5), \
            self.release('Discovery Closes Private Placement', days_ago=200)
        with patch('core.notifications.send_financing_flag_notification') as mail:
            _maybe_flag_financing(recent, self.company, recent.title, recent.url, recent.release_date, False,
                                  assessment=fa)
            flag = _maybe_flag_financing(late, self.company, late.title, late.url, late.release_date, False,
                                         assessment=fa)
        self.assertTrue(flag.review_notes.startswith('Found late:'))
        self.assertEqual(mail.call_count, 1)
        self.assertEqual(mail.call_args.args[2], recent)

    def test_window_and_dismissal_gate_still_apply(self):
        from core.financing_decisions import FinancingAssessment
        from core.models import DismissedNewsURL
        from core.tasks import _maybe_flag_financing
        fa = FinancingAssessment(probability=0.99, financing_type='private_placement', type_confidence=0.9,
                                 model='m', input_tokens=1)
        # 90 days for every company since 2026-11-28 (was 7 for an existing one)
        found_late = self.release('Discovery Closes Bought Deal', days_ago=30)
        self.assertIsNotNone(_maybe_flag_financing(found_late, self.company, found_late.title, found_late.url,
                                                   found_late.release_date, False, assessment=fa))
        NewsReleaseFlag.objects.filter(news_release=found_late).delete()
        # Past 90 days (2026-11-29): an existing company's release is flagged "found late", not read
        # automatically; a company's first scrape and anything past 48 months are not flagged.
        old = self.release('Discovery Closes Private Placement', days_ago=91)
        late = _maybe_flag_financing(old, self.company, old.title, old.url, old.release_date, False, assessment=fa)
        self.assertTrue(late.review_notes.startswith('Found late: stored 91 days after its date'))
        NewsReleaseFlag.objects.filter(news_release=old).delete()
        self.assertIsNone(_maybe_flag_financing(old, self.company, old.title, old.url, old.release_date,
                                                True, assessment=fa))
        ancient = self.release('Discovery Closes Flow-Through Placement', days_ago=1500)
        self.assertIsNone(_maybe_flag_financing(ancient, self.company, ancient.title, ancient.url,
                                                ancient.release_date, False, assessment=fa))
        title = 'Discovery Announces Brokered Private Placement'
        DismissedNewsURL.objects.create(
            company=self.company, url='https://discoverysilver.com/news/dismissed', title=title,
            reason='false_positive', normalized_url=DismissedNewsURL.normalize_url('https://discoverysilver.com/news/dismissed'),
            normalized_title=DismissedNewsURL.normalize_title(title), release_date=self.today - timedelta(days=2))
        dup = self.release(title, url='https://discoverysilver.com/news/dup')
        self.assertIsNone(_maybe_flag_financing(dup, self.company, dup.title, dup.url, dup.release_date,
                                                False, assessment=fa))
        self.assertEqual(NewsReleaseFlag.objects.count(), 0)


# ============================================================================
# The scrape loops: one call per created release, none for re-seen ones
# ============================================================================

class ScrapeLoopTests(Base):
    def items(self):
        d = lambda n: (self.today - timedelta(days=n)).isoformat()  # noqa: E731
        return [
            # Recent financing: classified and flagged from the same call.
            {'title': 'Discovery Announces C$15 Million Private Placement',
             'url': 'https://discoverysilver.com/news/pp', 'date': d(1), 'document_type': 'news_release'},
            # Recent award the keyword 'discover' used to call drill_results.
            {'title': 'Discovery Named 2026 TSX30 Top-Performing Company',
             'url': 'https://discoverysilver.com/news/tsx30', 'date': d(2), 'document_type': 'news_release'},
            # Outside every flag window: still classified.
            {'title': 'Discovery Commences 2026 Drill Program at Pamour',
             'url': 'https://discoverysilver.com/news/drill-start', 'date': d(200),
             'document_type': 'news_release'},
        ]

    def fake(self):
        return FakeJev({
            'Discovery Announces C$15 Million Private Placement':
                response('financing', 0.99, 0.2, p_fin=0.97, fin_type='private_placement', stage='new'),
            'Discovery Named 2026 TSX30 Top-Performing Company': response('corporate', 0.98, 0.3),
            'Discovery Commences 2026 Drill Program at Pamour': response('drill_results', 0.99, 0.05),
        })

    def run_task(self, task, items, fake):
        # The body-fetch queue is patched out in Base.setUp.
        with patch('core.tasks.crawl_news_releases', new=AsyncMock(return_value=(items, None))), \
                patch('core.tasks._maybe_flag_report'), \
                patch('core.chromadb_isolated.process_company_news_isolated',
                      return_value={'success': True, 'result': {}}), \
                patch('core.jev.ask', new=fake), \
                patch('core.financing_decisions.assess') as own_call:
            task(self.company.id)
        own_call.assert_not_called()   # the flagger never makes a second call

    def check(self, fake):
        self.assertEqual(len(fake.calls), 3)
        self.assertTrue(all(len(keys) == 14 for _, keys, _ in fake.calls))
        pp = NewsRelease.objects.get(url__endswith='/pp')
        self.assertEqual((pp.release_type, pp.is_material, pp.release_type_source), ('financing', True, 'jev'))
        self.assertEqual((pp.jev_release_type, pp.jev_release_type_confidence, pp.jev_reports_result, pp.jev_model),
                         ('financing', 0.99, 0.2, 'typesafe/jev-1.13-test'))
        flag = NewsReleaseFlag.objects.get(news_release=pp)
        self.assertEqual((flag.jev_probability, flag.jev_financing_type, flag.jev_stage, flag.detection_source),
                         (0.97, 'private_placement', 'new', 'both'))
        award = NewsRelease.objects.get(url__endswith='/tsx30')
        self.assertEqual((award.release_type, award.is_material), ('corporate', False))
        self.assertFalse(NewsReleaseFlag.objects.filter(news_release=award).exists())
        start = NewsRelease.objects.get(url__endswith='/drill-start')
        self.assertEqual((start.release_type, start.is_material, start.jev_reports_result),
                         ('drill_results', False, 0.05))
        self.assertFalse(NewsReleaseFlag.objects.filter(news_release=start).exists())

    def test_daily_task(self):
        from core.tasks import scrape_single_company_news_task
        fake = self.fake()
        self.run_task(scrape_single_company_news_task, self.items(), fake)
        self.check(fake)
        # Re-seen next day: no call, and the stored decision is not touched.
        NewsRelease.objects.filter(url__endswith='/tsx30').update(release_type='management')
        again = FakeJev(default=response('drill_results', 0.99, 0.99))
        self.run_task(scrape_single_company_news_task, self.items(), again)
        self.assertEqual(again.calls, [])
        self.assertEqual(NewsRelease.objects.get(url__endswith='/tsx30').release_type, 'management')

    def test_onboarding_task(self):
        from core.tasks import scrape_company_news_task
        fake = self.fake()
        self.run_task(scrape_company_news_task, self.items(), fake)
        self.check(fake)

    def test_jev_down_is_todays_behaviour(self):
        from core.news_classification import classify_release_type, is_material_release_type
        from core.tasks import scrape_single_company_news_task
        fake = FakeJev(default=None)
        self.run_task(scrape_single_company_news_task, self.items(), fake)
        self.assertEqual(len(fake.calls), 3)
        for item in self.items():
            row = NewsRelease.objects.get(url=item['url'])
            kw = classify_release_type(item['title'], self.company.name)
            self.assertEqual((row.release_type, row.is_material, row.release_type_source, row.jev_release_type),
                             (kw, is_material_release_type(kw), '', ''))
        # Keyword path for the placement: flagged, no Jev fields.
        flag = NewsReleaseFlag.objects.get(news_release__url__endswith='/pp')
        self.assertEqual(flag.detection_source, 'keywords')
        self.assertIsNone(flag.jev_probability)

    def test_low_confidence_keeps_keywords_but_records_jev(self):
        from core.tasks import scrape_single_company_news_task
        items = [{'title': 'HONEY BADGER SILVER TO SHOWCASE THE PC SILVER MINE PRELIMINARY ECONOMIC '
                           'ASSESSMENT RESULTS AT LEADING U.S. INVESTOR CONFERENCES',
                  'url': 'https://discoverysilver.com/news/hb', 'date': self.today.isoformat()}]
        self.run_task(scrape_single_company_news_task, items, FakeJev(default=response('study_results', 0.51, 0.06)))
        row = NewsRelease.objects.get(url__endswith='/hb')
        self.assertEqual((row.release_type, row.release_type_source, row.jev_release_type,
                          row.jev_release_type_confidence), ('corporate', 'keywords', 'study_results', 0.51))

    def test_crawler_type_is_kept(self):
        from core.tasks import scrape_single_company_news_task
        items = [{'title': 'Discovery Reports Q2 Results', 'url': 'https://discoverysilver.com/news/q2',
                  'date': self.today.isoformat(), 'document_type': 'financing'}]
        self.run_task(scrape_single_company_news_task, items, FakeJev(default=response('corporate', 0.99, 0.9)))
        row = NewsRelease.objects.get(url__endswith='/q2')
        self.assertEqual((row.release_type, row.release_type_source, row.jev_release_type),
                         ('financing', 'crawler', 'corporate'))

    def test_classification_error_lets_the_flagger_ask_as_before(self):
        from core.tasks import _ASK_JEV, scrape_single_company_news_task
        with patch('core.tasks.crawl_news_releases', new=AsyncMock(return_value=(self.items()[:1], None))), \
                patch('core.tasks._maybe_flag_report'), \
                patch('core.release_type_decisions.classify_created_release', side_effect=RuntimeError('db')), \
                patch('core.tasks._maybe_flag_financing') as flag_fin:
            scrape_single_company_news_task(self.company.id)
        self.assertIs(flag_fin.call_args.kwargs['assessment'], _ASK_JEV)
        row = NewsRelease.objects.get(url__endswith='/pp')
        self.assertEqual(row.release_type, 'financing')   # the keyword type stored on create

    def test_soft_time_limit_is_not_swallowed(self):
        from celery.exceptions import SoftTimeLimitExceeded
        from core.tasks import scrape_company_news_task
        with patch('core.tasks.crawl_news_releases', new=AsyncMock(return_value=(self.items(), None))), \
                patch('core.tasks._maybe_flag_report'), \
                patch('core.tasks._maybe_flag_financing') as flag_fin, \
                patch('core.release_type_decisions.classify_created_release',
                      side_effect=SoftTimeLimitExceeded()), \
                patch.object(scrape_company_news_task, 'retry', side_effect=RuntimeError('retry')) as retry:
            result = scrape_company_news_task(self.company.id)
        # The limit leaves the loop at once (no later release is flagged) and,
        # since 2026-10-24, ends the task as 'timeout' rather than retrying:
        # three backoff retries of a 30-minute crawl re-ran the same site.
        self.assertEqual(result['status'], 'timeout')
        retry.assert_not_called()
        flag_fin.assert_not_called()


class ManualStorageTests(Base):
    def test_store_news_releases_uses_jev(self):
        from mcp_servers.news_release_storage import store_news_releases
        fake = FakeJev({'Discovery Named 2026 TSX30 Top-Performing Company': response('corporate', 0.98, 0.3)})
        with patch('core.jev.ask', new=fake):
            stats = store_news_releases(self.company.name, [
                {'url': 'https://discoverysilver.com/news/tsx30', 'date': self.today.isoformat(),
                 'title': 'Discovery Named 2026 TSX30 Top-Performing Company'}])
        self.assertEqual(stats['created'], 1)
        row = NewsRelease.objects.get(url__endswith='/tsx30')
        self.assertEqual((row.release_type, row.release_type_source, row.is_material), ('corporate', 'jev', False))
        self.assertEqual(len(fake.calls), 1)


# ============================================================================
# jev_release_type_replay: read-only report
# ============================================================================

class ReplayCommandTests(Base):
    def setUp(self):
        super().setUp()
        titles = [
            ('Discovery Named 2026 TSX30 Top-Performing Company', 'drill_results', True),
            ('Discovery Announces Management Changes', 'drill_results', True),
            ('Discovery Intersects 5.1 g/t Au over 12 m at Pamour', 'drill_results', True),
            ('Discovery Commences 2026 Drill Program at Pamour', 'drill_results', True),
            ('Discovery Receives C$8.0 Million from Warrant Exercises', 'other', False),
        ]
        self.rows = [NewsRelease.objects.create(
            company=self.company, title=t, release_type=rt, is_material=m,
            release_date=self.today - timedelta(days=i + 1), url=f'https://discoverysilver.com/r/{i}')
            for i, (t, rt, m) in enumerate(titles)]
        self.fake = FakeJev({
            titles[0][0]: response('corporate', 0.98, 0.3),
            titles[1][0]: response('management', 0.99, 0.05),
            titles[2][0]: response('drill_results', 0.99, 0.97),
            titles[3][0]: response('drill_results', 0.99, 0.05),
            titles[4][0]: response('financing', 0.97, 0.9, p_fin=0.96),
        })

    def run_cmd(self, *args):
        out = StringIO()
        with patch('core.jev.ask', new=self.fake):
            call_command('jev_release_type_replay', *args, stdout=out, stderr=out)
        return out.getvalue()

    def snapshot(self):
        return list(NewsRelease.objects.order_by('id').values())

    def test_reports_and_writes_nothing(self):
        before = self.snapshot()
        out = self.run_cmd('--ids', ','.join(str(r.id) for r in self.rows))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(self.fake.calls), 5)
        self.assertIn('Answered 5, failed 0', out)
        self.assertIn('would change type', out)
        self.assertIn('drill_results   -> corporate', out)
        self.assertIn('is_material would turn on for 1 and off for 3', out)
        self.assertIn('Disagreements for hand review', out)
        self.assertIn('Read-only', out)

    def test_stratified_sample_runs(self):
        before = self.snapshot()
        out = self.run_cmd('--random', '3', '--per-stratum', '2', '--seed', '1')
        self.assertEqual(self.snapshot(), before)
        self.assertIn('Sample:', out)
        self.assertIn("'random': 3", out)
        self.assertIn('name_collision', out)

    def test_dry_run_sends_nothing(self):
        out = self.run_cmd('--random', '5', '--per-stratum', '0', '--dry-run')
        self.assertEqual(self.fake.calls, [])
        self.assertIn('Dry run: nothing sent.', out)

    def test_refuses_an_oversized_sample(self):
        with self.assertRaises(CommandError):
            self.run_cmd('--random', '5', '--per-stratum', '0', '--max-calls', '2')
        self.assertEqual(self.fake.calls, [])

    @override_settings(TYPESAFE_API_KEY='')
    def test_refuses_without_jev(self):
        with self.assertRaises(CommandError):
            self.run_cmd('--random', '2', '--per-stratum', '0')


# ============================================================================
# Public signal-to-noise page: a plan Jev typed drill_results is not signal
# ============================================================================

@override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                                       'LOCATION': 'c01-signal'}})
class SignalToNoiseTests(Base):
    def test_c01_plans_are_noise_and_history_is_unchanged(self):
        from django.test import RequestFactory
        from core.views.market_quality import signal_to_noise
        rows = [
            # (release_type, is_material, release_type_source, counted as hard)
            ('drill_results', False, '', True),           # gpu_worker.py insert: is_material=false always
            ('drill_results', True, '', True),            # keyword-typed history
            ('drill_results', False, 'jev', False),       # Jev: a drill start, not a result
            ('drill_results', True, 'jev', True),         # Jev: an assay result
            ('resource_update', False, 'keywords', False),  # low-confidence type, Jev's reports_result low
            ('corporate', False, 'jev', False),
        ]
        for i, (rt, material, source, _) in enumerate(rows):
            NewsRelease.objects.create(company=self.company, title=f'Release {i}', release_type=rt,
                                       is_material=material, release_type_source=source,
                                       release_date=self.today - timedelta(days=i + 1),
                                       url=f'https://discoverysilver.com/s/{i}')
        request = RequestFactory().get('/api/tools/signal-to-noise/', {'min_releases': 1, 'months': 0})
        data = signal_to_noise(request).data
        self.assertEqual(data['summary']['total_releases'], 6)
        self.assertEqual(data['summary']['hard_releases'], sum(1 for *_, hard in rows if hard))
        row = data['results'][0]
        self.assertEqual((row['hard_releases'], row['drill_releases'], row['signal_pct']), (3, 3, 50.0))
