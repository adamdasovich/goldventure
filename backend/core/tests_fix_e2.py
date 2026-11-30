"""
Group E2: the discovery gate, the technical-page crawler's labelling and the
morning ingestion audit.

Fixture openings are excerpts of real first chunks from production
(2026-09-28), with ' ... ' where the middle was cut; the document id each came
from is named. Network, browser and Chroma are never touched: HEAD sizes and
the crawler are patched, and test chunks carry no chroma_id.
"""
import asyncio
import json
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from core.models import (
    Company, Document, DocumentChunk, DocumentProcessingJob, NewsRelease,
    NewsReportFlag,
)
from core.tasks import (
    _reads_as_announcement, auto_discover_and_process_documents_task,
    verify_overnight_technical_ingestions_task,
)
from mcp_servers import report_hunter
from mcp_servers.report_hunter import (
    OVERSIZE_PREFIX, REVIEW_PREFIX, check_discovered_document, is_company_hosted,
    technical_link_subtype,
)

# --- real openings -----------------------------------------------------------

LAHONTAN_1004 = (
    '<!-- image --> NEWS RELEASE TSX.V LG, OTCQB LGCXF ## LAHONTAN GOLD ANNOUNCES FILING OF '
    'SANTA FE PRELIMINARY ECONOMIC ASSESSMENT &amp; TECHNICAL REPORT ## Toronto Ontario , '
    'January 24, 2025 -Lahontan Gold Corp. (TSXV:LG, OTCQB:LGCXF) (the " Company " or " '
    'Lahontan ") is pleased to announce that the Company has filed on SEDAR+ an independent '
    'Technical Report and Preliminary Economic Assessment (\'PEA\') titled "Prelimina ... y, '
    'PE, Trevor Rabb, P. Geo, Darcy Baker, PhD, P. Geo., and John M. Young, SME-RM; Effective '
    'Date: December 10, 2024, Report Date: January 24, 2025. The Technical Report i'
)
KORYX_1893 = (
    "<!-- image --> ## KORYX FILES UPDATED PEA FOR THE HAIB COPPER PROJECT, SOUTHERN NAMIBIA "
    "Vancouver, B.C., Canada -October 8, 2025 -Koryx Copper Inc. (' Koryx ' or the \" Company "
    "\") (TSX-V: KRY) is pleased to announce filing of the recently completed Preliminary "
    "Economic Assessment (' PEA ') of the Company's 100% -owned, flagship Haib Copper Project "
    "in southern Namibia. The results of the PEA were announced in the Company's news release "
    "on September 4, 2025. The Technical Report is publicly filed and is accessible under the "
    "Company's profile on SEDAR+ at www.sedarplus.ca. ## Qualified Persons The Qualified Person "
    "for the mineral resource estimate in the PEA is Mr. Jeremy C. Witley (BSc Hons, M"
)
ALDERON_440 = (
    "<!-- image --> Date : Press Release: Ticker Symbol: 09-Sept-2011 11-06 ALS.TSX ## ALDERON "
    "RELEASES POSITIVE PRELIMINARY ECONOMIC ASSESSMENT St. John's -Alderon Resource Corp. "
    "('Alderon'), a company in which Altius is a significant shareholder, yesterday reported "
    "the results of its Preliminary Economic Assessment Study on the Rose Central deposit"
)
CAIRO_1813 = (
    '## Cairo Resources Files Filing Statement and Technical Report for Qualifying Transaction '
    'with Bangles Gold Vancouver, British Columbia--(Newsfile Corp. - August 31, 2021) Cairo '
    'Resources Inc. (TSXV: QAI.H) (" Cairo " or the " Company "), a capital pool company '
    'listed on the TSX Venture Exchange, is pleased to announce that, further to its news '
    'releases dated January 26, 2021 and June 21, 2021, it has filed its Filing Statement ... '
    'rry North Project, NSW, Bangles Gold Pty Ltd" and dated eective May 3, 2021, was prepared '
    'by Geos Mining Mineral Consultants and authored by Murray Hu'
)
RESOURO_2349 = (
    '<!-- image --> ## Resouro Strategic Metals Inc. Announces Completion of Fundamental '
    'Acquisition and Filing of Technical Report Toronto, Ontario--(Newsfile Corp. - March 8, '
    '2024) - Resouro Strategic Metals Inc. (TSXV: RSM) (FSE: BU9) (" Resouro " or the " '
    'Company ") is pleased to announce that it has completed the previously announced'
)
# Genuine reports.
OUTCROP_4418 = (
    "200 Granville Street, Suite 202 Vancouver BC V6C 1S4 Canada ## Technical Report ## Santa "
    "Ana Property Mineral Resource Estimate Outcrop Silver and Gold Corporation ## Tolima "
    "Department, Colombia In accordance with the requirements of National Instrument 43-101 "
    "Qualified Persons: Rodney Webster, MAIG Robert Chesher, FAusIMM (CPMET) AMC Project "
    "0723022 ... quired to be filed pursuant to NI 43-101 in connection with the initial "
    "resource statement announced for the Santa Ana Project by Outcrop. The issuer, is Outcrop "
    "('Outcrop' TSX.V:OCG, OTC.QX:OCGSF, DB"
)
KOBO_3761 = (
    "## NI 43-101 Technical Report Update of the Kossou Gold Project Yamoussoukro District, "
    "Côte d'Ivoire ## Effective Date: 19 th December 2022 Report Date: 19 th December 2022 ## "
    "Report Prepared for ## Kobo Resources Inc. 100-801 Grande Allée Québec, Quebec G1S 1C1, "
    "Canada <!-- image --> KOBO* and ## Meteorite Capital Inc. (TSX-V: MTR) 1 Place Ville Marie"
)
RC_GOLD_3402 = (
    '## Clear Creek Property, RC Gold Project NI 43-101 Technical Report ## Dawson Mining '
    'District, Yukon Territory <!-- image --> Prepared for: Sitka Gold Corp. Prepared by: '
    'Ronald G. Simpson, P.Geo., GeoSim Services Inc. Report Effective Date: January 21, 2025 '
    'Mineral Resource Effective Date: January 2'
)
WALLBRIDGE_ESG_3411 = (
    "<!-- image --> ## Wallbridge Mining Company Limited 2025 Environmental, Social and "
    "Governance Report Wallbridge Mining Company Limited ('Wallbridge' or the 'Company') is "
    "focused on creating value through the exploration and sustainable development of gold "
    "projects along the Detour-Fenelon Gold Trend while respecting the environment and "
    "communities where it operates."
)
CASCADIA_FIGURE_3506 = (
    'CASCADIA MINERALS Zone 147 Sourtoe Target 51 53 Carmacks Property 2026 Drilling '
    '(September 1, 2026) 49 55 44 52 61 60 59 58 57 50 54 43 A Zone 2000S Legend Property '
    'Boundary Road 2026 Diamond Drill Hole Completed 2026 Diamond Drill Hole Planned Historic '
    'Drill Hole Mineralized Zone Carmacks Copper Deposit Kilometres 0 0.5 1'
)
FILLER = 'Drill hole CC-26-14 intersected 42.0 m of 1.1% Cu within altered granodiorite. ' * 4


class ReadsAsAnnouncementTests(TestCase):
    """b70 / b132 / b139: the audit's announcement test, table-driven."""

    def test_releases_that_stayed_in_the_corpus_now_read_as_releases(self):
        cases = {
            # QP paragraph ("Effective Date: ... Report Date:") used to veto.
            'Lahontan 1004': LAHONTAN_1004,
            # "## Qualified Persons" used to veto.
            'Koryx 1893': KORYX_1893,
            # "was prepared by Geos Mining" used to veto.
            'Cairo 1813': CAIRO_1813,
            # 'RELEASES' was not a verb.
            'Alderon 440': ALDERON_440,
            'Resouro 2349': RESOURO_2349,
            # The two cases the audit was built on still hold.
            'Q2 Metals': ('Q2 Metals Announces Inferred Mineral Resource Estimate on the Cisco '
                          'Lithium Project (TSXV: QTWO)'),
            'Angkor dateline': ('GRANDE PRAIRIE, ALBERTA (September 1, 2026): Angkor Resources '
                                'Corp. (TSXV: ANK) REPORTS VISUAL COPPER MINERALIZATION'),
        }
        for label, text in cases.items():
            with self.subTest(label):
                self.assertTrue(_reads_as_announcement(text))

    def test_genuine_report_openings_do_not(self):
        cases = {
            'RC Gold 3402': RC_GOLD_3402,
            'Kobo 3761 (ticker on the title page)': KOBO_3761,
            'Outcrop 4418': OUTCROP_4418,
            # A report whose summary cites a release with a parenthesised
            # ticker: its title-page furniture comes first, so it is kept.
            'Outcrop 4418 + ticker': OUTCROP_4418 + ' (TSX-V: OCG) announces',
            # Report-only structure vetoes wherever it is.
            'contents page': ('XYZ Announces PEA (TSXV: XYZ) ... ## Table of Contents '
                              '1 Summary 2 Introduction'),
            # 'releases' needs a results-shaped object.
            'news releases dated': ('Gold Corp. (TSXV: GC) further to its news releases dated '
                                    'May 3 has filed'),
        }
        for label, text in cases.items():
            with self.subTest(label):
                self.assertFalse(_reads_as_announcement(text))


class DiscoveryGateTests(TestCase):
    """b72 / b133 / b134 / b138 / b139: check_discovered_document."""

    SITE = 'https://gunnisoncopper.com'

    def gate(self, url, text='', website=SITE, size=9.7):
        with mock.patch.object(report_hunter, 'head_size_mb', return_value=size) as head:
            ok, reason = check_discovered_document(url, text, website)
        return ok, reason, head.called

    def test_report_in_a_presentation_folder_passes(self):
        # The 2026-09-16 refusal: only the folder said 'Presentation'.
        ok, reason, _ = self.gate(
            'https://gunnisoncopper.com/images/pdf/Presentation/2026/'
            'M3-PN210313.007-Gunnison_OP_HV_PEA_2025_Rev_0.pdf',
            'Gunnison Project NI 43-101Technical Report')
        self.assertTrue(ok, reason)

    def test_folder_negative_still_refuses_without_a_report_name(self):
        ok, _, head = self.gate('https://gunnisoncopper.com/presentations/2026/deck-q3.pdf')
        self.assertFalse(ok)
        self.assertFalse(head)

    def test_press_release_folder_refuses_even_with_a_report_name(self):
        ok, reason, _ = self.gate('https://altiusminerals.com/_resources/press-releases/'
                                  'PR-11-05-PEA.pdf', website='https://altiusminerals.com')
        self.assertFalse(ok)
        self.assertIn('folder', reason)

    def test_figures_maps_esg_and_assessment_files_refused_before_head(self):
        for url in (
            'https://cascadiaminerals.com/media/2026/08/2026.09.01-Figure-1-Drill-Plan-Map.pdf',
            'https://azimut-exploration.com/site/assets/files/7426/azm-pr20260519_fig1-2-p.pdf',
            'https://wallbridgemining.com/_resources/reports/WM_2025_ESG Report_FINAL.pdf',
            'https://scottieresources.com/files/scot_assessment_report_amended_20200519.pdf',
            'https://klondikegoldcorp.com/wp-content/uploads/LS_NugDrillPlan_11x17_Sep2016.pdf',
        ):
            with self.subTest(url):
                ok, reason, head = self.gate(url, website='')
                self.assertFalse(ok)
                self.assertFalse(reason.startswith(REVIEW_PREFIX))
                self.assertFalse(head)

    def test_economic_assessment_report_and_plain_words_still_pass(self):
        for url, text in (
            ('https://x-gold.com/r/preliminary-economic-assessment-report-2025.pdf', ''),
            ('https://x-gold.com/r/initial_assessment_report_sk1300.pdf', ''),
            ('https://x-gold.com/r/Mapleton-NI-43-101.pdf', 'Mine Plan 2025 Technical Report'),
        ):
            with self.subTest(url):
                ok, reason, _ = self.gate(url, text, website='https://x-gold.com')
                self.assertTrue(ok, reason)

    def test_held_for_review(self):
        cases = [
            # Nalcor gas-well report filed under Metals Creek (646 chunks).
            ('https://www.gov.nl.ca/em/files/publications-energy-nalcorseamusfwr.pdf',
             'https://www.metalscreek.com/', 9.4),
            # Heliostar's PEA found on Minaurum's site.
            ('https://www.heliostarmetals.com/_resources/reports/Ana_Paula_NI-43-101_PEA.pdf',
             'https://minaurum.com', 20.0),
            ('https://www.coyotecopper.com/documents/historic-reports/2022 - Geology and '
             'History of Globe-Miami Region, Arizona.pdf', 'https://www.coyotecopper.com', 30.0),
            # Scottie's 178MB report, named innocently.
            ('https://scottieresources.com/site/assets/files/3665/scottie-gold-mine-2020.pdf',
             'https://scottieresources.com/', 178.8),
        ]
        for url, website, size in cases:
            with self.subTest(url):
                ok, reason, _ = self.gate(url, website=website, size=size)
                self.assertFalse(ok)
                self.assertTrue(reason.startswith(REVIEW_PREFIX), reason)
                # Only the size hold stops the discovery walk (E2-1).
                self.assertEqual(reason.startswith(OVERSIZE_PREFIX), size > 100, reason)

    def test_company_cdns_pass_the_host_check(self):
        for url, site in (
            ('https://wp-sitkagold-2024.s3.ca-central-1.amazonaws.com/media/2025/02/'
             'RC-Gold-Technical-Report-2025.pdf', 'https://sitkagoldcorp.com'),
            ('https://cdn.prod.website-files.com/62b4/69fe_BRCTechReport.pdf',
             'https://blackrocksilver.com'),
            ('https://pw-galleongold.tor1.cdn.digitaloceanspaces.com/site/assets/files/3759/'
             'west_cache_gold_property_pea_23feb2022.pdf', 'https://galleongold.com'),
            ('https://ir.nexgold.com/files/NI-43-101-FS.pdf', 'nexgold.com'),
        ):
            with self.subTest(url):
                self.assertTrue(is_company_hosted(url, site))
        self.assertFalse(is_company_hosted('https://api.investi.com.au/api/announcements/x.pdf',
                                           'https://resouro.com/'))

    def test_size_floor_and_unknown_size_unchanged(self):
        url = 'https://gunnisoncopper.com/reports/NI-43-101-Technical-Report.pdf'
        self.assertFalse(self.gate(url, size=1.1)[0])
        ok, reason, _ = self.gate(url, size=None)
        self.assertFalse(ok)
        self.assertFalse(reason.startswith(REVIEW_PREFIX))


class TechnicalLinkSubtypeTests(TestCase):
    """b73: labelling of PDFs found on technical pages."""

    def test_pea_is_a_word_not_a_substring(self):
        for name in ('Peak Gold Project Overview', 'Speaker notes', 'Appearance of the core',
                     'European Lithium Update'):
            with self.subTest(name):
                self.assertNotEqual(technical_link_subtype(name, 'https://x.com/a/doc.pdf'), 'pea')
        self.assertEqual(
            technical_link_subtype('Download', 'https://x.com/a/Gunnison_OP_HV_PEA_2025_Rev_0.pdf'),
            'pea')

    def test_folder_does_not_label_the_file(self):
        self.assertEqual(technical_link_subtype('Figure 3', 'https://x.com/43-101/Figure-3.pdf'),
                         'other')

    def test_non_reports_are_not_priority(self):
        self.assertEqual(technical_link_subtype('2025 ESG Report', 'https://x.com/esg.pdf'), 'other')
        self.assertEqual(technical_link_subtype('ESTMA Report 2025', 'https://x.com/e.pdf'), 'other')
        self.assertEqual(technical_link_subtype('Corporate Presentation', 'https://x.com/c.pdf'),
                         'presentation')

    def test_unmatched_names_stay_technical_reports(self):
        # 33 of the 331 reports on file have no report word in the filename.
        self.assertEqual(technical_link_subtype('View', 'https://x.com/2022-Valentine.pdf'),
                         'technical_report')
        self.assertEqual(technical_link_subtype('Strong and Harris Technical Report',
                                                'https://x.com/r/Strong_and_Harris.pdf'),
                         'technical_report')


class CrawlTechnicalDocumentsTests(TestCase):
    """b73 / b135: the crawler emits link text, source page and word-level subtypes."""

    HTML = (
        '<html><body>'
        '<a href="/files/Peak-Project-Map.pdf">Peak Project Map</a>'
        '<a href="/43-101/Figure-3.pdf">Figure 3</a>'
        '<li>Gunnison PEA 2025 <a href="/files/gunnison-2025.pdf">Download</a></li>'
        '<a href="/files/2022-Valentine.pdf">Valentine Technical Report</a>'
        '</body></html>'
    )

    def test_labels_and_evidence(self):
        from mcp_servers import website_crawler

        html = self.HTML

        class _Result:
            success = True

            def __init__(self):
                self.html = html

        class _Crawler:
            def __init__(self, *a, **k):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def arun(self, url, config=None):
                return _Result()

        with mock.patch.object(website_crawler, 'AsyncWebCrawler', _Crawler):
            docs = asyncio.run(website_crawler.crawl_technical_documents('https://x-gold.com'))
        by_file = {d['url'].rsplit('/', 1)[-1]: d for d in docs}
        self.assertEqual(by_file['Peak-Project-Map.pdf']['document_subtype'], 'other')
        self.assertEqual(by_file['Figure-3.pdf']['document_subtype'], 'other')
        gunnison = by_file['gunnison-2025.pdf']
        self.assertEqual(gunnison['document_subtype'], 'pea')
        self.assertEqual(gunnison['link_text'], 'Download')
        self.assertTrue(gunnison['source_page'].startswith('https://x-gold.com'))
        self.assertEqual(by_file['2022-Valentine.pdf']['document_type'], 'ni43101')


class DiscoveryTaskTests(TestCase):
    """b74 / b135 / b136 / b137: candidate order, presentations, cancelled URLs."""

    def setUp(self):
        self.company = Company.objects.create(name='Test Gold Corp', status='public',
                                              website='https://testgold.com', is_active=True)

    def _doc(self, name, subtype, doc_type='ni43101', host='https://testgold.com', title=None):
        return {'url': f'{host}/reports/{name}', 'title': title or name,
                'link_text': title or name, 'document_type': doc_type,
                'document_subtype': subtype, 'source_page': 'https://testgold.com/reports/'}

    def test_refused_candidate_no_longer_takes_the_subtype_slot(self):
        crawled = [
            self._doc('Figure-3-Drill-Plan.pdf', 'technical_report', title='Figure 3'),
            self._doc('Strong-and-Harris-Technical-Report.pdf', 'technical_report'),
            self._doc('Older-Technical-Report.pdf', 'technical_report'),
            self._doc('Corporate-Presentation.pdf', 'presentation', doc_type='presentation'),
            # PEA candidates, newest first by the year in the name.
            self._doc('Cancelled-PEA-2026.pdf', 'pea', doc_type='pea'),
            self._doc('Other-PEA-2025.pdf', 'pea', doc_type='pea', host='https://www.gov.nl.ca'),
            self._doc('Real-PEA-2024.pdf', 'pea', doc_type='pea'),
        ]
        DocumentProcessingJob.objects.create(
            url='https://testgold.com/reports/Cancelled-PEA-2026.pdf', status='cancelled',
            error_message='Auto-reverted by the morning ingestion audit: the document '
                          'opens like a news release, not a technical report.')

        async def fake_crawl(url, max_depth=2):
            return [dict(d) for d in crawled]

        with mock.patch('mcp_servers.website_crawler.crawl_company_website', fake_crawl), \
                mock.patch.object(report_hunter, 'head_size_mb', return_value=9.7) as head, \
                mock.patch('core.company_decks.refresh_from_crawl', return_value=[]) as deck_refresh, \
                self.assertLogs('core.tasks', level='INFO') as logs:
            result = auto_discover_and_process_documents_task(company_ids=[self.company.id])

        queued = set(DocumentProcessingJob.objects.filter(status='pending')
                     .values_list('url', flat=True))
        self.assertEqual(queued, {
            'https://testgold.com/reports/Strong-and-Harris-Technical-Report.pdf',
            'https://testgold.com/reports/Real-PEA-2024.pdf',
        })
        self.assertEqual(result['jobs_created'], 2)
        # Figure refused on its name, gov.nl.ca held for review; the
        # presentation goes to the deck refresh (core/company_decks.py,
        # 2026-11-30), never to the gate, and is not counted as a refusal.
        self.assertEqual(result['gated'], 2)
        deck_refresh.assert_called_once()
        self.assertEqual([d['url'] for d in deck_refresh.call_args.args[1]],
                         ['https://testgold.com/reports/Corporate-Presentation.pdf'])
        self.assertIs(deck_refresh.call_args.kwargs['apply_changes'], True)
        self.assertEqual(result['previously_cancelled'], 1)
        self.assertEqual([r['url'] for r in result['held_for_review']],
                         ['https://www.gov.nl.ca/reports/Other-PEA-2025.pdf'])
        text = '\n'.join(logs.output)
        self.assertIn('https://testgold.com/reports/Figure-3-Drill-Plan.pdf', text)
        self.assertIn('[SKIP-CANCELLED]', text)
        self.assertNotIn('Corporate-Presentation', ' '.join(
            line for line in logs.output if '[GATED]' in line))
        # Only the two queued documents needed a HEAD.
        self.assertEqual(head.call_count, 2)

    def test_oversized_newest_stops_the_subtype_walk(self):
        """E2-1: a held 178MB newest PEA must not let the older PEA behind it queue."""
        big = 'https://testgold.com/reports/Big-PEA-2026.pdf'
        old = 'https://testgold.com/reports/Old-PEA-2023.pdf'
        crawled = [
            self._doc('Old-PEA-2023.pdf', 'pea', doc_type='pea'),
            self._doc('Big-PEA-2026.pdf', 'pea', doc_type='pea'),
        ]
        sizes = {big: 178.8, old: 10.0}

        async def fake_crawl(url, max_depth=2):
            return [dict(d) for d in crawled]

        with mock.patch('mcp_servers.website_crawler.crawl_company_website', fake_crawl), \
                mock.patch.object(report_hunter, 'head_size_mb',
                                  side_effect=lambda u, *a, **k: sizes[u]) as head, \
                self.assertLogs('core.tasks', level='INFO') as logs:
            result = auto_discover_and_process_documents_task(company_ids=[self.company.id])

        self.assertEqual([r['url'] for r in result['held_for_review']], [big])
        self.assertTrue(result['held_for_review'][0]['reason'].startswith('too large'))
        self.assertFalse(DocumentProcessingJob.objects.exists())
        self.assertEqual(result['jobs_created'], 0)
        # The older PEA was never even sized.
        self.assertEqual([c.args[0] for c in head.call_args_list], [big])
        self.assertIn('[STOP] pea: 1 older candidates not tried', '\n'.join(logs.output))

    def test_host_year_does_not_order_candidates(self):
        """A bucket's setup year in the host must not make an older file the newest."""
        bucket = 'https://wp-testgold-2026.s3.amazonaws.com'
        crawled = [
            self._doc('Old-PEA-2019.pdf', 'pea', doc_type='pea', host=bucket),
            self._doc('New-PEA-2025.pdf', 'pea', doc_type='pea'),
        ]

        async def fake_crawl(url, max_depth=2):
            return [dict(d) for d in crawled]

        with mock.patch('mcp_servers.website_crawler.crawl_company_website', fake_crawl), \
                mock.patch.object(report_hunter, 'head_size_mb', return_value=12.0):
            auto_discover_and_process_documents_task(company_ids=[self.company.id])

        self.assertEqual(list(DocumentProcessingJob.objects.values_list('url', flat=True)),
                         ['https://testgold.com/reports/New-PEA-2025.pdf'])


# Jev switched off: since c17 the audit asks Jev about every document, and a
# real TYPESAFE_API_KEY in the local .env would make these live, paid calls
# whose verdicts add review entries. These tests cover the regex audit alone;
# core/tests_jev_c17.py covers Jev's part with core.jev.ask mocked.
@override_settings(TYPESAFE_API_KEY='')
class MorningAuditTests(TestCase):
    """b70 / b71 / b137 / b139: verify_overnight_technical_ingestions_task."""

    def setUp(self):
        self.company = Company.objects.create(name='Test Gold Corp', status='public',
                                              website='https://testgold.com', is_active=True)

    def make_doc(self, url, first, n, company=None):
        doc = Document.objects.create(company=company or self.company, title=url[-40:],
                                      document_type='ni43101', file_url=url)
        DocumentChunk.objects.bulk_create([
            DocumentChunk(document=doc, chunk_index=i, text=first if i == 0 else FILLER,
                          token_count=100)
            for i in range(n)
        ])
        return doc

    def run_audit(self, **kwargs):
        return verify_overnight_technical_ingestions_task(hours=26, **kwargs)

    def test_short_release_reverted_with_flag_reopened(self):
        doc = self.make_doc('https://testgold.com/PR-File-Technical-Report-PEA.pdf',
                            LAHONTAN_1004, 2)
        job = DocumentProcessingJob.objects.create(url=doc.file_url, status='completed',
                                                   document=doc)
        release = NewsRelease.objects.create(company=self.company, title='Files PEA',
                                             url='https://testgold.com/news/1',
                                             release_date='2025-01-24')
        flag = NewsReportFlag.objects.create(news_release=release, status='reviewed_processed',
                                             hunt_status='auto_queued', processing_job=job,
                                             candidates=[{'url': doc.file_url}])
        result = self.run_audit()
        self.assertEqual(result['reverted'], [doc.id])
        self.assertFalse(Document.objects.filter(id=doc.id).exists())
        job.refresh_from_db()
        self.assertEqual(job.status, 'cancelled')
        self.assertTrue(job.error_message.startswith('Auto-reverted by the morning ingestion audit'))
        flag.refresh_from_db()
        self.assertEqual((flag.status, flag.hunt_status, flag.processing_job_id),
                         ('pending', 'found', None))

    def test_long_documents_are_reviewed_not_skipped(self):
        esg = self.make_doc('https://testgold.com/_resources/reports/WM_2025_ESG Report_FINAL.pdf',
                            WALLBRIDGE_ESG_3411, 56)
        long_release = self.make_doc('https://testgold.com/reports/release-appendix.pdf',
                                     LAHONTAN_1004, 60)
        result = self.run_audit()
        self.assertEqual(result['reverted'], [])
        review = {r['document']: ' '.join(r['reasons']) for r in result['review']}
        self.assertIn('names no report type', review[esg.id])
        self.assertIn('filename reads as', review[esg.id])
        self.assertIn('too long to revert', review[long_release.id])
        self.assertEqual(Document.objects.count(), 2)

    def test_labelled_figure_reviewed_not_reverted(self):
        doc = self.make_doc('https://testgold.com/media/2026.09.01-Figure-1-Drill-Plan-Map.pdf',
                            CASCADIA_FIGURE_3506, 1)
        result = self.run_audit()
        self.assertEqual(result['reverted'], [])
        self.assertEqual([r['document'] for r in result['review']], [doc.id])
        self.assertTrue(Document.objects.filter(id=doc.id).exists())

    def test_genuine_report_untouched_and_duplicate_listed(self):
        first = self.make_doc('https://testgold.com/RC-Gold-Technical-Report-2025.pdf',
                              RC_GOLD_3402, 40)
        twin = self.make_doc('https://testgold.com/RC-Gold-Technical-Report-2025-1.pdf',
                             RC_GOLD_3402, 40)
        result = self.run_audit()
        self.assertEqual(result['reverted'], [])
        self.assertEqual([r['document'] for r in result['review']], [twin.id])
        self.assertIn(f'document {first.id}', result['review'][0]['reasons'][0])

    def test_off_domain_host_listed(self):
        doc = self.make_doc('https://www.gov.nl.ca/em/files/publications-energy-nalcor.pdf',
                            RC_GOLD_3402.replace('Sitka Gold Corp.', 'Nalcor Energy'), 45)
        result = self.run_audit()
        self.assertEqual(result['review'][0]['document'], doc.id)
        self.assertIn('www.gov.nl.ca', ' '.join(result['review'][0]['reasons']))

    def test_image_only_still_reverted_and_dry_run_changes_nothing(self):
        doc = self.make_doc('https://testgold.com/BLM_Drill_Pad_Geology.pdf',
                            '<!-- image --> <!-- image -->', 1)
        DocumentChunk.objects.filter(document=doc).update(text='<!-- image -->')
        self.assertEqual(self.run_audit(dry_run=True)['reverted'], [doc.id])
        self.assertTrue(Document.objects.filter(id=doc.id).exists())
        self.assertEqual(self.run_audit()['reverted'], [doc.id])
        self.assertFalse(Document.objects.filter(id=doc.id).exists())


class AuditTechnicalCorpusCommandTests(TestCase):
    """b68 / b69: the corpus-wide listing and its opt-in revert."""

    def setUp(self):
        self.company = Company.objects.create(name='Lahontan Gold Corp.', status='public',
                                              website='https://lahontangoldcorp.com',
                                              is_active=True)
        self.release = Document.objects.create(
            company=self.company, title='PR File', document_type='ni43101',
            file_url='https://lahontangoldcorp.com/wp-content/uploads/2025/01/PR-File.pdf')
        DocumentChunk.objects.create(document=self.release, chunk_index=0,
                                     text=LAHONTAN_1004, token_count=100)
        self.job = DocumentProcessingJob.objects.create(url=self.release.file_url,
                                                        status='completed',
                                                        document=self.release)
        self.report = Document.objects.create(
            company=self.company, title='Santa Fe PEA', document_type='pea',
            file_url='https://lahontangoldcorp.com/wp-content/uploads/2025/01/Santa-Fe-PEA.pdf')
        DocumentChunk.objects.bulk_create([
            DocumentChunk(document=self.report, chunk_index=i,
                          text=RC_GOLD_3402 if i == 0 else FILLER, token_count=100)
            for i in range(35)])

    def test_dry_run_lists_and_changes_nothing(self):
        out = StringIO()
        call_command('audit_technical_corpus', stdout=out)
        text = out.getvalue()
        self.assertIn('1 the audit would revert', text)
        self.assertIn(str(self.release.id), text)
        self.assertEqual(Document.objects.count(), 2)

    def test_apply_needs_ids(self):
        with self.assertRaises(CommandError):
            call_command('audit_technical_corpus', '--apply', stdout=StringIO())

    def test_apply_reverts_named_ids_after_backup(self):
        with tempfile.TemporaryDirectory() as tmp, override_settings(BASE_DIR=Path(tmp)):
            call_command('audit_technical_corpus', '--apply', '--ids', str(self.release.id),
                         stdout=StringIO())
            backups = list((Path(tmp) / 'data_backups').glob('audit_technical_corpus-*.json'))
            self.assertEqual(len(backups), 1)
            payload = json.loads(backups[0].read_text(encoding='utf-8'))
        self.assertEqual([d['id'] for d in payload['documents']], [self.release.id])
        self.assertEqual(len(payload['chunks']), 1)
        self.assertEqual(payload['jobs'][0]['id'], self.job.id)
        self.assertFalse(Document.objects.filter(id=self.release.id).exists())
        self.assertTrue(Document.objects.filter(id=self.report.id).exists())
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, 'cancelled')
        self.assertIn('audit_technical_corpus', self.job.error_message)
