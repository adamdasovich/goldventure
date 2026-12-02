"""Discovery's Q4 press-release list and its addresses (2026-12-01). No database, no network.

- A Q4 slug that ends in the timestamp Q4 appends to keep it unique
  ("...-in-Q4-2025-02-19-2026-12-00-AM/default.aspx") is no YYYY-MM-DD date:
  read as one, it moved two releases of 2026 a year back.
- A list item's "Download PDF" button beside "Read more" to the release's
  page is not a release; the page is (on a day the Q4 feed is refused the
  link readers stored the PDFs, headlined '(Headline)"(opens in new window)').
"""

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

PAGE = "https://dsvmining.com/English/news-media/press-releases/default.aspx"
DETAIL = "/English/news-media/press-releases/press-releases-details/2026/Discovery-Announces-Details/default.aspx"
PDF = "https://s21.q4cdn.com/713783313/files/doc_news/Discovery-Announces-Details-2026.pdf"

# Discovery's list item, as the browser renders it (dsvmining.com, 2026-12-01).
ITEM = (
    '<div class="module_item"><div class="module_headline-text"><p>Oct 21, 2026 '
    '<span class="module_date-time block">Discovery Announces Details of Third Quarter 2026 Results</span></p></div>'
    '<div class="module_links"><a class="button--plus" href="' + PDF + '" target="_blank">'
    '<span class="module_link-text">Download PDF <span class="sr-only">(Discovery Announces Details of Third '
    'Quarter 2026 Results)"</span></span><span class="sr-only">(opens in new window)</span></a>'
    '<a class="button--plus" href="' + DETAIL + '">Read more <span class="sr-only">about Discovery Announces '
    'Details of Third Quarter 2026 Results </span></a></div></div>'
)
PDF_ONLY = ('<div class="module_item"><div class="module_headline-text"><p>Sep 1, 2026 '
            '<span class="module_date-time">A release kept as its PDF alone</span></p></div>'
            '<div class="module_links"><a href="https://s21.q4cdn.com/1/files/doc_news/alone.pdf">Download PDF</a>'
            '</div></div>')


class Q4SlugTimestampTests(SimpleTestCase):
    Q4 = ("https://dsvmining.com/English/news-media/press-releases/press-releases-details/2026/Discovery-Reports-"
          "Strong-Earnings-Growth-and-Cash-Generation-in-Q4-2025-02-19-2026-12-00-AM/default.aspx")

    def test_the_feeds_date_stands(self):
        self.assertEqual(wc.reconcile_year_with_url('2026-02-19', self.Q4), '2026-02-19')
        self.assertEqual(wc.reconcile_day_month_with_url('2026-02-19', self.Q4), '2026-02-19')
        jan = self.Q4.replace('Strong-Earnings-Growth-and-Cash-Generation-in-Q4-2025-02-19',
                              'Produces-66718-Ounces-of-Gold-in-Fourth-Quarter-2025-01-15')
        self.assertEqual(wc.reconcile_year_with_url('2026-01-15', jan), '2026-01-15')

    def test_a_date_in_the_address_still_counts(self):
        self.assertEqual(wc.reconcile_year_with_url('2026-09-15', 'https://vrr.test/news/20220915/release'),
                         '2022-09-15')
        self.assertEqual(wc.reconcile_day_month_with_url(
            '2026-08-01', 'https://homeland.test/news/release-2026-01-08-010502'), '2026-01-08')
        self.assertEqual(wc.reconcile_year_with_url(
            '2025-11-30', 'https://mineralroad.test/news/2026-11-30-completes-first-tranche/'), '2026-11-30')


class Q4PdfNamingTests(SimpleTestCase):
    def setUp(self):
        wc._non_release_urls.set(None)

    def test_the_pdf_beside_the_releases_own_page_is_named(self):
        soup = BeautifulSoup(f'<div class="module">{ITEM}{PDF_ONLY}</div>', 'html.parser')
        self.assertEqual(wc._name_q4_pdfs(soup, PAGE), 1)
        self.assertTrue(wc._is_named_non_release(PDF))
        self.assertFalse(wc._is_named_non_release('https://s21.q4cdn.com/1/files/doc_news/alone.pdf'))
        self.assertFalse(wc._is_named_non_release('https://dsvmining.com' + DETAIL))
        self.assertEqual(wc._name_q4_pdfs(soup, PAGE), 0)  # once

    def test_the_items_own_page_and_its_pdf(self):
        item = BeautifulSoup(ITEM, 'html.parser').select_one('.module_item')
        pages, pdfs = wc._q4_item_links(item, PAGE)
        self.assertEqual(pages, ['https://dsvmining.com' + DETAIL])
        self.assertEqual(pdfs, [PDF])

    def test_a_page_without_q4_items_names_nothing(self):
        soup = BeautifulSoup(f'<ul><li><a href="{DETAIL}">x</a> <a href="{PDF}">PDF</a></li></ul>', 'html.parser')
        self.assertEqual(wc._name_q4_pdfs(soup, PAGE), 0)
        self.assertFalse(wc._is_named_non_release(PDF))


class VisibleTextTests(SimpleTestCase):
    def test_screen_reader_text_is_left_out(self):
        link = BeautifulSoup(ITEM, 'html.parser').select_one('a.button--plus')
        self.assertEqual(wc._visible_text(link), 'Download PDF')
        headline = BeautifulSoup(ITEM, 'html.parser').select_one('.module_date-time')
        self.assertEqual(wc._visible_text(headline), 'Discovery Announces Details of Third Quarter 2026 Results')
        self.assertEqual(wc._visible_text(None), '')
