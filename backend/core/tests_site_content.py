"""Phase 2 of the Socrates access plan (2026-11-07): the site's written pages
and the glossary's expanded text reach the assistant, three read-only tools
(listings, the weekly report, events), index changes and financing
structures in the existing tools."""

from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

import requests
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from core.management.commands import import_guides as ig


class _Resp:
    def __init__(self, text='', status=200, payload=None):
        self.text = text
        self.status_code = status
        self._payload = payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))

    def json(self):
        if self._payload is None:
            raise ValueError('not json')
        return self._payload


class _Session:
    """requests.Session stand-in: the response whose key ends the URL."""

    def __init__(self, pages):
        self.pages = pages
        self.headers = {}

    def get(self, url, timeout=None):
        for suffix, resp in self.pages.items():
            if url.endswith(suffix):
                return resp
        return _Resp(status=404)


WORDS = 'explains what the chart shows and how an investor should read it '

TOOL_PAGE = f"""<html><head><meta name="description" content="Dilution, financing by financing."></head><body>
<header><nav>Companies News Tools</nav></header>
<h1>Dilution Tracker</h1>
<p data-socrates-content>{WORDS * 3}</p>
<div id="tool"><table><tr><td>LIVE ROW Gold Corp 12345 shares</td></tr></table></div>
<section data-socrates-content><h2>How to read it</h2><p>{WORDS * 4}</p></section>
<section><h2>Related tools</h2><p>Peer Comparison and Warrant Radar</p></section>
<section data-socrates-content id="faq"><h2>Frequently asked questions</h2><h3>Is it free?</h3><p>{WORDS * 4}</p></section>
</body></html>"""


class SitePageImportTests(SimpleTestCase):
    def test_marked_page_reads_only_the_marked_text(self):
        data = ig.extract_guide(TOOL_PAGE, 'https://x.test/investor-tools/dilution-tracker', marked=True)
        self.assertEqual(data['title'], 'Dilution Tracker')
        self.assertNotIn('LIVE ROW', data['body_text'])
        self.assertNotIn('Peer Comparison', data['body_text'])
        self.assertNotIn('Companies News Tools', data['body_text'])
        self.assertEqual([s['heading'] for s in data['sections']], ['', 'How to read it', 'Frequently asked questions'])

    def test_marked_page_without_a_marker_is_empty(self):
        html = TOOL_PAGE.replace(' data-socrates-content', '')
        self.assertEqual(ig.extract_guide(html, 'https://x.test/p', marked=True)['body_text'], '')
        # Unmarked mode keeps the old behaviour: the page's own sections,
        # with the related-tools card dropped as furniture.
        headings = [s['heading'] for s in ig.extract_guide(html, 'https://x.test/p')['sections']]
        self.assertIn('How to read it', headings)
        self.assertNotIn('Related tools', headings)

    def test_discovery_lists_guides_tools_and_site_pages(self):
        sitemap = ''.join(f'<url><loc>https://x.test{p}</loc></url>' for p in (
            '/guides/gold-grade-explained', '/investor-tools/dilution-tracker', '/companies/12-gold-corp'))
        paths = ig.discover_guide_paths(_Session({'/sitemap.xml': _Resp(f'<urlset>{sitemap}</urlset>')}), 'https://x.test')
        self.assertEqual(paths['/guides/gold-grade-explained'], ig.PageSpec('gold-grade-explained', 'guide', False))
        self.assertEqual(paths['/investor-tools/dilution-tracker'], ig.PageSpec('tool-dilution-tracker', 'tool', True))
        self.assertEqual(paths['/indexes/methodology'], ig.PageSpec('jmi-index-methodology', 'methodology', False))
        self.assertTrue(paths['/insiders'].marked)
        self.assertIn('/pricing', paths)  # listed although the sitemap leaves it out during the beta
        self.assertNotIn('/companies/12-gold-corp', paths)

    def test_fallback_spec_from_a_stored_row_keeps_the_marker_rule(self):
        self.assertTrue(ig.page_spec('/investor-tools/drill-scanner', 'tool-drill-scanner', 'tool').marked)
        self.assertEqual(ig.page_spec('/pricing', 'pricing', 'guide'), ig.PageSpec('pricing', 'product', False))
        self.assertEqual(ig.page_spec('/guides/x', 'x', 'guide'), ig.PageSpec('x', 'guide', False))

    def test_whitespace_class_still_folds_non_breaking_spaces(self):
        self.assertEqual(ig._clean('a   b'), 'a b')


class GlossaryExtrasImportTests(TestCase):
    def setUp(self):
        from core.models import GlossaryTerm
        GlossaryTerm.objects.create(term='Mineral Resource', definition='d', category='reporting')
        GlossaryTerm.objects.create(term='Stockwork', definition='d', category='geology', summary='old', has_page=True)
        payload = {'terms': {
            'mineral-resource': {'summary': 'S', 'whyItMatters': 'W', 'inPractice': 'P',
                                 'seeAlso': ['mineral-reserve'], 'hasPage': True},
            'ghost-term': {'summary': 'x'},
        }}
        self.session = _Session({'/glossary-extras.json': _Resp(payload=payload)})

    def test_copies_by_anchor_clears_the_dropped_and_reports_the_unmatched(self):
        from core.models import GlossaryTerm
        cache.set('socrates:glossary_terms:v2', ['stale'], 60)
        stats = ig.import_glossary_extras(self.session, 'https://x.test')
        mr = GlossaryTerm.objects.get(term='Mineral Resource')
        self.assertEqual((mr.summary, mr.why_it_matters, mr.in_practice, mr.pitfall), ('S', 'W', 'P', ''))
        self.assertEqual(mr.see_also, ['mineral-reserve'])
        self.assertTrue(mr.has_page)
        sw = GlossaryTerm.objects.get(term='Stockwork')
        self.assertEqual(sw.summary, '')
        self.assertFalse(sw.has_page)
        self.assertEqual((stats['updated'], stats['cleared'], stats['unmatched']), (1, 1, ['ghost-term']))
        self.assertIsNone(cache.get('socrates:glossary_terms:v2'))
        again = ig.import_glossary_extras(self.session, 'https://x.test')
        self.assertEqual((again['updated'], again['cleared'], again['unchanged']), (0, 0, 1))

    def test_dry_run_and_a_missing_file_change_nothing(self):
        from core.models import GlossaryTerm
        ig.import_glossary_extras(self.session, 'https://x.test', dry_run=True)
        self.assertEqual(GlossaryTerm.objects.get(term='Mineral Resource').summary, '')
        out = ig.import_glossary_extras(_Session({}), 'https://x.test')
        self.assertIn('error', out)
        self.assertEqual(GlossaryTerm.objects.get(term='Stockwork').summary, 'old')


class GlossaryAndGuideToolTests(TestCase):
    def test_glossary_search_ranks_the_term_and_returns_its_page_and_extras(self):
        from core.models import GlossaryTerm
        from mcp_servers.glossary_server import GlossaryServer
        GlossaryTerm.objects.create(term='Feasibility Study', definition='Follows a PEA and a PFS.', category='reporting')
        GlossaryTerm.objects.create(term='PEA', definition='Preliminary economic assessment.', category='reporting',
                                    summary='A first look.', why_it_matters='W', has_page=True)
        results = GlossaryServer()._search_glossary({'term': 'PEA'})['results']
        self.assertEqual(results[0]['term'], 'PEA')
        self.assertEqual(results[0]['url'], '/glossary/pea')
        self.assertEqual(results[0]['summary'], 'A first look.')
        self.assertEqual(results[1]['url'], '/glossary/category/resource-reporting#feasibility-study')
        self.assertNotIn('summary', results[1])

    def test_guide_search_carries_and_filters_the_kind(self):
        from core.models import Guide
        from mcp_servers.guide_server import GuideServer
        Guide.objects.create(slug='pricing', kind='product', title='Pricing', url='https://x.test/pricing',
                             body_text='The Prospector plan includes every tool.', word_count=7)
        Guide.objects.create(slug='gold-grade-explained', title='Gold grade', url='https://x.test/g',
                             body_text='Grams per tonne.', word_count=3)
        hits = [{'text': 'a', 'slug': 'gold-grade-explained', 'title': 'Gold grade', 'url': 'https://x.test/g'},
                {'text': 'b', 'slug': 'pricing', 'title': 'Pricing', 'url': 'https://x.test/pricing'}]
        with mock.patch.object(GuideServer, 'rag_manager', new_callable=mock.PropertyMock) as rag:
            rag.return_value.search_guides.return_value = hits
            every = GuideServer()._search({'query': 'plan'})
            products = GuideServer()._search({'query': 'plan', 'kind': 'product'})
        self.assertEqual([r['kind'] for r in every['results']], ['guide', 'product'])
        self.assertEqual([r['slug'] for r in products['results']], ['pricing'])


class EvidenceRowTests(SimpleTestCase):
    def test_guide_rows_use_the_page_title_and_kind(self):
        from claude_integration.socrates import extract_sources
        rows = extract_sources('guides_search', {}, {'results': [
            {'guide': 'Pricing', 'kind': 'product', 'url': 'https://x.test/pricing', 'slug': 'pricing'}]})
        self.assertEqual((rows[0]['title'], rows[0]['subtitle']), ('Pricing', 'Platform page'))
        rows = extract_sources('guides_get_section', {}, {
            'guide': 'Gold grade', 'kind': 'guide', 'url': 'https://x.test/g', 'slug': 'g', 'sections': []})
        self.assertEqual((rows[0]['title'], rows[0]['url']), ('Gold grade', 'https://x.test/g'))

    def test_new_tools_give_rows(self):
        from claude_integration.socrates import extract_sources
        listing = extract_sources('properties_search', {}, {'listings': [
            {'title': 'Red Lake claims', 'url': '/properties/red-lake', 'listed': '2026-11-01',
             'primary_mineral': 'Gold', 'location': 'Ontario, Canada'}]})
        self.assertEqual((listing[0]['kind'], listing[0]['subtitle']), ('listing', 'Gold · Ontario, Canada'))
        weekly = extract_sources('reports_weekly', {}, {'found': True, 'week_ending': '2026-11-06',
                                                        'url': '/reports/weekly/2026-11-06'})
        self.assertEqual(weekly[0]['kind'], 'weekly')
        events = extract_sources('events_upcoming', {}, {'events': [
            {'title': 'Q3 webinar', 'url': '/companies/1-x/events/4', 'start': '2026-11-20T15:00:00+00:00',
             'company': 'X Corp'}]})
        self.assertEqual((events[0]['kind'], events[0]['date']), ('event', '2026-11-20'))


class SiteToolTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from core.models import (
            Company, EventSpeaker, PropertyListing, ProspectorProfile, SpeakerEvent, SpeakingEvent, User,
            WeeklyIndustryReport,
        )
        cls.user = User.objects.create_user(username='seller', email='seller@x.test', password='x' * 16,
                                            first_name='Ada', last_name='Prospect')
        pros = ProspectorProfile.objects.create(user=cls.user, display_name='Ada Prospect', phone='555-0100')
        common = dict(prospector=pros, property_type='claim', province_state='Ontario', claim_numbers=[],
                      exploration_stage='early', listing_type='option', status='active')
        PropertyListing.objects.create(slug='red-lake-gold', title='Red Lake gold claims', country='CA',
                                       primary_mineral='gold', description='Quartz veins with visible gold.',
                                       asking_price=Decimal('250000'), **common)
        PropertyListing.objects.create(slug='atacama-copper', title='Atacama copper', country='CL',
                                       primary_mineral='copper', **{**common, 'province_state': 'Antofagasta'})
        PropertyListing.objects.create(slug='draft-silver', title='Draft silver', country='CA',
                                       primary_mineral='silver', **{**common, 'status': 'draft'})

        cls.company = Company.objects.create(name='Gold Corp', ticker_symbol='GLD', exchange='tsxv',
                                             is_active=True, status='public')
        now = timezone.now()
        event = SpeakerEvent.objects.create(company=cls.company, created_by=cls.user, title='Q3 webinar',
                                            description='d', topic='Drill results', status='scheduled',
                                            scheduled_start=now + timedelta(days=10),
                                            scheduled_end=now + timedelta(days=10, hours=1), duration_minutes=60)
        EventSpeaker.objects.create(event=event, user=cls.user, title='CEO')
        SpeakerEvent.objects.create(company=cls.company, created_by=cls.user, title='Old webinar', description='d',
                                    topic='t', status='ended', scheduled_start=now - timedelta(days=10),
                                    scheduled_end=now - timedelta(days=10), duration_minutes=60)
        SpeakingEvent.objects.create(company=cls.company, title='PDAC booth', event_type='conference',
                                     event_name='PDAC', location='Toronto', start_datetime=now + timedelta(days=20))
        SpeakingEvent.objects.create(company=cls.company, title='Next AGM', event_type='agm',
                                     start_datetime=now + timedelta(days=300))

        snapshot = {'week_ending': '2026-11-06', 'window_start': '2026-10-31', 'window_end': '2026-11-06',
                    'coverage': {'companies': 400}, 'stock_movers': [{'company': f'Co {i}'} for i in range(20)],
                    'metals': [{'metal': 'gold'}], 'ga4_top_companies': [{'company': 'X'}],
                    'attention': [{'company': 'Y'}]}
        WeeklyIndustryReport.objects.create(week_ending=date(2026, 11, 6), status='completed',
                                            data_snapshot=snapshot, executive_summary='Gold rose.')
        WeeklyIndustryReport.objects.create(week_ending=date(2026, 10, 30), status='completed',
                                            data_snapshot={'week_ending': '2026-10-30'})
        WeeklyIndustryReport.objects.create(week_ending=date(2026, 11, 13), status='failed', data_snapshot={})

    def server(self):
        from mcp_servers.site_tools import SiteToolsServer
        return SiteToolsServer()

    def test_listings_are_active_only_and_filter_by_label_or_code(self):
        s = self.server()
        self.assertEqual(s._properties_search()['total_matches'], 2)
        gold = s._properties_search(mineral='Gold', country='Canada')
        self.assertEqual([r['slug'] for r in gold['listings']], ['red-lake-gold'])
        self.assertEqual(gold['listings'][0]['url'], '/properties/red-lake-gold')
        self.assertEqual(s._properties_search(country='CL')['returned'], 1)
        self.assertIn('error', s._properties_search(country='Atlantis'))
        self.assertFalse(s._properties_search(slug='draft-silver')['found'])

    def test_listing_detail_quotes_the_seller_and_never_returns_contact_details(self):
        detail = self.server()._properties_search(slug='red-lake-gold')['listing']
        self.assertIn('<source', detail['description'])
        self.assertIn('visible gold', detail['description'])
        self.assertNotIn('555-0100', str(detail))
        self.assertNotIn('seller@x.test', str(detail))

    def test_weekly_report_digest_section_and_date(self):
        s = self.server()
        latest = s._reports_weekly()
        self.assertEqual(latest['week_ending'], '2026-11-06')
        self.assertEqual(latest['executive_summary'], 'Gold rose.')
        self.assertEqual(len(latest['digest']['stock_movers']), 6)  # 5 rows and the "more" marker
        self.assertNotIn('ga4_top_companies', latest['sections_available'])
        movers = s._reports_weekly(section='stock movers', limit=3)
        self.assertEqual(movers['stock_movers'][-1], {'_more': 17})
        self.assertEqual(s._reports_weekly(week_ending='2026-11-01')['week_ending'], '2026-10-30')
        self.assertFalse(s._reports_weekly(section='ga4_top_companies')['found'])

    def test_events_merge_both_kinds_in_date_order_and_skip_the_past_and_far(self):
        out = self.server()._events_upcoming()
        self.assertEqual([e['title'] for e in out['events']], ['Q3 webinar', 'PDAC booth'])
        hosted = out['events'][0]
        self.assertEqual(hosted['speakers'], [{'name': 'Ada Prospect', 'title': 'CEO'}])
        self.assertRegex(hosted['url'], rf'^/companies/{self.company.id}(-[\w-]+)?/events/\d+$')
        self.assertTrue(out['events'][1]['url'].endswith('?tab=events'))
        self.assertEqual(self.server()._events_upcoming(company='GLD', days=15)['returned'], 1)
        self.assertEqual(self.server()._events_upcoming(days=365)['returned'], 3)
        # The window is capped at a year.
        self.assertEqual(self.server()._events_upcoming(days=5000)['days_ahead'], 365)


class RegistryTests(SimpleTestCase):
    def test_new_tools_are_chat_tools_on_the_site_server(self):
        from mcp_servers.tool_registry import ToolRegistry, get_registry
        reg = get_registry()
        for name in ('properties_search', 'reports_weekly', 'events_upcoming'):
            self.assertTrue(reg.is_chat_tool(name), name)
            self.assertEqual(ToolRegistry.server_for(name), 'site', name)
            self.assertIsNotNone(reg.get_tool_schema(name), name)


class IndexAndFinancingDetailTests(TestCase):
    def test_constituents_carry_recent_public_changes_without_member_lists(self):
        from core.models import IndexEvent
        from core.models.indexes import ensure_definitions
        from mcp_servers.indexes_tools import IndexesToolsServer
        idx = ensure_definitions()[0]
        IndexEvent.objects.create(index=idx, date=date(2026, 3, 2), kind='base', detail={'members': [1, 2]})
        IndexEvent.objects.create(index=idx, date=date(2026, 11, 3), kind='hold', detail={})
        IndexEvent.objects.create(index=idx, date=date(2026, 11, 13), kind='proposal',
                                  detail={'adds': ['Gold Corp'], 'drops': [], 'members': [1, 2, 3],
                                          'reference_date': '2026-11-13'})
        changes = IndexesToolsServer._recent_changes(idx)
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0]['kind'], 'Reconstitution proposal')
        self.assertEqual(changes[0]['detail']['adds'], ['Gold Corp'])
        self.assertNotIn('members', changes[0]['detail'])

    def test_financing_tools_list_each_security_class(self):
        from core.models import Company, Financing, FinancingStructure
        from mcp_servers.financial_data import FinancialDataServer
        from mcp_servers.socrates_tools import SocratesToolsServer
        c = Company.objects.create(name='Flow Corp', ticker_symbol='FLW', exchange='tsxv', is_active=True,
                                   status='public')
        f = Financing.objects.create(company=c, financing_type='private_placement', status='open',
                                     announced_date=date(2026, 11, 1), amount_raised_usd=Decimal('2000000'))
        FinancingStructure.objects.create(financing=f, kind='wc_shares', amount=Decimal('1000000'),
                                          price=Decimal('0.10'), securities_count=10_000_000, sort_order=0)
        FinancingStructure.objects.create(financing=f, kind='ft_units', amount=Decimal('1000000'),
                                          price=Decimal('0.12'), warrants_per_unit=Decimal('0.5'),
                                          warrant_strike_price=Decimal('0.20'),
                                          warrant_expiry_date=date(2028, 11, 1), sort_order=1)
        row = FinancialDataServer()._list_financings(company_name='Flow Corp')['financings'][0]
        self.assertFalse(row['is_closed'])
        self.assertEqual([s['kind'] for s in row['structures']], ['Working Capital Shares', 'Flow-Through Units'])
        self.assertEqual(row['structures'][1]['warrant_expiry'], '2028-11-01')
        dossier_row = SocratesToolsServer._financing_row(f)
        self.assertEqual(dossier_row['structures'][1]['price'], 0.12)


class SocratesLinkTests(TestCase):
    """Phase 3 (2026-11-07): answers link the tools that show the same data,
    with the filters the answer used, every link tagged via=socrates; a
    company's dossier gets a Watch button the reader presses."""

    @classmethod
    def setUpTestData(cls):
        from core.models import Company
        cls.a = Company.objects.create(name='Alpha Gold', ticker_symbol='AG', exchange='tsxv', is_active=True,
                                       status='public')
        cls.b = Company.objects.create(name='Beta Copper', ticker_symbol='BC', exchange='tsxv', is_active=True,
                                       status='public')

    def links(self, tool, result):
        from claude_integration.socrates import tool_links
        rows = tool_links(tool, result)
        for r in rows:
            self.assertIn('via=socrates', r['url'])
        return {r['title']: r['url'] for r in rows}

    def test_dossier_links_every_tool_the_profile_offers(self):
        urls = self.links('company_dossier', {
            'found': True, 'company_id': self.a.id, 'company': 'Alpha Gold',
            'financings': {'total_on_file': 2}, 'resources': {'gold_oz': 1.0},
            'documents': {'technical_reports': 3}, 'insiders': {'filings_on_record': 4}})
        self.assertEqual(urls['Peer Comparison: Alpha Gold'],
                         f'/investor-tools/peer-comparison?company_id={self.a.id}&via=socrates')
        for title in ('Dilution Tracker: Alpha Gold', 'Warrant Radar: Alpha Gold', 'Resource Growth: Alpha Gold',
                      'Due Diligence: Alpha Gold', 'Insider Placement Tracker'):
            self.assertIn(title, urls)
        bare = self.links('company_dossier', {'found': True, 'company_id': self.a.id, 'company': 'Alpha Gold'})
        self.assertEqual(list(bare), ['Peer Comparison: Alpha Gold'])

    def test_single_company_insights_resolve_the_company_by_name(self):
        urls = self.links('insights_unusual_activity', {'found': True, 'company': 'Beta Copper'})
        self.assertEqual(urls, {'Unusual Activity: Beta Copper':
                                f'/investor-tools/unusual-activity?company_id={self.b.id}&via=socrates'})
        urls = self.links('insights_catalyst_impact', {'company': 'Alpha Gold', 'by_catalyst_type': [{}]})
        self.assertIn('Catalyst Impact: Alpha Gold', urls)
        self.assertEqual(self.links('insights_catalyst_impact', {'company': 'Alpha Gold', 'by_catalyst_type': []}), {})

    def test_comparison_and_screen_open_with_their_companies(self):
        urls = self.links('insights_compare_stock_performance', {
            'window_days': 200, 'results': [{'company': 'Alpha Gold'}, {'company': 'Beta Copper'},
                                            {'company': 'Unknown Co'}]})
        self.assertEqual(urls['Stock Comparator: these 2 companies'],
                         f'/investor-tools/stock-comparator?company_ids={self.a.id},{self.b.id}&days=180&via=socrates')
        urls = self.links('screen_companies', {'found': True, 'rows': [
            {'company_id': self.a.id}, {'company_id': self.b.id}]})
        self.assertEqual(urls['Portfolio X-Ray: these 2 companies'],
                         f'/investor-tools/portfolio-xray?company_ids={self.a.id},{self.b.id}&via=socrates')
        self.assertEqual(self.links('screen_companies', {'found': True, 'rows': [{'company_id': self.a.id}]}), {})

    def test_market_wide_tools_carry_their_window_and_filter(self):
        urls = self.links('insights_capital_flow', {'found': True, 'window_days': 365, 'commodity_filter': 'gold'})
        self.assertEqual(urls['Financing Flow'], '/investor-tools/financing-flow?months=12&commodity=gold&via=socrates')
        urls = self.links('insiders_recent_buying', {'days': 75, 'exchange': 'all'})
        self.assertEqual(urls['Insider Activity board'], '/insiders?days=90&via=socrates')
        self.assertEqual(urls['Insider Placement Tracker'], '/investor-tools/insider-placements?via=socrates')
        urls = self.links('insiders_recent_buying', {'days': 30, 'exchange': 'tsxv'})
        self.assertEqual(urls['Insider Activity board'], '/insiders?days=30&exchange=tsxv&via=socrates')

    def test_dossier_gets_a_watch_button_and_it_survives_the_merge(self):
        from claude_integration.socrates import extract_sources, merge_sources
        rows = extract_sources('company_dossier', {}, {'found': True, 'company_id': self.a.id, 'company': 'Alpha Gold'})
        action = [r for r in rows if r['kind'] == 'action']
        self.assertEqual(len(action), 1)
        self.assertEqual((action[0]['action'], action[0]['company_id'], action[0]['url']), ('watch', self.a.id, None))
        merged = merge_sources([rows, rows])
        self.assertEqual(len([r for r in merged if r['kind'] == 'action']), 1)
        self.assertEqual(extract_sources('news_search', {}, {'found': True, 'results': []}), [])
