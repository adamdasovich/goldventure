"""
An onboarding saves the company the site describes, or stops and says why.

Found 2026-12-03 from Karus Mining (https://www.karusmining.ca/, CSE: KARU):
three onboardings (ScrapingJob 696, 697, 698) came back as Vizsla Copper.
The homepage names its own listing in its <title> and footer, and its CEO's
biography reads "Past CEO of Vizsla Copper Corp. (TSXV: VCU)". The scraper's
whole-page search tried TSXV before CSE and read VCU; the saver found Vizsla
Copper holding VCU and returned it, and the Karus deck, filings and a project
were attached to Vizsla Copper. Two earlier tries typed without "https://"
(jobs 694, 695) failed to load, and the fallback's host of '' matched every
company on file: both were linked to 1911 Gold.

- the scraper reads the page's own title first, and passes over a listing
  written right after another issuer's name (mcp_servers/company_scraper.py)
- a company holding the scraped ticker is returned only when its website or
  a name agrees; otherwise the job fails naming it (core/views/onboarding.py)
- the form's address gets a scheme, and the fallback needs a host
"""

import asyncio
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from core.models import Company, CompanyDocument, ScrapingJob
from core.views.onboarding import (CompanyIdentityConflict, _create_or_update_company,
                                   normalize_site_url, site_host)
from mcp_servers.company_scraper import CompanyDataScraper, listing_owner, other_issuers_listing

# The Karus homepage's words, as the fetch read them on 2026-12-03.
KARUS_BIOS = (
    "Chris Donaldson, CEO & Director. Past CEO of Vizsla Copper Corp. (TSXV: VCU); "
    "most recently CEO and a director of Valkea Resources (TSXV: OZ). "
    "Director of Perseverance Metals (TSXV: PMI) and Itafos Inc. (TSXV: IFOS); "
    "formerly with Allied Gold (TSX: AAUC). "
)
KARUS_FOOTER = "© 2026 Karus Mining Inc. All rights reserved. CSE: KARU"


def scraper_named(name):
    scraper = CompanyDataScraper()
    scraper.extracted_data['company']['name'] = name
    return scraper


class ListingOwnerTests(SimpleTestCase):
    def owner(self, text, listing):
        return listing_owner(text, text.index(listing))

    def test_the_issuer_written_before_a_listing(self):
        self.assertEqual(self.owner("Past CEO of Vizsla Copper Corp. (TSXV: VCU)", "TSXV"),
                         "Vizsla Copper Corp.")
        self.assertEqual(self.owner("a director of Valkea Resources (TSXV: OZ)", "(TSXV"),
                         "Valkea Resources")

    def test_words_that_are_not_an_issuer_name(self):
        self.assertEqual(self.owner("The company's shares trade on the TSXV: ABC", "TSXV"), '')
        self.assertEqual(self.owner("Listed (TSXV: ABC)", "TSXV"), '')
        self.assertEqual(self.owner(KARUS_FOOTER, "CSE"), '')

    def test_our_own_name_is_ours(self):
        text = "Karus Mining Inc. (CSE: KARU)"
        self.assertEqual(other_issuers_listing(text, text.index("CSE"), "Karus Mining Inc."), '')
        text = "1911 Gold Corporation (TSXV: AUMB)"
        self.assertEqual(other_issuers_listing(text, text.index("TSXV"), "1911 Gold"), '')

    def test_without_our_name_nothing_is_judged(self):
        text = "Past CEO of Vizsla Copper Corp. (TSXV: VCU)"
        self.assertEqual(other_issuers_listing(text, text.index("TSXV"), ''), '')


class FindListingTests(SimpleTestCase):
    def test_bios_name_other_issuers_and_the_footer_ours(self):
        scraper = scraper_named("Karus Mining Inc.")
        self.assertEqual(scraper._find_listing(KARUS_BIOS + KARUS_FOOTER), ('KARU', 'CSE'))

    def test_a_page_of_other_issuers_listings_gives_none(self):
        scraper = scraper_named("Karus Mining Inc.")
        self.assertEqual(scraper._find_listing(KARUS_BIOS), (None, None))
        self.assertFalse(scraper._extract_ticker_from_page(None, KARUS_BIOS, "about page"))
        self.assertNotIn('ticker_symbol', scraper.extracted_data['company'])

    def test_the_about_page_takes_the_companys_own(self):
        scraper = scraper_named("Karus Mining Inc.")
        self.assertTrue(scraper._extract_ticker_from_page(None, KARUS_BIOS + KARUS_FOOTER, "about page"))
        self.assertEqual(scraper.extracted_data['company']['ticker_symbol'], 'KARU')
        self.assertEqual(scraper.extracted_data['company']['exchange'], 'CSE')

    def test_without_the_check_the_first_pattern_wins(self):
        # The page title is read this way, and an unnamed company as before.
        self.assertEqual(scraper_named("Karus Mining Inc.")._find_listing(
            KARUS_BIOS + KARUS_FOOTER, check_owner=False), ('VCU', 'TSXV'))
        self.assertEqual(scraper_named('')._find_listing(KARUS_BIOS + KARUS_FOOTER), ('VCU', 'TSXV'))


class FakeCrawler:
    def __init__(self, html):
        self.html = html

    async def arun(self, url, config=None):
        return SimpleNamespace(success=True, html=self.html)


def homepage(title, body):
    return (f"<html><head><title>{title}</title></head><body>"
            f"<main><h1>An emerging Canadian gold explorer</h1>"
            f"<section id='team'><p>{body}</p></section></main>"
            f"<footer><p>{KARUS_FOOTER}</p></footer></body></html>")


class HomepageTickerTests(SimpleTestCase):
    def scrape(self, html):
        scraper = CompanyDataScraper()
        scraper.base_url = "https://www.karusmining.ca/"
        scraper.domain = "www.karusmining.ca"
        asyncio.run(scraper._scrape_homepage(FakeCrawler(html), None))
        return scraper.extracted_data['company']

    def test_the_title_names_the_listing(self):
        company = self.scrape(homepage(
            "Karus Mining Inc. (CSE: KARU) — Emerging Canadian Gold Explorer", KARUS_BIOS))
        self.assertEqual(company['name'], "Karus Mining Inc.")
        self.assertEqual((company['ticker_symbol'], company['exchange']), ('KARU', 'CSE'))

    def test_without_it_the_bios_are_passed_over(self):
        company = self.scrape(homepage("Karus Mining Inc.", KARUS_BIOS))
        self.assertEqual((company.get('ticker_symbol'), company.get('exchange')), ('KARU', 'CSE'))

    WIDGET = ('<iframe src="https://s.tradingview.com/embed-widget/single-quote/?locale=en#'
              '%7B%22symbol%22%3A%22TSXV%3AMFG%22%2C%22width%22%3A350%7D"></iframe>')

    def test_the_sites_quote_widget_is_kept_over_the_page_text(self):
        # No listing in the title; the body names a partner's listing.
        html = homepage("Mayfair Gold", "Our drilling partner trades as CSE: ABC on the exchange.") \
            .replace("<main>", "<main>" + self.WIDGET)
        company = self.scrape(html)
        self.assertEqual((company.get('ticker_symbol'), company.get('exchange')), ('MFG', 'TSXV'))

    def test_the_title_is_read_before_the_widget(self):
        html = homepage("Karus Mining Inc. (CSE: KARU)", KARUS_BIOS).replace("<main>", "<main>" + self.WIDGET)
        company = self.scrape(html)
        self.assertEqual((company.get('ticker_symbol'), company.get('exchange')), ('KARU', 'CSE'))


class SiteAddressTests(SimpleTestCase):
    def test_a_scheme_is_added(self):
        self.assertEqual(normalize_site_url('karusmining.ca'), 'https://karusmining.ca')
        self.assertEqual(normalize_site_url(' www.karusmining.ca '), 'https://www.karusmining.ca')
        self.assertEqual(normalize_site_url('http://karusmining.ca/'), 'http://karusmining.ca/')
        self.assertEqual(normalize_site_url(''), '')
        self.assertEqual(normalize_site_url(None), '')

    def test_host(self):
        self.assertEqual(site_host('karusmining.ca'), 'karusmining.ca')
        self.assertEqual(site_host('https://WWW.KarusMining.ca/news'), 'karusmining.ca')
        self.assertEqual(site_host(''), '')
        self.assertEqual(site_host(None), '')


def karus_data(ticker='VCU', exchange='TSXV', name='Karus Mining Inc.'):
    return {'company': {'name': name, 'ticker_symbol': ticker, 'exchange': exchange}}


class TickerHolderTests(TestCase):
    def setUp(self):
        self.vizsla = Company.objects.create(
            name='Vizsla Copper Corp.', ticker_symbol='VCU', exchange='tsxv',
            website='https://vizslacopper.com/')

    def test_another_issuers_ticker_stops_the_save(self):
        before = Company.objects.count()
        with self.assertRaises(CompanyIdentityConflict) as caught:
            _create_or_update_company(karus_data(), 'https://www.karusmining.ca/', False)
        self.assertIn('Vizsla Copper Corp.', str(caught.exception))
        self.assertIn('Karus Mining Inc.', str(caught.exception))
        self.assertEqual(Company.objects.count(), before)

    def test_update_existing_does_not_write_over_it(self):
        with self.assertRaises(CompanyIdentityConflict):
            _create_or_update_company(karus_data(), 'https://www.karusmining.ca/', True)
        self.vizsla.refresh_from_db()
        self.assertEqual(self.vizsla.name, 'Vizsla Copper Corp.')

    def test_the_same_website_is_the_same_company(self):
        found = _create_or_update_company(
            karus_data(name='Vizsla Copper'), 'https://www.vizslacopper.com/', False)
        self.assertEqual(found.id, self.vizsla.id)

    def test_an_agreeing_name_is_the_same_company(self):
        found = _create_or_update_company(
            karus_data(name='Vizsla Copper Corporation'), 'https://vizsla-new-site.com/', False)
        self.assertEqual(found.id, self.vizsla.id)

    def test_a_former_name_is_the_same_company(self):
        self.vizsla.former_names = 'Karus Mining Inc.'
        self.vizsla.save()
        found = _create_or_update_company(karus_data(), 'https://www.karusmining.ca/', False)
        self.assertEqual(found.id, self.vizsla.id)

    def test_the_same_symbol_on_another_exchange_is_another_listing(self):
        created = _create_or_update_company(
            karus_data(exchange='ASX', name='Vector Copper Ltd'), 'https://vectorcu.com.au/', False)
        self.assertNotEqual(created.id, self.vizsla.id)
        self.assertEqual((created.ticker_symbol, created.exchange), ('VCU', 'asx'))

    def test_its_own_ticker_creates_it(self):
        created = _create_or_update_company(karus_data('KARU', 'CSE'), 'https://www.karusmining.ca/', False)
        self.assertEqual((created.name, created.ticker_symbol, created.exchange),
                         ('Karus Mining Inc.', 'KARU', 'cse'))


def scraped(data):
    async def fake(url, sections=None):
        return {'data': data, 'errors': []}
    return fake


class OnboardingTaskTests(TestCase):
    def setUp(self):
        self.vizsla = Company.objects.create(
            name='Vizsla Copper Corp.', ticker_symbol='VCU', exchange='tsxv',
            website='https://vizslacopper.com/')
        self.gold = Company.objects.create(name='1911 Gold Corporation', website='https://www.1911gold.com')

    def run_task(self, job, data):
        from core.tasks import scrape_and_save_company_task
        with mock.patch('mcp_servers.company_scraper.scrape_company_website', scraped(data)), \
                mock.patch('core.claude_validator.validate_scraped_data', side_effect=lambda d, u: d), \
                mock.patch('core.claude_validator.verify_onboarded_company',
                           return_value={'status': 'complete'}) as verify, \
                mock.patch('core.tasks.scrape_company_news_task.delay') as news, \
                mock.patch('core.tasks._queue_company_backfill') as backfill:
            result = scrape_and_save_company_task(job.id)
        job.refresh_from_db()
        return result, verify, news, backfill

    def test_a_clash_fails_the_job_and_touches_nothing(self):
        job = ScrapingJob.objects.create(company_name_input='https://www.karusmining.ca/',
                                         website_url='https://www.karusmining.ca/')
        data = karus_data()
        data.update({'documents': [{'title': 'Corporate Presentation', 'document_type': 'presentation',
                                    'url': 'https://www.karusmining.ca/karus-corporate-presentation.pdf'}],
                     'projects': [{'name': 'Mineral Creek'}]})
        before = Company.objects.count()
        result, verify, news, backfill = self.run_task(job, data)
        self.assertEqual(result['status'], 'error')
        self.assertEqual(job.status, 'failed')
        self.assertIsNone(job.company_id)
        self.assertIn('Vizsla Copper Corp.', job.error_messages[0])
        self.assertEqual(Company.objects.count(), before)
        self.assertFalse(CompanyDocument.objects.filter(company=self.vizsla).exists())
        self.assertFalse(self.vizsla.projects.filter(name='Mineral Creek').exists())
        self.assertFalse(verify.called or news.called or backfill.called)

    def test_a_failed_read_of_an_address_without_scheme_links_no_other_company(self):
        job = ScrapingJob.objects.create(company_name_input='karusmining.ca', website_url='karusmining.ca')
        result, verify, news, backfill = self.run_task(job, {'company': {}})
        self.assertEqual(result['status'], 'partial_success')
        self.assertNotIn(job.company_id, (self.vizsla.id, self.gold.id))
        stub = Company.objects.get(id=job.company_id)
        self.assertEqual(stub.website, 'https://karusmining.ca')


class OnboardingFormTests(TestCase):
    def test_the_form_address_gets_a_scheme(self):
        staff = get_user_model().objects.create_user(
            username='onboarder', email='onboarder@example.com', password='x' * 16, is_staff=True)
        client = APIClient()
        client.force_authenticate(staff)
        with mock.patch('core.tasks.scrape_and_save_company_task.delay',
                        return_value=SimpleNamespace(id='t1')):
            response = client.post('/api/admin/companies/scrape-save/', {'url': 'karusmining.ca'}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        job = ScrapingJob.objects.get(id=response.json()['job_id'])
        self.assertEqual(job.website_url, 'https://karusmining.ca')


class DocumentJobTests(TestCase):
    """A GPU job at the same address counts only when it is this company's
    (2026-12-03): Karus Mining's deck had been processed as Vizsla Copper's,
    and Karus's own onboarding then queued nothing."""
    URL = 'https://www.karusmining.ca/karus-corporate-presentation.pdf'

    def docs(self):
        return [{'document_type': 'presentation', 'source_url': self.URL, 'title': 'Corporate Presentation',
                 'year': 2026}]

    def test_another_companys_job_at_the_address_does_not_block(self):
        from core.models import DocumentProcessingJob
        from core.views.onboarding import _save_documents
        karus = Company.objects.create(name='Karus Mining Inc.', is_active=True, status='public')
        DocumentProcessingJob.objects.create(url=self.URL, document_type='presentation',
                                             company_name='Vizsla Copper Corp.', status='completed')
        jobs = _save_documents(karus, self.docs(), None)
        self.assertEqual([j['url'] for j in jobs], [self.URL])
        self.assertEqual(DocumentProcessingJob.objects.filter(url=self.URL, company_name='Karus Mining Inc.').count(), 1)
        # The company's own job stands, whatever the case of its name.
        DocumentProcessingJob.objects.filter(company_name='Karus Mining Inc.').update(company_name='KARUS MINING INC.')
        self.assertEqual(_save_documents(karus, self.docs(), None), [])
        self.assertEqual(DocumentProcessingJob.objects.filter(url=self.URL).count(), 2)

    def test_a_job_with_no_company_named_stands(self):
        from core.models import DocumentProcessingJob
        from core.views.onboarding import _save_documents
        karus = Company.objects.create(name='Karus Mining Inc.', is_active=True, status='public')
        DocumentProcessingJob.objects.create(url=self.URL, document_type='presentation', company_name='',
                                             status='pending')
        self.assertEqual(_save_documents(karus, self.docs(), None), [])


class OnboardingDocumentGateTests(TestCase):
    """Onboarding queues a technical report or a deck only through the gates
    the nightly discovery uses (2026-12-08): until then a release PDF or a
    figure typed 'pea' by the scraper went straight to the GPU."""

    def setUp(self):
        self.company = Company.objects.create(name='Northern Bluff Resources Inc.', is_active=True,
                                              status='public', website='https://northernbluff.com')

    def _save(self, *docs):
        from core.views.onboarding import _save_documents
        return [j['url'] for j in _save_documents(self.company, list(docs), None)]

    def test_a_report_must_pass_the_discovery_gate(self):
        big = 'https://northernbluff.com/docs/bluff-pea-technical-report-2026.pdf'
        small = 'https://northernbluff.com/docs/nr-2026-03-pea-results.pdf'
        with mock.patch('mcp_servers.report_hunter.head_size_mb', side_effect=lambda u: 14.0 if u == big else 0.4):
            urls = self._save(
                {'document_type': 'pea', 'source_url': big, 'title': 'Bluff PEA Technical Report', 'year': 2026},
                {'document_type': 'ni43101', 'source_url': small, 'title': 'News Release - PEA Results', 'year': 2026},
            )
        self.assertEqual(urls, [big])
        # The refused document is still catalogued.
        self.assertTrue(CompanyDocument.objects.filter(company=self.company, source_url=small).exists())

    def test_a_deck_whose_name_says_otherwise_is_not_queued(self):
        deck = 'https://northernbluff.com/docs/corporate-presentation-nov-2026.pdf'
        mre = 'https://northernbluff.com/docs/galway-ni43-101-mre-presentation.pdf'
        urls = self._save(
            {'document_type': 'presentation', 'source_url': deck, 'title': 'Corporate Presentation', 'year': 2026},
            {'document_type': 'fact_sheet', 'source_url': mre, 'title': 'MRE fact sheet', 'year': 2025},
        )
        self.assertEqual(urls, [deck])
