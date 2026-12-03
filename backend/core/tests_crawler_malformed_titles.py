"""Two headlines the crawler built wrong (2026-12-02). No database, no network.

Tectonic Metals' /news rows hold the headline in a `.title` div (strategy 4d.9,
NEWS-LISTING). clean_news_title took a title with more than two slashes for a
URL and put the title-cased slug in its place, so a headline with three grades,
"Intersects 5.61 g/t Au Over 41.15 m, Including 12.94 g/t Au Over 13.72 m,
Within 2.86 g/t Au Over 91.44 m", was stored as "Intersects 561 Gt Au Over 4115
M Including 1294 Gt Au Over 1372 M ..." (#22628, #22151; the daily crawl wrote
it back each morning). A headline with two grades kept its own.

SEGO's pages carry a "Recent News" sidebar whose <li> rows each link one PDF
three times: a thumbnail, the headline and the date. Strategy 4i (PDF-LIST)
took the first link, found it wordless, and read the text of its nearest
<div>, which was the page's content row: the search box, the first card and
the rest of the sidebar run together, "Search for:Search15 Oct, 26Sego
Resources Selects ...", stored on both releases the widget lists (#22185,
#21729).
"""

import asyncio
from datetime import datetime, timedelta
from unittest import mock

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from core.tests_changes_2026_11_17 import FakeCrawler, NoApiSession, failed, page_result
from mcp_servers import website_crawler as wc

SITE = 'https://junior.test'
TODAY = datetime.now()

THREE_GRADES = ('Tectonic Metals Intersects 5.61 g/t Au Over 41.15 m, Including 12.94 g/t Au Over 13.72 m, Within '
                '2.86 g/t Au Over 91.44 m, Strengthening Evidence for a Second Gold System at the Flat Gold Project')
THREE_GRADES_SLUG = ('tectonic-metals-intersects-561-gt-au-over-4115-m-including-1294-gt-au-over-1372-m-within-286-gt'
                     '-au-over-9144-m-strengthening-evidence-for-a-second-gold-system-at-the--flat-gold-project')
TWO_GRADES = ('Tectonic Metals Drills 1.40 g/t Au Over 30.00 Metres, Including 4.58 g/t Au Over 4.50 Metres, '
              'Extending Higher-Grade Corridor to 300 Metres Vertical Depth')
TWO_GRADES_SLUG = ('tectonic-metals-drills-140-gt-au-over-3000-metres-including-458-gt-au-over-450-metres-extending'
                   '--higher-grade-corridor-to-300-metres-vertical-depth')
OCT = 'Sego Resources Selects Drill Holes And Prepares For Drilling Strong Chargeability Anomalies Deep Below The Cuba'
SEP = 'Multiple Deep IP Targets Identified Beneath Cuba Copper Gold Zone & The South Gold Zone'


def day(days_ago):
    return TODAY - timedelta(days=days_ago)


def tectonic_page():
    rows = ''.join(
        f'<div class="item column"><div class="date">{day(d):%b %d, %Y}</div>'
        f'<div class="image" style="background-image: url(/_resources/news/news-bg-8.jpg);"></div>'
        f'<div class="title">{title}</div>'
        f'<a href="{slug}" class="button" aria-label="{title}">Read +</a></div>'
        for d, title, slug in ((10, THREE_GRADES, THREE_GRADES_SLUG), (40, TWO_GRADES, TWO_GRADES_SLUG)))
    return f'<html><body><main><div class="container"><div class="news-listing">{rows}</div></div></main></body></html>'


def sidebar_row(pdf, title, when):
    return (f'<li><a aria-label=" (opens in a new tab)" href="{pdf}" target="_blank"><span class="dsvy-rpw-img">'
            f'<img alt="" src="/wp-content/uploads/2022/03/fav-150x150.png"/></span></a>'
            f'<span class="dsvy-rpw-content"> <span class="dsvy-rpw-title"><a href="{pdf}" target="_blank">{title}</a>'
            f'</span> <span class="dsvy-rpw-date"><a href="{pdf}" target="_blank">{when:%B %d, %Y}</a></span> </span>'
            f'</li>')


OCT_PDF = f'{SITE}/wp-content/uploads/2026/10/October-15-2026-Sego-Resources-Selects-Drill-Holes.pdf'
SEP_PDF = f'{SITE}/wp-content/uploads/2026/09/SEPTEMBER-DEEP-IP-FOR-RELEASE.pdf'


def sego_page():
    """SEGO's WordPress theme, as the browser read /investors/news/ on 2026-12-02: the
    search form, the (empty) content area and the sidebar are the children of one
    `div.row`, and the "Recent News" rows have no <div> of their own."""
    rows = sidebar_row(OCT_PDF, OCT, day(10)) + sidebar_row(SEP_PDF, SEP, day(30))
    return (
        '<html><body><div class="site-content container" id="content"><div class="row multi-columns-row">'
        '<div class="dsvy-header-search-form-wrapper"><form><label><span>Search for:</span><input type="search">'
        '</label><button>Search</button></form></div>'
        '<div class="content-area col-md-9" id="primary"><p>Nothing found.</p></div>'
        '<aside class="widget-area col-md-3" id="secondary">'
        '<aside class="widget colza_recent_posts_widget" id="colza_recent_posts_widget-1">'
        '<h2 class="widget-title"><span>Recent News</span></h2>'
        f'<ul class="dsvy-rpw-list">{rows}</ul></aside>'
        '<aside class="widget widget_categories"><h2>Categories</h2><ul><li><a href="/category/news/">Company News'
        '</a></li></ul></aside></aside></div></div></body></html>')


def crawl(page, listing, months=12):
    crawler = FakeCrawler(lambda url, n: page_result(page) if url.rstrip('/') == listing else failed(404))
    wc._seen_slugs.set({})
    with mock.patch.object(wc, 'AsyncWebCrawler', lambda config=None: crawler), \
            mock.patch.object(wc.aiohttp, 'ClientSession', NoApiSession), \
            mock.patch.object(wc, 'is_safe_url', return_value=True), \
            mock.patch.object(wc, '_news_browser_config', return_value=None):
        items, _successful = asyncio.run(wc.crawl_html_news_pages(SITE, months=months, custom_news_url=listing))
    return {i['url']: i for i in items if i.get('date')}


class SlashesInAHeadlineTests(SimpleTestCase):
    def test_three_grades_are_a_headline_not_a_url(self):
        url = f'{SITE}/news/{THREE_GRADES_SLUG}'
        self.assertEqual(wc.clean_news_title(THREE_GRADES, url), THREE_GRADES)
        spread = 'Acme Drills 1.2 g/t Au and 30 g/t Ag (2.1 g/t AuEq) Over 10 m; Grades 0.5 oz/t at Surface'
        self.assertEqual(wc.clean_news_title(spread, f'{SITE}/news/acme-drills-12-gt-au'), spread)

    def test_a_path_is_still_read_from_its_file_name(self):
        url = f'{SITE}/wp-content/uploads/2024/05/Sego-March-14-24-PP-news-release-final1.pdf'
        self.assertEqual(wc.clean_news_title('/wp-content/uploads/2024/05/Sego-March-14-24-PP-news-release-final1.pdf',
                                             url), 'Sego March 14 24 Pp News Release Final1')
        url = f'{SITE}/news/acme-gold-closes-upsized-private-placement'
        self.assertEqual(wc.clean_news_title(url, url), 'Acme Gold Closes Upsized Private Placement')
        self.assertEqual(wc.clean_news_title('wp-content/uploads/2024/05/Acme%20Gold%20Final', url),
                         'Acme Gold Closes Upsized Private Placement')

    def test_the_listing_gives_both_headlines_whole(self):
        listing = f'{SITE}/news'
        items = crawl(tectonic_page(), listing, months=3)
        self.assertEqual(items[f'{SITE}/{THREE_GRADES_SLUG}']['title'], THREE_GRADES)
        self.assertEqual(items[f'{SITE}/{TWO_GRADES_SLUG}']['title'], TWO_GRADES)
        self.assertEqual(items[f'{SITE}/{THREE_GRADES_SLUG}']['date'], day(10).strftime('%Y-%m-%d'))


class SidebarPdfRowTests(SimpleTestCase):
    def test_the_rows_own_headline_link(self):
        soup = BeautifulSoup(sego_page(), 'html.parser')
        lis = soup.select('ul.dsvy-rpw-list li')
        self.assertEqual(wc._pdf_row_title(lis[0], lis[0].select_one('a')), OCT)
        self.assertEqual(wc._pdf_row_title(lis[1], lis[1].select_one('a')), SEP)

    def test_a_row_with_no_other_link_gives_its_own_words_not_the_pages(self):
        html = ('<div class="row"><form>Search for:<button>Search</button></form><ul>'
                f'<li><a href="{OCT_PDF}"><img src="/x.png"></a><span>{OCT}</span> <span>October 15, 2026</span></li>'
                f'<li><a href="{SEP_PDF}"><img src="/x.png"></a><span>{SEP}</span> <span>September 24, 2026</span></li>'
                '</ul></div>')
        li = BeautifulSoup(html, 'html.parser').select('li')[1]
        self.assertEqual(wc._pdf_row_title(li, li.select_one('a')), SEP)

    def test_a_div_inside_the_row_is_read_as_before(self):
        html = ('<ul><li><div><div>Jan 14, 2026</div></div><div><span>Viva Gold Announces Results of Fall Drill '
                'Program</span> <a href="/site/assets/files/6001/nr_26-01_viva.pdf">PDF</a></div></li></ul>')
        li = BeautifulSoup(html, 'html.parser').find('li')
        self.assertEqual(wc._pdf_row_title(li, li.select_one('a')), 'Viva Gold Announces Results of Fall Drill ProgramPDF')

    def test_the_sidebar_page_gives_each_release_its_headline(self):
        listing = f'{SITE}/investors/news'
        items = crawl(sego_page(), listing, months=3)
        self.assertEqual(items[OCT_PDF]['title'], OCT)
        self.assertEqual(items[SEP_PDF]['title'], SEP)
        self.assertEqual(items[SEP_PDF]['date'], day(30).strftime('%Y-%m-%d'))
        self.assertFalse(any('Search for' in i['title'] for i in items.values()))
