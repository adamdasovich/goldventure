"""
What readers ask Socrates (2026-12-07): company requests
(core/company_requests.py), the questions layer (core/reader_questions.py)
and Reader Needs (core/reader_needs.py). No model is called: every model
call goes through reader_needs._call, patched here.
"""

from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core import company_requests as cr
from core import reader_needs as rn
from core import reader_questions as rq
from core.models import (Company, CompanyLookupMiss, CompanyRequest, CompanyRequestSpelling,
                         CompanyRequestWatcher)

User = get_user_model()


def miss(name, tool='company_dossier', quote="'"):
    verb = 'matched' if quote == "'" else 'matches'
    return {'tool': tool, 'found': False, 'error': f"No company {verb} {quote}{name}{quote}."}


class NameKeyTests(SimpleTestCase):
    def test_one_key_however_the_name_is_typed(self):
        self.assertEqual(cr.name_key('NexGen Energy Ltd'), cr.name_key('nexgen energy'))
        self.assertEqual(cr.name_key('Collective Mining (CNL)'), 'collective mining')
        self.assertEqual(cr.name_key('Mineral Road Discoveries Inc.'), 'mineral road discoveries')
        self.assertEqual(cr.name_key('  '), '')

    def test_a_ticker_with_an_exchange_suffix(self):
        self.assertEqual(cr.bare_ticker('LAM.TO'), 'LAM')
        self.assertEqual(cr.bare_ticker('abb.to'), 'ABB')
        self.assertEqual(cr.bare_ticker('XYZ:CNX'), 'XYZ')
        self.assertIsNone(cr.bare_ticker('Aris Mining'))
        self.assertIsNone(cr.bare_ticker('CNL'))

    def test_a_name_with_its_listing_in_brackets(self):
        self.assertEqual(cr.bracket_parts('Aston Bay Holdings (BAY)'), ('Aston Bay Holdings', 'BAY', None))
        self.assertEqual(cr.bracket_parts('Collective Mining (TSXV: CNL)'),
                         ('Collective Mining', 'CNL', cr.CANADIAN))
        self.assertEqual(cr.bracket_parts('Collective Mining (TSX-V: CNL)'),
                         ('Collective Mining', 'CNL', cr.CANADIAN))
        self.assertEqual(cr.bracket_parts('Laramide (LAM.TO)'), ('Laramide', 'LAM', cr.CANADIAN))
        self.assertEqual(cr.bracket_parts('Westgold (ASX WGX)'), ('Westgold', 'WGX', ('asx',)))
        self.assertEqual(cr.bracket_parts('Westgold Resources (WGX.AX)'), ('Westgold Resources', 'WGX', ('asx',)))
        # A Frankfurt code is not the issuer's own ticker: no market here can match it.
        self.assertEqual(cr.bracket_parts('Thesis Gold (FSE: TGX)'), ('Thesis Gold', 'TGX', ()))
        self.assertIsNone(cr.one_listed('TGX', ()))
        # A share class or unit is part of the ticker.
        self.assertEqual(cr.bracket_parts('Teck Resources (TECK.B)')[:2], ('Teck Resources', 'TECK.B'))
        self.assertEqual(cr.bracket_parts('Some Trust (XYZ.UN)')[:2], ('Some Trust', 'XYZ.UN'))
        # A bracket that holds no listing, or only an exchange, gives the name alone.
        for term in ('Thesis Gold (the BC one)', 'Aris Mining (TSXV)', 'Aris Mining (TSX-V)',
                     'Aris Mining (OTC Pink)', 'Aris Mining (OTC-QB)'):
            self.assertIsNone(cr.bracket_parts(term).ticker, term)
        self.assertEqual(cr.ticker_listing('WGX.AX'), ('WGX', ('asx',)))
        self.assertEqual(cr.ticker_listing('LAM.V'), ('LAM', cr.CANADIAN))
        self.assertIsNone(cr.bracket_parts('Aston Bay Holdings'))
        self.assertIsNone(cr.bracket_parts('(BAY)'))

    def test_a_hint_is_named_by_what_it_is(self):
        self.assertEqual(cr.hint_words('resolves_now'), 'Socrates now finds')
        self.assertEqual(cr.hint_words('ticker_suffix'), 'on file as')
        self.assertEqual(cr.hint_words('close_spelling'), 'closest on file')
        self.assertEqual(cr.full_key('Thesis Gold Inc.'), cr.full_key('thesis gold'))
        self.assertNotEqual(cr.full_key('Xyz Resources (Canada) Inc.'), cr.full_key('Xyz Resources Ltd.'))

    def test_missed_names_reads_both_wordings_once_each(self):
        log = [miss('Collective Mining'), miss('CNL'), miss('Collective Mining', tool='news_search'),
               miss('Thesis Gold', tool='indexes_company_benchmark', quote='"'),
               {'tool': 'web_fetch', 'error': 'url_not_in_prior_context'},
               {'tool': 'news_search', 'found': False, 'error': None}]
        self.assertEqual(cr.missed_names(log), ['Collective Mining', 'CNL', 'Thesis Gold'])

    def test_one_group_per_company(self):
        self.assertEqual(cr.group_names(['Collective Mining', 'CNL']), [['Collective Mining', 'CNL']])
        # The ticker was asked first; the shorter name is the same company.
        self.assertEqual(cr.group_names(['DMET', 'Denarius Metals', 'Denarius']),
                         [['Denarius Metals', 'Denarius', 'DMET']])
        # Two names with words of their own are two companies, each with its ticker.
        self.assertEqual(cr.group_names(['Thesis Gold', 'TAU', 'Aris Mining', 'ARIS.TO']),
                         [['Thesis Gold', 'TAU'], ['Aris Mining', 'ARIS.TO']])
        self.assertEqual(cr.group_names(['LAM.TO']), [['LAM.TO']])
        self.assertEqual(cr.group_names([]), [])
        # A short one-word name is a name, not a ticker (2026-12-07).
        self.assertEqual(cr.group_names(['Thesis Gold', 'Kobo']), [['Thesis Gold'], ['Kobo']])
        self.assertEqual(cr.group_names(['Sitka', 'SGC', 'Aris Mining']), [['Sitka', 'SGC'], ['Aris Mining']])
        self.assertEqual(cr.group_names(['Collective Mining', 'cnl']), [['Collective Mining', 'cnl']])

    def test_the_page_gets_one_name_per_company(self):
        log = [miss('CNL'), miss('Collective Mining'), miss('Thesis Gold')]
        self.assertEqual(cr.missed_companies(log), ['Collective Mining', 'Thesis Gold'])

    def test_a_sentence_is_not_a_company_name(self):
        long = 'the company that drilled the long hole in northern Ontario last spring'
        self.assertEqual(cr.missed_names([miss(long)]), [])
        self.assertEqual(cr.missed_names(None), [])


class RecordTests(TestCase):
    def setUp(self):
        self.reader = User.objects.create_user(username='reader', email='reader@x.test', password='x' * 16)
        self.owner = User.objects.create_user(username='owner', email='o@x.test', password='x' * 16,
                                              is_staff=True, is_superuser=True)
        self.queue = mock.patch.object(cr, '_queue_notice').start()
        self.addCleanup(mock.patch.stopall)

    def record(self, user, calls, source='chat', question='Collective Mining (CNL)'):
        with self.captureOnCommitCallbacks(execute=True):
            return cr.record_from_answer(user=user, source=source, question=question, tool_calls=calls)

    def test_a_name_and_a_ticker_in_one_answer_are_one_request(self):
        ids = self.record(self.reader, [miss('Collective Mining'), miss('CNL')])
        self.assertEqual(len(ids), 1)
        request = CompanyRequest.objects.get()
        self.assertEqual(request.label, 'Collective Mining')
        self.assertEqual(sorted(s.label for s in request.spellings.all()), ['CNL', 'Collective Mining'])
        self.assertEqual(CompanyLookupMiss.objects.count(), 2)
        self.queue.assert_called_once_with(request.pk)

    def test_two_companies_missed_in_one_answer_are_two_requests(self):
        ids = self.record(self.reader, [miss('Thesis Gold'), miss('Aris Mining')],
                          question='Compare Thesis Gold with Aris Mining')
        self.assertEqual(len(set(ids)), 2)
        self.assertEqual(sorted(CompanyRequest.objects.values_list('label', flat=True)),
                         ['Aris Mining', 'Thesis Gold'])
        self.assertEqual(self.queue.call_count, 2)

    def test_the_ticker_alone_later_joins_the_same_request(self):
        self.record(self.reader, [miss('Collective Mining'), miss('CNL')])
        other = User.objects.create_user(username='two', email='two@x.test', password='x' * 16)
        self.record(other, [miss('CNL')], question='CNL')
        request = CompanyRequest.objects.get()
        self.assertEqual(cr.request_stats(request), {'misses': 3, 'readers': 2, 'by_staff': 0})

    def test_the_owners_own_miss_is_recorded_and_not_mailed(self):
        self.record(self.owner, [miss('Barrick Gold')], question='Barrick Gold')
        request = CompanyRequest.objects.get()
        self.assertTrue(request.events.get().by_staff)
        self.queue.assert_not_called()
        # The first reader to ask for it is what mails it.
        self.record(self.reader, [miss('Barrick Gold')], question='barrick')
        self.queue.assert_called_once_with(request.pk)

    def test_a_preset_check_or_a_saturday_reask_records_nothing(self):
        self.assertEqual(self.record(self.reader, [miss('Thesis Gold')], source='preset_check'), [])
        self.assertEqual(self.record(self.reader, [miss('Thesis Gold')], source='recurring'), [])
        self.assertFalse(CompanyRequest.objects.exists())

    def test_it_never_raises(self):
        self.assertEqual(cr.record_from_answer(user=None, source='chat', question=None,
                                               tool_calls=[None, 'x', {'error': 3}]), [])

    def test_the_hint_is_stored_and_changes_nothing(self):
        Company.objects.create(name='Luca Mining', ticker_symbol='LUCA', exchange='tsxv', is_active=True,
                               status='public')
        self.record(self.reader, [miss('Lucas Mining')], question='lucas mining future plans')
        request = CompanyRequest.objects.get()
        self.assertEqual(request.hint_company.name, 'Luca Mining')
        self.assertEqual(request.hint_kind, 'close_spelling')
        self.assertEqual(request.status, 'new')
        self.assertIsNone(cr.company_for('Lucas Mining'))


class ResolveTests(TestCase):
    def setUp(self):
        self.laramide = Company.objects.create(name='Laramide Resources Ltd.', ticker_symbol='LAM',
                                               exchange='tsx', is_active=True, status='public')
        self.reader = User.objects.create_user(username='reader', email='reader@x.test', password='x' * 16)
        mock.patch.object(cr, '_queue_notice').start()
        self.watchers = mock.patch.object(cr, '_queue_watchers').start()
        self.addCleanup(mock.patch.stopall)

    def test_a_ticker_with_its_exchange_suffix_resolves(self):
        from mcp_servers.rag_utils import resolve_company
        company, _ = resolve_company('LAM.TO')
        self.assertEqual(company, self.laramide)
        self.assertIsNone(resolve_company('WGX.TO')[0])

    def test_a_spelling_the_owner_settled_resolves_from_then_on(self):
        from mcp_servers.rag_utils import resolve_company
        cr.record_from_answer(user=self.reader, source='chat', question='laramide uranium',
                              tool_calls=[miss('Laramide Uranium Co')])
        self.assertIsNone(resolve_company('Laramide Uranium Co')[0])
        request = CompanyRequest.objects.get()
        with self.captureOnCommitCallbacks(execute=True):
            cr.settle_as_company(request, self.laramide, status='alias')
        self.assertEqual(resolve_company('Laramide Uranium Co')[0], self.laramide)
        self.assertEqual(resolve_company('laramide uranium co.')[0], self.laramide)
        self.watchers.assert_called_once_with(request.pk)
        cr.decline(request)
        self.assertIsNone(resolve_company('Laramide Uranium Co')[0])

    def test_a_name_with_its_ticker_in_brackets_resolves(self):
        from mcp_servers.rag_utils import resolve_company
        self.assertEqual(resolve_company('Laramide Resources (LAM)')[0], self.laramide)
        self.assertEqual(resolve_company('Laramide Resources Ltd. (TSX: LAM)')[0], self.laramide)
        # The name alone finds nothing; the ticker does, and its company's name agrees.
        self.assertEqual(resolve_company('Laramide Uranium (LAM)')[0], self.laramide)
        # A ticker after another issuer's name is not taken.
        self.assertIsNone(resolve_company('Collective Mining (LAM)')[0])
        self.assertIsNone(resolve_company('Collective Mining (CNL)')[0])
        # A name with no word in it cannot agree with any company.
        self.assertFalse(cr.listing_agrees('A', self.laramide))
        self.assertFalse(cr.listing_agrees('1', self.laramide))
        self.assertTrue(cr.listing_agrees('Laramide Uranium', self.laramide))

    def test_a_bracket_in_a_companys_own_name_still_finds_it(self):
        from mcp_servers.rag_utils import resolve_company
        Company.objects.create(name='Xyz Resources Ltd.', ticker_symbol='XYZ', exchange='tsxv',
                               is_active=True, status='public')
        canada = Company.objects.create(name='Xyz Resources (Canada) Inc.', ticker_symbol='XYC', exchange='cse',
                                        is_active=True, status='public')
        # "Xyz Resources" alone is two companies and "(Canada)" is no ticker on
        # file: the full term's own match decides.
        self.assertEqual(resolve_company('Xyz Resources (Canada)')[0], canada)

    def test_a_suffix_finds_a_ticker_on_its_own_market_only(self):
        from mcp_servers.rag_utils import resolve_company
        canadian = Company.objects.create(name='Sxg Canada Corp', ticker_symbol='SXG', exchange='tsxv',
                                          is_active=True, status='public')
        self.assertIsNone(resolve_company('SXG.AX')[0])
        self.assertEqual(resolve_company('SXG.V')[0], canadian)
        # A Canadian suffix finds the company on any of the three markets.
        self.assertEqual(resolve_company('LAM.V')[0], self.laramide)
        asx = Company.objects.create(name='Southern Cross Gold', ticker_symbol='SXG', exchange='asx',
                                     is_active=True, status='public')
        self.assertEqual(resolve_company('SXG.AX')[0], asx)
        self.assertEqual(resolve_company('Southern Cross Gold Consolidated (ASX: SXG)')[0], asx)
        self.assertEqual(cr.closest_on_file('SXG.AX'), (asx, 'ticker_suffix'))

    def test_a_form_the_look_up_now_reads_is_a_hint_not_a_decision(self):
        for name in ('LAM.TO', 'Laramide Resources (LAM)', 'Collective Mining (LAM)'):
            cr.record_from_answer(user=self.reader, source='chat', question=name, tool_calls=[miss(name)])
        with self.captureOnCommitCallbacks(execute=True):
            counts = cr.refresh_open()
        # The name with its own ticker is the company, legal form aside; the
        # suffixed ticker is only a hint.
        self.assertEqual((counts['open'], counts['onboarded'], counts['hinted']), (3, 1, 1))
        rows = {r.label: r for r in CompanyRequest.objects.all()}
        self.assertEqual((rows['Laramide Resources (LAM)'].status, rows['Laramide Resources (LAM)'].company),
                         ('onboarded', self.laramide))
        self.assertEqual((rows['LAM.TO'].status, rows['LAM.TO'].hint_company, rows['LAM.TO'].hint_kind),
                         ('new', self.laramide, cr.RESOLVES_NOW))
        self.assertIsNone(cr.company_for('LAM.TO'))
        self.assertEqual(rows['Collective Mining (LAM)'].hint_kind, '')
        self.assertEqual(self.watchers.call_count, 1)
        # The second run changes nothing.
        self.assertEqual(cr.refresh_open(), {'open': 2, 'onboarded': 0, 'hinted': 0})

    def test_a_hint_that_no_longer_holds_goes_back_to_the_spelling_hint(self):
        cr.record_from_answer(user=self.reader, source='chat', question='q', tool_calls=[miss('LAM.TO')])
        cr.refresh_open()
        request = CompanyRequest.objects.get()
        self.assertEqual(request.hint_kind, cr.RESOLVES_NOW)
        Company.objects.filter(pk=self.laramide.pk).update(ticker_symbol='LMR')
        self.assertEqual(cr.refresh_open()['hinted'], 1)
        request.refresh_from_db()
        self.assertEqual((request.hint_company, request.hint_kind), (None, ''))

    def test_the_nightly_run_settles_and_leaves_the_hints_to_the_page(self):
        cr.record_from_answer(user=self.reader, source='chat', question='q', tool_calls=[miss('LAM.TO')])
        with mock.patch.object(cr, '_found_now') as found:
            self.assertEqual(cr.refresh_open(hints=False)['hinted'], 0)
        found.assert_not_called()

    def test_a_name_on_file_with_its_legal_form_settles_the_request(self):
        cr.record_from_answer(user=self.reader, source='chat', question='q', tool_calls=[miss('Thesis Gold')])
        cr.record_from_answer(user=self.reader, source='chat', question='q',
                              tool_calls=[miss('Mineral Road (MRD)')])
        cr.record_from_answer(user=self.reader, source='chat', question='q',
                              tool_calls=[miss('Aris Mining (OTCQX: ARMN)')])
        thesis = Company.objects.create(name='Thesis Gold Inc.', ticker_symbol='TAU', exchange='tsxv',
                                        is_active=True, status='public')
        # Same name, another ticker than the bracket's: not settled.
        Company.objects.create(name='Mineral Road Ltd.', ticker_symbol='MRX', exchange='tsxv',
                               is_active=True, status='public')
        # A listing on another market says nothing about the company's own ticker.
        aris = Company.objects.create(name='Aris Mining Corporation', ticker_symbol='ARIS', exchange='tsx',
                                      is_active=True, status='public')
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(cr.refresh_open(hints=False)['onboarded'], 2)
        rows = {r.label: r for r in CompanyRequest.objects.all()}
        self.assertEqual(rows['Thesis Gold'].company, thesis)
        self.assertEqual(rows['Aris Mining (OTCQX: ARMN)'].company, aris)
        self.assertEqual(rows['Mineral Road (MRD)'].status, 'new')

    def test_a_decision_made_while_a_refresh_runs_stands(self):
        cr.record_from_answer(user=self.reader, source='chat', question='q', tool_calls=[miss('Thesis Gold')])
        thesis = Company.objects.create(name='Thesis Gold', ticker_symbol='TAU', exchange='tsxv', is_active=True,
                                        status='public')
        request = CompanyRequest.objects.get()
        stale = CompanyRequest.objects.get(pk=request.pk)  # what the refresh read before the owner acted
        cr.decline(request)
        self.assertFalse(cr.settle_as_company(stale, thesis, status='onboarded', only_if_open=True))
        request.refresh_from_db()
        self.assertEqual(request.status, 'declined')
        self.watchers.assert_not_called()

    def test_a_bracket_form_asked_later_is_read_from_the_look_ups(self):
        collective = Company.objects.create(name='Collective Gold Ltd.', ticker_symbol='CNL', exchange='tsxv',
                                            is_active=True, status='public')
        cr.record_from_answer(user=self.reader, source='chat', question='q', tool_calls=[miss('Collective Mining')])
        cr.record_from_answer(user=self.reader, source='chat', question='q',
                              tool_calls=[miss('Collective Mining (TSXV: CNL)')])
        request = CompanyRequest.objects.get()
        self.assertEqual(request.spellings.count(), 1)
        cr.refresh_open()
        request.refresh_from_db()
        self.assertEqual((request.status, request.hint_company, request.hint_kind),
                         ('new', collective, cr.RESOLVES_NOW))

    def test_a_ticker_settles_only_beside_a_name_that_agrees(self):
        cr.record_from_answer(user=self.reader, source='chat', question='q',
                              tool_calls=[miss('Thesis Gold'), miss('LAM')])
        request = CompanyRequest.objects.get()
        self.assertEqual(sorted(request.spellings.values_list('label', flat=True)), ['LAM', 'Thesis Gold'])
        # LAM is Laramide's, and Laramide is not Thesis Gold: not settled, not even hinted.
        self.assertEqual(cr.refresh_open()['onboarded'], 0)
        request.refresh_from_db()
        self.assertEqual((request.status, request.hint_kind), ('new', ''))
        Company.objects.filter(pk=self.laramide.pk).update(ticker_symbol='LMR')
        cr.record_from_answer(user=self.reader, source='chat', question='q',
                              tool_calls=[miss('Laramide Uranium'), miss('LMR')])
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(cr.refresh_open()['onboarded'], 1)
        self.assertEqual(CompanyRequest.objects.get(label='Laramide Uranium').company, self.laramide)

    def test_a_reopened_request_waits_for_the_owner(self):
        cr.record_from_answer(user=self.reader, source='chat', question='q', tool_calls=[miss('Thesis Gold')])
        Company.objects.create(name='Thesis Gold', ticker_symbol='TAU', exchange='tsxv', is_active=True,
                               status='public')
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(cr.refresh_open()['onboarded'], 1)
        request = CompanyRequest.objects.get()
        cr.reopen(request)
        self.assertEqual((request.status, request.note), ('new', 'Reopened'))
        self.assertEqual(cr.refresh_open()['onboarded'], 0)
        request.refresh_from_db()
        self.assertEqual(request.status, 'new')

    def test_two_requests_for_one_company_become_one(self):
        other = User.objects.create_user(username='two', email='two@x.test', password='x' * 16)
        cr.record_from_answer(user=self.reader, source='chat', question='barrick gold',
                              tool_calls=[miss('Barrick Gold')])
        cr.record_from_answer(user=other, source='chat', question='american barrick',
                              tool_calls=[miss('American Barrick'), miss('ABX')])
        first = CompanyRequest.objects.get(label='Barrick Gold')
        second = CompanyRequest.objects.get(label='American Barrick')
        cr.watch(self.reader, 'Barrick Gold', 'q1')
        cr.watch(self.reader, 'American Barrick', 'q2')  # the same reader, on both
        cr.watch(other, 'American Barrick', 'q3')
        CompanyRequest.objects.filter(pk=second.pk).update(notified_at=timezone.now())
        with self.captureOnCommitCallbacks(execute=True):
            cr.merge(second, first)
        self.assertFalse(CompanyRequest.objects.filter(pk=second.pk).exists())
        first.refresh_from_db()
        self.assertEqual(sorted(first.spellings.values_list('label', flat=True)),
                         ['ABX', 'American Barrick', 'Barrick Gold'])
        self.assertEqual(cr.request_stats(first), {'misses': 3, 'readers': 2, 'by_staff': 0})
        self.assertEqual(sorted(first.watchers.values_list('question', flat=True)), ['q1', 'q3'])
        # The owner was mailed about it under the other spelling: no second mail.
        self.assertIsNotNone(first.notified_at)
        self.watchers.assert_not_called()
        with self.assertRaises(ValueError):
            cr.merge(first, first)

    def test_a_reopened_request_merged_keeps_the_target_waiting(self):
        cr.record_from_answer(user=self.reader, source='chat', question='q', tool_calls=[miss('Thesis Gold')])
        cr.record_from_answer(user=self.reader, source='chat', question='q', tool_calls=[miss('Thesis Gold Corp NV')])
        source = CompanyRequest.objects.get(label='Thesis Gold')
        target = CompanyRequest.objects.get(label='Thesis Gold Corp NV')
        cr.reopen(source)
        with self.captureOnCommitCallbacks(execute=True):
            cr.merge(source, target)
        target.refresh_from_db()
        self.assertEqual((target.status, target.note), ('new', 'Reopened'))
        self.assertIsNotNone(target.decided_at)
        Company.objects.create(name='Thesis Gold', ticker_symbol='TAU', exchange='tsxv', is_active=True,
                               status='public')
        self.assertEqual(cr.refresh_open()['onboarded'], 0)
        self.watchers.assert_not_called()

    def test_a_settled_request_is_not_merged_away(self):
        from mcp_servers.rag_utils import resolve_company
        cr.record_from_answer(user=self.reader, source='chat', question='q', tool_calls=[miss('Laramide Uranium Co')])
        cr.record_from_answer(user=self.reader, source='chat', question='q', tool_calls=[miss('Thesis Gold')])
        settled = CompanyRequest.objects.get(label='Laramide Uranium Co')
        cr.settle_as_company(settled, self.laramide, status='alias')
        with self.assertRaises(ValueError):
            cr.merge(settled, CompanyRequest.objects.get(label='Thesis Gold'))
        self.assertEqual(resolve_company('Laramide Uranium Co')[0], self.laramide)
        self.assertEqual(CompanyRequest.objects.count(), 2)

    def test_a_request_merged_into_a_settled_one_resolves_and_its_readers_are_told(self):
        from mcp_servers.rag_utils import resolve_company
        cr.record_from_answer(user=self.reader, source='chat', question='q', tool_calls=[miss('Laramide Uranium Co')])
        cr.record_from_answer(user=self.reader, source='chat', question='q', tool_calls=[miss('LRM Uranium')])
        target = CompanyRequest.objects.get(label='Laramide Uranium Co')
        with self.captureOnCommitCallbacks(execute=True):
            cr.settle_as_company(target, self.laramide, status='alias')
        cr.watch(self.reader, 'LRM Uranium', 'What is LRM drilling?')
        self.assertIsNone(resolve_company('LRM Uranium')[0])
        with self.captureOnCommitCallbacks(execute=True):
            cr.merge(CompanyRequest.objects.get(label='LRM Uranium'), target)
        self.assertEqual(resolve_company('LRM Uranium')[0], self.laramide)
        self.assertEqual(self.watchers.call_count, 2)

    def test_the_page_merges_and_names_the_request_that_went(self):
        from rest_framework.test import APIClient
        owner = User.objects.create_user(username='owner', email='o@x.test', password='x' * 16,
                                         is_staff=True, is_superuser=True)
        cr.record_from_answer(user=self.reader, source='chat', question='q', tool_calls=[miss('Barrick Gold')])
        cr.record_from_answer(user=self.reader, source='chat', question='q', tool_calls=[miss('American Barrick')])
        first = CompanyRequest.objects.get(label='Barrick Gold')
        second = CompanyRequest.objects.get(label='American Barrick')
        client = APIClient()
        client.force_authenticate(owner)
        res = client.post(f'/api/admin/company-requests/{second.pk}/', {'action': 'merge', 'into_id': first.pk},
                          format='json')
        self.assertEqual(res.status_code, 200)
        self.assertEqual((res.data['id'], res.data['merged_from'], res.data['misses']), (first.pk, second.pk, 2))
        self_merge = client.post(f'/api/admin/company-requests/{first.pk}/',
                                 {'action': 'merge', 'into_id': first.pk}, format='json')
        self.assertEqual(self_merge.status_code, 400)
        cr.record_from_answer(user=self.reader, source='chat', question='q', tool_calls=[miss('Thesis Gold')])
        cr.decline(first)
        settled = client.post(f'/api/admin/company-requests/{first.pk}/',
                              {'action': 'merge', 'into_id': CompanyRequest.objects.get(label='Thesis Gold').pk},
                              format='json')
        self.assertEqual(settled.status_code, 400)
        self.assertIn('already decided', settled.data['error'])
        reopened = client.post(f'/api/admin/company-requests/{first.pk}/', {'action': 'reopen'}, format='json')
        self.assertEqual((reopened.data['status'], reopened.data['note']), ('new', 'Reopened'))

    def test_a_request_is_settled_when_its_company_is_on_file(self):
        cr.record_from_answer(user=self.reader, source='chat', question='thesis gold',
                              tool_calls=[miss('Thesis Gold')])
        self.assertEqual(cr.refresh_open()['onboarded'], 0)
        thesis = Company.objects.create(name='Thesis Gold', ticker_symbol='TAU', exchange='tsxv',
                                        is_active=True, status='public')
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(cr.refresh_open()['onboarded'], 1)
        request = CompanyRequest.objects.get()
        self.assertEqual((request.status, request.company), ('onboarded', thesis))

    def test_a_reader_watches_only_a_name_that_was_missed(self):
        state, error = cr.watch(self.reader, 'Thesis Gold', 'thesis gold')
        self.assertIsNone(state)
        self.assertTrue(error)
        cr.record_from_answer(user=self.reader, source='chat', question='thesis gold',
                              tool_calls=[miss('Thesis Gold')])
        state, error = cr.watch(self.reader, 'thesis gold inc', '  Run the checklist on   Thesis Gold ')
        self.assertEqual((state['watching'], error), (True, None))
        watcher = CompanyRequestWatcher.objects.get()
        self.assertEqual(watcher.question, 'Run the checklist on Thesis Gold')
        cr.watch(self.reader, 'Thesis Gold', 'again')
        self.assertEqual(CompanyRequestWatcher.objects.count(), 1)
        self.assertEqual(cr.unwatch(self.reader, 'Thesis Gold'), 1)

    def test_the_note_to_a_reader_goes_once_and_only_with_a_postal_address(self):
        cr.record_from_answer(user=self.reader, source='chat', question='q', tool_calls=[miss('Thesis Gold')])
        cr.watch(self.reader, 'Thesis Gold', 'What is Thesis Gold drilling?')
        request = CompanyRequest.objects.get()
        thesis = Company.objects.create(name='Thesis Gold', ticker_symbol='TAU', exchange='tsxv',
                                        is_active=True, status='public')
        cr.settle_as_company(request, thesis, status='onboarded')
        with mock.patch.dict('os.environ', {'OUTREACH_POSTAL_ADDRESS': ''}):
            counts = cr.notify_watchers(request.pk)
        self.assertEqual((counts['sent'], counts['skipped']), (0, 1))
        CompanyRequestWatcher.objects.update(outcome='', sent_at=None)
        with mock.patch.dict('os.environ', {'OUTREACH_POSTAL_ADDRESS': '1 Main St, Toronto'}), \
                mock.patch('core.email_service.EmailService.is_configured', return_value=True), \
                mock.patch('core.email_service.EmailService._send_html', return_value=True) as send:
            self.assertEqual(cr.notify_watchers(request.pk)['sent'], 1)
            self.assertEqual(cr.notify_watchers(request.pk)['sent'], 0)
        self.assertEqual(send.call_count, 1)
        html = send.call_args.args[2]
        self.assertIn('Thesis Gold', html)
        self.assertIn('Unsubscribe from all emails', html)


class QuestionFactsTests(SimpleTestCase):
    def test_answer_facts_tags(self):
        answer = {'id': 9, 'tool_log': [miss('Thesis Gold'), {'tool': 'news_search', 'found': False, 'error': None}],
                  'tools_called': ['company_dossier', 'news_search', 'web_search'], 'sources': [{'kind': 'checked'}],
                  'negative': True, 'partial': False, 'duration_ms': 61000, 'rounds': 3}
        facts = rq.answer_facts(answer)
        self.assertEqual(facts['misses'], ['Thesis Gold'])
        self.assertEqual(facts['empty_tools'], ['news_search'])
        self.assertEqual(set(facts['tags']), {'not_on_file', 'nothing_found', 'slow', 'no_source', 'web'})
        self.assertEqual(facts['families'], ['Company dossier', 'News and releases', 'The web'])
        self.assertFalse(rq.answer_facts(None)['answered'])

    def test_origin(self):
        with mock.patch.dict(rq._ORIGIN_CACHE, {'match': lambda q: q == 'a chip wording'}):
            self.assertEqual(rq.origin_of('A chip wording?'), 'chip')
            self.assertEqual(rq.origin_of('What about its cash?', 'What about its cash?'), 'next')
            self.assertEqual(rq.origin_of('heliostar'), 'typed')

    def test_two_questions_about_one_company_are_not_the_same_question(self):
        drop = frozenset({'aston', 'bay', 'holdings', 'inc'})
        release = 'Can you tell me if the news release Aston Bay put out today is of any importance'
        self.assertEqual(rq.related_score('How is aston bay doing', release, True, drop), 0.0)
        self.assertEqual(rq.related_score('Aston Bay holdings', release, True, drop), 0.0)

    def test_a_metal_alone_matches_nothing(self):
        self.assertEqual(rq.related_score('AMEX Gold', 'How many gold projects are in Saskatchewan', False), 0.0)
        self.assertLess(rq.related_score('What is the most undervalued gold company',
                                         'How many gold projects are in Saskatchewan', False),
                        rq.RELATED_MIN_SCORE)

    def test_the_same_words_match(self):
        q = 'What were the most notable drill results announced by junior miners in the last 30 days?'
        self.assertGreaterEqual(rq.related_score(q, q, False), rq.RELATED_MIN_SCORE)


@override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                                       'LOCATION': 'related-tests'}})
class RelatedEndpointTests(TestCase):
    """socrates/related/ is public and asked at every pause in typing
    (2026-12-08): a result is kept, and a burst is refused."""

    INDEX = [{'slug': 'drill-results', 'heading': 'Which juniors reported the best drill results this month',
              'asked_at': '2026-12-01T00:00:00+00:00', 'company_ids': []}]

    def setUp(self):
        cache.clear()

    def test_a_result_is_kept_and_follows_the_index(self):
        q = 'Which juniors reported the best drill results this month'
        with (
            mock.patch.object(rq, 'published_index', return_value=list(self.INDEX)),
            mock.patch.object(rq, 'related_answers', wraps=rq.related_answers) as worked,
        ):
            first = rq.cached_related_answers(q)
            again = rq.cached_related_answers(q)
        self.assertEqual([r['slug'] for r in first], ['drill-results'])
        self.assertEqual(again, first)
        self.assertEqual(worked.call_count, 1)
        # The answer taken down: the index changes and the kept result goes with it.
        with (
            mock.patch.object(rq, 'published_index', return_value=[]),
            mock.patch.object(rq, 'related_answers', wraps=rq.related_answers) as worked,
        ):
            self.assertEqual(rq.cached_related_answers(q), [])
        self.assertEqual(worked.call_count, 1)

    def test_the_key_follows_headings_and_companies_too(self):
        # The same slugs with another heading or another company is another
        # index: the kept result is not served for it (2026-12-09 review).
        q = 'Which juniors reported the best drill results this month'
        retitled = [dict(self.INDEX[0], heading='How is Aston Bay financed')]
        about_one = [dict(self.INDEX[0], company_ids=[38])]
        for index in (list(self.INDEX), retitled, about_one):
            with (
                mock.patch.object(rq, 'published_index', return_value=index),
                mock.patch.object(rq, 'related_answers', wraps=rq.related_answers) as worked,
            ):
                rq.cached_related_answers(q)
            self.assertEqual(worked.call_count, 1, index)

    def test_a_result_is_not_kept_when_the_company_look_up_failed(self):
        q = 'Which juniors reported the best drill results this month'
        with (
            mock.patch.object(rq, 'published_index', return_value=list(self.INDEX)),
            mock.patch('core.socrates_context.find_companies', side_effect=RuntimeError('db')),
            mock.patch.object(rq, 'related_answers', wraps=rq.related_answers) as worked,
        ):
            rq.cached_related_answers(q)
            rq.cached_related_answers(q)
        self.assertEqual(worked.call_count, 2)
        # Once the look-up works the result is kept.
        with (
            mock.patch.object(rq, 'published_index', return_value=list(self.INDEX)),
            mock.patch('core.socrates_context.find_companies', return_value=[]),
            mock.patch.object(rq, 'related_answers', wraps=rq.related_answers) as worked,
        ):
            rq.cached_related_answers(q)
            rq.cached_related_answers(q)
        self.assertEqual(worked.call_count, 1)

    def test_a_burst_is_refused_and_our_own_server_is_not_counted(self):
        from core.throttling import TypingLookupThrottle
        url = '/api/socrates/related/?q=' + 'which juniors drilled best'.replace(' ', '+')
        client = APIClient()
        with (
            mock.patch.object(TypingLookupThrottle, 'THROTTLE_RATES', {'socrates_typing': '2/min'}),
            mock.patch.object(rq, 'published_index', return_value=[]),
        ):
            for _ in range(4):
                self.assertEqual(client.get(url).status_code, 200)  # loopback, no proxy header
            visitor = {'HTTP_X_FORWARDED_FOR': '203.0.113.9', 'REMOTE_ADDR': '127.0.0.1'}
            codes = [client.get(url, **visitor).status_code for _ in range(3)]
        self.assertEqual(codes, [200, 200, 429])


def case(i, user, served='no', origin='typed', reason='company_not_on_file', days_ago=1):
    return {'id': i, 'user_id': user, 'origin': origin, 'served': served, 'reason': reason,
            'asked_at': timezone.now() - timedelta(days=days_ago), 'want': 'x', 'question': 'q', 'tags': []}


class NeedsTests(SimpleTestCase):
    def test_stats_count_readers_and_weigh_a_chip_less(self):
        stats = rn.need_stats([case(1, 10), case(2, 10), case(3, 11, origin='chip'), case(4, 12, served='yes')])
        self.assertEqual((stats['questions'], stats['readers'], stats['unserved'], stats['unserved_readers']),
                         (4, 3, 3, 2))
        self.assertEqual(stats['typed_unserved_readers'], 1)
        self.assertEqual(stats['weight'], 2.5)

    def test_a_need_qualifies_on_typed_questions_from_two_readers(self):
        one = rn.need_stats([case(1, 10), case(2, 10), case(3, 11, origin='chip')])
        two = rn.need_stats([case(1, 10), case(2, 11)])
        self.assertFalse(rn.qualifies(one))
        self.assertTrue(rn.qualifies(two))
        self.assertFalse(rn.qualifies(two, shipped=True))

    def test_a_declined_need_returns_when_its_readers_have_doubled(self):
        three = rn.need_stats([case(i, 10 + i) for i in range(3)])
        four = rn.need_stats([case(i, 10 + i) for i in range(4)])
        self.assertFalse(rn.qualifies(three, status='declined', declined_readers=2))
        self.assertTrue(rn.qualifies(four, status='declined', declined_readers=2))

    def test_filing_drops_what_does_not_exist(self):
        cases = [{'id': 1, 'want': 'a', 'intent': 'screen', 'served': 'no', 'reason': 'no_tool_for_it'},
                 {'id': 2, 'want': 'b', 'intent': 'screen', 'served': 'yes', 'reason': 'none'},
                 {'id': 3, 'want': 'c', 'intent': 'other', 'served': 'no', 'reason': 'question_unclear'}]
        raw = {'new_needs': [{'ref': 'N1', 'phrase': 'A list by grade', 'kind': 'screen'},
                             {'ref': 'N2', 'phrase': 'never used', 'kind': 'nonsense'}],
               'assignments': [{'case': 1, 'need': 'N1'}, {'case': 2, 'need': 'E7'}, {'case': 2, 'need': 'E99'},
                               {'case': 44, 'need': 'N1'}, {'case': 3, 'need': 'X'}]}
        with mock.patch.object(rn, '_call', return_value=raw):
            new, filed = rn.cluster(cases, [{'id': 7, 'phrase': 'on file', 'kind': 'tool'}])
        self.assertEqual([n['ref'] for n in new], ['N1'])
        self.assertEqual(filed, {1: 'N1', 2: 7, 3: None})

    def need(self):
        examples = [dict(case(i, 10 + i), question=f'question {i}') for i in (1, 2, 3)]
        return {'id': 5, 'phrase': 'Open a profile by name', 'kind': 'tool', 'examples': examples,
                'stats': rn.need_stats(examples)}

    def test_a_proposal_keeps_only_cases_of_its_need_and_the_codes_counts(self):
        raw = {'proposals': [
            {'need': 5, 'title': 'Offer the profile as the name is typed', 'what_exists': 'the list',
             'smallest_change': 'match names under the box', 'effort': 'S', 'cases': [1, 2, 999],
             'already_on_backlog': ''},
            {'need': 5, 'title': 'a second for the same need', 'what_exists': '', 'smallest_change': '',
             'effort': 'S', 'cases': [1], 'already_on_backlog': ''},
            {'need': 6, 'title': 'a need not given', 'what_exists': '', 'smallest_change': '', 'effort': 'S',
             'cases': [1], 'already_on_backlog': ''},
            {'need': 5, 'title': 'cites nothing real', 'what_exists': '', 'smallest_change': '', 'effort': 'XL',
             'cases': [999], 'already_on_backlog': ''},
        ]}
        with mock.patch.object(rn, '_call', return_value=raw):
            out = rn.propose([self.need()], catalogue_text='tools', backlog_text='lines')
        self.assertEqual(len(out), 1)
        p = out[0]
        self.assertEqual(p['case_ids'], [1, 2])
        self.assertEqual((p['questions'], p['readers']), (3, 3))
        self.assertIn('need:5', p['backlog_line'])
        self.assertTrue(p['backlog_line'].startswith('- [ ] assistant -- Offer the profile'))

    def test_nothing_is_asked_when_no_need_qualifies(self):
        with mock.patch.object(rn, '_call') as call:
            self.assertEqual(rn.propose([]), [])
            self.assertEqual(rn.cluster([], []), ([], {}))
        call.assert_not_called()

    def test_the_backlog_says_what_is_planned_and_done(self):
        lines = [(' ', 'assistant -- a change (reader needs, need:5: 3 questions) <!-- 2026-12-07 -->'),
                 ('x', 'assistant -- shipped (need:9) <!-- 2026-12-01 -->'),
                 ('>', 'assistant -- in progress, need:9 again'),
                 (' ', 'seo -- nothing to do with it')]
        with mock.patch.object(rn, 'backlog_lines', return_value=lines):
            self.assertEqual(rn.backlog_status(), {5: 'planned', 9: 'done'})

    def test_the_score_counts_before_and_since(self):
        shipped = timezone.now() - timedelta(days=5)
        cases = [case(1, 10, days_ago=9), case(2, 11, served='yes', days_ago=8),
                 case(3, 12, served='yes', days_ago=2), case(4, 13, served='yes', days_ago=1)]
        score = rn.score(cases, shipped)
        self.assertEqual(score['before'], {'asked': 2, 'served': 1})
        self.assertEqual(score['since'], {'asked': 2, 'served': 2})
        self.assertIsNone(rn.score(cases, None))

    def test_a_label_is_kept_inside_the_fixed_lists(self):
        row = {'question': 'heliostar', 'origin': 'typed', 'position': 1, 'answer': rq.answer_facts(None),
               'answer_text': ''}
        raw = {'want': '  The profile of a   named company ', 'intent': 'made up', 'served': 'yes',
               'reason': 'company_not_on_file', 'disputes_data': 0, 'language': 'EN'}
        with mock.patch.object(rn, '_call', return_value=raw):
            label = rn.label_case(row)
        self.assertEqual(label, {'want': 'The profile of a named company', 'intent': 'other', 'served': 'yes',
                                 'reason': 'none', 'disputes_data': False, 'language': 'en'})


class DisputedFigureMailTests(TestCase):
    def test_a_disputed_figure_is_marked_and_counted_in_the_monday_mail(self):
        # Pacific Empire's market cap, 2026-11-26: a reader said Socrates' figure
        # was wrong, and nothing listed it until 2026-12-07.
        from django.contrib.auth import get_user_model
        from django.utils import timezone

        from core import reader_questions as rq
        from core.models import ReaderCase
        from core.models.socrates import SocratesTurn
        from core.views.socrates import persist_turns

        reader = get_user_model().objects.create_user(username='r1', email='r1@x.com', password='x' * 12)
        stats = {'duration_ms': 1000, 'rounds': 1, 'usage': {'input_tokens': 1, 'output_tokens': 1}, 'tool_log': []}
        for q in ("I've got $11.46M marketcap at 0.035$ (CAD) from ceo.ca", 'What is Pacific Empire?'):
            persist_turns(reader, {'save': True}, None, q, 'An answer.', tools_called=[], stats=stats)
        turn = SocratesTurn.objects.get(role='user', content__startswith="I've got")
        ReaderCase.objects.create(turn=turn, user=reader, asked_at=timezone.now(), disputes_data=True)
        text = '\n'.join(rq.mail_lines(7))
        self.assertIn("1 said a figure was wrong", text)
        line = next(x for x in text.split('\n') if 'marketcap' in x)
        self.assertIn('[disputes a figure]', line)
        other = next(x for x in text.split('\n') if 'What is Pacific Empire' in x)
        self.assertNotIn('disputes', other)
