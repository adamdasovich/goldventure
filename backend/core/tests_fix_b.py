"""
Group B fixes: news ingestion, release dates and release-type classification.

Covers the rebuilt keyword classifier (b10, b97, b98), create-only scrape
fields (b20), project linking in the scrape tasks (b54), the manual storage
path (b96), the company "financial" bucket (b99), the crawler's media and
interview-page filters (b25, b93), headline furniture (b94), per-item
Squarespace pairing (b24), date repairs (b29, b30), and the data commands.

Network, Jev and Anthropic are never reached: the crawler is mocked and the
flagging helpers are patched out.
"""

import json
import shutil
import tempfile
from datetime import date, datetime
from io import StringIO
from unittest.mock import AsyncMock, patch

from bs4 import BeautifulSoup
from django.core.management import call_command
from django.test import RequestFactory, TestCase, override_settings

from core.models import Company, NewsRelease, NewsReleaseFlag, Project
from core.news_classification import (
    VALID_RELEASE_TYPES,
    classify_release_type,
    is_material_release_type,
)


def _company(name='Test Gold Corp', **kw):
    kw.setdefault('status', 'public')
    kw.setdefault('website', 'https://example-miner.com')
    kw.setdefault('is_active', True)
    return Company.objects.create(name=name, **kw)


# ============================================================================
# b10 / b97 / b98: the release-type classifier
# ============================================================================

class ReleaseTypeClassifierTests(TestCase):
    """Regression cases are real stored headlines from the 2026-09 survey."""

    def assertTypes(self, cases, company_name=''):
        for title, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(classify_release_type(title, company_name), expected)

    def test_company_name_is_not_a_keyword(self):
        # Discovery Silver: 27 of 27 releases typed drill_results by its name.
        self.assertTypes([
            ('Discovery Named 2026 TSX30™ Top-Performing Company', 'corporate'),
            ('Discovery Announces Management Changes', 'management'),
            ('Discovery Announces Increase and Extension of Revolving Credit Facility', 'financing'),
            ('Discovery’s New Name Receives TSX Approval', 'corporate'),
            ('Discovery Completes Acquisition of Kidd Operations', 'acquisition'),
        ], 'Discovery Silver Corp.')
        self.assertTypes([
            ('King Copper Discovery Appoints David Burrows to Technical Advisory Team', 'management'),
            ('King Copper Discovery Announces Private Placement', 'financing'),
            ('King Copper Discovery Corp. Enters Investor Relations Contract', 'corporate'),
        ], 'King Copper Discovery')
        self.assertTypes([
            ('Electrum Discovery Completes Merger with MinRex Resources', 'acquisition'),
            ('Electrum&rsquo;s Merger with MinRex Receives Final Court Order', 'acquisition'),
        ], 'Electrum Discovery')

    def test_only_leading_name_words_are_stripped(self):
        self.assertEqual(
            classify_release_type('Western Exploration Announces Exploration Results at Doby George',
                                  'Western Exploration'),
            'drill_results')

    def test_financing_wins_over_drilling(self):
        self.assertTypes([
            ('Viva Gold Announces CDN$3.0 Million Private Placement to Fund Drilling of the New '
             'Midway Hills Gold Discovery', 'financing'),
            ('Alaska Silver Announces C$7.6 Million PIPE Financing to Expand 2026 Drill Program '
             'to 9,000 Metres', 'financing'),
            ('Sonoro GOLD CLOSES CAD $12.2M Private Placement & COMMENCES DRILLING PROGRAM', 'financing'),
            ('Awalé Closes $19 Million Strategic Investment by Predictive Discovery and Fortuna Mining',
             'financing'),
        ])

    def test_missing_financing_phrases(self):
        # 92 of 736 reviewer-confirmed financings were typed something else.
        self.assertTypes([
            ('Gold Terra Closes Third and Final Tranche of Its LIFE Offering for Gross Proceeds', 'financing'),
            ('Tudor Gold Announces $10 Million Brokered LIFE Offering', 'financing'),
            ('Thunder Gold Announces Warrant Exercise for CDN$1,085,416', 'financing'),
            ('Juggernaut Receives $10,341,500 From Warrants Exercised (PDF Link)', 'financing'),
            ('Lahontan Receives $4,316,948 From the Exercise of Warrants and Options', 'financing'),
            ('Blue Lagoon Announces C$10 Million Strategic Investment By Nicola Mining And Ocean Partners',
             'financing'),
            ('Prospector Announces $10 Million Equity Investment By B2Gold', 'financing'),
            ('Perpetua Resources Announces $70 Million Offering of Common Shares', 'financing'),
            ('Troilus Receives US$850 Million Credit-Approved Debt Commitment Letter', 'financing'),
            ('Spanish Mountain Gold Announces Sale of a 1.5% Royalty to Wheaton Precious Metals', 'financing'),
            ("HARFANG ANNONCE LA CLÔTURE D'UN PLACEMENT PRIVÉ SANS COURTIER", 'financing'),
            ('McFarlane Lake Mining annonce un placement privé par voie de prise ferme', 'financing'),
            ('Lahontan Closes Second Tranche of Private Placemetn For an Aggregate of $11.7M', 'financing'),
        ])

    def test_closing_of_is_not_a_financing_keyword(self):
        self.assertTypes([
            ('Volta Metals Announces Closing of Acquisition of Claims Contiguous to the Springer REE Project',
             'acquisition'),
            ('G Mining Ventures and G2 Goldfields Announce Closing of Arrangement', 'acquisition'),
            ('Thunder Gold Options Electra Property, Shebandowan Greenstone Belt, Ontario', 'acquisition'),
        ])

    def test_plans_and_permits_are_not_results(self):
        self.assertTypes([
            ('T2 Metals Commences Drilling at Aurora Gold-Silver Project, Yukon, Canada', 'corporate'),
            ('Lode Gold Receives Three-Year Drill Permit At Flagship Fremont Gold Mine, California', 'corporate'),
            ('Prospect Ridge Stakes Additional Targets At Excalibur Following Successful Initial Drill Program',
             'corporate'),
            ('Intrepid Metals Selects Major Drilling for 10,000-Metre Drill Program', 'corporate'),
            ('Galway Metals Commences Preliminary Economic Assessment at Clarence Stream Gold Project',
             'corporate'),
            ('T2 Metals Commences Mineral Resource Estimate For Sherridon Copper Project, Manitoba', 'corporate'),
        ])

    def test_results_stay_results(self):
        self.assertTypes([
            ('Freegold Intersects 3.10 g/t Au over 102.8 m', 'drill_results'),
            ('Kootenay Reports Drill Results As 60,000-Meter Columba Program Advances', 'drill_results'),
            ('Eagle Plains Reports up to 427g/t Au at the Pine Channel Gold Project, Saskatchewan',
             'drill_results'),
            ('North Arrow Drills 12 M Grading 171 Gt Au Within 27 M Grading 111 Gt Au', 'drill_results'),
            ('Selkirk Copper Announces Positive PEA for the Minto Project, Delivering After-Tax NPV of C$494M',
             'study_results'),
            ('Omai Gold Increases Indicated Mineral Resources to 2.5 Moz Au at 2.04 g/t Au (38.1 Mt)',
             'resource_update'),
            ('Argenta Silver Reports Up to 96% Silver Recovery and 14,857 g/t Ag Concentrate from '
             'Initial Cleaner Flotation Tests', 'study_results'),
        ])

    def test_notices_are_not_results(self):
        self.assertTypes([
            ('HONEY BADGER SILVER TO SHOWCASE THE PC SILVER MINE PRELIMINARY ECONOMIC ASSESSMENT RESULTS '
             'AT LEADING U.S. INVESTOR CONFERENCE', 'corporate'),
            ('Discovery Announces Details of Second Quarter 2026 Results Conference Call and Webcast',
             'corporate'),
            ('Happy Creek Announces Name Change to Fox Tungsten Ltd.', 'corporate'),
        ])

    def test_fallback_api_without_company_name(self):
        self.assertEqual(classify_release_type(''), 'other')
        self.assertEqual(classify_release_type(None), 'other')
        self.assertEqual(classify_release_type('Gold Corp Closes Private Placement'), 'financing')
        for title in ('Xyz', 'Quarterly newsletter', 'Chairman’s Message – June 2026'):
            self.assertIn(classify_release_type(title), VALID_RELEASE_TYPES)

    def test_material_types(self):
        self.assertTrue(is_material_release_type('financing'))
        self.assertTrue(is_material_release_type('drill_results'))
        self.assertFalse(is_material_release_type('corporate'))


# ============================================================================
# b20 / b54 / b155: scrape paths
# ============================================================================

class UpsertCreateOnlyTests(TestCase):
    def setUp(self):
        self.company = _company()

    def test_create_defaults_are_written_once(self):
        url = 'https://example-miner.com/news/drill-results'
        obj, created = NewsRelease.upsert_from_scrape(
            company=self.company, url=url, defaults={'title': 'Old headline for release'},
            create_defaults={'release_type': 'drill_results', 'release_date': date(2026, 2, 1),
                             'is_material': True},
        )
        self.assertTrue(created)
        obj.release_type = 'management'  # a reviewer or model reclassifies it
        obj.save()

        obj2, created2 = NewsRelease.upsert_from_scrape(
            company=self.company, url=url, defaults={'title': 'New headline for release'},
            create_defaults={'release_type': 'other', 'release_date': date(2026, 9, 22),
                             'is_material': False},
        )
        self.assertFalse(created2)
        obj2.refresh_from_db()
        self.assertEqual(obj2.title, 'New headline for release')
        self.assertEqual(obj2.release_type, 'management')
        self.assertEqual(obj2.release_date, date(2026, 2, 1))
        self.assertTrue(obj2.is_material)

    def test_create_only_date_still_matches_a_moved_url(self):
        NewsRelease.objects.create(
            company=self.company, title='Gold Corp Announces Results at Main',
            url='https://old-host.com/news/gold-corp-announces-results', release_date=date(2026, 3, 3),
            release_type='drill_results',
        )
        obj, created = NewsRelease.upsert_from_scrape(
            company=self.company, url='https://new-host.com/news/gold-corp-announces-results',
            defaults={'title': 'Gold Corp Announces Results at Main'},
            create_defaults={'release_date': date(2026, 3, 3), 'release_type': 'other'},
        )
        self.assertFalse(created)
        self.assertEqual(obj.url, 'https://new-host.com/news/gold-corp-announces-results')
        self.assertEqual(NewsRelease.objects.count(), 1)

    def test_callable_create_default_runs_only_on_create(self):
        calls = []

        def project_id():
            calls.append(1)
            return None

        for _ in range(3):
            NewsRelease.upsert_from_scrape(
                company=self.company, url='https://example-miner.com/news/a',
                defaults={'title': 'Gold Corp Intersects 5 g/t over 10 m'},
                create_defaults={'release_date': date(2026, 9, 1), 'release_type': 'drill_results',
                                 'project_id': project_id},
            )
        self.assertEqual(len(calls), 1)

    def test_keep_ids_are_not_updated(self):
        row = NewsRelease.objects.create(
            company=self.company, title='Headline the reviewer saw on this row',
            url='https://example-miner.com/s/a.pdf', release_date=date(2026, 4, 20), release_type='financing')
        NewsRelease.upsert_from_scrape(
            company=self.company, url=row.url, defaults={'title': 'Another release entirely here'},
            create_defaults={'release_date': date(2026, 6, 1)}, keep_ids={row.id},
        )
        row.refresh_from_db()
        self.assertEqual(row.title, 'Headline the reviewer saw on this row')

    def test_same_headline_nearby_is_the_stored_row(self):
        kept = NewsRelease.objects.create(
            company=self.company, title='Gold Corp Closes $5 Million Private Placement',
            url='https://example-miner.com/news/closes-placement', release_date=date(2026, 8, 10),
            release_type='financing')
        obj, created = NewsRelease.upsert_from_scrape(
            company=self.company, url='https://example-miner.com/s/NR-2026-08-12.pdf',
            defaults={'title': 'GOLD CORP CLOSES $5 MILLION PRIVATE PLACEMENT'},
            create_defaults={'release_date': date(2026, 8, 12), 'release_type': 'financing'},
        )
        self.assertEqual((obj.id, created), (kept.id, False))
        kept.refresh_from_db()
        self.assertEqual(kept.url, 'https://example-miner.com/news/closes-placement')  # URL not moved
        # A year later, or a short generic headline, is a different release.
        _, created = NewsRelease.upsert_from_scrape(
            company=self.company, url='https://example-miner.com/news/closes-placement-2027',
            defaults={'title': 'Gold Corp Closes $5 Million Private Placement'},
            create_defaults={'release_date': date(2027, 8, 10), 'release_type': 'financing'},
        )
        self.assertTrue(created)
        NewsRelease.objects.create(company=self.company, title='AGM Results', url='https://example-miner.com/a',
                                   release_date=date(2026, 6, 1), release_type='corporate')
        _, created = NewsRelease.upsert_from_scrape(
            company=self.company, url='https://example-miner.com/b', defaults={'title': 'AGM Results'},
            create_defaults={'release_date': date(2026, 6, 2), 'release_type': 'corporate'},
        )
        self.assertTrue(created)


# Jev off: since c01 every created release asks Jev for its type, and these
# assertions test the keyword classifier (and must never reach the network).
@override_settings(TYPESAFE_API_KEY='')
class ScrapeTaskTests(TestCase):
    def setUp(self):
        # Both scrape tasks enqueue a body fetch per created row; with no
        # broker on the test machine one apply_async blocks ~108 s.
        p = patch('core.tasks_news_bodies.enqueue_body_fetch')
        p.start()
        self.addCleanup(p.stop)
        self.company = _company(name='Discovery Silver Corp.', website='https://discoverysilver.com')
        self.project = Project.objects.create(
            company=self.company, name='Pamour', country='Canada', primary_commodity='gold',
            project_stage='exploration')
        self.items = [
            {'title': 'Discovery Announces Management Changes',
             'url': 'https://discoverysilver.com/news/management-changes', 'date': '2026-09-07',
             'document_type': 'news_release'},
            {'title': 'Discovery Intersects 5.1 g/t Au over 12 m at Pamour',
             'url': 'https://discoverysilver.com/news/pamour-results', 'date': '2026-09-01',
             'document_type': 'news_release'},
        ]

    def _run(self, task, items, company=None):
        # The onboarding task spawns the ChromaDB subprocess against the
        # configured DB_NAME, not the test database; it must never run here.
        with patch('core.tasks.crawl_news_releases', new=AsyncMock(return_value=(items, None))), \
                patch('core.tasks._maybe_flag_financing'), patch('core.tasks._maybe_flag_report'), \
                patch('core.chromadb_isolated.process_company_news_isolated',
                      return_value={'success': True, 'result': {}}) as chroma:
            result = task((company or self.company).id)
        self.chroma_calls = chroma.call_count
        return result

    def _check_first_run(self):
        mgmt = NewsRelease.objects.get(url__endswith='management-changes')
        self.assertEqual(mgmt.release_type, 'management')
        self.assertFalse(mgmt.is_material)
        drill = NewsRelease.objects.get(url__endswith='pamour-results')
        self.assertEqual(drill.release_type, 'drill_results')
        self.assertEqual(drill.project_id, self.project.id)

    def _check_second_run_keeps_fields(self, task):
        NewsRelease.objects.filter(url__endswith='management-changes').update(release_type='corporate')
        items = [dict(self.items[0], date='2026-09-28', title='Discovery Announces Management Changes')]
        self._run(task, items)
        mgmt = NewsRelease.objects.get(url__endswith='management-changes')
        self.assertEqual(mgmt.release_type, 'corporate')
        self.assertEqual(mgmt.release_date, date(2026, 9, 7))

    def test_daily_task(self):
        from core.tasks import scrape_single_company_news_task
        result = self._run(scrape_single_company_news_task, self.items)
        self.assertEqual(result['created'], 2)
        self._check_first_run()
        self._check_second_run_keeps_fields(scrape_single_company_news_task)

    def test_onboarding_task(self):
        from core.models import CompanyNews
        from core.tasks import scrape_company_news_task
        self._run(scrape_company_news_task, self.items)
        self.assertEqual(self.chroma_calls, 1)  # patched: a new company's first scrape
        self._check_first_run()
        self._check_second_run_keeps_fields(scrape_company_news_task)
        # The CompanyNews copy keeps its first date too (b20, fallback table).
        cn = CompanyNews.objects.get(source_url__endswith='management-changes')
        self.assertEqual(cn.publication_date, date(2026, 9, 7))

    def test_onboarding_task_passes_the_cached_listing_for_a_thorough_crawl(self):
        # The page the daily crawl reads, so its older pages are read; only
        # 20 of the 132 listings that link to older pages had news_url set.
        from core.tasks import scrape_company_news_task
        Company.objects.filter(pk=self.company.pk).update(
            last_working_news_url='https://discoverysilver.com/news')
        crawl = AsyncMock(return_value=([], None))
        with patch('core.tasks.crawl_news_releases', new=crawl), \
                patch('core.chromadb_isolated.process_company_news_isolated',
                      return_value={'success': True, 'result': {}}):
            scrape_company_news_task(self.company.id)
        kwargs = crawl.call_args.kwargs
        self.assertEqual(kwargs['cached_news_url'], 'https://discoverysilver.com/news')
        self.assertIsNone(kwargs['custom_news_url'])
        self.assertTrue(kwargs['thorough'])
        self.assertEqual(kwargs['months'], 48)

    def test_company_named_project_is_not_linked_by_company_name(self):
        # Gunnison Copper's "Gunnison Project": without company_name, every
        # Gunnison release was linked to it (470 releases, 14 companies).
        from core.tasks import scrape_company_news_task, scrape_single_company_news_task
        for task in (scrape_single_company_news_task, scrape_company_news_task):
            with self.subTest(task=task.name):
                company = _company(name='Gunnison Copper Corp.', website='https://gunnisoncopper.com')
                project = Project.objects.create(
                    company=company, name='Gunnison Project', country='USA',
                    primary_commodity='copper', project_stage='development')
                self._run(task, [
                    {'title': 'Gunnison Copper Reports Q2 Results', 'date': '2026-08-14',
                     'url': 'https://gunnisoncopper.com/news/q2-results'},
                    {'title': 'Gunnison Copper Intersects 1.2% Cu over 40 m at the Gunnison Project',
                     'date': '2026-08-20', 'url': 'https://gunnisoncopper.com/news/drill-results'},
                ], company=company)
                q2 = NewsRelease.objects.get(url__endswith='/q2-results', company=company)
                self.assertIsNone(q2.project_id)
                drill = NewsRelease.objects.get(url__endswith='/drill-results', company=company)
                self.assertEqual(drill.project_id, project.id)
                company.delete()

    def test_flagged_row_keeps_its_headline(self):
        # Volta 18714: after the Squarespace fix the daily scrape emits the
        # met-results headline for the URL a reviewed LIFE-closing flag sits on.
        from core.tasks import scrape_single_company_news_task
        row = NewsRelease.objects.create(
            company=self.company, title='Discovery Announces Closing of LIFE Offering',
            url='https://discoverysilver.com/s/met-results.pdf', release_date='2026-04-20',
            release_type='financing')
        NewsReleaseFlag.objects.create(news_release=row, detected_keywords=['life offering'],
                                       status='reviewed_financing')
        unflagged = NewsRelease.objects.create(
            company=self.company, title='Discovery Old Headline For This Page',
            url='https://discoverysilver.com/s/other.pdf', release_date='2026-04-09',
            release_type='other')
        self._run(scrape_single_company_news_task, [
            {'title': 'Discovery Delivers Positive Metallurgical Results', 'url': row.url,
             'date': '2026-06-01'},
            {'title': 'Discovery Strengthens Senior Team with Appointments', 'url': unflagged.url,
             'date': '2026-05-04'},
        ])
        row.refresh_from_db()
        unflagged.refresh_from_db()
        self.assertEqual(row.title, 'Discovery Announces Closing of LIFE Offering')
        self.assertEqual(unflagged.title, 'Discovery Strengthens Senior Team with Appointments')

    def test_second_url_for_a_stored_release_is_not_stored_or_flagged(self):
        # b154: the PDF copy of a release kept as HTML, emitted by a later crawl.
        from core.tasks import scrape_single_company_news_task
        html = NewsRelease.objects.create(
            company=self.company, title='Discovery Announces Closing of C$15 Million Private Placement',
            url='https://discoverysilver.com/news/closing-private-placement', release_date='2026-09-20',
            release_type='financing')
        with patch('core.tasks.crawl_news_releases', new=AsyncMock(return_value=([
                {'title': 'Discovery Announces Closing of C$15 Million Private Placement',
                 'url': 'https://discoverysilver.com/s/NR-2026-09-21.pdf', 'date': '2026-09-21'},
        ], None))), patch('core.tasks._maybe_flag_financing') as flag_fin, \
                patch('core.tasks._maybe_flag_report') as flag_rep:
            result = scrape_single_company_news_task(self.company.id)
        self.assertEqual(result['created'], 0)
        self.assertEqual(NewsRelease.objects.filter(company=self.company).count(), 1)
        html.refresh_from_db()
        self.assertEqual(html.url, 'https://discoverysilver.com/news/closing-private-placement')
        flag_fin.assert_not_called()
        flag_rep.assert_not_called()


# ============================================================================
# b96: manual crawl_news storage path
# ============================================================================

@override_settings(TYPESAFE_API_KEY='')  # keyword path, no network (see ScrapeTaskTests)
class ManualStorageTests(TestCase):
    def setUp(self):
        # store_news_releases enqueues a body fetch per created row (see
        # ScrapeTaskTests.setUp).
        p = patch('core.tasks_news_bodies.enqueue_body_fetch')
        p.start()
        self.addCleanup(p.stop)

    def test_store_news_releases_classifies(self):
        from mcp_servers.news_release_storage import store_news_releases
        company = _company(name='King Copper Discovery')
        stats = store_news_releases(company.name, [
            {'url': 'https://example-miner.com/news/pp', 'date': '2026-01-08',
             'title': 'King Copper Discovery Announces Private Placement'},
            {'url': 'https://example-miner.com/news/appt', 'date': '2026-05-20',
             'title': 'King Copper Discovery Appoints Harp Gosal as Director of Capital Markets'},
        ])
        self.assertEqual(stats['created'], 2)
        pp = NewsRelease.objects.get(url__endswith='/pp')
        self.assertEqual((pp.release_type, pp.is_material), ('financing', True))
        appt = NewsRelease.objects.get(url__endswith='/appt')
        self.assertEqual((appt.release_type, appt.is_material), ('management', False))

    def test_company_named_project_is_not_linked_by_company_name(self):
        from mcp_servers.news_release_storage import store_news_releases
        company = _company(name='Omai Gold Mines Corp.')
        Project.objects.create(company=company, name='Omai Property', country='Guyana',
                               primary_commodity='gold', project_stage='exploration')
        store_news_releases(company.name, [
            {'url': 'https://example-miner.com/news/closes', 'date': '2026-08-01',
             'title': 'Omai Gold Mines Corp. Closes Financing'},
        ])
        self.assertIsNone(NewsRelease.objects.get(url__endswith='/closes').project_id)


# ============================================================================
# b99: the company "financial" bucket
# ============================================================================

class FinancialBucketTests(TestCase):
    def test_only_financing_releases(self):
        from core.views import company_news_releases
        company = _company()
        NewsRelease.objects.create(company=company, title='Gold Corp Closes Private Placement',
                                   url='https://example-miner.com/news/pp', release_date='2026-09-01',
                                   release_type='financing', is_material=True)
        NewsRelease.objects.create(company=company, title='Gold Corp Intersects 5 g/t over 10 m',
                                   url='https://example-miner.com/news/drill', release_date='2026-09-02',
                                   release_type='drill_results', is_material=True)
        request = RequestFactory().get(f'/api/companies/{company.id}/news-releases/')
        data = company_news_releases(request, company.id).data
        self.assertEqual([r['title'] for r in data['financial']], ['Gold Corp Closes Private Placement'])
        self.assertEqual(data['non_financial_count'], 2)


# ============================================================================
# Crawler: b93 / b25 filters, b94 furniture, b24 pairing, b29 / b30 dates
# ============================================================================

class CrawlerFilterTests(TestCase):
    def test_media_hosts(self):
        from mcp_servers.website_crawler import is_media_coverage_url
        for url in ('https://www.canadianminingjournal.com/news/mining-people-getty-copper/',
                    'https://stockhead.com.au/resources/waratah-minerals-keeps-up-golden-pace-at-spur/',
                    'https://news.google.com/rss/articles/CBMivwFBVV95?oc=5',
                    'https://attendee.gotowebinar.com/recording/8844036585011001941',
                    'https://podcasts.apple.com/ca/podcast/105-digging-for-dollars/id1'):
            self.assertTrue(is_media_coverage_url(url), url)
        for url in ('https://www.voltametals.ca/s/VLTA-NR-2026-06-15.pdf',
                    'https://finance.yahoo.com/news/omega-pacific-commences-drill-program.html',
                    'https://mailchi.mp/frontierlithium/closing'):
            self.assertFalse(is_media_coverage_url(url), url)

    def test_interview_and_webinar_pages(self):
        from mcp_servers.website_crawler import is_non_release_path
        self.assertTrue(is_non_release_path(
            'https://brwexplo.ca/brw-in-the-news/brunswick-exploration-ceo-speaks-with-betweenplays/'))
        self.assertTrue(is_non_release_path('https://oregroup.ca/xxix-metal-live-webinar-qa/'))
        self.assertTrue(is_non_release_path('https://oregroup.ca/evergold-corp-webinar-live-qa/'))
        # A company's own release announcing a webinar is a release.
        self.assertFalse(is_non_release_path(
            'https://eminentgoldcorp.com/news-media/news-releases/eminent-live-investor-webinar-with-'
            'presentation-and-audience-q-a/'))
        self.assertFalse(is_non_release_path(
            'https://www.vivagoldcorp.com/news/viva-gold-to-host-interactive-webinar-with-jim-hesketh/'))


class LinkHeadlineTests(TestCase):
    def test_chip_inside_the_row_link_is_not_the_title(self):
        from mcp_servers.website_crawler import link_headline, strip_title_furniture
        html = ('<a class="release-row" href="/news/164011"><span class="release-date">October 9, 2026</span>'
                '<span class="n-chip static">Milestone</span><h3>Scottie Resources Announces Closing of '
                'Brokered Private Placement</h3></a>')
        link = BeautifulSoup(html, 'html.parser').find('a')
        self.assertEqual(link_headline(link), 'Scottie Resources Announces Closing of Brokered Private Placement')
        # No heading: the chip span is left out of the anchor text.
        html = ('<a href="/news/1"><span class="badge">Partnership</span> Scottie Resources Engages '
                'Dino Ghoussias as Project Financing Advisor</a>')
        link = BeautifulSoup(html, 'html.parser').find('a')
        self.assertEqual(link_headline(link), 'Scottie Resources Engages Dino Ghoussias as Project Financing Advisor')
        # A plain link is unchanged.
        link = BeautifulSoup('<a href="/n/2">Scottie Announces $27 Million Non-Brokered Financing</a>',
                             'html.parser').find('a')
        self.assertEqual(link_headline(link), 'Scottie Announces $27 Million Non-Brokered Financing')
        # And the furniture pass catches the glued label if it ever gets through.
        for raw, want in (('MilestoneScottie Resources Reports 27.9 g/t Gold over 4.15 m',
                           'Scottie Resources Reports 27.9 g/t Gold over 4.15 m'),
                          ('NewsScottie Announces $27 Million Non-Brokered Financing',
                           'Scottie Announces $27 Million Non-Brokered Financing'),
                          ('PartnershipScottie Resources Engages Dino Ghoussias',
                           'Scottie Resources Engages Dino Ghoussias')):
            self.assertEqual(strip_title_furniture(raw)[0], want)

    def test_storage_sees_a_prefixed_twin_as_the_same_release(self):
        from mcp_servers.news_release_storage import same_release_other_title
        company = Company.objects.create(name='Scottie Resources Corp.', website='https://scottieresources.com/')
        original = NewsRelease.objects.create(
            company=company, title='Scottie Announces $27 Million Non-Brokered Financing',
            url='https://scottieresources.com/news/2026/scottie-announces-27-million-non-brokered-financing/',
            release_date=date(2026, 9, 11))
        self.assertEqual(same_release_other_title(company, 'NewsScottie Announces $27 Million Non-Brokered Financing',
                                                  date(2026, 9, 11)), original)
        self.assertIsNone(same_release_other_title(company, 'Scottie Announces Drill Results', date(2026, 9, 11)))
        self.assertIsNone(same_release_other_title(company, 'NewsScottie Announces $27 Million Non-Brokered Financing',
                                                   date(2026, 9, 12)))


class TitleFurnitureTests(TestCase):
    def test_strips_furniture_and_keeps_date(self):
        from mcp_servers.website_crawler import strip_title_furniture as strip
        cases = [
            ('Westward Gold Announces Upsizing of Non-Brokered Private Placement Financing to C$12MRead →',
             'Westward Gold Announces Upsizing of Non-Brokered Private Placement Financing to C$12M', None),
            ('FinancingGolden Cariboo Resources Grants OptionsRead More →',
             'Golden Cariboo Resources Grants Options', None),
            ('09FinancingJuly 16, 2026Scorpio Gold Closes Upsized Private Placement Offering',
             'Scorpio Gold Closes Upsized Private Placement Offering', '2026-07-16'),
            ('Pirate Gold Appoints Former Gold Fields Chief Geologist as Strategic AdvisorPress Release'
             'August 11, 20262026Read more',
             'Pirate Gold Appoints Former Gold Fields Chief Geologist as Strategic Advisor', '2026-08-11'),
            ('Pacifica Silver Announces AGM Results; Appoints New CFO and DirectorREAD MORE',
             'Pacifica Silver Announces AGM Results; Appoints New CFO and Director', None),
        ]
        for raw, title, found in cases:
            with self.subTest(raw=raw):
                self.assertEqual(strip(raw), (title, found))

    def test_separated_date_is_cut_only_when_it_is_the_listing_date(self):
        from mcp_servers.website_crawler import strip_title_furniture as strip
        # Wolfden lists "Sep 9"; the headline's ", Sep 9, 2025" is that date.
        self.assertEqual(strip('Wolfden Announces Grant of Options, Sep 9, 2025', '2026-09-09'),
                         ('Wolfden Announces Grant of Options', '2025-09-09'))
        self.assertEqual(strip('Wolfden Announces Grant of Options, Sep 9, 2025', date(2025, 9, 9)),
                         ('Wolfden Announces Grant of Options', '2025-09-09'))
        # Any other date after punctuation is the event the headline announces.
        for title in ('Notice of Annual General Meeting to be Held Thursday, June 12, 2026',
                      'Company to Present at Red Cloud Conference (September 18, 2026)',
                      'Company Announces Record Date - June 30, 2026',
                      'Wolfden Announces Grant of Options, Sep 9, 2025'):
            for listing in (None, '2026-05-28'):
                with self.subTest(title=title, listing=listing):
                    self.assertEqual(strip(title, listing), (title, None))
        # After a weekday it is prose even on the listing's own day (14392).
        title = 'Commences Trading as Oreterra Metals Corp. Under Ticker OTMC on Monday, February 2, 2026'
        self.assertEqual(strip(title, '2026-02-02'), (title, None))

    def test_leaves_real_headlines_alone(self):
        from mcp_servers.website_crawler import strip_title_furniture as strip
        for title in ('DLP Receives Drill Permits at Esperanza; First-Ever Drill Program to Commence '
                      'September 18, 2026',
                      'Cascadia and Little Salmon Carmacks First Nation Issue Joint Press Release',
                      'Exploration Update: Drilling Resumes at Main Zone'):
            self.assertEqual(strip(title), (title, None))

    def test_rejects_page_names_and_ticker_strings(self):
        from mcp_servers.website_crawler import is_valid_news_title, strip_title_furniture
        for raw in ('CSE:GXLD| OTC:GXLDF| FSE:B630', 'Explore Our Media Library',
                    'Latest News ReleaseArrow Right', 'News Release — August 6, 2026Read →'):
            self.assertFalse(is_valid_news_title(strip_title_furniture(raw)[0]), raw)


class AddNewsItemRepairTests(TestCase):
    def setUp(self):
        import mcp_servers.website_crawler as wc
        wc._seen_slugs.set({})  # a ContextVar since 2026-10-24
        self.cutoff = datetime(2020, 1, 1)

    def test_headline_year_beats_inferred_year(self):
        from mcp_servers.website_crawler import _add_news_item
        found = {}
        news = {'title': 'Wolfden Closes Final Tranche of Financing, Aug 8, 2025',
                'url': 'https://www.wolfdenresources.com/wp-content-uploads-2025-08-wlfaug82025-pdf/',
                'date': '2026-08-08', 'document_type': 'news_release'}
        self.assertTrue(_add_news_item(found, news, self.cutoff, 'TEST'))
        item = list(found.values())[0]
        self.assertEqual(item['date'], '2025-08-08')
        self.assertEqual(item['title'], 'Wolfden Closes Final Tranche of Financing')

    def test_event_date_is_neither_cut_nor_used_as_release_date(self):
        from mcp_servers.website_crawler import _add_news_item
        title = 'Gold Corp Notice of Annual General Meeting to be Held Thursday, June 12, 2026'
        dated, undated = {}, {}
        _add_news_item(dated, {'title': title, 'url': 'https://g.com/news/agm-notice', 'date': '2026-05-20',
                               'document_type': 'news_release'}, self.cutoff, 'TEST')
        self.assertEqual([(i['title'], i['date']) for i in dated.values()], [(title, '2026-05-20')])
        _add_news_item(undated, {'title': title, 'url': 'https://g.com/news/agm-notice-2', 'date': None,
                                 'document_type': 'news_release'}, self.cutoff, 'TEST')
        self.assertEqual([(i['title'], i['date']) for i in undated.values()], [(title, None)])

    def test_swapped_day_month_loses_to_url(self):
        from mcp_servers.website_crawler import _add_news_item
        found = {}
        news = {'title': 'Homeland Continues to Extend Near-Surface Anomalous Radioactivity',
                'url': 'https://homeland.com/news/homeland-continues-to-extend-radioact2026-01-08-010502',
                'date': '2026-08-01', 'document_type': 'news_release'}
        _add_news_item(found, news, self.cutoff, 'TEST')
        self.assertEqual(list(found.values())[0]['date'], '2026-01-08')

    def test_gambling_spam_rejected_but_casino_deposit_is_not(self):
        from mcp_servers.website_crawler import _add_news_item, is_gambling_spam
        spam = {'title': 'Electrum Copper Provides Candela Mine Update',
                'url': 'https://electrumcopper.com/casino-slot-quick-hit-urban-heist-adventure/',
                'date': '2026-06-13', 'document_type': 'news_release'}
        self.assertFalse(_add_news_item({}, spam, self.cutoff, 'TEST'))
        self.assertTrue(is_gambling_spam('Canada No Deposit Bonus 2026'))
        for real in ('White Gold Corp. Further Outlines Two Large Porphyry Targets Near the Casino Deposit',
                     'Sitka Confirms High-Grade Gold Zone at Blackjack with 141.5 g/t Au',
                     'Goliath Reports 1.77 gpt Au over 4.85 Metre Channel Cut at Bingo'):
            self.assertFalse(is_gambling_spam(real), real)

    def test_interview_page_rejected(self):
        from mcp_servers.website_crawler import _add_news_item
        news = {'title': 'Brunswick Exploration CEO Killian Charles speaks with Betweenplays',
                'url': 'https://brwexplo.ca/brw-in-the-news/ceo-speaks-with-betweenplays/',
                'date': '2026-08-12', 'document_type': 'news_release'}
        self.assertFalse(_add_news_item({}, news, self.cutoff, 'TEST'))


class AmbiguousDateTests(TestCase):
    def test_parsers_record_evidence_and_mark_ambiguity(self):
        from collections import Counter
        import mcp_servers.website_crawler as wc
        token = wc._DATE_ORDER_EVIDENCE.set(Counter())
        try:
            unambiguous = wc.parse_date_standalone('12/25/2025')
            ambiguous = wc.parse_date_standalone('01/08/2026')
            evidence = wc._DATE_ORDER_EVIDENCE.get()
        finally:
            wc._DATE_ORDER_EVIDENCE.reset(token)
        self.assertEqual(unambiguous, '2025-12-25')
        self.assertEqual(evidence['mdy'], 1)
        # Slashed dates still default to day-first...
        self.assertEqual(ambiguous, '2026-08-01')
        self.assertIsInstance(ambiguous, wc.AmbiguousDate)
        # ...until the site's own dates say otherwise.
        items = [{'date': ambiguous, 'year': '2026'}]
        self.assertEqual(wc.resolve_ambiguous_dates(items, evidence), 1)
        self.assertEqual(items[0]['date'], '2026-01-08')

    def test_no_evidence_changes_nothing(self):
        from collections import Counter
        import mcp_servers.website_crawler as wc
        d = wc.parse_date_standalone('03.04.2026')
        self.assertIsInstance(d, wc.AmbiguousDate)
        items = [{'date': d}]
        self.assertEqual(wc.resolve_ambiguous_dates(items, Counter()), 0)
        self.assertEqual(items[0]['date'], d)

    def test_crawl_resolves_one_reading_per_site(self):
        import asyncio
        import mcp_servers.website_crawler as wc

        async def fake_pages(url, **kw):
            # A day-first site: one unambiguous date settles the other.
            first = wc.parse_date_comprehensive('25.03.2026 Gold Corp Intersects 5 g/t over 10 m')[0]
            second = wc.parse_date_comprehensive('04.03.2026 Gold Corp Closes Private Placement')[0]
            return [
                {'title': 'Gold Corp Intersects 5 g/t over 10 m', 'url': 'https://g.com/news/a',
                 'date': first},
                {'title': 'Gold Corp Closes Private Placement', 'url': 'https://g.com/news/b',
                 'date': second},
            ], None

        with patch.object(wc, 'crawl_html_news_pages', new=fake_pages):
            items, _ = asyncio.run(wc.crawl_news_releases('https://g.com'))
        dates = {i['url']: i['date'] for i in items}
        self.assertEqual(dates['https://g.com/news/a'], '2026-03-25')
        self.assertEqual(dates['https://g.com/news/b'], '2026-03-04')  # not 2026-04-03


class SquarespacePairingTests(TestCase):
    HTML = """
    <html><body>
      <div class="header"><a href="/s/Volta-Metals-Ltd-Amended-LIFE-Offering-Document-FINAL.pdf">LIFE doc</a></div>
      <div class="fluid-engine"><div class="fe-block"><p><span class="sqsrte-text-color--accent">
        <strong>June 15, 2026</strong></span></p><p>Volta Reports Drill Hole SL25-25 Results at Springer</p></div>
        <div class="fe-block"><a href="/s/VLTA-NR-2026-06-15.pdf">PDF</a></div></div>
      <div class="fluid-engine"><div class="fe-block"><p><span class="sqsrte-text-color--accent">
        <strong>June 5, 2026</strong></span></p><p>MRE Update Webcast with the Volta Management Team</p></div>
        <div class="fe-block"><a href="https://vimeo.com/123">Video</a></div></div>
      <div class="fluid-engine"><div class="fe-block"><p><span class="sqsrte-text-color--accent">
        <strong>June 1, 2026</strong></span></p><p>Volta Delivers Positive Initial Metallurgical Results</p></div>
        <div class="fe-block"><a href="/s/VLTA_NR_MetResultsJune2026.pdf">PDF</a></div></div>
    </body></html>
    """

    def test_each_date_gets_its_own_pdf(self):
        from mcp_servers.website_crawler import _squarespace_item_pdf
        soup = BeautifulSoup(self.HTML, 'html.parser')
        got = [
            (span.get_text(strip=True), _squarespace_item_pdf(span))
            for span in soup.select('span.sqsrte-text-color--accent strong')
        ]
        self.assertEqual(got, [
            ('June 15, 2026', '/s/VLTA-NR-2026-06-15.pdf'),
            ('June 5, 2026', None),  # no PDF of its own: skipped, not given the next one
            ('June 1, 2026', '/s/VLTA_NR_MetResultsJune2026.pdf'),
        ])


# ============================================================================
# Data commands (dry run by default; --apply backs up first)
# ============================================================================

class _CommandTestBase(TestCase):
    def setUp(self):
        # The merge test re-runs both scrape tasks; neither may reach the
        # broker (see ScrapeTaskTests.setUp).
        p = patch('core.tasks_news_bodies.enqueue_body_fetch')
        p.start()
        self.addCleanup(p.stop)
        self.backup_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.backup_dir, ignore_errors=True)

    def run_cmd(self, name, *args):
        out = StringIO()
        call_command(name, *args, '--backup-dir', self.backup_dir, stdout=out)
        return out.getvalue()

    def backup(self):
        import os
        files = os.listdir(self.backup_dir)
        self.assertEqual(len(files), 1)
        with open(os.path.join(self.backup_dir, files[0]), encoding='utf-8') as fh:
            return json.load(fh)


class ReclassifyCommandTests(_CommandTestBase):
    def test_dry_run_then_apply(self):
        company = _company(name='Discovery Silver Corp.')
        nr = NewsRelease.objects.create(company=company, title='Discovery Announces Management Changes',
                                        url='https://example-miner.com/news/m', release_date='2026-09-07',
                                        release_type='drill_results', is_material=True)
        out = self.run_cmd('reclassify_release_types')
        self.assertIn('drill_results -> management', out)
        nr.refresh_from_db()
        self.assertEqual(nr.release_type, 'drill_results')

        self.run_cmd('reclassify_release_types', '--apply')
        nr.refresh_from_db()
        self.assertEqual((nr.release_type, nr.is_material), ('management', False))
        self.assertEqual(self.backup()['rows'][0]['release_type'], 'drill_results')


class RepairTitlesDatesCommandTests(_CommandTestBase):
    def test_wolfden_year_and_furniture(self):
        company = _company(name='Wolfden Resources Corporation')
        nr = NewsRelease.objects.create(
            company=company, title='Wolfden Closes Final Tranche of Financing, Aug 8, 2025',
            url='https://www.wolfdenresources.com/wp-content-uploads-2025-08-wlfaug82025-pdf/',
            release_date='2026-08-08', release_type='financing')
        junk = NewsRelease.objects.create(
            company=company, title='News Release — August 6, 2026Read →',
            url='https://example-miner.com/nr.pdf', release_date='2026-08-06', release_type='other')
        # Dates the headlines announce, not the stored date: left in place.
        events = [NewsRelease.objects.create(
            company=company, title=title, url=f'https://example-miner.com/news/event-{i}',
            release_date='2026-05-20', release_type='corporate')
            for i, title in enumerate(('Wolfden Notice of Annual General Meeting to be Held Thursday, June 12, 2026',
                                       'Wolfden to Present at Red Cloud Conference (September 18, 2026)',
                                       'Wolfden Announces Record Date - June 30, 2026'))]

        out = self.run_cmd('repair_release_titles_dates')
        self.assertIn('2026-08-08 -> 2025-08-08', out)
        self.assertIn('Headlines to clean: 1', out)
        nr.refresh_from_db()
        self.assertEqual(nr.release_date, date(2026, 8, 8))

        self.run_cmd('repair_release_titles_dates', '--apply')
        nr.refresh_from_db()
        junk.refresh_from_db()
        self.assertEqual(nr.release_date, date(2025, 8, 8))
        self.assertEqual(nr.title, 'Wolfden Closes Final Tranche of Financing')
        self.assertEqual(junk.title, 'News Release — August 6, 2026Read →')  # listed, not renamed
        for event in events:
            before = event.title
            event.refresh_from_db()
            self.assertEqual((event.title, event.release_date), (before, date(2026, 5, 20)))
        self.assertEqual([r['id'] for r in self.backup()['rows']], [nr.id])
        self.assertEqual(self.backup()['rows'][0]['release_date'], '2026-08-08')


class AuditJunkCommandTests(_CommandTestBase):
    def test_report_then_delete_unflagged_spam(self):
        company = _company(name='Electrum Copper')
        spam = NewsRelease.objects.create(
            company=company, title='Chicken Road 2 Crash Game: Schnelle Gewinne und Multiplikatoren',
            url='https://electrumcopper.com/chicken-road-2/', release_date='2026-06-27', release_type='other')
        flagged = NewsRelease.objects.create(
            company=company, title='Plinko: High-Intensity Instant Wins on the Classic Board',
            url='https://electrumcopper.com/plinko/', release_date='2026-06-24', release_type='other')
        NewsReleaseFlag.objects.create(news_release=flagged, detected_keywords=[])
        real = NewsRelease.objects.create(
            company=company, title='Electrum Copper Intersects 1.2% Cu over 40 m at Main Zone',
            url='https://electrumcopper.com/news/main-zone/', release_date='2026-06-20',
            release_type='drill_results')

        out = self.run_cmd('audit_junk_releases')
        self.assertIn('spam: 2 rows', out)
        self.assertEqual(NewsRelease.objects.count(), 3)

        with self.assertRaises(Exception):
            self.run_cmd('audit_junk_releases', '--apply')
        self.run_cmd('audit_junk_releases', '--category', 'spam', '--apply')
        self.assertFalse(NewsRelease.objects.filter(id=spam.id).exists())
        self.assertTrue(NewsRelease.objects.filter(id=flagged.id).exists())
        self.assertTrue(NewsRelease.objects.filter(id=real.id).exists())
        self.assertEqual([r['pk'] for r in self.backup()['rows']], [spam.id])

    def test_bad_title_is_never_judged_on_length(self):
        # --apply --category bad_title deletes: a short real headline must not
        # land there.
        from core.management.commands.audit_junk_releases import categorise
        company = _company(name='Orosur Mining Inc')

        def row(title, url='https://example-miner.com/news/x', release_date=date(2026, 8, 6)):
            return NewsRelease(company=company, title=title, url=url, release_date=release_date)

        for title in ('Corporate Update', 'Drilling Update', 'AGM Results', 'Q2 2026 Results',
                      'Orosur Mining Inc - Share Placing'):
            with self.subTest(title=title):
                self.assertIsNone(categorise(row(title)))
        for title in ('Investor Presentation', 'CSE:GXLD| OTC:GXLDF| FSE:B630',
                      'News Release — August 6, 2026Read →', 'Latest News ReleaseArrow Right'):
            with self.subTest(title=title):
                self.assertEqual(categorise(row(title)), 'bad_title')


@override_settings(TYPESAFE_API_KEY='')  # runs the scrape tasks; no network (see ScrapeTaskTests)
class MergeDuplicatesCommandTests(_CommandTestBase):
    def test_keeps_html_and_moves_flag(self):
        company = _company(name='NexGold Mining Corp.')
        html = NewsRelease.objects.create(
            company=company, title='NexGold Announces Closing of C$15 Million Private Placement',
            url='https://nexgold.com/news/closing-private-placement', release_date='2026-08-10',
            release_type='financing')
        pdf = NewsRelease.objects.create(
            company=company, title='NexGold Announces Closing of C$15 Million Private Placement',
            url='https://nexgold.com/s/NR-2026-08-11.pdf', release_date='2026-08-11',
            release_type='financing', full_text='Body text of the release ' * 20)
        flag = NewsReleaseFlag.objects.create(news_release=pdf, detected_keywords=['private placement'])
        other_year = NewsRelease.objects.create(
            company=company, title='NexGold Announces Closing of C$15 Million Private Placement',
            url='https://nexgold.com/news/closing-private-placement-2025', release_date='2025-08-10',
            release_type='financing')

        out = self.run_cmd('merge_duplicate_releases')
        self.assertIn('1 duplicate groups', out)
        self.assertEqual(NewsRelease.objects.count(), 3)

        self.run_cmd('merge_duplicate_releases', '--apply')
        self.assertFalse(NewsRelease.objects.filter(id=pdf.id).exists())
        flag.refresh_from_db()
        html.refresh_from_db()
        self.assertEqual(flag.news_release_id, html.id)
        self.assertTrue(html.full_text.startswith('Body text'))
        self.assertTrue(NewsRelease.objects.filter(id=other_year.id).exists())
        backup = self.backup()
        self.assertEqual(backup['dropped'][0]['pk'], pdf.id)
        self.assertEqual(backup['moved_flags'][0]['to_release'], html.id)

    def test_merged_away_url_is_not_stored_or_flagged_again(self):
        # The kept HTML copy still carries the furniture it was stored with;
        # the crawl now emits the PDF copy's URL under the clean headline.
        from core.tasks import scrape_company_news_task, scrape_single_company_news_task
        company = _company(name='NexGold Mining Corp.', website='https://nexgold.com')
        html = NewsRelease.objects.create(
            company=company, title='NexGold Announces Closing of C$15 Million Private PlacementRead More →',
            url='https://nexgold.com/news/closing-private-placement', release_date='2026-08-10',
            release_type='financing')
        pdf = NewsRelease.objects.create(
            company=company, title='NexGold Announces Closing of C$15 Million Private Placement',
            url='https://nexgold.com/s/NR-2026-08-11.pdf', release_date='2026-08-11',
            release_type='financing')
        NewsReleaseFlag.objects.create(news_release=pdf, detected_keywords=['private placement'])
        self.run_cmd('merge_duplicate_releases', '--apply')
        self.assertEqual(list(NewsRelease.objects.values_list('id', flat=True)), [html.id])

        crawled = [{'title': 'NexGold Announces Closing of C$15 Million Private Placement',
                    'url': pdf.url, 'date': '2026-08-11', 'document_type': 'news_release'}]
        for task in (scrape_single_company_news_task, scrape_company_news_task):
            with self.subTest(task=task.name), \
                    patch('core.tasks.crawl_news_releases', new=AsyncMock(return_value=(crawled, None))), \
                    patch('core.tasks._maybe_flag_financing') as flag_fin, \
                    patch('core.tasks._maybe_flag_report') as flag_rep, \
                    patch('core.chromadb_isolated.process_company_news_isolated',
                          return_value={'success': True, 'result': {}}):
                task(company.id)
                self.assertEqual(list(NewsRelease.objects.values_list('id', flat=True)), [html.id])
                self.assertEqual(list(NewsReleaseFlag.objects.values_list('news_release_id', flat=True)),
                                 [html.id])
                flag_fin.assert_not_called()
                flag_rep.assert_not_called()


class ResyncCommandTests(_CommandTestBase):
    def test_corrects_mispaired_rows_and_holds_flagged(self):
        company = _company(name='Volta Metals', website='https://www.voltametals.ca/')
        met = NewsRelease.objects.create(
            company=company, title='Volta Metals Announces Closing of Non-Brokered LIFE Offering',
            url='https://www.voltametals.ca/s/VLTA_NR_MetResultsJune2026.pdf', release_date='2026-04-20',
            release_type='financing', is_material=True)
        NewsReleaseFlag.objects.create(news_release=met, detected_keywords=['life offering'])
        tr = NewsRelease.objects.create(
            company=company, title='Volta Files Technical Report for Springer REE Deposit',
            url='https://www.voltametals.ca/s/VLTA_NR_Senior_Appointments_May-4.pdf',
            release_date='2026-04-09', release_type='other')
        crawled = [
            {'title': 'Volta Delivers Positive Initial Metallurgical Results at Springer',
             'url': met.url, 'date': '2026-06-01'},
            {'title': 'Volta Metals Strengthens Senior Team with Appointments', 'url': tr.url,
             'date': '2026-05-04'},
        ]
        with patch('core.management.commands.resync_company_releases.crawl', return_value=crawled):
            out = self.run_cmd('resync_company_releases', '--company-id', str(company.id))
            self.assertIn('Rows to correct: 1', out)
            self.assertIn('Flagged rows held back', out)
            self.run_cmd('resync_company_releases', '--company-id', str(company.id), '--apply')
        tr.refresh_from_db()
        met.refresh_from_db()
        self.assertEqual((tr.title, tr.release_date, tr.release_type),
                         ('Volta Metals Strengthens Senior Team with Appointments', date(2026, 5, 4),
                          'management'))
        self.assertEqual(met.release_date, date(2026, 4, 20))  # flagged: held back
        self.assertEqual(self.backup()['rows'][0]['id'], tr.id)
