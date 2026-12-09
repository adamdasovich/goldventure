"""Tests for k1: the owner's 2026-09-29 release-type rulings, the catalyst
weight of c01-classified rows, and manage.py jev_release_type_backfill.

    DB_NAME=goldventure_decide_k1 ./venv/Scripts/python.exe manage.py test core.tests_decide_k1 --noinput

core.jev.ask is always mocked: no test reaches Jev or the network. Every
command run passes --backup-dir, so nothing lands in backend/data_backups.
"""
import json
import os
import shutil
import tempfile
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from core import jev
from core.models import Company, NewsRelease, NewsReleaseFlag
from core.tests_jev_c01 import JEV_ON, FakeJev, response


# ============================================================================
# The rulings are written into the question text Jev reads
# ============================================================================

class RulingTextTests(SimpleTestCase):
    def test_a_filed_technical_report_is_a_result(self):
        from core.release_type_decisions import RELEASE_TYPES, REPORTS_RESULT_INSTRUCTIONS
        self.assertIn('a filed technical report', REPORTS_RESULT_INSTRUCTIONS)
        self.assertIn('has been filed is yes', REPORTS_RESULT_INSTRUCTIONS)
        # Filings stay with study_results alone: offering them to
        # resource_update too split "Files Technical Report" under the gate.
        self.assertIn('filing of the technical report', RELEASE_TYPES['study_results'])
        self.assertNotIn('filing', RELEASE_TYPES['resource_update'])
        # Plans are still no.
        self.assertIn('Answer no when it announces only a plan', REPORTS_RESULT_INSTRUCTIONS)

    def test_government_loans_term_sheets_and_co_investment_are_financing(self):
        from core.release_type_decisions import RELEASE_TYPES
        fin, corp = RELEASE_TYPES['financing'], RELEASE_TYPES['corporate']
        for phrase in ('government', 'export credit agency', 'term sheet', 'letter of interest',
                       "co-investment by a government or partner in the company's project"):
            self.assertIn(phrase, fin)
        self.assertIn('A government grant is corporate, not financing.', fin)
        self.assertIn('government grants and other non-repayable government funding', corp)
        # "non-dilutive" covered loans too and pulled Generation Mining's
        # Ontario term sheet into corporate at 0.87.
        self.assertNotIn('non-dilutive', corp)

    def test_director_interest_notices_are_corporate(self):
        from core.release_type_decisions import RELEASE_TYPES
        self.assertIn("Change of Director's Interest Notice) is corporate, not management",
                      RELEASE_TYPES['management'])
        self.assertIn('Appendix 3Y', RELEASE_TYPES['corporate'])

    def test_staking_is_corporate_and_buying_ground_is_acquisition(self):
        from core.release_type_decisions import RELEASE_TYPES
        self.assertIn('staking or registering new claims itself is corporate, not acquisition',
                      RELEASE_TYPES['acquisition'])
        self.assertIn('with another party', RELEASE_TYPES['acquisition'])
        self.assertIn("staking or registering the company's own new mineral claims", RELEASE_TYPES['corporate'])

    def test_a_malformed_management_answer_keeps_the_type(self):
        from types import SimpleNamespace
        from core.release_type_decisions import _parse_release_part
        r = response('corporate', 0.9, 0.2)
        r.answers['management_change'] = SimpleNamespace(choice='yes')     # no .noul
        self.assertEqual(_parse_release_part(r), ('corporate', 0.9, {'corporate': 0.9}, 0.2, None))

    def test_questions_still_build(self):
        from core.release_type_decisions import combined_questions
        self.assertEqual(sorted(combined_questions()),
                         ['financing_step', 'financing_type', 'is_financing', 'item_kind', 'listing_change',
                          'management_change', 'name_or_symbol_change', 'release_type', 'report_kind',
                          'report_status', 'reports_result', 'share_consolidation', 'stage', 'taken_over'])


# ============================================================================
# core/reports/scoring.py: a c01 row that is not material weighs as corporate
# ============================================================================

class ScoringWeightTests(SimpleTestCase):
    def test_release_weight(self):
        from core.reports.scoring import RELEASE_TYPE_WEIGHTS, release_weight
        corp = RELEASE_TYPE_WEIGHTS['corporate']
        cases = [
            # (row, weight)
            ({'release_type': 'drill_results', 'is_material': False, 'release_type_source': 'jev'}, corp),
            ({'release_type': 'drill_results', 'is_material': False, 'release_type_source': 'keywords'}, corp),
            ({'release_type': 'study_results', 'is_material': True, 'release_type_source': 'jev'}, 1.00),
            # History: '' source, or no keys at all (every snapshot today).
            ({'release_type': 'drill_results', 'is_material': False, 'release_type_source': ''}, 0.85),
            ({'release_type': 'drill_results'}, 0.85),
            ({'release_type': 'financing', 'release_type_source': 'jev'}, 0.70),
            ({'release_type': 'nonsense'}, 0.20),
        ]
        for row, weight in cases:
            with self.subTest(row=row):
                self.assertEqual(release_weight(row), weight)

    def test_a_c01_plan_no_longer_outranks_an_acquisition(self):
        from core.reports.scoring import rank_top_developments
        releases = [
            {'company_id': 1, 'title': 'X Commences 2026 Drill Program', 'release_type': 'drill_results',
             'release_date': '2026-10-01', 'is_material': False, 'release_type_source': 'jev'},
            {'company_id': 1, 'title': 'X Acquires Y Property', 'release_type': 'acquisition',
             'release_date': '2026-09-30', 'is_material': True, 'release_type_source': 'jev'},
        ]
        data = {'stock_movers': [{'company_id': 1, 'weekly_return_pct': 10}], 'material_releases': releases}
        top = rank_top_developments(data)[0]
        self.assertEqual((top['event_weight'], top['catalyst']['title']), (0.75, 'X Acquires Y Property'))
        # The same plan stored before c01 keeps its drill weight.
        for r in releases:
            r['release_type_source'] = ''
        top = rank_top_developments(data)[0]
        self.assertEqual((top['event_weight'], top['catalyst']['release_type']), (0.85, 'drill_results'))


# ============================================================================
# manage.py jev_release_type_backfill
# ============================================================================

TITLES = {
    # title: (stored type, stored is_material, days ago, Jev's answer)
    'Discovery Named 2026 TSX30 Top-Performing Company':
        ('drill_results', True, 20, response('corporate', 0.98, 0.3)),
    'Discovery Commences 2026 Drill Program at Pamour':
        ('drill_results', True, 30, response('drill_results', 0.99, 0.05)),
    'Discovery Files NI 43-101 Technical Report for the Cordero Project':
        ('other', False, 40, response('study_results', 0.97, 0.96)),
    'Discovery Announces Management Changes':
        ('drill_results', True, 50, response('management', 0.60, 0.05, mc=0.9)),
    'Discovery Announces C$15 Million Private Placement':
        ('other', False, 1, response('financing', 0.99, 0.2, p_fin=0.99, fin_type='private_placement',
                                     stage='new')),
}


@override_settings(**JEV_ON)
class BackfillTests(TestCase):
    def setUp(self):
        jev.reset_client()
        self.addCleanup(jev.reset_client)
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.today = timezone.localtime().date()
        self.company = Company.objects.create(name='Discovery Silver Corp.', is_active=True, status='public',
                                              website='https://discoverysilver.com')
        self.rows = {}
        for i, (title, (rt, mat, days, _)) in enumerate(TITLES.items()):
            self.rows[title] = NewsRelease.objects.create(
                company=self.company, title=title, release_type=rt, is_material=mat,
                release_date=self.today - timedelta(days=days), url=f'https://discoverysilver.com/n/{i}')
        # Already classified at creation, and a crawler-typed row: never
        # re-asked without --force; the crawler's type never.
        self.done = NewsRelease.objects.create(
            company=self.company, title='Discovery Reports Q2 2026 Results', release_type='corporate',
            release_type_source='jev', jev_release_type='corporate', jev_release_type_confidence=0.99,
            jev_reports_result=0.9, jev_model='m', release_date=self.today - timedelta(days=3),
            url='https://discoverysilver.com/n/done')
        self.crawler = NewsRelease.objects.create(
            company=self.company, title='Discovery Crawler Typed Release', release_type='financing',
            release_type_source='crawler', release_date=self.today - timedelta(days=4),
            url='https://discoverysilver.com/n/crawler')
        self.other_co = Company.objects.create(name='Other Gold Corp.', is_active=True, status='public',
                                               website='https://othergold.com')
        self.other = NewsRelease.objects.create(
            company=self.other_co, title='Other Gold Intersects 12 m of 5 g/t Au', release_type='other',
            release_date=self.today - timedelta(days=500), url='https://othergold.com/n/1')
        answers = {t: spec[3] for t, spec in TITLES.items()}
        answers[self.done.title] = response('corporate', 0.99, 0.9)
        answers[self.other.title] = response('drill_results', 0.99, 0.97)
        self.answers = answers

    def fake(self):
        return FakeJev(dict(self.answers))

    def run_cmd(self, *args, fake=None):
        fake = fake if fake is not None else self.fake()
        out = StringIO()
        with patch('core.jev.ask', new=fake):
            call_command('jev_release_type_backfill', *args, '--backup-dir', self.dir, stdout=out, stderr=out)
        return out.getvalue(), fake

    def snapshot(self):
        return list(NewsRelease.objects.order_by('id').values())

    def backups(self):
        return sorted(f for f in os.listdir(self.dir) if f.endswith('.json'))

    def load_backup(self):
        files = self.backups()
        self.assertEqual(len(files), 1, files)
        with open(os.path.join(self.dir, files[0]), encoding='utf-8') as fh:
            return json.load(fh)

    def row(self, title):
        return NewsRelease.objects.get(title=title)

    # ---------------------------------------------------------------- dry run

    def test_dry_run_writes_nothing_and_summarises_per_type(self):
        before = self.snapshot()
        out, fake = self.run_cmd()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.backups(), [])            # no backup without --apply
        self.assertEqual(len(fake.calls), 6)            # 5 + the other company; not done/crawler
        self.assertTrue(all(len(keys) == 14 for _, keys, _ in fake.calls))   # the c01 combined call
        self.assertIn('6 releases selected', out)
        self.assertIn('drill_results -> corporate', out)
        self.assertIn('other -> study_results', out)
        self.assertIn('other -> financing', out)
        self.assertIn('Per type, decided rows before -> after', out)
        self.assertRegex(out, r'drill_results\s+3 ->\s+2')
        self.assertIn('5 typed by Jev at or above the gate, 1 kept the keyword type', out)
        self.assertIn('Signal page, decided rows dated in the last 90d', out)
        self.assertIn('Dry run: nothing written', out)
        self.assertEqual(NewsReleaseFlag.objects.count(), 0)

    # ---------------------------------------------------------------- apply

    def test_apply_writes_what_c01_would_and_backs_up_every_row(self):
        out, fake = self.run_cmd('--apply')
        award = self.row('Discovery Named 2026 TSX30 Top-Performing Company')
        self.assertEqual((award.release_type, award.is_material, award.release_type_source,
                          award.jev_release_type, award.jev_release_type_confidence, award.jev_model),
                         ('corporate', False, 'jev', 'corporate', 0.98, 'typesafe/jev-1.13-test'))
        plan = self.row('Discovery Commences 2026 Drill Program at Pamour')
        self.assertEqual((plan.release_type, plan.is_material, plan.jev_reports_result),
                         ('drill_results', False, 0.05))
        filing = self.row('Discovery Files NI 43-101 Technical Report for the Cordero Project')
        self.assertEqual((filing.release_type, filing.is_material), ('study_results', True))
        # Under the gate: today's keyword type, Jev's answer recorded.
        low = self.row('Discovery Announces Management Changes')
        self.assertEqual((low.release_type, low.is_material, low.release_type_source,
                          low.jev_release_type, low.jev_release_type_confidence),
                         ('management', False, 'keywords', 'management', 0.6))
        # Financing answers are ignored: no flag, even for yesterday's placement at p=0.99.
        pp = self.row('Discovery Announces C$15 Million Private Placement')
        self.assertEqual((pp.release_type, pp.is_material), ('financing', True))
        self.assertEqual(NewsReleaseFlag.objects.count(), 0)
        # Untouched.
        self.done.refresh_from_db()
        self.crawler.refresh_from_db()
        self.assertEqual((self.done.jev_release_type_confidence, self.crawler.release_type,
                          self.crawler.release_type_source), (0.99, 'financing', 'crawler'))

        backup = self.load_backup()
        self.assertEqual(len(backup['rows']), 6)
        by_id = {r['id']: r for r in backup['rows']}
        b = by_id[award.id]
        self.assertEqual((b['before']['release_type'], b['before']['is_material'],
                          b['before']['release_type_source'], b['before']['jev_release_type_confidence']),
                         ('drill_results', True, '', None))
        self.assertEqual(b['after']['release_type'], 'corporate')
        self.assertEqual(backup['fields'][:3], ['release_type', 'is_material', 'release_type_source'])
        self.assertIn('Updated 6 releases', out)
        self.assertIn('Backup written', out)

    def test_a_second_run_finds_nothing_left(self):
        self.run_cmd('--apply')
        out, fake = self.run_cmd('--apply')
        self.assertEqual(fake.calls, [])
        self.assertIn('0 releases selected', out)
        self.assertIn('Nothing to do', out)

    def test_dry_run_answers_are_reused_by_apply(self):
        _, first = self.run_cmd()
        self.assertEqual(len(first.calls), 6)
        silent = FakeJev(default=response('other', 0.99, 0.0))   # would show if it were asked
        out, _ = self.run_cmd('--apply', fake=silent)
        self.assertEqual(silent.calls, [])
        self.assertIn('6 answers cached, 0 new Jev calls needed', out)
        self.assertEqual(self.row('Discovery Named 2026 TSX30 Top-Performing Company').release_type, 'corporate')
        # Every answer of the call survives the cache, the management question's too.
        self.assertEqual(self.row('Discovery Announces Management Changes').jev_management_change, 0.9)

    def test_a_changed_question_or_title_is_asked_again(self):
        self.run_cmd()
        NewsRelease.objects.filter(pk=self.other.pk).update(title='Other Gold Intersects 14 m of 5 g/t Au')
        self.answers['Other Gold Intersects 14 m of 5 g/t Au'] = response('drill_results', 0.99, 0.97)
        _, fake = self.run_cmd()
        self.assertEqual([s['headline'] for s, _, _ in fake.calls], ['Other Gold Intersects 14 m of 5 g/t Au'])
        from core import release_type_decisions as rtd
        with patch.dict(rtd.RELEASE_TYPES, {'other': rtd.RELEASE_TYPES['other'] + ' '}):
            _, fake = self.run_cmd()
        self.assertEqual(len(fake.calls), 6)

    def test_no_cache_asks_every_row(self):
        self.run_cmd()
        _, fake = self.run_cmd('--no-cache')
        self.assertEqual(len(fake.calls), 6)

    # ---------------------------------------------------------------- selection

    def test_force_re_asks_classified_rows_but_never_the_crawlers(self):
        _, fake = self.run_cmd('--force', '--apply')
        asked = {s['headline'] for s, _, _ in fake.calls}
        self.assertIn(self.done.title, asked)
        self.assertNotIn(self.crawler.title, asked)
        self.crawler.refresh_from_db()
        self.assertEqual((self.crawler.release_type, self.crawler.release_type_source), ('financing', 'crawler'))

    def test_since_company_limit_and_batch(self):
        _, fake = self.run_cmd('--company-id', str(self.other_co.id))
        self.assertEqual([s['headline'] for s, _, _ in fake.calls], [self.other.title])
        _, fake = self.run_cmd('--since', (self.today - timedelta(days=25)).isoformat(), '--no-cache')
        self.assertEqual({s['headline'] for s, _, _ in fake.calls},
                         {'Discovery Named 2026 TSX30 Top-Performing Company',
                          'Discovery Announces C$15 Million Private Placement'})
        out, fake = self.run_cmd('--limit', '3', '--batch', '2', '--apply', '--no-cache')
        self.assertEqual(len(fake.calls), 3)
        self.assertIn('batch 2/2', out)
        self.assertEqual(len(self.load_backup()['rows']), 3)
        self.assertEqual(NewsRelease.objects.exclude(release_type_source='').count(), 3 + 2)
        # --after-id resumes past a given row.
        first_left = NewsRelease.objects.filter(release_type_source='').order_by('id').first()
        _, fake = self.run_cmd('--after-id', str(first_left.id), '--no-cache')
        self.assertNotIn(first_left.title, {s['headline'] for s, _, _ in fake.calls})

    def test_max_calls_refuses_before_any_call(self):
        before = self.snapshot()
        fake = self.fake()
        with self.assertRaisesMessage(CommandError, '6 new Jev calls needed'):
            self.run_cmd('--max-calls', '5', '--apply', fake=fake)
        self.assertEqual(fake.calls, [])
        self.assertEqual(self.snapshot(), before)

    # ---------------------------------------------------------------- Jev unavailable

    @override_settings(TYPESAFE_API_KEY='')
    def test_refuses_without_jev_and_changes_nothing(self):
        before = self.snapshot()
        fake = self.fake()
        with self.assertRaisesMessage(CommandError, 'Jev is not configured'):
            self.run_cmd('--apply', fake=fake)
        self.assertEqual(fake.calls, [])
        self.assertEqual(self.snapshot(), before)

    def test_a_full_cache_needs_no_jev(self):
        self.run_cmd()
        with override_settings(TYPESAFE_API_KEY=''):
            out, fake = self.run_cmd('--apply')
        self.assertEqual(fake.calls, [])
        self.assertIn('Updated 6 releases', out)

    def test_breaker_stops_cleanly_writes_what_was_decided_and_resumes(self):
        answers = self.answers
        order = []

        def failing_after_two(state, questions, *, purpose=''):
            order.append(state['headline'])
            if len(order) <= 2:
                return answers[state['headline']]
            for _ in range(jev.BREAKER_FAILURES):   # what jev.ask records on a dead endpoint
                jev._record_failure()
            return None

        out, _ = self.run_cmd('--apply', '--batch', '4', fake=failing_after_two)
        self.assertEqual(len(order), 3)            # the breaker stops the calls
        self.assertIn('Stopped early: Jev circuit breaker opened', out)
        self.assertIn('Updated 2 releases', out)
        written = NewsRelease.objects.filter(release_type_source__in=('jev', 'keywords')).exclude(pk=self.done.pk)
        self.assertEqual(written.count(), 2)
        self.assertEqual(len(self.load_backup()['rows']), 2)
        self.assertEqual(NewsRelease.objects.filter(title=order[2], release_type_source='').count(), 1)

        jev.reset_client()
        out, fake = self.run_cmd('--apply')
        self.assertEqual(len(fake.calls), 4)       # only the rows not yet written
        self.assertEqual(NewsRelease.objects.filter(release_type_source='').count(), 0)

    def test_breaker_already_open_stops_before_calling(self):
        fake = self.fake()
        with patch('core.jev.breaker_open', return_value=True):
            out, _ = self.run_cmd('--apply', fake=fake)
        self.assertEqual(fake.calls, [])
        self.assertIn('Stopped early: Jev became unavailable', out)
        self.assertEqual(NewsRelease.objects.filter(release_type_source='').count(), 6)

    def test_one_failed_call_leaves_its_row_for_the_next_run(self):
        self.answers['Discovery Announces Management Changes'] = None
        out, _ = self.run_cmd('--apply')
        self.assertIn('1 failed', out)
        self.assertIn('Updated 5 releases', out)
        low = self.row('Discovery Announces Management Changes')
        self.assertEqual((low.release_type, low.release_type_source), ('drill_results', ''))

    def test_an_unreadable_answer_leaves_its_row_alone_and_is_not_cached(self):
        self.answers['Discovery Announces Management Changes'] = response('management', 0.9, 0.1,
                                                                          drop=('reports_result',))
        out, _ = self.run_cmd('--apply')
        self.assertIn('1 unreadable', out)
        self.assertEqual(self.row('Discovery Announces Management Changes').release_type_source, '')
        self.answers['Discovery Announces Management Changes'] = response('management', 0.9, 0.1)
        _, fake = self.run_cmd('--apply')
        self.assertEqual(len(fake.calls), 1)

    # ---------------------------------------------------------------- concurrency

    def test_a_row_changed_between_read_and_write_is_left_alone(self):
        answers = self.answers
        award = self.rows['Discovery Named 2026 TSX30 Top-Performing Company']

        def meanwhile(state, questions, *, purpose=''):
            if state['headline'] == award.title:
                NewsRelease.objects.filter(pk=award.pk).update(release_type='management')
            return answers[state['headline']]

        out, _ = self.run_cmd('--apply', fake=meanwhile)
        award.refresh_from_db()
        self.assertEqual((award.release_type, award.release_type_source), ('management', ''))
        self.assertIn('1 were changed by something else', out)
        self.assertIn('Updated 5 releases', out)
