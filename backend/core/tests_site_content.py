"""Phase 2 of the Socrates access plan (2026-11-07): the site's written pages
and the glossary's expanded text reach the assistant, three read-only tools
(listings, the weekly report, events), index changes and financing
structures in the existing tools."""

from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

import requests
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from rest_framework.test import APIClient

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

    def test_a_renamed_tool_pages_title_is_both_names(self):
        # The h1 of a tool renamed on 2026-12-04: the new name, then the
        # literal one on a second line. The guide's title carries both, so a
        # search by either finds the page.
        html = TOOL_PAGE.replace(
            '<h1>Dilution Tracker</h1>',
            '<h1>Can I Actually Sell?<span class="block">Liquidity &amp; Days to Exit</span></h1>')
        data = ig.extract_guide(html, 'https://x.test/investor-tools/liquidity-screener', marked=True)
        self.assertEqual(data['title'], 'Can I Actually Sell? (Liquidity & Days to Exit)')
        # A heading in one part, or in several of its own, is joined as before.
        plain = ig.extract_guide(TOOL_PAGE.replace('<h1>Dilution Tracker</h1>', '<h1>A <em>fine</em> title</h1>'),
                                 'https://x.test/p', marked=True)
        self.assertEqual(plain['title'], 'A fine title')
        two = ig.extract_guide(TOOL_PAGE.replace('<h1>Dilution Tracker</h1>', '<h1>Gold <em>explained</em></h1>'),
                               'https://x.test/p', marked=True)
        self.assertEqual(two['title'], 'Gold explained')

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
                                 'dryLine': 'A dry aside.',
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
        # The dry sentence is its own field, not part of any other.
        self.assertEqual(mr.dry_line, 'A dry aside.')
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
        # No dry sentence on file: no key; with one, under its own key.
        self.assertNotIn('dry_line', results[0])
        GlossaryTerm.objects.filter(term='PEA').update(dry_line='A question asked in the form of an answer.')
        again = GlossaryServer()._search_glossary({'term': 'PEA'})['results'][0]
        self.assertEqual(again['dry_line'], 'A question asked in the form of an answer.')
        self.assertEqual(again['definition'], 'Preliminary economic assessment.')

    def test_the_three_terms_the_dry_lines_needed_are_seeded(self):
        from core.models import GlossaryTerm
        rows = {t.term: t for t in GlossaryTerm.objects.filter(
            term__in=['Fully Funded', 'Up To (Placement)', 'Strategic Investor'])}
        self.assertEqual(sorted(rows), ['Fully Funded', 'Strategic Investor', 'Up To (Placement)'])
        self.assertTrue(all(t.category == 'finance' and t.definition for t in rows.values()))
        from core.glossary_links import term_anchor
        self.assertEqual({term_anchor(t) for t in rows},
                         {'fully-funded', 'up-to-placement', 'strategic-investor'})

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

    def test_a_list_of_financings_links_each_rounds_release(self):
        from claude_integration.socrates import extract_sources
        rows = extract_sources('financial_list_financings', {}, {'financings': [
            {'company': 'Flow Corp', 'company_id': 7, 'type': 'private_placement', 'announced_date': '2026-11-04',
             'closing_date': None, 'press_release_url': 'https://flow.test/news/placement'},
            {'company': 'No Link Corp', 'company_id': 8, 'type': 'bought_deal', 'announced_date': '2026-11-02',
             'press_release_url': None},
            # A row the tier gate cut to company and type carries no address.
            {'company': 'Locked Corp', 'type': 'private_placement', 'is_closed': False, 'is_locked': True,
             'announced_date': None, 'press_release_url': None},
        ]})
        self.assertEqual([(r['kind'], r['title'], r['url'], r['date']) for r in rows],
                         [('release', 'Flow Corp: private placement', 'https://flow.test/news/placement', '2026-11-04')])

    def test_a_long_list_of_financings_links_the_first_eight(self):
        from claude_integration.socrates import extract_sources
        rows = extract_sources('financial_list_financings', {}, {'financings': [
            {'company': f'Corp {i}', 'type': 'private_placement', 'announced_date': '2026-11-04',
             'press_release_url': f'https://x.test/{i}'} for i in range(22)]})
        self.assertEqual([r['url'] for r in rows], [f'https://x.test/{i}' for i in range(8)])

    def test_price_movers_link_the_top_of_each_list(self):
        from claude_integration.socrates import extract_sources
        def mover(i, pct):
            return {'company': f'Mover {i}', 'company_id': i, 'url': f'/companies/{i}-mover-{i}',
                    'ticker': f'M{i}.TSXV', 'change_percent': pct}
        rows = extract_sources('financial_top_movers', {'days': 30}, {
            'period': '30 days', 'total_companies_analyzed': 300,
            'top_gainers': [mover(i, 50.0 - i) for i in range(1, 7)],
            'top_losers': [mover(i, -40.0 + i) for i in range(11, 13)] + [{'company': 'No Page', 'change_percent': -5.0}]})
        self.assertEqual([r['title'] for r in rows], ['Mover 1', 'Mover 2', 'Mover 3', 'Mover 4', 'Mover 11', 'Mover 12'])
        self.assertEqual((rows[0]['kind'], rows[0]['url'], rows[0]['subtitle']),
                         ('company', '/companies/1-mover-1', 'M1.TSXV · +49.0% in 30 days'))
        self.assertEqual(rows[4]['subtitle'], 'M11.TSXV · -29.0% in 30 days')

    def test_peer_valuation_links_the_companies_it_ranks(self):
        from claude_integration.socrates import extract_sources
        rows = extract_sources('insights_peer_valuation', {'commodity': 'gold'}, {'found': True, 'results': [
            {'company': 'Cheap Gold', 'company_id': 3, 'url': '/companies/3-cheap-gold', 'ticker': 'CHP.TSXV',
             'market_cap_per_oz': 6.76},
            {'company': 'No Page Gold', 'ticker': 'NP.TSXV', 'market_cap_per_oz': 10.0}]})
        self.assertEqual([(r['kind'], r['title'], r['url'], r['subtitle']) for r in rows],
                         [('company', 'Cheap Gold', '/companies/3-cheap-gold', 'CHP.TSXV · US$6.76 per ounce')])

    def test_a_person_known_only_from_sedi_links_the_insiders_tab(self):
        from claude_integration.socrates import extract_sources
        rows = extract_sources('people_search_person', {'name': 'Jared Saunders'}, {
            'found': True, 'roles': [], 'releases': [], 'releases_total': 0,
            'insider': {'filings': 13, 'latest': [], 'companies': [
                {'company_id': 38, 'company': 'New Found Gold Corp', 'ticker': 'NFGC', 'filings': 13,
                 'url': '/companies/38-new-found-gold-corp?tab=insiders'}]}})
        self.assertEqual([(r['kind'], r['title'], r['url'], r['subtitle']) for r in rows],
                         [('insiders', 'New Found Gold Corp insider filings (SEDI)',
                           '/companies/38-new-found-gold-corp?tab=insiders', 'NFGC · 13 filings')])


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
                    'attention': [{'company': 'Y'}],
                    'financings': {'count': 2, 'items': [{'company': 'Above', 'discount_pct': 18.8},
                                                         {'company': 'Below', 'discount_pct': -12.5}]}}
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

    def test_round_price_against_the_market_is_named_for_what_it_is(self):
        # Stored as discount_pct, positive for a premium: three premiums were
        # read as discounts on 2026-11-27.
        s = self.server()
        for out, rows in ((s._reports_weekly(), lambda o: o['digest']['financings']['items']),
                          (s._reports_weekly(section='financings'), lambda o: o['financings']['items'])):
            self.assertEqual([r['price_vs_market_pct'] for r in rows(out)], [18.8, -12.5])
            self.assertNotIn('discount_pct', str(out))
            self.assertIn('positive a premium', out['note'])
        self.assertNotIn('premium', s._reports_weekly(section='stock movers').get('note', ''))
        from core.models import WeeklyIndustryReport
        stored = WeeklyIndustryReport.objects.get(week_ending=date(2026, 11, 6)).data_snapshot
        self.assertEqual(stored['financings']['items'][0]['discount_pct'], 18.8)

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
                                     announced_date=date(2026, 11, 1), amount_raised_usd=Decimal('2000000'),
                                     press_release_url='https://flow.test/news/placement')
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
        # The round's release, which the Evidence panel links.
        self.assertEqual(row['press_release_url'], 'https://flow.test/news/placement')
        dossier_row = SocratesToolsServer._financing_row(f)
        self.assertEqual(dossier_row['structures'][1]['price'], 0.12)

    def test_a_round_sold_in_two_classes_counts_both_in_the_dilution_history(self):
        from core.models import Company, Financing, FinancingStructure
        from mcp_servers.insights_tools import InsightsToolsServer
        cache.clear()
        c = Company.objects.create(name='Two Class Corp', ticker_symbol='TCC', exchange='tsxv', is_active=True,
                                   status='public', shares_outstanding=100_000_000)
        f = Financing.objects.create(company=c, financing_type='private_placement', status='closed', is_closed=True,
                                     announced_date=date(2024, 4, 24), closing_date=date(2024, 6, 20),
                                     amount_raised_usd=Decimal('4130460'))
        FinancingStructure.objects.create(financing=f, kind='wc_units', amount=Decimal('2046759.96'),
                                          price=Decimal('0.12'), securities_count=17_056_333,
                                          warrants_per_unit=Decimal('1'), warrant_strike_price=Decimal('0.18'),
                                          warrant_expiry_date=date(2026, 6, 6), sort_order=0)
        FinancingStructure.objects.create(financing=f, kind='ft_shares', amount=Decimal('2083699.95'),
                                          price=Decimal('0.15'), securities_count=13_891_333, sort_order=1)
        f.sync_legacy_columns()
        # The flat column is the first class alone; the round issued both.
        self.assertEqual((f.shares_issued, f.securities_issued), (17_056_333, 30_947_666))
        # A round with no structure keeps its own figure.
        exercise = Financing.objects.create(company=c, financing_type='warrant_exercise', status='closed',
                                            is_closed=True, announced_date=date(2025, 1, 10),
                                            amount_raised_usd=Decimal('500000'), shares_issued=5_000_000)
        self.assertEqual(exercise.securities_issued, 5_000_000)

        tool = InsightsToolsServer()._dilution_history({'company_name': 'Two Class Corp'})
        self.assertEqual([r['shares_issued'] for r in tool['financings']], [30_947_666, 5_000_000])
        self.assertEqual((tool['total_shares_issued_via_financings'], tool['issued_shares_pct_of_current']),
                         (35_947_666, 35.9))

        # The Dilution Tracker page reads the same table: the same figures.
        user = get_user_model().objects.create_superuser(username='owner-dil', email='o@example.com',
                                                         password='a-long-password-1')
        client = APIClient()
        client.force_authenticate(user)
        page = client.get('/api/tools/dilution-tracker/', {'company_id': c.id}).json()
        self.assertEqual([r['shares_issued'] for r in page['financings']], [30_947_666, 5_000_000])
        self.assertEqual([r['cumulative_shares'] for r in page['financings']], [30_947_666, 35_947_666])
        self.assertEqual((page['summary']['total_shares_issued'], page['summary']['issued_shares_pct_of_current']),
                         (35_947_666, 35.9))

    def test_rounds_before_a_consolidation_count_in_todays_shares(self):
        # Strike Point Gold: two placements before its 10:1 of 2026-10-05
        # read as 123% of today's shares outstanding.
        from core.models import Company, Financing, StockPrice
        from mcp_servers.insights_tools import InsightsToolsServer
        cache.clear()
        c = Company.objects.create(name='Consolidated Corp', ticker_symbol='CNS', exchange='tsxv', is_active=True,
                                   status='public', shares_outstanding=10_000_000)
        # The history before the consolidation is restated into new shares.
        for d, close, src in ((date(2026, 3, 2), '0.50', 'Stockwatch (split-adj 10:1 to 2026-10-02)'),
                              (date(2026, 9, 9), '2.00', 'Stockwatch (split-adj 10:1 to 2026-10-02)'),
                              (date(2026, 10, 2), '2.00', 'Stockwatch (split-adj 10:1 to 2026-10-02)'),
                              (date(2026, 10, 6), '1.90', 'Stockwatch')):
            StockPrice.objects.create(company=c, date=d, open_price=Decimal(close), high_price=Decimal(close),
                                      low_price=Decimal(close), close_price=Decimal(close), volume=1000, source=src)
        # A placement in old shares at C$0.05; subscription receipts dated
        # before the consolidation but sold in new shares at C$2.00 (Strike
        # Point's of 2026-09-09); a round after it; and one with no price,
        # which the date alone decides.
        for day, count, price in ((date(2026, 3, 2), 60_000_000, '0.05'), (date(2026, 9, 9), 5_000_000, '2.00'),
                                  (date(2026, 9, 10), 2_000_000, None), (date(2026, 11, 2), 1_000_000, '1.90')):
            Financing.objects.create(company=c, financing_type='private_placement', status='closed', is_closed=True,
                                     announced_date=day, closing_date=day, amount_raised_usd=Decimal('100000'),
                                     shares_issued=count, price_per_share=Decimal(price) if price else None)
        tool = InsightsToolsServer()._dilution_history({'company_name': 'Consolidated Corp'})
        self.assertEqual([(r['shares_issued'], r['shares_in_current_terms']) for r in tool['financings']],
                         [(60_000_000, 6_000_000), (5_000_000, 5_000_000), (2_000_000, 200_000),
                          (1_000_000, 1_000_000)])
        self.assertEqual((tool['total_shares_issued_via_financings'], tool['issued_shares_pct_of_current']),
                         (12_200_000, 122.0))
        self.assertEqual(tool['consolidations'], [{'ratio': '10:1', 'last_old_share_day': '2026-10-02'}])
        user = get_user_model().objects.create_superuser(username='owner-dil2', email='o2@example.com',
                                                         password='a-long-password-1')
        client = APIClient()
        client.force_authenticate(user)
        page = client.get('/api/tools/dilution-tracker/', {'company_id': c.id}).json()
        # The first three rows (the tier gate redacts the rest for a free reader).
        self.assertEqual([r['shares_issued'] for r in page['financings'][:3]], [60_000_000, 5_000_000, 2_000_000])
        self.assertEqual([r['cumulative_shares'] for r in page['financings'][:3]],
                         [6_000_000, 11_000_000, 11_200_000])
        self.assertEqual(page['summary']['issued_shares_pct_of_current'], 122.0)

    def test_a_consolidation_recorded_without_a_price_marker_counts_too(self):
        # Sunday Lake Gold: fix_listing wrote Yahoo's already-restated
        # history, so its 20:1 of 2026-10-19 left no marker and two rounds
        # before it read 788.5% of today's shares.
        from core.models import Company, Financing, ShareConsolidation, StockPrice
        from core.share_terms import consolidations
        from mcp_servers.insights_tools import InsightsToolsServer
        cache.clear()
        c = Company.objects.create(name='Restated Corp', ticker_symbol='RST', exchange='tsxv', is_active=True,
                                   status='public', shares_outstanding=10_000_000)
        for d, close in ((date(2026, 3, 2), '1.00'), (date(2026, 10, 16), '1.00'), (date(2026, 10, 19), '0.95')):
            StockPrice.objects.create(company=c, date=d, open_price=Decimal(close), high_price=Decimal(close),
                                      low_price=Decimal(close), close_price=Decimal(close), volume=1000,
                                      source='Yahoo')
        Financing.objects.create(company=c, financing_type='private_placement', status='closed', is_closed=True,
                                 announced_date=date(2026, 3, 2), closing_date=date(2026, 3, 2),
                                 amount_raised_usd=Decimal('2000000'), shares_issued=40_000_000,
                                 price_per_share=Decimal('0.05'))
        tool = InsightsToolsServer()._dilution_history({'company_name': 'Restated Corp'})
        self.assertEqual(tool['financings'][0]['shares_in_current_terms'], 40_000_000)
        ShareConsolidation.objects.create(company=c, old_shares=Decimal('20'), new_shares=Decimal('1'),
                                          last_old_day=date(2026, 10, 16), source='release')
        tool = InsightsToolsServer()._dilution_history({'company_name': 'Restated Corp'})
        self.assertEqual(tool['financings'][0]['shares_in_current_terms'], 2_000_000)
        self.assertEqual(tool['issued_shares_pct_of_current'], 20.0)
        self.assertEqual(tool['consolidations'], [{'ratio': '20:1', 'last_old_share_day': '2026-10-16'}])
        # The same event as a price-row marker a few days off is counted once.
        StockPrice.objects.filter(company=c, date__lte=date(2026, 10, 16)).update(
            source='Yahoo (split-adj 20:1 to 2026-10-14)')
        self.assertEqual(consolidations([c.id])[c.id], [(Decimal('20'), Decimal('1'), date(2026, 10, 14))])

    def test_a_consolidation_release_in_a_yahoo_history_is_named_until_recorded(self):
        from core.models import Company, NewsRelease, ShareConsolidation
        from core.share_terms import unrecorded_consolidation_releases
        c = Company.objects.create(name='Unrecorded Corp', ticker_symbol='UNR', exchange='tsxv', is_active=True,
                                   status='public')
        for i, (day, title) in enumerate(((date(2026, 2, 12), 'Unrecorded Announces Share Consolidation'),
                                          (date(2026, 5, 12), 'Unrecorded Consolidates District-Scale Position'),
                                          (date(2026, 6, 1), 'Unrecorded Completes 10 to 1 Consolidation'))):
            NewsRelease.objects.create(company=c, title=title, url=f'https://unrecorded.example/{i}',
                                       release_date=day)
        found = unrecorded_consolidation_releases(c.id, date(2026, 1, 1), date(2026, 11, 27))
        self.assertEqual([t for _id, _d, t in found], ['Unrecorded Announces Share Consolidation',
                                                       'Unrecorded Completes 10 to 1 Consolidation'])
        self.assertEqual(unrecorded_consolidation_releases(c.id, date(2026, 7, 1), date(2026, 11, 27)), [])
        ShareConsolidation.objects.create(company=c, old_shares=Decimal('10'), last_old_day=date(2026, 5, 29))
        self.assertEqual(unrecorded_consolidation_releases(c.id, date(2026, 1, 1), date(2026, 11, 27)), [])

    def test_a_called_off_consolidation_and_a_decimal_range_are_not_named(self):
        """Goliath, 2026-12-05: a proposal the board did not proceed with and
        "0.85 Km2 To 1.17 Km2" held its receipt and its marks."""
        from core.models import Company, NewsRelease
        from core.share_terms import consolidation_headlines, unrecorded_consolidation_releases
        rows = [
            (1, date(2024, 9, 18), 'Upsizes Placement As Investor Increases Share Purchase From 1,000,000 To 1,100,000'),
            (2, date(2025, 12, 16), 'Goliath Resources Proposes Potential Share Consolidation'),
            (3, date(2026, 1, 15), 'Announces Results of Shareholder Meeting, BOD Exercised Its Discretion Not To '
                                   'Proceed With Consolidation'),
            (4, date(2026, 8, 24), 'Drilling Expands Golden Gate Zone From 0.85 Km2 To 1.17 Km2'),
        ]
        self.assertEqual(consolidation_headlines(rows), [])
        # Without the later headline the proposal stands; one made after it does too.
        self.assertEqual([r[0] for r in consolidation_headlines(rows[:2])], [2])
        later = rows + [(5, date(2026, 10, 1), 'Announces 5 for 1 Share Consolidation')]
        self.assertEqual([r[0] for r in consolidation_headlines(later)], [5])
        self.assertEqual([r[0] for r in consolidation_headlines(
            [(6, date(2024, 8, 1), 'Proposed 10-for-1 Consolidation'),
             (7, date(2024, 8, 8), 'Update: Consolidation Cancelled; Property Purchase to Proceed')])], [])
        # Whole-number ratios still count, whatever joins them.
        for title in ('Completes 10 to 1 Consolidation', 'Announces 3-for-one Rollback', 'Reverse Stock Split'):
            self.assertEqual(len(consolidation_headlines([(8, date(2026, 1, 1), title)])), 1, title)
        # "Consolidation" alone after an effective date or a completion, not a
        # land package (2026-12-08).
        for title, n in (('Vizsla Copper Announces Effective Date for Consolidation and Upsize of Placement', 1),
                         ('Transpacific Completes Consolidation and Name Change', 1),
                         ('Triumph Gold Announces Consolidation of Share Capital', 1),
                         ('Aztec Completes Consolidation of Tombstone Gold-Silver District Land Package', 0),
                         ('Fury Completes Consolidation of Interests at Eleonore South Gold Project', 0),
                         ('Renegade Gold Expands Red Lake Land Package; consolidated land position', 0)):
            self.assertEqual(len(consolidation_headlines([(9, date(2026, 1, 1), title)])), n, title)

        c = Company.objects.create(name='Called Off Corp', ticker_symbol='COC', exchange='tsxv', is_active=True,
                                   status='public')
        for rid, day, title in rows:
            NewsRelease.objects.create(company=c, title=title, url=f'https://calledoff.example/{rid}',
                                       release_date=day)
        self.assertEqual(unrecorded_consolidation_releases(c.id, date(2024, 1, 1), date(2026, 12, 5)), [])

    def test_live_warrant_classes_count_every_unit_class(self):
        """The Dilution Tracker and Socrates' dilution history read the flat
        columns (the first unit class) until 2026-12-05."""
        from core.models import Company
        from core.views.warrant_radar import live_warrant_terms
        from mcp_servers.insights_tools import InsightsToolsServer
        cache.clear()
        today = timezone.now().date()
        later, lapsed = today + timedelta(days=300), today - timedelta(days=30)
        c = Company.objects.create(name='Tranche Corp', ticker_symbol='TRC', exchange='tsxv', is_active=True,
                                   status='public', shares_outstanding=100_000_000)
        # Two unit classes, both live: two tranches, as the radar lists them.
        both = self._round(c, [('wc_units', 10_000_000, '0.10'), ('ft_units', 5_000_000, '0.12')],
                           today - timedelta(days=60), '1600000', later)
        # The first class has lapsed, the second has not.
        second = self._round(c, [('wc_units', 4_000_000, '0.10'), ('ft_units', 2_000_000, '0.12')],
                             today - timedelta(days=400), '640000', lapsed)
        second.structures.filter(kind='ft_units').update(warrant_expiry_date=later,
                                                         warrant_strike_price=Decimal('0.20'))
        # Shares only, and a round whose warrants have all lapsed.
        shares = self._round(c, [('ft_shares', 1_000_000, '0.25')], today - timedelta(days=90), '250000')
        gone = self._round(c, [('wc_units', 3_000_000, '0.10')], today - timedelta(days=800), '300000', lapsed)

        self.assertEqual(len(live_warrant_terms(both, today)), 2)
        self.assertEqual(live_warrant_terms(second, today), [(Decimal('0.20'), later)])
        self.assertEqual(live_warrant_terms(shares, today), [])
        self.assertEqual(live_warrant_terms(gone, today), [])

        tool = InsightsToolsServer()._dilution_history({'company_name': 'Tranche Corp'})
        self.assertEqual(tool['active_warrant_tranches'], 3)
        by_day = {r['announced_date']: r for r in tool['financings']}
        row = by_day[second.announced_date.isoformat()]
        self.assertTrue(row['warrant_still_outstanding'])
        self.assertEqual((row['warrant_strike_price'], row['warrant_expiry_date']), (0.2, later.isoformat()))
        self.assertFalse(by_day[gone.announced_date.isoformat()]['warrant_still_outstanding'])

        user = get_user_model().objects.create_superuser(username='owner-lw', email='lw@example.com',
                                                         password='a-long-password-1')
        client = APIClient()
        client.force_authenticate(user)
        data = client.get('/api/tools/dilution-tracker/', {'company_id': c.id}).json()
        self.assertEqual(data['summary']['active_warrant_tranches'], 3)
        rows = {r['id']: r for r in data['financings']}
        self.assertTrue(rows[second.id]['warrant_active'])
        self.assertEqual((rows[second.id]['warrant_strike_price'], rows[second.id]['warrant_expiry_date']),
                         (0.2, later.isoformat()))
        # The newest round is past the free rows for this reader (tier_gated);
        # the summary above counts its two classes all the same.
        self.assertFalse(rows[gone.id]['warrant_active'])
        self.assertFalse(rows[shares.id]['warrant_active'])
        self.assertTrue(by_day[both.announced_date.isoformat()]['warrant_still_outstanding'])
        self.assertEqual(by_day[both.announced_date.isoformat()]['live_warrant_classes'], 2)

    def _round(self, company, classes, announced, amount, expiry=None, strike='0.15'):
        """A closed placement sold in `classes`: (kind, count, price) each."""
        from core.models import Financing, FinancingStructure
        f = Financing.objects.create(company=company, financing_type='private_placement', status='closed',
                                     is_closed=True, announced_date=announced, closing_date=announced,
                                     amount_raised_usd=Decimal(amount))
        for i, (kind, count, price) in enumerate(classes):
            units = kind in FinancingStructure.UNIT_KINDS
            FinancingStructure.objects.create(
                financing=f, kind=kind, amount=(Decimal(count) * Decimal(price)).quantize(Decimal('0.01')),
                price=Decimal(price), securities_count=count, sort_order=i,
                warrants_per_unit=Decimal('1') if units else None,
                warrant_strike_price=Decimal(strike) if units else None,
                warrant_expiry_date=expiry if units else None)
        f.sync_legacy_columns()
        return f

    def test_the_warrant_radar_counts_every_unit_class_and_no_share_class(self):
        from core.models import Company
        cache.clear()
        expiry = timezone.now().date() + timedelta(days=200)
        today = timezone.now().date()

        def company(name):
            return Company.objects.create(name=name, ticker_symbol=name[:3].upper(), exchange='tsxv', is_active=True,
                                          status='public', shares_outstanding=100_000_000)

        # Units beside flow-through units: both classes carry warrants.
        both = self._round(company('Both Units Corp'), [('wc_units', 10_000_000, '0.10'), ('ft_units', 5_000_000, '0.12')],
                           today, '1600000', expiry)
        # Flow-through shares first, units second: the flat column is the share class.
        mixed = self._round(company('Shares First Corp'), [('ft_shares', 4_000_000, '0.25'), ('wc_units', 6_000_000, '0.20')],
                            today, '2200000', expiry)
        self.assertEqual((both.shares_issued, both.warrant_units), (10_000_000, 15_000_000))
        self.assertEqual((mixed.shares_issued, mixed.warrant_units), (4_000_000, 6_000_000))
        # A class whose count contradicts its own amount and price is still a parse error.
        bad = self._round(company('Bad Count Corp'), [('wc_units', 1_000_000, '0.10')], today, '100000', expiry)
        bad.structures.update(securities_count=101_000_000)
        bad.sync_legacy_columns()

        user = get_user_model().objects.create_superuser(username='owner-wr', email='w@example.com',
                                                         password='a-long-password-1')
        client = APIClient()
        client.force_authenticate(user)
        data = client.get('/api/tools/warrant-radar/', {'coverage': '1'}).json()
        units = {}
        for t in data['tranches']:
            units[t['financing_id']] = units.get(t['financing_id'], 0) + t['units_issued']
        # Neither two-class round is dropped as implausible, and each counts its unit classes.
        self.assertEqual(units, {both.id: 15_000_000, mixed.id: 6_000_000})
        self.assertEqual(data['summary']['excluded_implausible'], 1)
        self.assertEqual(data['summary']['est_warrants'], 21_000_000)
        # Each unit class is a tranche of its own, keyed apart.
        keys = [t['tranche_key'] for t in data['tranches']]
        self.assertEqual(len(keys), 3)
        self.assertEqual(len(set(keys)), 3)

    def test_the_warrant_radar_reads_each_class_ratio_and_strike(self):
        # Until 2026-11-28 every round was half a warrant per unit at its
        # first class's strike; 222 of 302 live classes carry a full warrant.
        from core.models import Company, FinancingStructure
        cache.clear()
        today = timezone.now().date()
        expiry = today + timedelta(days=300)
        c = Company.objects.create(name='Ratio Corp', ticker_symbol='RAT', exchange='tsxv', is_active=True,
                                   status='public', shares_outstanding=100_000_000)
        f = self._round(c, [('wc_units', 10_000_000, '0.10'), ('ft_units', 4_000_000, '0.125')],
                        today, '1500000', expiry, strike='0.15')
        FinancingStructure.objects.filter(financing=f, kind='ft_units').update(
            warrants_per_unit=Decimal('0.5'), warrant_strike_price=Decimal('0.20'))
        user = get_user_model().objects.create_superuser(username='owner-wr2', email='w2@example.com',
                                                         password='a-long-password-1')
        client = APIClient()
        client.force_authenticate(user)
        data = client.get('/api/tools/warrant-radar/', {'company_id': c.id}).json()
        rows = sorted((t['units_issued'], t['warrants_per_unit'], t['strike_price'], t['est_warrants'],
                       t['est_proceeds'], t['ratio_on_file']) for t in data['tranches'])
        self.assertEqual(rows, [(4_000_000, 0.5, 0.2, 2_000_000, 400_000.0, True),
                                (10_000_000, 1.0, 0.15, 10_000_000, 1_500_000.0, True)])
        self.assertEqual((data['summary']['tranches_ratio_on_file'], data['summary']['tranches_ratio_assumed']),
                         (2, 0))
        # The coverage setting does not override a ratio on file.
        cache.clear()
        again = client.get('/api/tools/warrant-radar/', {'company_id': c.id, 'coverage': '0.25'}).json()
        self.assertEqual(again['summary']['est_warrants'], 12_000_000)

    def test_the_weekly_snapshot_counts_every_class_of_a_round(self):
        from core.models import Company
        from core.reports.weekly_industry import get_financings_in_window, get_warrant_radar
        week_ending = date(2026, 11, 20)
        c = Company.objects.create(name='Weekly Two Class', ticker_symbol='WTC', exchange='tsxv', is_active=True,
                                   status='public', shares_outstanding=100_000_000)
        f = self._round(c, [('wc_units', 10_000_000, '0.10'), ('ft_shares', 5_000_000, '0.12')],
                        date(2026, 11, 18), '1600000', expiry=date(2026, 12, 30), strike='0.15')
        row = next(i for i in get_financings_in_window(week_ending)['items'] if i['financing_id'] == f.id)
        # Dilution is the whole round over the shares outstanding: 15.0%, not the units' 10.0%.
        self.assertEqual((row['shares_issued'], row['dilution_pct']), (15_000_000, 15.0))
        radar = next(i for i in get_warrant_radar(week_ending)['items'] if i['financing_id'] == f.id)
        # Warrants ride on the units only: 10,000,000 at the $0.15 strike.
        self.assertEqual((radar['units_issued'], radar['est_proceeds']), (10_000_000, 1_500_000))

    def test_the_weekly_warrant_section_reads_each_class_as_the_radar_does(self):
        # Until 2026-11-28 the section took one warrant per unit at the
        # round's first strike; the radar reads each class's own terms.
        from core.models import Company, FinancingStructure
        from core.reports.weekly_industry import get_warrant_radar
        week_ending = date(2026, 11, 20)
        c = Company.objects.create(name='Weekly Ratio Corp', ticker_symbol='WRC', exchange='tsxv', is_active=True,
                                   status='public', shares_outstanding=100_000_000)
        f = self._round(c, [('wc_units', 10_000_000, '0.10'), ('ft_units', 4_000_000, '0.125')],
                        date(2026, 11, 18), '1500000', expiry=date(2027, 1, 30), strike='0.15')
        # The flow-through class: half a warrant at $0.20, expiring outside the 90 days.
        FinancingStructure.objects.filter(financing=f, kind='ft_units').update(
            warrants_per_unit=Decimal('0.5'), warrant_strike_price=Decimal('0.20'),
            warrant_expiry_date=date(2027, 6, 30))
        # A unit class with no ratio stored takes the radar's assumed half warrant.
        g = self._round(c, [('wc_units', 2_000_000, '0.10')], date(2026, 11, 18), '200000',
                        expiry=date(2026, 12, 30), strike='0.12')
        FinancingStructure.objects.filter(financing=g).update(warrants_per_unit=None)
        radar = get_warrant_radar(week_ending)
        rows = sorted((i['financing_id'], i['units_issued'], i['warrants_per_unit'], i['strike'], i['est_warrants'],
                       i['est_proceeds'], i['ratio_on_file']) for i in radar['items'])
        self.assertEqual(rows, [(f.id, 10_000_000, 1.0, 0.15, 10_000_000, 1_500_000, True),
                                (g.id, 2_000_000, 0.5, 0.12, 1_000_000, 120_000, False)])
        # The class past the horizon is outstanding, not due.
        self.assertEqual(radar['outstanding_count'], 3)
        keys = {i['tranche_key'] for i in radar['items']}
        self.assertEqual(len(keys), 2)

    def test_peer_valuation_ranks_active_companies_only_and_gives_each_its_page(self):
        from core.models import Company, Project, ResourceEstimate
        from mcp_servers.insights_tools import InsightsToolsServer

        def company(name, active):
            c = Company.objects.create(name=name, ticker_symbol=name[:3].upper(), exchange='tsxv', is_active=active,
                                       status='public', market_cap_usd=Decimal('20000000'))
            p = Project.objects.create(company=c, name=f'{name} Project', project_stage='resource',
                                       primary_commodity='gold', country='Canada')
            ResourceEstimate.objects.create(project=p, category='indicated', tonnes=1000, gold_ounces=1_000_000,
                                            report_date=date(2025, 1, 1), effective_date=date(2025, 1, 1))
            return c

        live = company('Live Gold', True)
        company('Gone Gold', False)   # inactive: its cap is whatever it was left with
        result = InsightsToolsServer()._peer_valuation({'commodity': 'gold'})
        self.assertEqual([r['company'] for r in result['results']], ['Live Gold'])
        self.assertEqual((result['results'][0]['company_id'], result['results'][0]['url']),
                         (live.id, live.profile_path))


class FinancingListWindowTests(TestCase):
    """financial_list_financings can be asked for a period and for open or
    closed rounds, newest first (2026-11-27). Its one date argument kept
    rounds with a closing date in the last year, so an open round with no
    expected closing date was never listed, and the list came in
    closing-date order cut to about 30 rows: asked for the placements of the
    past 7 days, Socrates listed 6 of the 13 on file."""

    TODAY = date(2026, 11, 27)

    @classmethod
    def setUpTestData(cls):
        from core.models import Company, Financing
        c = Company.objects.create(name='Window Corp', ticker_symbol='WIN', exchange='tsxv', is_active=True,
                                   status='public')

        def round_(label, announced, closing=None, status='announced', is_closed=False, amount='1000000', **extra):
            return Financing.objects.create(
                company=c, financing_type=extra.pop('financing_type', 'private_placement'), status=status,
                is_closed=is_closed, announced_date=cls.TODAY - timedelta(days=announced),
                closing_date=cls.TODAY + timedelta(days=closing) if closing is not None else None,
                amount_raised_usd=Decimal(amount), notes=label, **extra)

        cls.open_no_date = round_('open, no expected date', 2, amount='35000000')
        cls.open_expected = round_('open, expected in 20 days', 3, closing=20, amount='14100000')
        cls.closed_recent = round_('closed 4 days ago', 4, closing=-4, status='closed', is_closed=True)
        cls.cancelled = round_('cancelled', 5, status='cancelled')
        cls.overdue = round_('still announced past its expected date', 23, closing=-14, amount='5000000')
        cls.closed_old = round_('closed 180 days ago', 200, closing=-180, status='closed', is_closed=True,
                                amount='9000000')
        cls.open_old = round_('open for 400 days', 400, amount='3000000')
        cls.deleted = round_('deleted', 1, is_deleted=True)

    def rows(self, **params):
        from mcp_servers.financial_data import FinancialDataServer
        with mock.patch('mcp_servers.financial_data.today_et', return_value=self.TODAY):
            result = FinancialDataServer().execute_tool('financial_list_financings', params)
        self.assertNotIn('error', result, result)
        return result

    def ids(self, **params):
        from core.models import Financing
        result = self.rows(**params)
        by_day = {f.announced_date.isoformat(): f.id for f in Financing.objects.all()}
        return [by_day[r['announced_date']] for r in result['financings']]

    def test_a_week_of_announcements_newest_first_open_rounds_included(self):
        result = self.rows(announced_since='2026-11-20')
        self.assertEqual(self.ids(announced_since='2026-11-20'),
                         [self.open_no_date.id, self.open_expected.id, self.closed_recent.id, self.cancelled.id])
        self.assertEqual((result['total_count'], result['returned'], result['sort']), (4, 4, 'announced'))
        self.assertEqual(result['filters'], {'announced_since': '2026-11-20'})
        self.assertEqual(result['as_of'], '2026-11-27')
        self.assertNotIn('note', result)
        self.assertEqual(self.ids(announced_since='2026-11-20', announced_until='2026-11-24'),
                         [self.open_expected.id, self.closed_recent.id, self.cancelled.id])

    def test_open_is_not_closed_and_not_cancelled_whatever_its_dates(self):
        self.assertEqual(self.ids(status='open'),
                         [self.open_no_date.id, self.open_expected.id, self.overdue.id, self.open_old.id])
        self.assertEqual(self.ids(status='closed'), [self.closed_recent.id, self.closed_old.id])
        self.assertEqual(self.rows(status='closed')['sort'], 'closed')
        self.assertEqual(self.ids(status='cancelled'), [self.cancelled.id])

    def test_a_window_on_closings_reads_closed_rounds_only(self):
        # The overdue round's expected date and the open round's are inside
        # the window; neither has closed.
        result = self.rows(closed_since='2026-10-28')
        self.assertEqual([r['closing_date'] for r in result['financings']], ['2026-11-23'])
        self.assertEqual(result['sort'], 'closed')
        self.assertEqual(self.ids(closed_since='2026-01-01', closed_until='2026-06-30'), [self.closed_old.id])

    def test_recent_only_keeps_an_open_round_with_no_closing_date(self):
        ids = self.ids(recent_only=True)
        self.assertIn(self.open_no_date.id, ids)
        self.assertNotIn(self.open_old.id, ids)
        self.assertNotIn(self.deleted.id, ids)

    def test_sort_and_the_summary_of_every_match(self):
        result = self.rows(status='open', sort='amount', limit=2)
        self.assertEqual([r['amount_raised'] for r in result['financings']], [35000000.0, 14100000.0])
        self.assertEqual((result['total_count'], result['returned']), (4, 2))
        self.assertIn('2 more rounds match', result['note'])
        self.assertEqual(result['summary']['rounds'], 4)
        self.assertEqual(result['summary']['total_raised'], 57100000.0)

    def test_the_summary_totals_each_type_apart(self):
        # "40 open financings, roughly $988 million" (2026-11-27) was 31
        # placements of C$292.1M beside debt facilities and a base shelf.
        from core.models import Financing
        Financing.objects.create(company=self.open_no_date.company, financing_type='debt', status='announced',
                                 announced_date=self.TODAY - timedelta(days=6),
                                 amount_raised_usd=Decimal('95000000'), notes='credit facility')
        summary = self.rows(status='open')['summary']
        self.assertEqual(summary['total_raised'], 152100000.0)
        self.assertEqual(summary['by_type'], {
            'debt': {'rounds': 1, 'total_raised': 95000000.0},
            'private_placement': {'rounds': 4, 'total_raised': 57100000.0},
        })
        self.assertEqual(list(summary['by_type']), ['debt', 'private_placement'])

    def test_a_date_that_is_not_one_is_said(self):
        from mcp_servers.financial_data import FinancialDataServer
        server = FinancialDataServer()
        self.assertEqual(server.execute_tool('financial_list_financings', {'announced_since': 'last week'}),
                         {'error': 'announced_since must be YYYY-MM-DD'})
        self.assertIn('status must be', server.execute_tool('financial_list_financings', {'status': 'live'})['error'])
        self.assertIn('sort must be', server.execute_tool('financial_list_financings', {'sort': 'size'})['error'])

    def test_the_chat_client_hands_over_every_row_asked_for(self):
        """Through the client's result filter, which keeps a list to 30 rows
        unless the call asked for more: 45 rounds in a week come back as 30
        with the count of the rest, and as 45 when the call says limit 45."""
        from claude_integration.client_optimized import OptimizedClaudeClient
        from core.models import Company, Financing, FinancingStructure
        from mcp_servers.tool_registry import get_registry
        c = Company.objects.get(ticker_symbol='WIN')
        for i in range(41):
            f = Financing.objects.create(company=c, financing_type='private_placement', status='announced',
                                         announced_date=self.TODAY - timedelta(days=1),
                                         amount_raised_usd=Decimal('2000000'),
                                         press_release_url=f'https://window.test/news/{i}')
            FinancingStructure.objects.create(financing=f, kind='ft_units', amount=Decimal('2000000'),
                                              price=Decimal('0.12'), securities_count=16_666_666,
                                              warrants_per_unit=Decimal('0.5'), warrant_strike_price=Decimal('0.20'),
                                              warrant_expiry_date=date(2028, 11, 1), sort_order=0)
        client = OptimizedClaudeClient.__new__(OptimizedClaudeClient)
        client.company_id, client.user, client.user_tier = None, None, 'prospector'
        client._result_cache, client._used_tools, client._servers = {}, set(), {}
        client.registry = get_registry()
        with mock.patch('mcp_servers.financial_data.today_et', return_value=self.TODAY):
            short = client._route_tool_call('financial_list_financings', {'announced_since': '2026-11-20'})
            full = client._route_tool_call('financial_list_financings',
                                           {'announced_since': '2026-11-20', 'limit': 45})
        self.assertEqual((short['total_count'], short['returned'], len(short['financings'])), (45, 30, 30))
        self.assertIn('15 more rounds match', short['note'])
        self.assertEqual((full['returned'], len(full['financings'])), (45, 45))
        self.assertTrue(all(r.get('structures') for r in full['financings'][:41]))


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
        # A renamed tool (2026-12-04) goes by its new name; a name that is a
        # question takes the company after it with no colon.
        self.assertEqual(urls['Compared to What? Alpha Gold'],
                         f'/investor-tools/peer-comparison?company_id={self.a.id}&via=socrates')
        for title in ('Where Did All These Shares Come From? Alpha Gold', "Shares That Don't Exist Yet: Alpha Gold",
                      'Did They Find More Rock? Alpha Gold', 'Due Diligence: Alpha Gold', 'Skin in the Round'):
            self.assertIn(title, urls)
        bare = self.links('company_dossier', {'found': True, 'company_id': self.a.id, 'company': 'Alpha Gold'})
        self.assertEqual(list(bare), ['Compared to What? Alpha Gold'])

    def test_a_renamed_tool_keeps_its_literal_name_in_the_row(self):
        from claude_integration.socrates import tool_links
        rows = tool_links('company_dossier', {
            'found': True, 'company_id': self.a.id, 'company': 'Alpha Gold',
            'financings': {'total_on_file': 2}, 'resources': {'gold_oz': 1.0},
            'documents': {'technical_reports': 3}, 'insiders': {'filings_on_record': 4}})
        rows += tool_links('insights_liquidity', {'results': [{}]})
        rows += tool_links('insiders_recent_buying', {'days': 90, 'exchange': 'all'})
        said = {r['title']: r.get('subtitle') or '' for r in rows}
        for title, literal in (
                ('Compared to What? Alpha Gold', 'Peer Comparison Engine: '),
                ("Shares That Don't Exist Yet: Alpha Gold", 'Warrant Overhang Radar: '),
                ('Did They Find More Rock? Alpha Gold', 'Resource Growth Tracker: '),
                ('Skin in the Round', 'Insider Placement Tracker: '),
                ('Can I Actually Sell?', 'Liquidity & Days to Exit: '),
                ('Who Bought, Who Sold', 'Insider Activity board: '),
                # Two more on 2026-12-08.
                ('Where Did All These Shares Come From? Alpha Gold', 'Dilution Tracker: ')):
            self.assertTrue(said[title].startswith(literal), (title, said.get(title)))
        # A tool that kept its name says it once.
        self.assertFalse(said['Due Diligence: Alpha Gold'].startswith('Due Diligence'))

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
        self.assertEqual(urls['Who Raised, and How?'],
                         '/investor-tools/financing-flow?months=12&commodity=gold&via=socrates')
        urls = self.links('insiders_recent_buying', {'days': 75, 'exchange': 'all'})
        self.assertEqual(urls['Who Bought, Who Sold'], '/insiders?days=90&via=socrates')
        self.assertEqual(urls['Skin in the Round'], '/investor-tools/insider-placements?via=socrates')
        urls = self.links('insiders_recent_buying', {'days': 30, 'exchange': 'tsxv'})
        self.assertEqual(urls['Who Bought, Who Sold'], '/insiders?days=30&exchange=tsxv&via=socrates')

    def test_dossier_gets_a_watch_button_and_it_survives_the_merge(self):
        from claude_integration.socrates import extract_sources, merge_sources
        rows = extract_sources('company_dossier', {}, {'found': True, 'company_id': self.a.id, 'company': 'Alpha Gold'})
        action = [r for r in rows if r['kind'] == 'action']
        self.assertEqual(len(action), 1)
        self.assertEqual((action[0]['action'], action[0]['company_id'], action[0]['url']), ('watch', self.a.id, None))
        merged = merge_sources([rows, rows])
        self.assertEqual(len([r for r in merged if r['kind'] == 'action']), 1)
        self.assertEqual(extract_sources('news_search', {}, {'found': True, 'results': []}), [])
