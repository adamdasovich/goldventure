"""
News cards of a date, an unlinked heading and a "Read Full Release" button
in plain <div>s (website_crawler._button_card_items, strategy 4d.7c3), the
known page read again a few seconds after it loads (LATE-LIST), and one
slug under two days read as two releases (_paths_name_other_days).

Rocky Shore Gold and Adyton Resources moved to sites built with Lovable
(React, drawn in the browser) and had stored nothing since January
(2026-11-25). Each card is a date (Rocky Shore's with a time of day after
it), an <h3> and a button; no reader took it. Rocky Shore's page asks its API
for the list after load, so the crawler's read, which does not wait for the
network, held no release at all. No database, no network.
"""

import asyncio
import re
from datetime import timedelta
from unittest import mock

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from core.tests_changes_2026_11_17 import FakeCrawler, failed, page_result
from core.tests_crawler_archive_pages import SITE, TODAY
from core.tests_crawler_cached_address import _wordpress_session
from mcp_servers import website_crawler as wc


def rocky_card(day, slug, title):
    return (f'<div class="animate-fadeIn"><div class="rounded-lg text-card-foreground shadow-sm group border">'
            f'<div class="flex flex-col p-6 space-y-4"><div class="flex flex-col sm:flex-row gap-4">'
            f'<time class="text-sm font-medium">{day:%B} {day.day}, {day:%Y} at 7:00 AM EDT</time></div>'
            f'<div class="text-left"><h3 class="font-semibold tracking-tight">{title}</h3></div></div>'
            f'<div class="flex items-center p-6 pt-6"><a class="inline-flex items-center no-underline" '
            f'href="/news/{day:%Y-%m-%d}/{slug}">Read Full Release<svg class="lucide"></svg></a></div></div></div>')


def adyton_card(day, href, title, tag=''):
    return (f'<div class="border rounded-lg p-5 flex flex-col"><div class="flex flex-wrap gap-1.5 mb-3">'
            f'{f"<span>{tag}</span>" if tag else ""}</div>'
            f'<p class="text-sm mb-2 font-body">{day:%B} {day.day}, {day:%Y}</p>'
            f'<h3 class="font-display font-semibold text-xl">{title}</h3>'
            f'<p class="line-clamp-2 mb-4">Brisbane, Australia--(Newsfile Corp. - {day:%B} {day.day}, {day:%Y}) - '
            f'Adyton Resources Corporation (TSXV: ADY) is pleased to announce that the P</p>'
            f'<a class="inline-flex items-center w-full" href="{href}" target="_blank">Read Full Release'
            f'<svg class="lucide lucide-external-link"></svg></a></div>')


ROCKY = [
    (TODAY - timedelta(days=21), 'rocky-shore-initiates-exploration-at-rocky-pond',
     'Rocky Shore Initiates Exploration at Rocky Pond; Drilling Planned for Q1 2027'),
    (TODAY - timedelta(days=30), 'rocky-shore-discovers-new-bulk-scale-mth-gold-zone',
     'Rocky Shore Discovers New Bulk-Scale MTH Gold Zone, Reports Record High-Grade Intercept'),
    (TODAY - timedelta(days=35), 'rocky-shore-gold-engages-independent-trading-group',
     'Rocky Shore Gold Engages Independent Trading Group as Market Maker'),
]


def rocky_page(cards=ROCKY):
    return ('<html><body><nav><a href="/">Home</a><a href="/news">News</a></nav><main><h1>News &amp; Updates</h1>'
            f'<h2>2026</h2><div class="grid">{"".join(rocky_card(*c) for c in cards)}</div></main></body></html>')


SHELL = ('<html><body><nav><a href="/">Home</a><a href="/news">News</a></nav>'
         '<main><h1>News &amp; Updates</h1></main></body></html>')


class ButtonCardTests(SimpleTestCase):
    def items(self, html, url=f'{SITE}/news'):
        return wc._button_card_items(BeautifulSoup(html, 'html.parser'), url)

    def test_rocky_shores_cards(self):
        items = self.items(rocky_page())
        self.assertEqual([i['title'] for i in items], [c[2] for c in ROCKY])
        self.assertEqual([i['date'] for i in items], [f'{c[0]:%Y-%m-%d}' for c in ROCKY])
        self.assertEqual(items[0]['url'], f'{SITE}/news/{ROCKY[0][0]:%Y-%m-%d}/{ROCKY[0][1]}')

    def test_adytons_cards_to_the_wire_and_to_its_own_pages(self):
        days = [TODAY - timedelta(days=d) for d in (1, 33, 61)]
        html = ('<html><body><section><h2>Press Releases</h2><div class="grid">'
                + adyton_card(days[0], 'https://www.newsfilecorp.com/release/325518/Adyton-Wapolu-Mining-Lease',
                              'Adyton Resources Announces Wapolu Mining Lease Granted')
                + adyton_card(days[1], 'https://www.newsfilecorp.com/release/320574/Adyton-Expands-Kabang',
                              'Adyton Expands Kabang Gold-Copper Corridor to 2.2 km')
                + adyton_card(days[2], '/news/adyton-grants-stock-options-and-rsus',
                              'Adyton Grants Stock Options and RSUs', tag='News')
                + '</div></section></body></html>')
        items = self.items(html)
        self.assertEqual([i['date'] for i in items], [f'{d:%Y-%m-%d}' for d in days])
        self.assertEqual(items[0]['title'], 'Adyton Resources Announces Wapolu Mining Lease Granted')
        self.assertEqual(items[2]['url'], f'{SITE}/news/adyton-grants-stock-options-and-rsus')

    def test_fewer_than_three_cards_is_not_a_news_list(self):
        self.assertEqual(self.items(rocky_page(ROCKY[:2])), [])

    def test_a_card_with_a_linked_heading_is_left_to_the_link_pass(self):
        html = rocky_page().replace('<h3 class="font-semibold tracking-tight">Rocky Shore Gold Engages',
                                    '<h3 class="font-semibold tracking-tight"><a href="/x">Rocky Shore Gold Engages')
        html = html.replace('as Market Maker</h3>', 'as Market Maker</a></h3>')
        self.assertEqual(self.items(html), [])   # two cards left, under the floor

    def test_a_card_with_two_dates_or_none_is_skipped(self):
        two = rocky_card(*ROCKY[0]).replace('</time>', '</time><span>January 5, 2026</span>')
        none = re.sub(r'<time[^>]*>.*?</time>', '', rocky_card(*ROCKY[1]))
        html = f'<html><body><div>{two}{none}{"".join(rocky_card(*c) for c in ROCKY)}</div></body></html>'
        self.assertEqual(len(self.items(html)), 3)

    def test_a_date_with_its_time_of_day(self):
        for text, expected in (('October 26, 2026 at 7:00 AM EDT', '2026-10-26'),
                               ('November 4, 2026 at 7:00 AM EST', '2026-11-04'),
                               ('October 15, 2026 at 4:15 PM EDT', '2026-10-15'),
                               ('Nov 24, 2026', '2026-11-24'),
                               ('September 2, 2026, 6:00 a.m.', '2026-09-02')):
            el = BeautifulSoup(f'<time>{text}</time>', 'html.parser').time
            self.assertEqual(wc._card_date(el), expected, text)

    def test_a_date_beside_the_block_that_holds_the_heading(self):
        # Homeland Nickel's /news (2026-12-02): the date is a sibling of the block with the
        # heading and the "Read article" button; the link pass read "Read article" as each title.
        rows = [(TODAY - timedelta(days=d), t, f) for d, t, f in (
            (22, 'Homeland Nickel Marketing Agreement', 'PR-Homeland-Nickel-Marketing-Agreement.pdf'),
            (28, 'Homeland Nickel &#8211; Appointment of Advisory Chair', 'APPOINTMENT-OF-ADVISORY-CHAIR.pdf'),
            (62, 'HOMELAND AND WESTWIN SIGN BINDING OFFTAKE AGREEMENT AT RED FLAT', 'Offtake-Red-Flat.pdf'))]
        html = ('<html><body><section class="news_list_block"><div class="news_list"><div class="row">'
                + ''.join(f'<div class="col-lg-12 news_col"><div class="text_list_item">'
                          f'<span class="post_date">{d:%B} {d:%d}, {d:%Y}</span><div class="post_content">'
                          f'<div class="title_col"><h2>{t}</h2></div><div class="links_col">'
                          f'<a class="icon_link" href="{SITE}/wp-content/uploads/{d:%Y}/{d:%m}/{f}" target="_blank">'
                          f'<span class="icon"><i class="fa-regular fa-file-pdf"></i></span>'
                          f'<span class="text">Read article</span></a></div></div></div></div>'
                          for d, t, f in rows)
                + '</div></div></section></body></html>')
        items = self.items(html)
        self.assertEqual([i['date'] for i in items], [f'{d:%Y-%m-%d}' for d, _t, _f in rows])
        self.assertEqual(items[1]['title'], 'Homeland Nickel – Appointment of Advisory Chair')
        self.assertTrue(items[0]['url'].endswith('/PR-Homeland-Nickel-Marketing-Agreement.pdf'))

    def test_a_sentence_with_a_date_in_it_is_not_a_date(self):
        el = BeautifulSoup('<p>Brisbane, Australia--(Newsfile Corp. - November 24, 2026) - Adyton</p>',
                           'html.parser').p
        self.assertIsNone(wc._card_date(el))


class SlugUnderAnotherDayTests(SimpleTestCase):
    """Rocky Shore files each release under its day and reuses headlines:
    the slug de-duplication read 9 of its 72 releases inside 48 months as
    copies of an earlier one."""

    def add(self, items, url, day):
        news = {'title': 'Rocky Shore Gold Closes First Tranche of Non-Brokered Private Placement',
                'url': url, 'date': day, 'document_type': 'news_release', 'year': day[:4]}
        return wc._add_news_item(items, news, TODAY - timedelta(days=4 * 365), 'TEST')

    def setUp(self):
        wc._seen_slugs.set({})

    def test_one_slug_under_two_days_is_two_releases(self):
        items = {}
        slug = 'rocky-shore-gold-closes-first-tranche-of-non-brokered-private-placement'
        self.assertTrue(self.add(items, f'{SITE}/news/2025-09-02/{slug}', '2025-09-02'))
        self.assertTrue(self.add(items, f'{SITE}/news/2026-02-20/{slug}', '2026-02-20'))
        self.assertTrue(self.add(items, f'{SITE}/2026/09/25/{slug}/', '2026-09-25'))
        self.assertEqual(len(items), 3)

    def test_an_address_without_a_day_is_still_a_copy(self):
        items = {}
        slug = 'rocky-shore-gold-closes-first-tranche-of-non-brokered-private-placement'
        self.assertTrue(self.add(items, f'{SITE}/news/2026-02-20/{slug}', '2026-02-20'))
        self.assertFalse(self.add(items, f'{SITE}/news/{slug}', '2026-02-20'))
        self.assertFalse(self.add(items, f'{SITE}/press/2026-02-20/{slug}', '2026-02-20'))
        self.assertEqual(len(items), 1)

    def test_the_sweep_hands_back_all_three(self):
        slug = 'rocky-shore-gold-closes-first-tranche-of-non-brokered-private-placement'
        title = 'Rocky Shore Gold Closes First Tranche of Non-Brokered Private Placement'
        page = rocky_page([(TODAY - timedelta(days=d), slug, title) for d in (20, 90, 300)])
        crawler = FakeCrawler(lambda url, n: page_result(page) if url.rstrip('/') == f'{SITE}/news' else failed(404))
        with mock.patch.object(wc, 'AsyncWebCrawler', lambda config=None: crawler), \
                mock.patch.object(wc.aiohttp, 'ClientSession', _wordpress_session([])), \
                mock.patch.object(wc, 'is_safe_url', return_value=True), \
                mock.patch.object(wc, '_news_browser_config', return_value=None):
            items, _address = asyncio.run(wc.crawl_html_news_pages(SITE, months=12, custom_news_url=f'{SITE}/news'))
        self.assertEqual(len(items), 3)


class _WaitAwareCrawler(FakeCrawler):
    """Answers by whether the read gives the page time to draw its list."""

    def __init__(self, answer):
        super().__init__(answer)
        self.waits = []

    async def arun(self, url, config=None):
        self.calls.append(url)
        late = (getattr(config, 'delay_before_return_html', 0) or 0) >= wc.LATE_LIST_DELAY_S
        self.waits.append((url.rstrip('/'), late))
        return self.answer(url, late)


class LateListTests(SimpleTestCase):
    KNOWN = f'{SITE}/news'

    def sweep(self, answer, months=3):
        crawler = _WaitAwareCrawler(answer)
        with mock.patch.object(wc, 'AsyncWebCrawler', lambda config=None: crawler), \
                mock.patch.object(wc.aiohttp, 'ClientSession', _wordpress_session([])), \
                mock.patch.object(wc, 'is_safe_url', return_value=True), \
                mock.patch.object(wc, '_news_browser_config', return_value=None):
            items, _address = asyncio.run(wc.crawl_html_news_pages(SITE, months=months, custom_news_url=self.KNOWN))
        return items, crawler

    def test_a_known_page_whose_list_arrives_late_is_read_again_waiting(self):
        def answer(url, idle):
            if url.rstrip('/') == self.KNOWN:
                return page_result(rocky_page() if idle else SHELL)
            return failed(404)
        items, crawler = self.sweep(answer)
        self.assertEqual(sorted(i['title'] for i in items), sorted(c[2] for c in ROCKY))
        self.assertEqual([u for u, idle in crawler.waits if idle], [self.KNOWN])
        self.assertFalse(crawler.waits[0][1], 'the first read does not wait')
        # Read again before the sweep's guesses: the custom page's year
        # variants come next in the queue.
        urls = [u for u, _idle in crawler.waits]
        idle_at = [idle for _u, idle in crawler.waits].index(True)
        self.assertNotIn(f'{SITE}/news/{TODAY.year}', urls[:idle_at])

    def test_a_quiet_companys_page_is_not_read_again(self):
        # Its releases are older than the daily window: listed, so not a
        # page whose list had not arrived.
        old = [(TODAY - timedelta(days=d), f'rocky-shore-old-release-{d}', f'Rocky Shore Reports Older Result {d}')
               for d in (200, 230, 260)]

        def answer(url, idle):
            if url.rstrip('/') == self.KNOWN:
                return page_result(rocky_page(old))
            return failed(404)
        items, crawler = self.sweep(answer)
        self.assertEqual(items, [])
        self.assertFalse(any(idle for _url, idle in crawler.waits))

    def test_a_page_empty_both_ways_is_read_again_once(self):
        def answer(url, idle):
            return page_result(SHELL) if url.rstrip('/') == self.KNOWN else failed(404)
        _items, crawler = self.sweep(answer)
        self.assertEqual(sum(1 for u, idle in crawler.waits if idle), 1)

    def test_a_guessed_page_is_never_read_again(self):
        def answer(url, idle):
            return page_result(SHELL)
        _items, crawler = self.sweep(answer)
        self.assertEqual({u for u, idle in crawler.waits if idle}, {self.KNOWN})
