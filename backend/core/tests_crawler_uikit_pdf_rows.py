"""UIkit rows whose only link is a PDF (website_crawler, strategy 5b-UIKIT).

Azimut's news page lists 499 releases in one layout: date column, headline
column, links column. The 33 newest have a VIEW link to a page; the 464
before them have a PDF alone, and the reader skipped every row without a
page link (2026-11-23: 32 releases on file). Markup below is the site's.
No database, no network."""
import asyncio
from datetime import datetime, timedelta
from unittest import mock

from django.test import SimpleTestCase

from core.tests_changes_2026_11_17 import FakeCrawler, NoApiSession, failed, page_result
from mcp_servers import website_crawler as wc

SITE = 'https://www.azimut-exploration.test'
NEWS = f'{SITE}/news'
TODAY = datetime.now()
COLUMNS = ('uk-width-1-4@s', 'uk-width-expand@s', 'uk-width-1-5@s uk-text-right')


def row(days_ago, title, view=None, pdf=None, columns=COLUMNS):
    day = TODAY - timedelta(days=days_ago)
    links = ''
    if view:
        links += f'<div class="uk-display-inline-block"><a class="" href="{view}" title="View">VIEW</a></div>'
    if pdf:
        links += (f'<div class="uk-display-inline-block uk-margin-small-left"><a class="" href="{pdf}" '
                  f'rel="nofollow noreferrer" target="_blank"> PDF </a></div>')
    return (f'<div class="year" data-year="{day:%Y}"><div class="uk-grid-small" uk-grid uk-margin>'
            f'<div class="{columns[0]}"> {day:%B %d, %Y} </div>'
            f'<div class="{columns[1]}"> {title} </div>'
            f'<div class="{columns[2]}">{links}</div></div><hr /></div>')


PAGE_ROWS = [
    row(20, 'Azimut Undertakes New Mineral Resource Estimate on the Patwon Gold Deposit',
        view='/news/azimut-undertakes-new-mineral-resource-estimate/', pdf='/site/assets/files/7457/azm_patwon_mre.pdf'),
    row(45, 'Azimut Reports Drilling Results from the Wabamisk Antimony-Gold Project',
        view='/news/azimut-reports-drilling-results-wabamisk/', pdf='/site/assets/files/7440/azm_wabamisk_results.pdf'),
    row(80, 'Azimut Closes Non-Brokered Private Placement of $6 Million',
        view='/news/azimut-closes-non-brokered-private-placement/', pdf='/site/assets/files/7421/azm_financing.pdf'),
]
PDF_ROWS = [
    row(460, 'Azimut and KGHM Resume Drilling on the Perseus High-Grade Nickel-PGE Discovery at Kukamas',
        pdf='/site/assets/files/7352/azm_kghm_kukamas_2025_drilling_en_wfig.pdf'),
    row(1080, 'Azimut Signs Option Agreement for its Pilipas Property, James Bay Region, Quebec',
        pdf='/site/assets/files/7149/azm_ophir_pilipas_agreement_en.pdf'),
    row(1300, 'Azimut and SOQUEM Report Channel Sampling Results from the Pikwa Property',
        pdf='/site/assets/files/7011/azm_soquem_pikwa_channels_en.pdf'),
]


def page(rows):
    return page_result('<html><body><div class="news-list">' + ''.join(rows) + '</div></body></html>')


class UikitPdfRowTests(SimpleTestCase):
    def crawl(self, rows, months=48):
        pages = {NEWS: page(rows)}
        crawler = FakeCrawler(lambda url, n: pages.get(url.rstrip('/'), failed(404)))
        with mock.patch.object(wc, 'AsyncWebCrawler', lambda config=None: crawler), \
                mock.patch.object(wc.aiohttp, 'ClientSession', NoApiSession), \
                mock.patch.object(wc, 'is_safe_url', return_value=True), \
                mock.patch.object(wc, '_news_browser_config', return_value=None):
            items, _successful = asyncio.run(wc.crawl_html_news_pages(SITE, months=months, custom_news_url=NEWS))
        return {i['url']: i for i in items}

    def test_a_pdf_only_row_is_read_beside_rows_with_a_page(self):
        items = self.crawl(PAGE_ROWS + PDF_ROWS)
        self.assertEqual(len(items), 6)
        pdf = items[f'{SITE}/site/assets/files/7149/azm_ophir_pilipas_agreement_en.pdf']
        self.assertEqual(pdf['title'], 'Azimut Signs Option Agreement for its Pilipas Property, James Bay Region, Quebec')
        self.assertEqual(pdf['date'], f'{TODAY - timedelta(days=1080):%Y-%m-%d}')
        # A row with a page keeps the page as its address, not the PDF beside it.
        self.assertIn(f'{SITE}/news/azimut-closes-non-brokered-private-placement/', items)
        self.assertNotIn(f'{SITE}/site/assets/files/7421/azm_financing.pdf', items)

    def test_pdf_rows_alone_are_left(self):
        # No row with a page: a dated list of PDFs may be filings.
        self.assertEqual(self.crawl(PDF_ROWS), {})

    def test_two_page_rows_are_not_enough(self):
        items = self.crawl(PAGE_ROWS[:2] + PDF_ROWS)
        self.assertEqual(len(items), 2)
        self.assertEqual(wc.UIKIT_PDF_MIN_PAGE_ROWS, 3)

    def test_a_pdf_row_in_another_layout_is_left(self):
        filings = row(200, 'Condensed Interim Financial Statements for the Third Quarter',
                      pdf='/site/assets/files/7300/azm_q3_fs.pdf',
                      columns=('uk-width-1-3@s', 'uk-width-expand@s', 'uk-width-auto'))
        items = self.crawl(PAGE_ROWS + PDF_ROWS[:1] + [filings])
        self.assertEqual(len(items), 4)
        self.assertNotIn(f'{SITE}/site/assets/files/7300/azm_q3_fs.pdf', items)

    def test_a_row_with_a_page_link_the_reader_does_not_take_is_not_stored_under_its_pdf(self):
        # The page is the release's address (2026-11-23 review): the row is
        # left alone, as before the PDF rows were read, rather than stored
        # under the PDF beside it.
        other = row(120, 'Azimut Reports the Results of its Annual General Meeting of Shareholders',
                    pdf='/site/assets/files/7400/azm_agm.pdf')
        other = other.replace(
            '<div class="uk-display-inline-block uk-margin-small-left">',
            '<div class="uk-display-inline-block"><a href="/investors/azimut-agm-results/">Read</a></div>'
            '<div class="uk-display-inline-block uk-margin-small-left">', 1)
        items = self.crawl(PAGE_ROWS + [other])
        self.assertNotIn(f'{SITE}/site/assets/files/7400/azm_agm.pdf', items)

    def test_a_row_past_the_window_is_not_stored(self):
        old = row(2000, 'Azimut Options the Eleonore South Property to Eastmain Resources',
                  pdf='/site/assets/files/5120/azm_eleonore_south_en.pdf')
        self.assertEqual(len(self.crawl(PAGE_ROWS + [old])), 3)
