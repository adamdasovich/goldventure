"""
A `.news-link` row's date is its own (strategy 4f, `_news_link_date` in
mcp_servers/website_crawler.py, 2026-11-26).

The strategy took the first date in the row's parent. Golconda's home page
holds three rows in one `#news-items`, each with its own date, so its Q2
results of August 28 were stored a second time under Nov 19, the first
row's date (release 28926).
"""

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

GOLCONDA_HOME = """
<div id="news-items">
 <div class="news-link"><a href="/news/english/display/golconda-gold-releases-financial-and-operating-results-for-q3-2026">
  <div class="news-date">Nov 19, 2026</div>
  <div class="news-title">Golconda Gold Releases Financial and Operating Results for Q3 2026</div></a></div>
 <div class="news-link"><a href="/news/english/display/golconda-gold-releases-q3-2026-production-update-at-galaxy">
  <div class="news-date">Oct 15, 2026</div>
  <div class="news-title">Golconda Gold Releases Q3 2026 Production Update at Galaxy</div></a></div>
 <div class="news-link"><a href="/news/english/display/golconda-gold-releases-financial-and-operating-results-for-q2-2026">
  <div class="news-date">Aug 28, 2026</div>
  <div class="news-title">Golconda Gold Releases Financial and Operating Results for Q2 2026</div></a></div>
</div>
"""

COSA = """
<div class="list">
 <div class="flex row">Jan 21, 2026<div class="news-link"><a href="/news/cosa-acquires-uranium-project">Cosa Acquires Uranium Project in the Athabasca Basin</a></div></div>
 <div class="flex row">Dec 3, 2025<div class="news-link"><a href="/news/cosa-closes-financing">Cosa Closes Flow-Through Financing</a></div></div>
</div>
"""


def _dates(html):
    soup = BeautifulSoup(html, 'html.parser')
    return [wc._news_link_date(el) for el in soup.select('.news-link')]


class NewsLinkDateTests(SimpleTestCase):
    def test_each_row_in_a_shared_list_keeps_its_own_date(self):
        self.assertEqual(_dates(GOLCONDA_HOME), ['2026-11-19', '2026-10-15', '2026-08-28'])

    def test_a_date_beside_the_row_in_its_own_wrapper_is_still_read(self):
        self.assertEqual(_dates(COSA), ['2026-01-21', '2025-12-03'])

    def test_a_shared_parent_lends_no_date_to_an_undated_row(self):
        html = ('<div id="news-items"><div class="news-date">Nov 19, 2026</div>'
                '<div class="news-link"><a href="/news/a">Acme Gold Intersects 10.2 Metres of 4.1 g/t Gold</a></div>'
                '<div class="news-link"><a href="/news/b">Acme Gold Closes Non-Brokered Private Placement</a></div></div>')
        self.assertEqual(_dates(html), [None, None])
