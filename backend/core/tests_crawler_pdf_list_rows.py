"""A list row that links its release's page is not a PDF release too
(2026-11-25, Yukon Metals). No database.

Strategy 4i (PDF-LIST, written for Viva Gold's ProcessWire list) takes
every <li> with a PDF link as a release. Yukon Metals' Joomla list gives
each release an <li> with the headline link to its page and an empty PDF
icon; the PDF was stored a second time under its file name or the list's
run-together text (35 rows by the history run of 2026-11-24 and the daily
crawls).
"""

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

YUKON_ROW = (
    '<li><div class="mod-articles-category-content"><img aria-hidden="true" src="/images/logo/2026/YMC.svg"/>'
    '<p class="mod-articles-category-readmore"><a class="mod-articles-category-title arrowLink" '
    'href="/news/news-2026/all-2026/yukon-metals-identifies-new-copper-gold-zones-at-az-project-2026-11-19-050502">'
    ' Read more: Yukon Metals... </a></p><span class="mod-articles-category-date">Nov 19, 2026</span>'
    '<a class="mod-articles-category-title" '
    'href="/news/news-2026/all-2026/yukon-metals-identifies-new-copper-gold-zones-at-az-project-2026-11-19-050502">'
    'Yukon Metals Identifies New Copper-Gold Zones at AZ Project With Surface Samples Grading Up to 10.41% Copper</a>'
    '</div><a class="news-list-pdf-icon" href="/images/News/2026/26_11_18_AZ_Surface_FINAL.pdf"> </a></li>')
VIVA_ROW = ('<li><div><div>Jan 14, 2026</div></div><div><a href="/site/assets/files/6001/nr_26-01_viva.pdf">'
            'Viva Gold Announces Results of Fall Drill Program at Tonopah</a></div></li>')
BUTTONS_ROW = ('<li><span>Jan 14, 2026</span> <a href="/files/nr-2026-01.pdf">Viva Gold Announces Drill Results</a>'
               ' <a href="#top">Back to the top of this page</a> <a href="mailto:ir@x.com">Contact investor relations</a>'
               ' <a href="/news">News</a></li>')


def row(html):
    return BeautifulSoup('<ul>' + html + '</ul>', 'html.parser').find('li')


class PdfListRowTests(SimpleTestCase):
    def test_a_row_with_its_page_under_the_headline(self):
        self.assertTrue(wc._links_its_own_page(row(YUKON_ROW)))

    def test_a_row_that_is_only_the_pdf(self):
        self.assertFalse(wc._links_its_own_page(row(VIVA_ROW)))

    def test_anchors_and_short_links_are_not_the_release_page(self):
        self.assertFalse(wc._links_its_own_page(row(BUTTONS_ROW)))
