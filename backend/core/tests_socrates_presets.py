"""The preset check (core/socrates_presets.py, manage.py
check_socrates_presets): the list, the wordings with blanks, what is asked
once, the pass rule, when a run stops, and that its answers stay out of the
readers' web budget. No test here calls the model."""

import io
import json
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase

from core import socrates_presets as sp


def preset(pid, question, kind='fixed', surface='guide', scope=None, company_id=None):
    return sp.Preset(id=pid, surface=surface, place='somewhere', kind=kind, question=question,
                     scope=scope, company_id=company_id)


def record(key='k1', **kw):
    """A passing answer's record, with whatever a test changes; its verdict
    is the rule's."""
    base = {'key': key, 'question': 'Q?', 'presets': ['guide.x.1'], 'surfaces': ['guide'], 'seconds': 9.0,
            'words': 120, 'sources': 3, 'negative': False, 'partial': False, 'web_searches': 0,
            'web_fetches': 0, 'cost_usd': 0.07, 'tools': ['company_dossier']}
    base.update(kw)
    base['verdict'], base['reasons'] = sp.verdict(base)
    return base


class ManifestTests(SimpleTestCase):
    def test_the_list_on_file_loads_and_covers_every_surface(self):
        presets = sp.load_presets()
        surfaces = {p.surface for p in presets}
        for s in ('full page', 'home', 'companies', 'platform', 'guide', 'tool page', 'analyzer',
                  'company panel', 'first question', 'row chip', 'email'):
            self.assertIn(s, surfaces)
        self.assertGreater(len(presets), 100)
        self.assertEqual(len({p.id for p in presets}), len(presets))
        for p in presets:
            self.assertIn(p.kind, ('fixed', 'company', 'row'))
            self.assertTrue(p.question.strip(), p.id)

    def test_the_emails_questions_are_on_it_and_the_dossier_is_asked_under_its_company(self):
        from core.socrates_emails import FIRST_QUESTION, WELCOME_QUESTIONS
        emails = {p.id: p for p in sp.email_presets()}
        self.assertEqual(len(emails), len(WELCOME_QUESTIONS) + 1)
        self.assertEqual(emails['email.note'].question, FIRST_QUESTION)
        scoped = [p for p in emails.values() if p.company_id]
        self.assertEqual(len(scoped), 1)
        self.assertEqual(scoped[0].scope, 'company')
        self.assertIn('dossier', scoped[0].question)


class WordingTests(SimpleTestCase):
    def test_a_fixed_question_is_asked_as_written(self):
        p = preset('a', 'Which gold juniors report the highest grades?')
        self.assertEqual(sp.resolve(p, {}), (p.question, None))

    def test_blanks_are_filled_from_the_sample(self):
        p = preset('row.news', 'What does "{title}" add to what {company} said before? ({date})', kind='row')
        q, missing = sp.resolve(p, {'title': 'Drilling Hits', 'company': 'Acme Gold', 'date': 'Nov 3, 2026'})
        self.assertIsNone(missing)
        self.assertEqual(q, 'What does "Drilling Hits" add to what Acme Gold said before? (Nov 3, 2026)')

    def test_a_blank_with_nothing_behind_it_is_named_and_the_question_is_not_asked(self):
        p = preset('row.report', 'What does {report} assume?', kind='row')
        self.assertEqual(sp.resolve(p, {'company': 'Acme'}), (None, 'report'))

    def test_a_value_that_contains_a_blank_is_not_filled_again(self):
        p = preset('row.news', 'About "{title}" by {company}', kind='row')
        q, _ = sp.resolve(p, {'title': 'The {company} Story', 'company': 'Acme'})
        self.assertEqual(q, 'About "The {company} Story" by Acme')

    def test_sample_values_come_from_the_rows_given(self):
        release = SimpleNamespace(title=' Acme Drills 10 m of 5 g/t ', release_date=date(2026, 11, 3))
        financing = SimpleNamespace(
            get_financing_type_display=lambda: 'Private Placement', amount_raised_usd=Decimal('5000000'),
            price_per_share=Decimal('0.25'), has_warrants=True, announced_date=date(2026, 10, 1))
        v = sp.values_from('Acme Gold', release=release, financing=financing, insider_name='McLeod, Robert John',
                           index_name='JMI Gold', report_title='Acme PEA 2026')
        self.assertEqual(v['title'], 'Acme Drills 10 m of 5 g/t')
        self.assertEqual(v['date'], 'Nov 3, 2026')
        self.assertEqual(v['type'], 'private placement')
        self.assertEqual(v['announced'], '2026-10-01')
        self.assertEqual(v['terms'],
                         'Private Placement, $5,000,000, at $0.250 a share, with warrants, announced 2026-10-01')
        self.assertEqual(v['person'], 'Robert John McLeod')
        self.assertEqual((v['index'], v['report'], v['days']), ('JMI Gold', 'Acme PEA 2026', '7'))

    def test_a_company_with_no_rows_leaves_those_blanks_out(self):
        v = sp.values_from('Acme Gold')
        self.assertEqual(set(v), {'company', 'days', 'section'})

    def test_a_filer_that_is_not_a_person_keeps_its_name(self):
        self.assertEqual(sp.display_insider_name('2176423 Ontario Ltd., Sprott'), '2176423 Ontario Ltd., Sprott')
        self.assertEqual(sp.display_insider_name('Smith, Jane'), 'Jane Smith')
        self.assertEqual(sp.display_insider_name('Jane Smith'), 'Jane Smith')


class PlanTests(SimpleTestCase):
    def test_the_same_words_in_two_places_are_asked_once(self):
        q = 'Which companies had the most net insider buying in the last 90 days?'
        asks, skipped = sp.plan([preset('page.example.3', q, surface='full page'),
                                 preset('home.hero.1', q, surface='home'),
                                 preset('guide.x.1', 'Another question entirely?')], {}, None)
        self.assertEqual(skipped, [])
        self.assertEqual([a.presets for a in asks], [['page.example.3', 'home.hero.1'], ['guide.x.1']])
        self.assertEqual(asks[0].surfaces, ['full page', 'home'])

    def test_the_same_words_under_a_company_and_not_are_two_questions(self):
        q = 'Give me the dossier on Acme: projects and cash.'
        asks, _ = sp.plan([preset('a', q), preset('b', q, scope='company', company_id=38)], {}, None)
        self.assertEqual(len(asks), 2)
        self.assertEqual([a.company_id for a in asks], [None, 38])
        self.assertNotEqual(asks[0].key, asks[1].key)

    def test_a_company_wording_is_asked_under_the_sample_company(self):
        asks, _ = sp.plan([preset('panel.1', 'Dossier on {company}?', kind='company', scope='company')],
                          {'company': 'Acme'}, 38)
        self.assertEqual((asks[0].question, asks[0].company_id), ('Dossier on Acme?', 38))

    def test_a_chip_with_its_own_sample_is_asked_about_that_company(self):
        # The MD&A chip was asked about New Found Gold, which has no MD&A.
        presets = [preset('panel.1', 'Dossier on {company}?', kind='company', scope='company'),
                   preset('row.mda', "What does {company}'s latest MD&A say?", kind='row', scope='company')]
        asks, _ = sp.plan(presets, {'company': 'New Found Gold'}, 38,
                          {'row.mda': (2, {'company': '1911 Gold'})})
        self.assertEqual([(a.question, a.company_id) for a in asks],
                         [('Dossier on New Found Gold?', 38), ("What does 1911 Gold's latest MD&A say?", 2)])
        self.assertEqual(set(sp.SAMPLE_COMPANY_FOR), {'panel.7', 'row.mda'})

    def test_what_cannot_be_worded_is_reported_not_asked(self):
        asks, skipped = sp.plan(
            [preset('row.report', 'What does {report} assume?', kind='row', scope='company'),
             preset('panel.1', 'Dossier on {company}?', kind='company', scope='company')],
            {}, None)
        self.assertEqual(asks, [])
        self.assertEqual([(p.id, why) for p, why in skipped], [('row.report', 'report'), ('panel.1', 'company')])

    def test_a_scoped_wording_with_no_sample_company_is_not_asked_unscoped(self):
        asks, skipped = sp.plan([preset('row.x', 'Fixed words, company scope', kind='row', scope='company')],
                                {}, None)
        self.assertEqual(asks, [])
        self.assertEqual(skipped[0][1], 'company')

    def test_the_filters(self):
        asks, _ = sp.plan([preset('guide.a.1', 'Q one?', surface='guide'),
                           preset('tool.b.sector', 'Q two?', surface='tool page'),
                           preset('home.hero.1', 'Q three?', surface='home')], {}, None)
        previous = {asks[0].key: {'verdict': 'pass'}, asks[1].key: {'verdict': 'fail'}}
        ids = lambda xs: [a.presets[0] for a in xs]  # noqa: E731
        self.assertEqual(ids(sp.select(asks, surfaces=['tool page', 'home'])), ['tool.b.sector', 'home.hero.1'])
        self.assertEqual(ids(sp.select(asks, ids=['guide.a.1'])), ['guide.a.1'])
        self.assertEqual(ids(sp.select(asks, previous=previous, only_new=True)), ['home.hero.1'])
        self.assertEqual(ids(sp.select(asks, previous=previous, only_failed=True)), ['tool.b.sector'])
        self.assertEqual(ids(sp.select(asks, limit=2)), ['guide.a.1', 'tool.b.sector'])


class VerdictTests(SimpleTestCase):
    def test_from_the_library_with_a_source_in_time_passes(self):
        self.assertEqual(sp.verdict(record()), ('pass', []))
        self.assertEqual(sp.verdict(record(seconds=30.0))[0], 'pass')

    def test_each_reason(self):
        self.assertEqual(sp.verdict(record(seconds=30.1)), ('fail', ['slow']))
        self.assertEqual(sp.verdict(record(web_searches=1)), ('fail', ['web']))
        self.assertEqual(sp.verdict(record(web_fetches=2)), ('fail', ['web']))
        self.assertEqual(sp.verdict(record(negative=True)), ('fail', ['nothing_found']))
        self.assertEqual(sp.verdict(record(sources=0)), ('fail', ['no_sources']))
        self.assertEqual(sp.verdict(record(partial=True)), ('fail', ['cut_off']))
        self.assertEqual(sp.verdict(record(words=0, partial=True, sources=0)), ('fail', ['empty', 'no_sources']))

    def test_several_reasons_are_all_given(self):
        self.assertEqual(sp.verdict(record(seconds=90, web_searches=2, negative=True)),
                         ('fail', ['nothing_found', 'web', 'slow']))

    def test_an_answer_that_never_came_is_an_error_not_a_fail(self):
        self.assertEqual(sp.verdict({'error': 'APITimeoutError: timed out', 'seconds': 600}), ('error', ['error']))


class ResultsTests(SimpleTestCase):
    def test_the_newest_record_per_question_wins_and_a_broken_file_is_passed_over(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            sp.write_run(d / 'presets-20261101-010000.json',
                         {'records': [{'key': 'a', 'verdict': 'fail'}, {'key': 'b', 'verdict': 'pass'}]})
            sp.write_run(d / 'presets-20261201-010000.json', {'records': [{'key': 'a', 'verdict': 'pass'}]})
            (d / 'presets-20261215-010000.json').write_text('{not json', encoding='utf-8')
            (d / 'notes.json').write_text('{"records": [{"key": "b", "verdict": "fail"}]}', encoding='utf-8')
            last = sp.last_results(d)
        self.assertEqual({k: v['verdict'] for k, v in last.items()}, {'a': 'pass', 'b': 'pass'})

    def test_no_directory_is_no_results(self):
        self.assertEqual(sp.last_results(Path(tempfile.gettempdir()) / 'no-such-preset-dir'), {})


class RunTests(SimpleTestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / 'presets-test.json'
        self.asks = [sp.Ask(key=f'k{i}', question=f'Question {i}?', company_id=None,
                            presets=[f'guide.x.{i}'], surfaces=['guide']) for i in range(1, 7)]

    def go(self, ask_fn, **kw):
        lines = []
        out = sp.run(self.asks, user=None, path=self.path, report=lines.append, ask_fn=ask_fn, pause_s=0, **kw)
        return out, lines

    def test_every_question_is_asked_and_the_file_holds_them(self):
        out, lines = self.go(lambda u, a: record(key=a.key, presets=a.presets, cost_usd=0.10))
        self.assertEqual(len(out['records']), 6)
        self.assertIsNone(out['stopped'])
        self.assertAlmostEqual(out['spent_usd'], 0.60)
        self.assertEqual(len(lines), 6)
        on_file = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual([r['key'] for r in on_file['records']], [a.key for a in self.asks])
        self.assertIsNotNone(on_file['finished_at'])

    def test_the_cap_stops_it_before_the_next_question(self):
        out, _ = self.go(lambda u, a: record(key=a.key, cost_usd=0.40), max_cost=Decimal('1.00'))
        # 0.40, 0.80, 1.20: the third takes it past the cap, the fourth is not asked.
        self.assertEqual(len(out['records']), 3)
        self.assertIn('cap of US$1.00', out['stopped'])

    def test_out_of_credit_stops_it_at_once_and_keeps_the_record(self):
        def ask_fn(user, ask):
            if ask.key == 'k3':
                raise sp.StopRun('the Anthropic account is out of credit',
                                 {'key': ask.key, 'error': 'BadRequestError', 'verdict': 'error',
                                  'reasons': ['error'], 'presets': ask.presets})
            return record(key=ask.key)
        out, _ = self.go(ask_fn)
        self.assertEqual([r['key'] for r in out['records']], ['k1', 'k2', 'k3'])
        self.assertIn('out of credit', out['stopped'])
        self.assertEqual(len(json.loads(self.path.read_text(encoding='utf-8'))['records']), 3)

    def test_three_failures_in_a_row_stop_it_but_two_do_not(self):
        calls = []

        def ask_fn(user, ask):
            calls.append(ask.key)
            bad = ask.key in ('k1', 'k2', 'k4', 'k5', 'k6')
            return ({'key': ask.key, 'error': 'APIConnectionError', 'verdict': 'error', 'reasons': ['error'],
                     'presets': ask.presets, 'seconds': 1} if bad else record(key=ask.key))
        out, _ = self.go(ask_fn)
        self.assertEqual(calls, ['k1', 'k2', 'k3', 'k4', 'k5', 'k6'])
        self.assertIn('failed in a row', out['stopped'])

    def test_the_file_is_written_after_each_answer(self):
        seen = []

        def ask_fn(user, ask):
            if self.path.exists():
                seen.append(len(json.loads(self.path.read_text(encoding='utf-8'))['records']))
            return record(key=ask.key)
        self.go(ask_fn)
        self.assertEqual(seen, [1, 2, 3, 4, 5])


class RenderTests(SimpleTestCase):
    def test_the_report_counts_and_lists_what_did_not_pass(self):
        run = {'started_at': '2026-11-27T02:00:00', 'planned': 4, 'spent_usd': 0.61, 'max_cost': 25.0,
               'stopped': None, 'records': [
                   record(key='a'),
                   record(key='b', seconds=91.0, web_searches=2, presets=['guide.ni.1'],
                          question='What did Discovery Silver report at Cordero?'),
                   record(key='c', negative=True, presets=['tool.x.sector', 'home.hero.2'],
                          surfaces=['tool page', 'home']),
                   {'key': 'd', 'error': 'APITimeoutError: timed out', 'verdict': 'error', 'reasons': ['error'],
                    'presets': ['analyzer.example.2'], 'surfaces': ['analyzer'], 'seconds': 600,
                    'question': 'What are the resource estimates in the latest technical report?'},
               ]}
        text = '\n'.join(sp.render(run))
        self.assertIn('4 of 4 questions asked; 1 passed, 2 did not, 1 failed to run', text)
        self.assertIn('US$0.61', text)
        self.assertIn('guide.ni.1', text)
        self.assertIn('needed the web, took over 30 seconds', text)
        self.assertIn('tool.x.sector, home.hero.2', text)
        self.assertIn('APITimeoutError', text)
        self.assertIn('guide 1/1', text)
        # The slowest first.
        self.assertLess(text.index('analyzer.example.2'), text.index('guide.ni.1'))

    def test_a_stopped_run_says_so(self):
        text = '\n'.join(sp.render({'records': [record()], 'planned': 9, 'spent_usd': 25.1, 'max_cost': 25.0,
                                    'stopped': 'the cap of US$25 was reached after 1 questions'}))
        self.assertIn('1 of 9 questions asked', text)
        self.assertIn('STOPPED: the cap of US$25', text)


class LedgerTests(TestCase):
    def spend(self, cost, source, web=True):
        from core.models import SocratesSpend
        return SocratesSpend.objects.create(cost_usd=Decimal(str(cost)), web_used=web, model='claude-sonnet-5',
                                            source=source, web_searches=2 if web else 0)

    def test_a_preset_checks_web_answers_are_not_in_the_readers_web_budget(self):
        from core.socrates_costs import PRESET_SOURCE, web_spend
        self.spend('0.40', 'chat')
        self.spend('0.10', 'recurring')
        self.spend('2.90', PRESET_SOURCE)
        self.assertEqual(web_spend(), {'day': Decimal('0.50'), 'month': Decimal('0.50')})

    def test_the_governor_stays_at_full_through_a_run_that_would_have_crossed_the_budget(self):
        from core.models import SocratesCostSettings
        from core.socrates_costs import PRESET_SOURCE, budget_state, web_spend
        cfg = SocratesCostSettings.load()
        for _ in range(20):
            self.spend('0.20', PRESET_SOURCE)
        self.assertGreater(Decimal('4.00'), cfg.daily_budget_usd)
        self.assertEqual(budget_state(cfg, web_spend())['level'], 'full')

    def test_the_summary_keeps_them_in_the_totals_and_out_of_the_averages(self):
        from core.socrates_costs import PRESET_SOURCE, cost_summary, render_cost_lines
        self.spend('0.10', 'chat', web=False)
        self.spend('0.30', 'chat', web=True)
        for _ in range(4):
            self.spend('0.50', PRESET_SOURCE, web=True)
        s = cost_summary()
        self.assertEqual(s['month_to_date']['answers'], 6)
        self.assertAlmostEqual(s['month_to_date']['cost'], 2.40)
        self.assertEqual(s['preset_checks']['month_to_date']['answers'], 4)
        self.assertAlmostEqual(s['preset_checks']['month_to_date']['cost'], 2.00)
        self.assertEqual(s['with_web']['answers'], 1)
        self.assertAlmostEqual(s['with_web']['avg_cost'], 0.30)
        self.assertAlmostEqual(s['governor']['day_spent'], 0.30)
        self.assertIn('Preset checks this month: $2.00 over 4 answers', '\n'.join(render_cost_lines(s)))

    def test_no_preset_check_no_line_in_the_mail(self):
        from core.socrates_costs import cost_summary, render_cost_lines
        self.spend('0.10', 'chat', web=False)
        self.assertNotIn('Preset checks', '\n'.join(render_cost_lines(cost_summary())))


class AskOneTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username='owner', email='owner@example.com', password='a-long-password-1')
        self.ask = sp.Ask(key='k1', question='Which gold juniors report the highest grades?', company_id=None,
                          presets=['guide.gold.1'], surfaces=['guide'])

    def answer(self, message='Three juniors report over 10 g/t.', sources=None, cost='0.081', searches=0, **extra):
        """A stand-in for answer_question that leaves the ledger row a real
        answer leaves."""
        def fake(user, question, *, usage, options, company=None, log_tag='', client_options=None, **kw):
            from core.models import SocratesSpend
            self.seen = {'options': options, 'client_options': client_options, 'company': company,
                         'log_tag': log_tag}
            SocratesSpend.objects.create(
                user=user, source=client_options['source'], cost_usd=Decimal(cost), model='claude-sonnet-5',
                web_used=bool(searches), web_searches=searches, web_level='full', calls=3)
            return {'message': message, 'follow_up': 'And the widths?', 'partial': False, 'rounds': 3,
                    'sources': sources if sources is not None else [
                        {'kind': 'checked', 'title': 'screen_companies'}, {'kind': 'company', 'title': 'Acme'},
                        {'kind': 'report', 'title': 'Acme PEA'}],
                    'tool_calls': [{'tool': 'screen_companies'}], **extra}
        return fake

    def test_it_asks_unsaved_under_the_preset_label_and_reads_the_cost_from_the_ledger(self):
        with mock.patch('core.views.ai_chat.answer_question', self.answer()):
            r = sp.ask_one(self.user, self.ask)
        self.assertEqual(self.seen['options'], {'mode': '', 'dialogue_id': None, 'save': False})
        self.assertEqual(self.seen['client_options'], {'source': 'preset_check', 'web_tools': True})
        self.assertIsNone(self.seen['company'])
        self.assertEqual((r['verdict'], r['reasons']), ('pass', []))
        self.assertAlmostEqual(r['cost_usd'], 0.081)
        # 'checked' says what was consulted; the two others are sources.
        self.assertEqual((r['sources'], r['source_kinds']), (2, {'company': 1, 'report': 1}))
        self.assertEqual((r['tools'], r['rounds'], r['web_searches']), (['screen_companies'], 3, 0))
        self.assertEqual(r['answer'], 'Three juniors report over 10 g/t.')

    def test_a_link_to_the_investor_tools_page_is_a_source_and_a_button_is_not(self):
        tool_page = [{'kind': 'checked', 'title': 'Checked financings: read'},
                     {'kind': 'tool', 'title': 'Financing Flow', 'url': '/investor-tools/financing-flow?months=6'}]
        with mock.patch('core.views.ai_chat.answer_question', self.answer(sources=tool_page)):
            r = sp.ask_one(self.user, self.ask)
        self.assertEqual((r['verdict'], r['sources'], r['source_kinds']), ('pass', 1, {'tool': 1}))
        button = [{'kind': 'checked', 'title': 'Checked company file: read'},
                  {'kind': 'action', 'title': 'Acme', 'action': 'watch', 'company_id': 3}]
        with mock.patch('core.views.ai_chat.answer_question', self.answer(sources=button)):
            r = sp.ask_one(self.user, self.ask)
        self.assertEqual((r['verdict'], r['reasons'], r['sources']), ('fail', ['no_sources'], 0))

    def test_a_reader_without_the_web_is_asked_without_it(self):
        with mock.patch('core.views.ai_chat.answer_question', self.answer()):
            sp.ask_one(self.user, self.ask, web_tools=False)
        self.assertIs(self.seen['client_options']['web_tools'], False)

    def test_a_web_search_and_a_not_found_are_reasons(self):
        fake = self.answer(message="The platform has no record of that company's drilling.", searches=2, sources=[])
        with mock.patch('core.views.ai_chat.answer_question', fake):
            r = sp.ask_one(self.user, self.ask)
        self.assertEqual(r['verdict'], 'fail')
        self.assertEqual(r['reasons'], ['nothing_found', 'web', 'no_sources'])

    def test_out_of_credit_ends_the_run_and_any_other_failure_is_one_record(self):
        class OutOfCredit(Exception):
            status_code = 400

        def broke(*a, **kw):
            raise OutOfCredit('Your credit balance is too low to access the Anthropic API.')

        def flaky(*a, **kw):
            raise TimeoutError('timed out')

        with mock.patch('core.views.ai_chat.answer_question', broke):
            with self.assertRaises(sp.StopRun) as ctx:
                sp.ask_one(self.user, self.ask)
        self.assertIn('out of credit', ctx.exception.reason)
        self.assertEqual(ctx.exception.record['verdict'], 'error')
        with mock.patch('core.views.ai_chat.answer_question', flaky):
            r = sp.ask_one(self.user, self.ask)
        self.assertEqual((r['verdict'], r['reasons']), ('error', ['error']))
        self.assertIn('TimeoutError', r['error'])

    def test_a_company_that_is_not_on_file_is_an_error_and_nothing_is_asked(self):
        ask = sp.Ask(key='k2', question='Dossier?', company_id=987654, presets=['panel.1'], surfaces=['company panel'])
        with mock.patch('core.views.ai_chat.answer_question', side_effect=AssertionError('asked')):
            r = sp.ask_one(self.user, ask)
        self.assertEqual(r['verdict'], 'error')
        self.assertIn('987654', r['error'])


class CommandTests(TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def call(self, *args):
        out = io.StringIO()
        call_command('check_socrates_presets', '--out', self.dir.name, *args, stdout=out)
        return out.getvalue()

    def test_a_dry_run_lists_and_asks_nothing(self):
        with mock.patch('core.socrates_presets.ask_one', side_effect=AssertionError('a dry run asked')):
            text = self.call()
        self.assertIn('presets on the list', text)
        self.assertIn('distinct questions', text)
        self.assertIn('Dry run: nothing was asked', text)
        self.assertEqual(list(Path(self.dir.name).glob('*.json')), [])

    def test_ask_needs_a_superuser(self):
        with mock.patch('core.socrates_presets.ask_one', side_effect=AssertionError('asked')):
            with self.assertRaises(CommandError):
                self.call('--ask', '--id', 'page.example.1')

    def test_ask_runs_the_selected_question_and_writes_the_file(self):
        get_user_model().objects.create_superuser(username='owner', email='o@example.com',
                                                  password='a-long-password-1')
        asked = []

        def fake(user, ask, web_tools=True):
            asked.append((ask.presets, web_tools))
            return record(key=ask.key, presets=ask.presets, surfaces=ask.surfaces)

        with mock.patch('core.socrates_presets.ask_one', fake), \
                mock.patch('core.socrates_presets.reader_gets_web', return_value=(False, 'off in this test')):
            text = self.call('--ask', '--id', 'page.example.1')
        self.assertEqual(len(asked), 1)
        self.assertIn('page.example.1', asked[0][0])
        self.assertIs(asked[0][1], False)
        self.assertIn('1 of 1 questions asked; 1 passed', text)
        files = list(Path(self.dir.name).glob('presets-*.json'))
        self.assertEqual(len(files), 1)
        self.assertEqual(len(json.loads(files[0].read_text(encoding='utf-8'))['records']), 1)

    def test_ask_is_refused_while_the_governor_has_the_readers_web_reduced(self):
        get_user_model().objects.create_superuser(username='owner', email='o@example.com',
                                                  password='a-long-password-1')
        with mock.patch('core.socrates_presets.ask_one', side_effect=AssertionError('asked')), \
                mock.patch('core.socrates_presets.reader_gets_web', return_value=(True, '')), \
                mock.patch('core.management.commands.check_socrates_presets.Command._web_level',
                           return_value=('reduced', 'Past 80% of the daily budget')):
            with self.assertRaises(CommandError) as ctx:
                self.call('--ask', '--id', 'page.example.1')
        self.assertIn('reduced', str(ctx.exception))

    def test_report_prints_the_newest_run(self):
        sp.write_run(Path(self.dir.name) / 'presets-20261127-020000.json',
                     {'started_at': '2026-11-27T02:00:00', 'planned': 1, 'spent_usd': 0.07, 'max_cost': 25.0,
                      'stopped': None, 'records': [record()]})
        with mock.patch('core.socrates_presets.ask_one', side_effect=AssertionError('asked')):
            text = self.call('--report')
        self.assertIn('1 of 1 questions asked; 1 passed', text)
