"""Cases for the changes of 2026-11-17, which shipped on hand checks only,
and for the known-news-page-first read of 2026-11-19. No database.

- French headlines are not stored (core/news_language.py);
- website_crawler: the bare ISO date, a month-named date in a file name,
  the Webflow, year-group, date-link and Avada list readers, the 429 stop
  of the pattern sweep, the known news page read before the fixed probes;
- `crawl_news` passes the company's news URLs;
- the Saturday briefing's dark announcement block;
- the soft time limit passes through the Snapshot email's render.
"""

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

import aiohttp
from bs4 import BeautifulSoup
from celery.exceptions import SoftTimeLimitExceeded
from django.core.management import call_command
from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc
from core.news_language import is_french_title


def soup(html):
    return BeautifulSoup(html, 'html.parser')


# ── French headlines ────────────────────────────────────────────────────────

class FrenchTitleTests(SimpleTestCase):
    def test_french_headlines(self):
        # From the 7 AM crawl's [FRENCH] lines of 2026-11-18 and 11-19.
        for title in (
            'Midland nomme Jean-François Larivière au poste de Vice-Président Exploration',
            'Midland et SOQUEM découvrent de nouveaux blocs et indices de cuivre, or et argent',
            'NioBay annonce la nomination d’un nouveau membre à son conseil d’administration',
            'Les Métaux NioBay annonce des nouvelles intersections minéralisées',
            'Exploits Discovery annonce un changement au sein de sa direction',
            'Exploits augmente et clôt la dernière tranche de son placement privé',
            'HARFANG ANNONCE LA SOUMISSION DE DEMANDES DE PERMIS D’EXPLORATION EN PROFONDEUR',
            'Retour du PDAC : Une Exploration Qui Prend de l’Altitude !',
        ):
            self.assertTrue(is_french_title(title), title)

    def test_english_headlines_with_french_names_stay(self):
        for title in (
            'La Ronge Gold Announces Closing of Private Placement',
            'Company Intersects 12 g/t Gold at Val-d’Or East',
            'Drilling Begins at Lac du Bonnet Lithium Project',
            'Les Métaux NioBay Announces New Mineralized Intersections',
            'Midland Begins a Drilling Program on its Héva Gold Project',
            'Sirios Resources Provides Update on the Cheechoo Project',
        ):
            self.assertFalse(is_french_title(title), title)

    def test_a_bilingual_headline_holding_both_versions_stays(self):
        self.assertFalse(is_french_title(
            'NioBay annonce la nomination / NioBay Announces the Appointment of a Director'))

    def test_too_short_to_judge(self):
        for title in ('', None, 'Nouvelles', 'Résultats de forage'):
            self.assertFalse(is_french_title(title), title)

    def test_the_storage_path_skips_a_french_twin(self):
        from mcp_servers import news_release_storage as storage

        french = {'title': 'NioBay annonce la nomination d’un nouveau membre à son conseil',
                  'url': 'https://niobay.test/fr/nouvelles/x', 'date': '2026-11-10'}
        with mock.patch.object(storage, 'Company') as company, \
                mock.patch.object(storage, 'Project') as project, \
                mock.patch.object(storage, 'NewsRelease') as release:
            company.DoesNotExist = Exception
            project.objects.filter.return_value.values_list.return_value = []
            stats = storage.store_news_releases('Niobay Metals', [french])
        self.assertEqual((stats['created'], stats['skipped'], stats['errors']), (0, 1, []))
        release.objects.assert_not_called()
        self.assertEqual(release.mock_calls, [], 'no lookup and no row for a French headline')


# ── dates ───────────────────────────────────────────────────────────────────

class BareIsoDateTests(SimpleTestCase):
    def test_year_first_with_any_separator(self):
        for text in ('2026-10-07', '2026.10.07', '2026/10/07', '2026-10-7', ' 2026-10-07 '):
            self.assertEqual(wc.parse_date_standalone(text), '2026-10-07', text)

    def test_an_impossible_or_mixed_date_is_not_one(self):
        self.assertIsNone(wc.parse_date_standalone('2026-13-07'))
        self.assertIsNone(wc.parse_date_standalone('2026-02-31'))
        self.assertIsNone(wc.parse_date_standalone('2026-10/07'))


class UrlNamedDateTests(SimpleTestCase):
    """Targa lists "November 10" and names its PDFs "...Nov-10-2025..."."""

    URL = 'https://targaexploration.test/wp-content/uploads/Targa-NR-Nov-10-2025-Final.pdf'

    def test_the_file_names_year_wins_when_month_and_day_agree(self):
        self.assertEqual(wc.reconcile_year_with_url('2026-11-10', self.URL), '2025-11-10')
        self.assertEqual(wc.reconcile_year_with_url(
            '2026-11-10', self.URL.replace('Nov-10-2025', 'nov_10_2025')), '2025-11-10')

    def test_another_day_or_month_leaves_the_parsed_date(self):
        self.assertEqual(wc.reconcile_year_with_url('2026-11-12', self.URL), '2026-11-12')
        self.assertEqual(wc.reconcile_year_with_url('2026-10-10', self.URL), '2026-10-10')

    def test_a_word_that_ends_in_a_month_is_not_a_date(self):
        url = 'https://x.test/files/Remar-10-2025.pdf'
        self.assertEqual(wc.reconcile_year_with_url('2026-03-10', url), '2026-03-10')

    def test_a_numeric_url_date_is_still_read_first(self):
        url = 'https://vrr.test/news/20220915/release'
        self.assertEqual(wc.reconcile_year_with_url('2026-09-15', url), '2022-09-15')


# ── list readers ────────────────────────────────────────────────────────────

class WebflowTests(SimpleTestCase):
    """Churchill Resources and Oreterra."""

    LISTING = 'https://www.churchillresources.test/media'

    @staticmethod
    def item(date, slug, title, tag=''):
        tag_html = f'<div class="tag">{tag}</div>' if tag else ''
        return (f'<div role="listitem" class="collection-item w-dyn-item"><a href="/media/{slug}" class="card">'
                f'<div class="date-tag">{date}</div>{tag_html}<h4>{title}</h4>'
                f'<div class="more">Read more</div></a></div>')

    ROWS = [
        ('November 13, 2026', 'cfo', 'Churchill Resources Announces Change in Chief Financial Officer'),
        ('August 28, 2026', 'antimony', 'Churchill Intersects 19.23% Antimony over 1.40 Metres at Black Raven'),
        ('July 9, 2026', 'financing', 'Churchill Resources Closes $3 Million Private Placement'),
    ]

    def page(self, rows):
        return soup('<div class="w-dyn-list"><div role="list" class="w-dyn-items">'
                    + ''.join(self.item(*r) for r in rows) + '</div></div>')

    def test_each_item_has_its_date_heading_and_absolute_url(self):
        items = wc._webflow_collection_items(self.page(self.ROWS), self.LISTING)
        self.assertEqual([i['date'] for i in items], ['2026-11-13', '2026-08-28', '2026-07-09'])
        self.assertEqual(items[0]['title'], self.ROWS[0][2])
        self.assertEqual(items[0]['url'], 'https://www.churchillresources.test/media/cfo')
        self.assertEqual(items[0]['year'], '2026')

    def test_the_date_and_link_side_by_side(self):
        # Oreterra: the link is not around the date.
        rows = ''.join(
            f'<div class="w-dyn-item"><div class="news-date">{d}</div>'
            f'<h3>{t}</h3><a href="/news/{s}">View</a></div>' for d, s, t in self.ROWS)
        items = wc._webflow_collection_items(soup(rows), 'https://oreterra.test/news')
        self.assertEqual([i['url'] for i in items], [f'https://oreterra.test/news/{r[1]}' for r in self.ROWS])

    def test_a_video_or_interview_is_not_a_release(self):
        rows = self.ROWS + [('October 2, 2026', 'video', 'Churchill CEO Interviewed on the Black Raven Program', 'Video')]
        items = wc._webflow_collection_items(self.page(rows), self.LISTING)
        self.assertEqual(len(items), 3)
        self.assertNotIn('https://www.churchillresources.test/media/video', [i['url'] for i in items])

    def test_two_items_are_not_a_news_list(self):
        self.assertEqual(wc._webflow_collection_items(self.page(self.ROWS[:2]), self.LISTING), [])

    def test_an_item_with_no_date_or_no_heading_is_left_out(self):
        rows = self.page(self.ROWS).decode() + (
            '<div class="w-dyn-item"><a href="/media/a"><h4>Churchill Resources Team Photograph Gallery</h4></a></div>'
            '<div class="w-dyn-item"><a href="/media/b"><div>June 1, 2026</div></a></div>')
        self.assertEqual(len(wc._webflow_collection_items(soup(rows), self.LISTING)), 3)


class YearGroupRowTests(SimpleTestCase):
    """Power Metallic: rows with a yearless date under a year heading."""

    LISTING = 'https://powermetallic.test/news/'

    @staticmethod
    def row(date, slug, title, summary=''):
        extra = f'<div><p>{summary}</p></div>' if summary else ''
        return (f'<div class="row"><a href="/{slug}/"><div>{date}</div><div><span>NEWS RELEASE</span></div>'
                f'<div><div>{title}</div></div>{extra}</a></div>')

    def page(self):
        return soup(
            '<section><div class="year">2026</div>'
            + self.row('OCT 5', 'pea', 'Power Metallic Commences Preliminary Economic Assessment at NISK')
            + self.row('Sept. 22', 'lion', 'Lion extends 25% deeper: 5.70 m @ 14.00% CuEq Rec in hole 26-125',
                       'The hole extends the Lion zone a further 150 metres down plunge of the last intercept.')
            + '</section><section><div class="year">2025</div>'
            + self.row('DEC 18', 'pp', 'Power Metallic Closes $50 Million Private Placement')
            + '</section>')

    def test_the_year_comes_from_the_heading_before_the_row(self):
        items = wc._year_group_row_items(self.page(), self.LISTING)
        self.assertEqual([i['date'] for i in items], ['2026-10-05', '2026-09-22', '2025-12-18'])
        self.assertEqual(items[0]['url'], 'https://powermetallic.test/pea/')

    def test_the_headline_is_neither_the_badge_nor_the_summary(self):
        items = wc._year_group_row_items(self.page(), self.LISTING)
        self.assertEqual(items[0]['title'], 'Power Metallic Commences Preliminary Economic Assessment at NISK')
        self.assertTrue(items[1]['title'].startswith('Lion extends 25% deeper'))

    def test_rows_with_no_year_heading_are_not_read(self):
        html = self.page().decode().replace('<div class="year">2026</div>', '').replace(
            '<div class="year">2025</div>', '')
        self.assertEqual(wc._year_group_row_items(soup(html), self.LISTING), [])

    def test_two_rows_are_not_a_news_list(self):
        html = ('<div>2026</div>' + self.row('OCT 5', 'a', 'Power Metallic Commences Preliminary Economic Assessment')
                + self.row('SEP 8', 'b', 'Power Metallic Defines High-Grade Maiden Resource at Lion'))
        self.assertEqual(wc._year_group_row_items(soup(html), self.LISTING), [])


class DateLinkTitleTests(SimpleTestCase):
    """Almadex (Squarespace): the link is the date, the headline follows it."""

    LISTING = 'https://almadexminerals.test/news-releases'
    ROWS = [
        ('October 21st, 2026', '/s/DEX-10-21-26.pdf', 'Almadex Expands Claim Block at New Hope, Provides Update'),
        ('August 25th, 2026', '/s/DEX-08-25-26.pdf', 'Almadex Commences Drilling at the King Copper-Gold Project'),
        ('June 13th, 2026', '/s/DEX-06-16-26.pdf', 'Almadex Reports Results of its Annual General Meeting'),
    ]

    def page(self, rows):
        return soup('<div class="sqs-html-content">'
                    + ''.join(f'<p><a href="{h}">{d}</a><br>{t}</p>' for d, h, t in rows) + '</div>')

    def test_the_links_date_and_the_paragraphs_headline(self):
        items = wc._date_link_title_items(self.page(self.ROWS), self.LISTING)
        self.assertEqual([i['date'] for i in items], ['2026-10-21', '2026-08-25', '2026-06-13'])
        self.assertEqual(items[0]['title'], self.ROWS[0][2])
        self.assertEqual(items[0]['url'], 'https://almadexminerals.test/s/DEX-10-21-26.pdf')

    def test_a_paragraph_with_a_second_link_is_not_such_a_row(self):
        html = self.page(self.ROWS).decode().replace(
            'Provides Update</p>', 'Provides Update <a href="/s/map.pdf">map</a></p>')
        self.assertEqual(wc._date_link_title_items(soup(html), self.LISTING), [])

    def test_a_link_whose_text_is_not_a_date(self):
        rows = [('Download the PDF 2026', h, t) for _d, h, t in self.ROWS]
        self.assertEqual(wc._date_link_title_items(self.page(rows), self.LISTING), [])

    def test_two_rows_are_not_a_news_list(self):
        self.assertEqual(wc._date_link_title_items(self.page(self.ROWS[:2]), self.LISTING), [])


class AvadaPostCardTests(SimpleTestCase):
    """Silver X: Avada's post-card grid."""

    LISTING = 'https://silverxmining.test/news/'
    ROWS = [
        ('October 30, 2026', 'ni-43-101', 'Silver X Files NI 43-101 Technical Report for the Nueva Recuperada Project'),
        ('October 8, 2026', 'q3-production', 'Silver X Grows the AgEq Processed by 42% and Gold Production in Q3'),
        ('September 22, 2026', 'resource', 'Silver X Increases Measured and Indicated Resources at Tangana'),
    ]

    @staticmethod
    def card(date, slug, title):
        return (f'<li class="fusion-layout-column fusion-post-cards-grid-column 2026">'
                f'<div class="fusion-text"><p>{date}</p></div>'
                f'<div class="fusion-title"><div><a href="/{slug}/">{title}</a></div></div>'
                f'<a class="fusion-button" href="/{slug}/">More</a></li>')

    def page(self, rows):
        return soup('<ul class="fusion-grid">' + ''.join(self.card(*r) for r in rows) + '</ul>')

    def test_each_card_has_its_date_and_headline_link(self):
        items = wc._avada_post_card_items(self.page(self.ROWS), self.LISTING)
        self.assertEqual([i['date'] for i in items], ['2026-10-30', '2026-10-08', '2026-09-22'])
        self.assertEqual(items[0]['title'], self.ROWS[0][2])
        self.assertEqual(items[0]['url'], 'https://silverxmining.test/ni-43-101/')

    def test_a_card_with_no_date_is_left_out(self):
        html = self.page(self.ROWS).decode() + self.card('Featured', 'x', 'Silver X Corporate Presentation for Investors')
        self.assertEqual(len(wc._avada_post_card_items(soup(html), self.LISTING)), 3)

    def test_two_cards_are_not_a_news_list(self):
        self.assertEqual(wc._avada_post_card_items(self.page(self.ROWS[:2]), self.LISTING), [])


# ── the pattern sweep: 429 stop, known page first ───────────────────────────

class RateLimitAnswerTests(SimpleTestCase):
    def test_a_429_by_status_or_by_message(self):
        self.assertTrue(wc._is_rate_limit_answer(SimpleNamespace(status_code=429, error_message='')))
        self.assertTrue(wc._is_rate_limit_answer(SimpleNamespace(status_code=None,
                                                                 error_message='Failed: HTTP 429')))
        self.assertTrue(wc._is_rate_limit_answer(SimpleNamespace(error_message='Too Many Requests')))

    def test_other_failures_are_not_rate_limits(self):
        for result in (SimpleNamespace(status_code=404, error_message='Not Found'),
                       SimpleNamespace(status_code=503, error_message=None),
                       SimpleNamespace(error_message='net::ERR_TIMED_OUT'),
                       SimpleNamespace()):
            self.assertFalse(wc._is_rate_limit_answer(result), result)


def page_result(html):
    return SimpleNamespace(success=True, status_code=200, html=html, error_message='')


def failed(status):
    return SimpleNamespace(success=False, status_code=status, html='', error_message=f'HTTP {status}')


class FakeCrawler:
    """AsyncWebCrawler's slice the sweep uses; `answer(url)` decides."""

    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def arun(self, url, config=None):
        self.calls.append(url)
        return self.answer(url, len(self.calls))


class NoApiSession:
    """An aiohttp session on which every request fails to connect."""

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def get(self, *args, **kwargs):
        raise aiohttp.ClientError('no network in tests')

    post = get


class SweepTests(SimpleTestCase):
    SITE = 'https://junior.test'

    def sweep(self, answer, **kwargs):
        crawler = FakeCrawler(answer)
        with mock.patch.object(wc, 'AsyncWebCrawler', lambda config=None: crawler), \
                mock.patch.object(wc.aiohttp, 'ClientSession', NoApiSession), \
                mock.patch.object(wc, 'is_safe_url', return_value=True), \
                mock.patch.object(wc, '_news_browser_config', return_value=None):
            items, successful = asyncio.run(wc.crawl_html_news_pages(self.SITE, months=3, **kwargs))
        return crawler.calls, items, successful

    def test_two_429s_in_a_row_end_the_sweep(self):
        calls, items, successful = self.sweep(lambda url, n: failed(429))
        self.assertEqual((items, successful), ([], None))
        # The first two patterns were asked, the third and the rest were not.
        self.assertIn(f'{self.SITE}/news/all/', calls)
        self.assertNotIn(f'{self.SITE}/en/news/', calls)
        self.assertNotIn(f'{self.SITE}/press-releases/', calls)

    def test_a_429_between_other_failures_does_not(self):
        # 429 on every other request never makes two in a row.
        calls, _items, _successful = self.sweep(lambda url, n: failed(429 if n % 2 else 404))
        self.assertIn(f'{self.SITE}/press-releases/', calls)
        self.assertIn(self.SITE, calls, 'the sweep ran to its last pattern, the home page')

    def news_page(self):
        today = datetime.now()
        rows = [(today - timedelta(days=d), f'release-{d}', t) for d, t in (
            (5, 'Junior Mines Intersects 12.4 g/t Gold over 6.0 Metres at Main Zone'),
            (20, 'Junior Mines Closes $4 Million Non-Brokered Private Placement'),
            (41, 'Junior Mines Appoints Jane Doe as Vice President of Exploration'))]
        return '<html><body><div class="w-dyn-items">' + ''.join(
            f'<div class="w-dyn-item"><a href="/media/{slug}"><div class="date-tag">{day:%B %d, %Y}</div>'
            f'<h4>{title}</h4></a></div>' for day, slug, title in rows) + '</div></body></html>'

    def test_the_known_news_page_is_the_first_request_and_asked_once(self):
        known = f'{self.SITE}/media'
        html = self.news_page()
        calls, items, successful = self.sweep(
            lambda url, n: page_result(html) if url == known else failed(429),
            custom_news_url=known + '/')
        self.assertEqual(calls[0], known)
        self.assertEqual(calls.count(known), 1, 'the loop reads the first answer, it does not ask again')
        self.assertEqual(len(items), 3)
        self.assertEqual(successful, known)
        # Found and current: the sweep ends on it, no guessed pattern is asked.
        self.assertNotIn(f'{self.SITE}/news/all/', calls)
        self.assertNotIn(f'{self.SITE}/press-releases/', calls)

    def test_a_known_page_that_fails_first_is_asked_again_in_its_turn(self):
        known = f'{self.SITE}/media'
        html = self.news_page()
        calls, items, _successful = self.sweep(
            lambda url, n: (page_result(html) if n > 1 else failed(503)) if url == known else failed(404),
            custom_news_url=known)
        self.assertEqual(calls[0], known)
        self.assertEqual(calls.count(known), 2)
        self.assertEqual(len(items), 3)

    def test_no_known_page_no_extra_request(self):
        calls, _items, _successful = self.sweep(lambda url, n: failed(429))
        self.assertEqual(calls[0], f'{self.SITE}/news/default.aspx')


# ── crawl_news ──────────────────────────────────────────────────────────────

class CrawlNewsCommandTests(SimpleTestCase):
    def test_it_passes_the_companys_news_urls(self):
        from core.management.commands import crawl_news

        companies = [
            SimpleNamespace(name='Solitario Resources', website='https://solitario.test',
                            news_url='https://solitario.test/news-library/',
                            last_working_news_url='https://solitario.test/news-library'),
            SimpleNamespace(name='Plain Gold', website='https://plain.test', news_url='', last_working_news_url=''),
        ]
        crawl = mock.AsyncMock(return_value=([], None))
        with mock.patch.object(crawl_news, 'Company') as company, \
                mock.patch.object(crawl_news, 'crawl_news_releases', crawl), \
                mock.patch.object(crawl_news, 'proxy_url_for', return_value=''), \
                mock.patch.object(crawl_news, 'store_news_releases') as store:
            company.objects.filter.return_value = companies
            call_command('crawl_news', '--all', stdout=mock.Mock())
        store.assert_not_called()
        first, second = (c.kwargs for c in crawl.call_args_list)
        self.assertEqual((first['url'], first['custom_news_url'], first['cached_news_url']),
                         ('https://solitario.test', 'https://solitario.test/news-library/',
                          'https://solitario.test/news-library'))
        self.assertEqual((second['custom_news_url'], second['cached_news_url']), (None, None))


# ── emails ──────────────────────────────────────────────────────────────────

ANNOUNCEMENT = {'key': 'data_exports', 'title': 'Data Exports <new>', 'text': 'Ten files as CSV.',
                'href': '/data-exports', 'cta': 'Open Data Exports'}


class AnnouncementBlockTests(SimpleTestCase):
    user = SimpleNamespace(id=7, email='reader@example.test')

    def block(self, dark, items=(ANNOUNCEMENT,), **patch):
        from core.email_service import EmailService
        with mock.patch('core.views.dashboard._announcements', return_value=list(items), **patch):
            return EmailService._announcements_html(self.user, dark=dark)

    def test_the_briefings_block_is_a_table_row_in_its_dark_colours(self):
        html = self.block(dark=True)
        self.assertTrue(html.startswith('<tr><td'))
        self.assertTrue(html.endswith('</td></tr>'))
        self.assertIn('background:#0f172a', html)
        self.assertIn('color:#f8fafc', html)
        self.assertNotIn('#8a6508', html, "none of the Snapshot's light-page link colour")
        self.assertIn('Data Exports &lt;new&gt;', html)
        self.assertIn('/data-exports', html)
        self.assertIn('Open Data Exports', html)

    def test_the_snapshots_block_is_unchanged(self):
        html = self.block(dark=False)
        self.assertFalse(html.startswith('<tr>'))
        self.assertNotIn('#0f172a', html)
        self.assertIn('Open Data Exports', html)

    def test_nothing_to_announce_or_a_failed_lookup_is_no_block(self):
        self.assertEqual(self.block(dark=True, items=()), '')
        from core.email_service import EmailService
        with mock.patch('core.views.dashboard._announcements', side_effect=RuntimeError('db')):
            self.assertEqual(EmailService._announcements_html(self.user, dark=True), '')


class SnapshotSoftLimitTests(SimpleTestCase):
    """The soft time limit is the task's signal to stop the mail loop; read
    as a failed render it let the loop run on into the hard kill."""

    user = SimpleNamespace(id=7, email='reader@example.test')
    report = SimpleNamespace(html='<html><body><p>The week</p></body></html>',
                             week_ending=datetime(2026, 11, 13).date())

    def send(self, lookup_error):
        from core.email_service import EmailService
        with mock.patch.object(EmailService, 'is_configured', return_value=True), \
                mock.patch.object(EmailService, '_send_html', return_value=True) as send, \
                mock.patch.dict('os.environ', {'OUTREACH_POSTAL_ADDRESS': '1 Test St'}), \
                mock.patch('core.views.dashboard._announcements', side_effect=lookup_error):
            sent = EmailService.send_weekly_industry_report(
                self.user, self.report, 'https://x.test/r/', 'https://x.test/u/')
        return sent, send

    def test_the_soft_limit_is_raised_not_swallowed(self):
        with self.assertRaises(SoftTimeLimitExceeded):
            self.send(SoftTimeLimitExceeded())

    def test_any_other_failed_lookup_still_sends_the_report(self):
        sent, send = self.send(RuntimeError('db'))
        self.assertTrue(sent)
        self.assertIn('The week', send.call_args[0][2])
