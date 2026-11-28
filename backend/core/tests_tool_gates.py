"""Socrates' tier gate (mcp_servers/tool_gates.py) and the Phase 1 fixes that
came with it (2026-11-07): report lists matched by company id, the daily
briefing's non-public documents, and the glossary and report links."""

import copy
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase

from claude_integration.socrates import glossary_term_href
from mcp_servers.tool_gates import (
    FREE_PREVIEW_COUNT, OPEN_FINANCINGS_PREVIEW, RULES, gate_tool_result,
)


def _filings(n):
    return [{'company': f'Co {i}', 'ticker': f'C{i}', 'insider': f'Person {i}', 'date': '2026-11-01',
             'amount': 1000.0 * (i + 1), 'unit_price': 0.25} for i in range(n)]


class GateRuleTests(SimpleTestCase):
    """Every gated tool, as a free reader: what survives and what does not."""

    def gate(self, tool, result, tier='explorer'):
        before = copy.deepcopy(result)
        out = gate_tool_result(tool, result, tier)
        self.assertEqual(result, before, 'the tool result itself must never be mutated')
        return out

    def test_prospector_and_unruled_tools_pass_unchanged(self):
        result = {'insider': {'filings': 5, 'latest': _filings(5)}}
        self.assertIs(self.gate('people_search_person', result, 'prospector'), result)
        self.assertIs(self.gate('people_search_person', result, 'miner'), result)
        news = {'results': _filings(9)}
        self.assertIs(self.gate('news_search', news), news)

    def test_nothing_withheld_means_no_lock_flags(self):
        result = {'insider': {'filings': 2, 'latest': _filings(2)}}
        out = self.gate('people_search_person', result)
        self.assertIs(out, result)
        self.assertNotIn('is_locked', out)

    def test_person_insider_filings_past_the_preview_are_identity_only(self):
        out = self.gate('people_search_person', {'found': True, 'insider': {'filings': 5, 'latest': _filings(5)}})
        latest = out['insider']['latest']
        self.assertEqual(latest[:FREE_PREVIEW_COUNT], _filings(5)[:FREE_PREVIEW_COUNT])
        for row in latest[FREE_PREVIEW_COUNT:]:
            self.assertTrue(row['is_locked'])
            self.assertIsNotNone(row['company'])
            self.assertIsNone(row['amount'])
            self.assertIsNone(row['insider'])
        self.assertTrue(out['is_locked'])
        self.assertEqual(out['locked_count'], 2)
        self.assertEqual(out['required_tier'], 'prospector')
        self.assertIn('locked_note', out)

    def test_screener_keeps_its_columns_and_drops_insider_figures_past_three(self):
        rows = [{'company': f'Co {i}', 'market_cap': 10.0, 'insider_net_value': 5000.0,
                 'insider_buys': 2, 'insider_sells': 0} for i in range(5)]
        out = self.gate('screen_companies', {'rows': rows})
        self.assertEqual(out['rows'][:3], rows[:3])
        for row in out['rows'][3:]:
            self.assertEqual(row['market_cap'], 10.0)
            self.assertIsNone(row['insider_net_value'])
            self.assertIsNone(row['insider_buys'])
            self.assertTrue(row['insider_locked'])
        plain = {'rows': [{'company': f'Co {i}', 'market_cap': 1.0} for i in range(8)]}
        self.assertIs(self.gate('screen_companies', plain), plain)

    def test_document_search_withholds_filing_text_only(self):
        result = {
            'technical': {'found': True, 'results': [
                {'text': 'drill core', 'source': {'document_type_code': 'ni43101', 'document_type': 'NI 43-101'}},
                {'text': 'liquidity', 'source': {'document_type_code': 'mda', 'document_type': 'MD&A'}},
                {'text': 'cash', 'source': {'document_type': 'Financial Statements'}},
            ]},
            'financial': {'found': True, 'results': [
                {'text': 'balance sheet', 'section_type': 'balance_sheet', 'source': {'document_id': 7}},
            ]},
        }
        out = self.gate('documents_search', result)
        tech = out['technical']['results']
        self.assertEqual(tech[0]['text'], 'drill core')
        self.assertIsNone(tech[1]['text'])
        self.assertIsNone(tech[2]['text'])
        self.assertEqual(tech[1]['source']['document_type'], 'MD&A')
        self.assertIsNone(out['financial']['results'][0]['text'])
        self.assertEqual(out['financial']['results'][0]['source']['document_id'], 7)
        self.assertEqual(out['locked_count'], 3)

    def test_whole_filing_becomes_its_link_and_a_technical_report_passes(self):
        filing = {'found': True, 'content_type': 'full_text', 'content': 'MD&A text', 'char_count': 9,
                  'truncated': False, 'note': 'n',
                  'metadata': {'document_type_code': 'mda', 'file_url': 'https://x.test/mda.pdf'}}
        out = self.gate('reports_get_content', filing)
        self.assertIsNone(out['content'])
        self.assertEqual(out['content_type'], 'url')
        self.assertEqual(out['file_url'], 'https://x.test/mda.pdf')
        self.assertNotIn('char_count', out)
        self.assertTrue(out['is_locked'])
        report = {**filing, 'metadata': {'document_type_code': 'ni43101', 'file_url': 'https://x.test/r.pdf'}}
        self.assertIs(self.gate('reports_get_content', report), report)

    def test_financings_preview_five_open_rounds_and_leave_closed_ones(self):
        rows = [{'company': f'Open {i}', 'company_id': i, 'ticker': 'O', 'type': 'private_placement',
                 'amount_raised': 1e6, 'price_per_share': 0.1, 'status': 'announced', 'is_closed': False}
                for i in range(OPEN_FINANCINGS_PREVIEW + 2)]
        rows.insert(2, {'company': 'Closed', 'company_id': 99, 'type': 'private_placement',
                        'amount_raised': 2e6, 'status': 'closed', 'is_closed': True})
        out = self.gate('financial_list_financings', {'total_count': len(rows), 'financings': rows})
        fin = out['financings']
        self.assertEqual(fin[2]['amount_raised'], 2e6)
        locked = [r for r in fin if r.get('is_locked')]
        self.assertEqual(len(locked), 2)
        for row in locked:
            self.assertEqual(row['type'], 'private_placement')
            self.assertIsNone(row['amount_raised'])
            self.assertIsNone(row['status'])
            self.assertIsNotNone(row['company'])
        self.assertEqual(out['locked_count'], 2)

    def test_stock_comparison_hides_the_ranking_of_locked_rows(self):
        results = [{'company': f'Co {i}', 'ticker': f'C{i}', 'pct_change': float(i)} for i in range(5)]
        out = self.gate('insights_compare_stock_performance', {
            'results': results, 'best_performer': results[4], 'worst_performer': results[0],
            'ranking_best_to_worst': [r['ticker'] for r in reversed(results)]})
        self.assertTrue(out['results'][4]['is_locked'])
        self.assertIsNone(out['best_performer']['pct_change'])
        self.assertTrue(out['worst_performer']['is_locked'])
        self.assertIsNone(out['ranking_best_to_worst'])

    def test_peer_valuation_locks_the_dearest_name_with_the_list(self):
        results = [{'company': f'Co {i}', 'market_cap_per_oz': float(i)} for i in range(6)]
        out = self.gate('insights_peer_valuation', {
            'results': results, 'cheapest': results[0], 'most_expensive': results[-1], 'median_market_cap_per_oz': 2.5})
        self.assertEqual(out['cheapest'], results[0])
        self.assertIsNone(out['most_expensive']['market_cap_per_oz'])
        self.assertEqual(out['median_market_cap_per_oz'], 2.5)

    def test_unusual_activity_keeps_three_days(self):
        days = [{'date': f'2026-10-{d:02d}', 'volume_ratio': 3.0} for d in range(1, 7)]
        out = self.gate('insights_unusual_activity', {'unusual_days': days})
        self.assertEqual(out['unusual_days'], days[:3])
        self.assertEqual(out['locked_count'], 3)

    def test_single_list_rules(self):
        for tool, key in (('insights_resource_growth', 'projects'), ('insights_daily_briefing', 'companies'),
                          ('insights_dilution_history', 'financings')):
            rows = [{'company': f'Co {i}', 'project': f'P {i}', 'value': i} for i in range(4)]
            out = self.gate(tool, {key: rows})
            self.assertEqual(out[key][:3], rows[:3], tool)
            self.assertTrue(out[key][3]['is_locked'], tool)
            self.assertIsNone(out[key][3]['value'], tool)

    def test_every_rule_names_a_live_chat_tool(self):
        from mcp_servers.tool_registry import get_registry
        reg = get_registry()
        for tool in RULES:
            self.assertTrue(reg.is_chat_tool(tool), tool)

    def test_the_insider_tools_are_left_to_gate_themselves(self):
        for tool in ('insiders_company_summary', 'insiders_recent_buying', 'insiders_search_insider'):
            self.assertNotIn(tool, RULES)


class ClientAppliesTheGateTests(SimpleTestCase):
    def test_route_tool_call_gates_for_a_free_reader(self):
        from claude_integration.client_optimized import OptimizedClaudeClient
        client = OptimizedClaudeClient()
        self.assertEqual(client.user_tier, 'explorer')
        rows = [{'company': 'Co', 'shares': i} for i in range(5)]
        with mock.patch.object(client, '_execute_tool', return_value={'financings': rows}):
            out = client._route_tool_call('insights_dilution_history', {'company': 'Co'})
        self.assertTrue(out['is_locked'])
        self.assertIsNone(out['financings'][4]['shares'])

    def test_route_tool_call_leaves_a_prospector_alone(self):
        from claude_integration.client_optimized import OptimizedClaudeClient
        client = OptimizedClaudeClient()
        client.user_tier = 'prospector'
        rows = [{'company': 'Co', 'shares': i} for i in range(5)]
        with mock.patch.object(client, '_execute_tool', return_value={'financings': rows}):
            out = client._route_tool_call('insights_dilution_history', {'company': 'Co'})
        self.assertNotIn('is_locked', out)
        self.assertEqual(out['financings'][4]['shares'], 4)

    def test_a_long_result_keeps_its_hint_whole(self):
        # Past about 3,000 estimated tokens every string is cut to 400
        # characters. A tool's hint is its instructions to the model: the
        # watchlist briefing's (about 1,600) lost its wording rules on any
        # watchlist of ten companies or so (review of 2026-11-24).
        from claude_integration.client_optimized import OptimizedClaudeClient
        client = OptimizedClaudeClient()
        client.user_tier = 'prospector'
        hint = 'Name the period as the result gives it. ' * 40
        rows = [{'company': f'Co {i}', 'note': 'n' * 600} for i in range(40)]
        with mock.patch.object(client, '_execute_tool', return_value={'companies': rows, 'hint': hint}):
            out = client._route_tool_call('insights_daily_briefing', {})
        self.assertEqual(out['hint'], hint)
        self.assertIn('[truncated', out['companies'][0]['note'])    # the cut did run


class GlossaryLinkTests(SimpleTestCase):
    def test_database_key_becomes_the_page_slug_and_anchor(self):
        self.assertEqual(glossary_term_href('Grade (g/t)', 'reporting'),
                         '/glossary/category/resource-reporting#grade-g-t')
        self.assertEqual(glossary_term_href('NPV', 'finance'), '/glossary/category/mining-finance#npv')
        self.assertEqual(glossary_term_href('Stockwork', 'geology'), '/glossary/category/geology#stockwork')
        self.assertEqual(glossary_term_href('Lithium', 'general'), '/glossary/category/metals-and-materials#lithium')

    def test_unknown_category_links_the_glossary(self):
        self.assertEqual(glossary_term_href('X', 'Reporting & Standards'), '/glossary')
        self.assertEqual(glossary_term_href('X', None), '/glossary')

    def test_evidence_row_uses_the_category_code(self):
        from claude_integration.socrates import extract_sources
        rows = extract_sources('glossary_search', {'term': 'grade'}, {'results': [
            {'term': 'Grade (g/t)', 'definition': 'd', 'category': 'Reporting & Standards',
             'category_code': 'reporting'}]})
        self.assertEqual(rows[0]['url'], '/glossary/category/resource-reporting#grade-g-t')


class Phase1DatabaseTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from core.models import Company, Document
        cls.gold = Company.objects.create(name='Gold Corp', ticker_symbol='GLD', exchange='tsxv',
                                          is_active=True, status='public')
        cls.gold_terra = Company.objects.create(name='Gold Corp Terra', ticker_symbol='GCT', exchange='tsxv',
                                                is_active=True, status='public')
        Document.objects.create(company=cls.gold, title='Gold Corp 43-101', document_type='ni43101',
                                file_url='https://x.test/a.pdf')
        Document.objects.create(company=cls.gold_terra, title='Terra 43-101', document_type='ni43101',
                                file_url='https://x.test/b.pdf')

    def test_report_list_by_company_id_ignores_name_substrings(self):
        from mcp_servers.ni43101_reports import NI43101ReportsServer
        server = NI43101ReportsServer()
        by_name = server._search_technical({'company_name': 'Gold Corp', 'limit': 10})
        by_id = server._search_technical({'company_name': 'Gold Corp', 'company_id': self.gold.id, 'limit': 10})
        self.assertEqual(by_name['total_matches'], 2)
        self.assertEqual(by_id['total_matches'], 1)

    def test_briefing_lists_only_public_documents_to_a_reader(self):
        from core.models import Document, User, Watchlist
        from mcp_servers.insights_tools import InsightsToolsServer
        Document.objects.create(company=self.gold, title='Internal draft', document_type='ni43101',
                                file_url='https://x.test/c.pdf', is_public=False)
        user = User.objects.create_user(username='reader', email='reader@x.test', password='x' * 16)
        wl = Watchlist.objects.create(user=user, name='Mine')
        wl.companies.add(self.gold)
        out = InsightsToolsServer(user=user)._daily_briefing({'watchlist_name': 'Mine', 'days_back': 7})
        titles = [d['title'] for c in out['companies'] for d in c['new_documents']]
        self.assertIn('Gold Corp 43-101', titles)
        self.assertNotIn('Internal draft', titles)

    def test_briefing_gives_the_session_and_the_window_as_two_dated_figures(self):
        # The dashboard's prices (core/briefing_prices.py): 1911 Gold's closes
        # of November 2026, read on Tuesday the 24th. The tool used to give
        # one `change_pct` from the first close inside the window.
        from datetime import date
        from decimal import Decimal
        from unittest import mock
        from core.models import StockPrice, User, Watchlist
        from mcp_servers.insights_tools import InsightsToolsServer
        for day, close in ((16, '0.52'), (17, '0.52'), (18, '0.49'), (19, '0.46'), (20, '0.42'), (23, '0.44')):
            StockPrice.objects.create(company=self.gold, date=date(2026, 11, day),
                                      close_price=Decimal(close), volume=1000)
        # No trade since Friday the 20th.
        for day, close in ((16, '0.20'), (20, '0.15')):
            StockPrice.objects.create(company=self.gold_terra, date=date(2026, 11, day),
                                      close_price=Decimal(close), volume=1000)
        user = User.objects.create_user(username='reader', email='reader@x.test', password='x' * 16)
        wl = Watchlist.objects.create(user=user, name='Mine')
        wl.companies.add(self.gold, self.gold_terra)
        with mock.patch('core.trading_calendar.today_et', return_value=date(2026, 11, 24)):
            out = InsightsToolsServer(user=user)._daily_briefing({'watchlist_name': 'Mine', 'days_back': 7})
        self.assertEqual(out['last_session'], '2026-11-23')
        # The window's name is data, first in the result, and the hint's
        # last word; "week" appears in the hint only where it is ruled out.
        self.assertEqual(list(out)[:2], ['found', 'period'])
        self.assertEqual(out['period'], 'the past 7 days, to the close of Monday, November 23, 2026')
        self.assertIn('over the past 7 days', out['hint'])
        self.assertTrue(out['hint'].endswith('Do not write "this week", "the week" or "today" for it.'))
        self.assertEqual(out['hint'].count('week'), 4)   # weekday, calendar week, "this week", "the week"
        prices = {c['company']: c['price'] for c in out['companies']}
        gold = prices['Gold Corp']
        self.assertTrue(gold['traded_in_last_session'])
        self.assertEqual((gold['last_session_change_pct'], gold['previous_close_date']), (4.76, '2026-11-20'))
        self.assertEqual((gold['change_pct'], gold['change_from_close_of']), (-15.38, '2026-11-16'))
        terra = prices['Gold Corp Terra']
        self.assertFalse(terra['traded_in_last_session'])
        self.assertIsNone(terra['last_session_change_pct'])     # Friday's fall is not Monday's
        self.assertEqual((terra['as_of'], terra['change_pct']), ('2026-11-20', -25.0))
        # No row for a session is no trade or a close the feed missed: the
        # model is told to say "no close", not "did not trade".
        self.assertIn('has no close on file for that session', out['hint'])
        # The days each window is made of, from the close it is measured from.
        self.assertEqual([r['date'] for r in gold['closes']],
                         ['2026-11-16', '2026-11-17', '2026-11-18', '2026-11-19', '2026-11-20', '2026-11-23'])
        self.assertEqual([r.get('change_pct') for r in gold['closes']], [None, 0.0, -5.77, -6.12, -8.7, 4.76])
        self.assertEqual(terra['closes'], [{'date': '2026-11-16', 'close': 0.2},
                                           {'date': '2026-11-20', 'close': 0.15, 'change_pct': -25.0}])
        self.assertIn('`closes`', out['hint'])

    def test_a_long_watchlist_gets_fewer_closes_each(self):
        from datetime import date
        from decimal import Decimal
        from unittest import mock
        from core.models import Company, StockPrice, User, Watchlist
        from mcp_servers import insights_tools
        user = User.objects.create_user(username='reader', email='reader@x.test', password='x' * 16)
        wl = Watchlist.objects.create(user=user, name='Mine')
        for n in range(4):
            company = Company.objects.create(name=f'Long List {n}', ticker_symbol=f'LL{n}', exchange='tsxv',
                                             is_active=True, status='public')
            wl.companies.add(company)
            for day in (16, 17, 18, 19, 20, 23):
                StockPrice.objects.create(company=company, date=date(2026, 11, day),
                                          close_price=Decimal('1.00'), volume=1000)
        with mock.patch('core.trading_calendar.today_et', return_value=date(2026, 11, 24)), \
                mock.patch.object(insights_tools, 'BRIEFING_CLOSES_TOTAL', 16):
            out = insights_tools.InsightsToolsServer(user=user)._daily_briefing({'watchlist_name': 'Mine'})
        # 16 across four companies: four each, the newest.
        for c in out['companies']:
            self.assertEqual([r['date'] for r in c['price']['closes']],
                             ['2026-11-18', '2026-11-19', '2026-11-20', '2026-11-23'])
        self.assertIn('the newest 4 at most', out['hint'])

    def test_the_briefing_hint_reaches_the_model_whole_for_a_long_watchlist(self):
        # The real tool through the client's size filter: 20 companies put
        # the result over the filter's threshold, where the hint was cut.
        from datetime import date
        from decimal import Decimal
        from claude_integration.client_optimized import OptimizedClaudeClient
        from core.models import Company, StockPrice, User, Watchlist
        from mcp_servers.data_filter import TokenEstimator
        from mcp_servers.insights_tools import InsightsToolsServer
        user = User.objects.create_user(username='reader', email='reader@x.test', password='x' * 16)
        wl = Watchlist.objects.create(user=user, name='Mine', is_default=True)
        for n in range(20):
            company = Company.objects.create(name=f'Long List Company Number {n}', ticker_symbol=f'LL{n}',
                                             exchange='tsxv', is_active=True, status='public')
            wl.companies.add(company)
            for day in (16, 17, 18, 19, 20, 23):
                StockPrice.objects.create(company=company, date=date(2026, 11, day),
                                          close_price=Decimal('1.00'), volume=1000)
        with mock.patch('core.trading_calendar.today_et', return_value=date(2026, 11, 24)):
            raw = InsightsToolsServer(user=user)._daily_briefing({})
            self.assertTrue(TokenEstimator.should_filter(raw, max_tokens=3000))
            client = OptimizedClaudeClient(user=user)
            client.user_tier = 'prospector'
            out = client._route_tool_call('insights_daily_briefing', {})
        self.assertEqual(out['hint'], raw['hint'])
        self.assertTrue(out['hint'].endswith('Do not write "this week", "the week" or "today" for it.'))
        self.assertEqual(len(out['companies']), 20)

    def test_a_watchlist_over_thirty_reaches_the_model_whole(self):
        # The filter kept lists to 30 rows: a 40-company watchlist reached
        # the model as 30 and an omitted count.
        from datetime import date
        from decimal import Decimal
        from claude_integration.client_optimized import OptimizedClaudeClient
        from core.models import Company, StockPrice, User, Watchlist
        user = User.objects.create_user(username='reader', email='reader@x.test', password='x' * 16)
        wl = Watchlist.objects.create(user=user, name='Mine', is_default=True)
        for n in range(40):
            company = Company.objects.create(name=f'Big List Company Number {n}', ticker_symbol=f'BL{n}',
                                             exchange='tsxv', is_active=True, status='public')
            wl.companies.add(company)
            for day in (16, 20, 23):
                StockPrice.objects.create(company=company, date=date(2026, 11, day),
                                          close_price=Decimal('1.00'), volume=1000)
        with mock.patch('core.trading_calendar.today_et', return_value=date(2026, 11, 24)):
            client = OptimizedClaudeClient(user=user)
            client.user_tier = 'prospector'
            out = client._route_tool_call('insights_daily_briefing', {})
        self.assertEqual(len(out['companies']), 40)
        self.assertNotIn('omitted_count', str(out['companies'][-1]))

    def test_days_back_sent_as_null_or_as_words_is_the_default(self):
        # int(None) and int('7 days') raised, and the reader got no briefing.
        from core.models import User, Watchlist
        from mcp_servers.insights_tools import InsightsToolsServer
        user = User.objects.create_user(username='reader', email='reader@x.test', password='x' * 16)
        wl = Watchlist.objects.create(user=user, name='Mine')
        wl.companies.add(self.gold)
        server = InsightsToolsServer(user=user)
        for sent in (None, '7 days', '', 'a week'):
            out = server._daily_briefing({'watchlist_name': 'Mine', 'days_back': sent})
            self.assertEqual((out['found'], out['window_days']), (True, 7), sent)
        self.assertEqual(server._daily_briefing({'watchlist_name': 'Mine', 'days_back': '30'})['window_days'], 30)
        self.assertEqual(server._daily_briefing({'watchlist_name': 'Mine', 'days_back': 500})['window_days'], 60)

    def test_glossary_terms_endpoint_sends_the_link(self):
        from core.models import GlossaryTerm
        cache.delete('socrates:glossary_terms:v2')
        GlossaryTerm.objects.create(term='Grade (g/t)', definition='Grams per tonne.', category='reporting')
        rows = self.client.get('/api/socrates/glossary-terms/').json()['results']
        row = next(r for r in rows if r['term'] == 'Grade (g/t)')
        self.assertEqual(row['url'], '/glossary/category/resource-reporting#grade-g-t')
