"""
The address a crawl hands back as `last_working_news_url`
(website_crawler.crawl_html_news_pages, 2026-11-23).

The scrape tasks store whatever address the crawl returns. It was the first
page of the sweep to ADD a release, so where the cached listing added nothing
new (the WordPress API had supplied its releases) a later guess took its
place: on the 2026-11-23 history run Erdene's became its home page, Fitzroy's
and Legacy's a /news/all that answers 404. Now a cached listing that still
lists a recent release is kept, and otherwise only a page that added dated
releases is taken. No database, no network.
"""

import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from core.tests_crawler_archive_pages import KNOWN, SITE, TODAY, listing_page
from core.tests_changes_2026_11_17 import FakeCrawler, failed, page_result
from mcp_servers import website_crawler as wc

GUESS = f'{SITE}/news/all'


def _posts(days_ago):
    return [{
        'title': {'rendered': f'Junior Mines Reports Drill Results from Hole JM-{d} at Main Zone'},
        'link': f'{SITE}/media/junior-mines-drill-results-hole-{d}',
        'date': f'{TODAY - timedelta(days=d):%Y-%m-%dT10:00:00}',
    } for d in days_ago]


class _Response:
    def __init__(self, status, body=b'', content_type='application/json'):
        self.status = status
        self.headers = {'Content-Type': content_type}
        self.url = 'fake'
        self.charset = 'utf-8'
        self._body = body
        self.content = SimpleNamespace(iter_chunked=self._chunks)

    async def _chunks(self, _size):
        yield self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _wordpress_session(posts):
    """An aiohttp session on which the WordPress posts endpoint answers
    `posts` and everything else is a 404."""
    class Session:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def get(self, url, *args, **kwargs):
            if url.startswith(f'{SITE}/wp-json/wp/v2/posts'):
                return _Response(200, json.dumps(posts).encode())
            return _Response(404, b'', 'text/html')

        post = get
    return Session


class CachedAddressTests(SimpleTestCase):
    def sweep(self, pages, posts=(), **kwargs):
        crawler = FakeCrawler(lambda url, n: pages.get(url.rstrip('/'), failed(404)))
        with mock.patch.object(wc, 'AsyncWebCrawler', lambda config=None: crawler), \
                mock.patch.object(wc.aiohttp, 'ClientSession', _wordpress_session(list(posts))), \
                mock.patch.object(wc, 'is_safe_url', return_value=True), \
                mock.patch.object(wc, '_news_browser_config', return_value=None):
            items, successful = asyncio.run(wc.crawl_html_news_pages(SITE, months=48, thorough=True, **kwargs))
        return items, successful

    def test_a_cached_listing_the_api_had_already_read_is_kept(self):
        pages = {
            KNOWN: listing_page((5, 20, 41)),          # what the API gave, nothing new
            GUESS: listing_page((5, 20, 41, 700)),     # one older release besides
        }
        items, successful = self.sweep(pages, posts=_posts((5, 20, 41)), cached_news_url=KNOWN)
        self.assertEqual(successful, KNOWN)
        self.assertEqual(len(items), 4)

    def test_a_cached_listing_that_is_no_longer_current_gives_way(self):
        # Its newest release is 200 days old: a stale archive, not the listing.
        pages = {
            KNOWN: listing_page((200, 300, 400)),
            GUESS: listing_page((5, 20, 41)),
        }
        _items, successful = self.sweep(pages, posts=_posts((200, 300, 400)), cached_news_url=KNOWN)
        self.assertEqual(successful.rstrip('/'), GUESS)

    def test_a_page_with_no_dated_release_is_never_the_address(self):
        undated = page_result(
            '<html><body><article class="news-item"><h3><a href="/media/junior-mines-annual-meeting-notice">'
            'Junior Mines Announces Results of its Annual General Meeting of Shareholders</a></h3>'
            '</article></body></html>')
        pages = {KNOWN: failed(404), f'{SITE}/news': undated, GUESS: listing_page((5, 20, 41))}
        items, successful = self.sweep(pages, cached_news_url=KNOWN)
        self.assertTrue(any(not i.get('date') for i in items), 'the undated page was read')
        self.assertEqual(successful.rstrip('/'), GUESS)


class SameListingTests(SimpleTestCase):
    """The sweep's "is this the company's own news address" (2026-11-23):
    was a string prefix on the address without its query."""

    def test_the_listing_and_its_year_and_numbered_pages(self):
        for url in ('https://metalsource.ca/news/', 'https://www.metalsource.ca/news/2025',
                    'https://metalsource.ca/news/page/3/'):
            self.assertTrue(wc._same_listing(url, 'https://metalsource.ca/news'), url)

    def test_a_longer_path_is_another_page(self):
        # MetalSource's sweep ended on /news-releases/ as if it were /news.
        self.assertFalse(wc._same_listing('https://metalsource.ca/news-releases/', 'https://metalsource.ca/news'))

    def test_a_news_url_with_a_query_matches_itself(self):
        self.assertTrue(wc._same_listing('https://x.ca/news?cat=press', 'https://x.ca/news?cat=press'))
        self.assertTrue(wc._same_listing('https://x.ca/news?cat=press&page=2', 'https://x.ca/news?cat=press'))
        self.assertFalse(wc._same_listing('https://x.ca/news?cat=blog', 'https://x.ca/news?cat=press'))


class NewerYearPagesTests(SimpleTestCase):
    """A known address that names a year hands over to the next year's page
    in January (2026-11-23): the old year still lists December's releases,
    so the daily crawl's sweep ended on it before the new page was asked."""

    def test_each_way_a_listing_names_its_year(self):
        for url, expected in (
                ('https://www.cerradogold.com/news-media/news-2026', ['https://www.cerradogold.com/news-media/news-2027']),
                ('https://voltametals.ca/press-releases-2026', ['https://voltametals.ca/press-releases-2027']),
                ('https://grizzlydiscoveries.com/news/2026', ['https://grizzlydiscoveries.com/news/2027']),
                ('https://argentasilver.com/2026', ['https://argentasilver.com/2027']),
                ('https://bluelagoonresources.com/news/?current_year=2026',
                 ['https://bluelagoonresources.com/news/?current_year=2027'])):
            self.assertEqual(wc._newer_year_pages(url, 2027), expected, url)

    def test_two_years_behind_asks_for_both_newest_first(self):
        self.assertEqual(wc._newer_year_pages('https://athenagold.com/2025', 2027),
                         ['https://athenagold.com/2027', 'https://athenagold.com/2026'])

    def test_the_current_year_or_no_year_asks_for_nothing(self):
        for url in ('https://www.cerradogold.com/news-media/news-2027', 'https://junior.test/news',
                    'https://junior.test/news/2026/page/2'):
            self.assertEqual(wc._newer_year_pages(url, 2027), [], url)

    def test_a_later_year_of_the_cached_listing_is_not_undone(self):
        self.assertTrue(wc._is_newer_year_of('https://junior.test/news/2027', 'https://junior.test/news/2026'))
        self.assertFalse(wc._is_newer_year_of('https://junior.test/news/2026/page/2', 'https://junior.test/news/2026'))
        self.assertFalse(wc._is_newer_year_of('https://junior.test/press/2027', 'https://junior.test/news/2026'))

    def test_the_sweep_asks_for_the_new_year_before_the_known_page(self):
        known = f'{SITE}/news/{TODAY.year - 1}'
        newer = f'{SITE}/news/{TODAY.year}'
        pages = {known: listing_page((5, 20, 41)), newer: listing_page((2, 9, 16))}
        crawler = FakeCrawler(lambda url, n: pages.get(url.rstrip('/'), failed(404)))
        with mock.patch.object(wc, 'AsyncWebCrawler', lambda config=None: crawler), \
                mock.patch.object(wc.aiohttp, 'ClientSession', _wordpress_session([])), \
                mock.patch.object(wc, 'is_safe_url', return_value=True), \
                mock.patch.object(wc, '_news_browser_config', return_value=None):
            _items, successful = asyncio.run(wc.crawl_html_news_pages(SITE, months=3, cached_news_url=known))
        calls = [c.rstrip('/') for c in crawler.calls]
        # The known page is fetched first (2026-11-24, before the probes a
        # rate-limited host answers 429 to); its answer is read in the sweep
        # after the newer year's page, which is what hands the address over.
        self.assertEqual(calls[0], known)
        self.assertIn(newer, calls)
        self.assertEqual(calls.count(known), 1)
        self.assertEqual(successful.rstrip('/'), newer)
