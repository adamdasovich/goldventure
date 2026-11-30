"""
WP Engine pacing (mcp_servers/website_crawler.py, 2026-11-24).

14 of the 16 hosts that answered the daily crawl with 429 are on WP Engine's
edge (141.193.213.x). Each refused crawl opened with a dozen browser loads
and API calls for CMSs a WordPress host never runs, then asked for the known
news page and got 429. On a WP Engine host the crawl now skips the other
CMSs' probes, reads the known page first, and spaces every request.
No database, no network.
"""

import asyncio
from types import SimpleNamespace
from unittest import mock
from urllib.parse import urlparse

from django.test import SimpleTestCase

from core.tests_changes_2026_11_17 import FakeCrawler, failed
from core.tests_crawler_archive_pages import KNOWN, SITE, listing_page
from mcp_servers import website_crawler as wc


def is_strapi_probe(url):
    """The Strapi probe's request, by path: since 2026-11-29 it carries paging
    (/api/news?pagination[pageSize]=100&pagination[page]=1, _strapi_page_url),
    which an address test ending in /api/news no longer matched."""
    return urlparse(url).path.endswith('/api/news')


class PacerTests(SimpleTestCase):
    def test_requests_to_a_paced_host_wait_their_turn(self):
        async def go():
            pacer = wc._HostPacer(gap=0.1)
            pacer.add('www.onebullion.com')
            loop = asyncio.get_running_loop()
            start = loop.time()
            for url in ('https://onebullion.com/2026', 'https://www.onebullion.com/news', 'https://onebullion.com/'):
                await pacer.wait(url)
            paced = loop.time() - start
            start = loop.time()
            for _ in range(3):
                await pacer.wait('https://another.test/news')
            return paced, loop.time() - start

        paced, other = asyncio.run(go())
        self.assertGreaterEqual(paced, 0.17)   # three requests, two gaps (Windows clock ticks are ~15 ms)
        self.assertLess(other, 0.02)

    def test_an_unpaced_crawl_costs_nothing(self):
        async def go():
            pacer = wc._HostPacer(gap=10)
            loop = asyncio.get_running_loop()
            start = loop.time()
            await pacer.wait('https://onebullion.com/')
            await pacer.wait('https://onebullion.com/')
            return loop.time() - start

        self.assertLess(asyncio.run(go()), 0.02)

    def test_the_browser_and_the_api_session_both_wait(self):
        async def go():
            pacer = wc._HostPacer(gap=0.1)
            pacer.add('onebullion.com')
            inner = mock.AsyncMock()
            inner.arun.return_value = 'page'
            crawler = wc._PacedCrawler(inner, pacer)
            loop = asyncio.get_running_loop()
            start = loop.time()
            self.assertEqual(await crawler.arun(url='https://onebullion.com/2026', config=None), 'page')
            hook = pacer.trace_config().on_request_start[0]
            await hook(None, None, SimpleNamespace(url='https://onebullion.com/wp-json/wp/v2/posts'))
            return loop.time() - start, inner.arun.call_args

        elapsed, call = asyncio.run(go())
        self.assertGreaterEqual(elapsed, 0.08)
        self.assertEqual(call.kwargs['url'], 'https://onebullion.com/2026')


class _RecordingSession:
    """An aiohttp session that records every URL and answers 404."""
    urls = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def get(self, url, *args, **kwargs):
        _RecordingSession.urls.append(url)

        class _Response:
            status = 404
            headers = {'Content-Type': 'text/html'}

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False
        return _Response()

    post = get


class SweepTests(SimpleTestCase):
    def sweep(self, on_wp_engine, **kwargs):
        kwargs.setdefault('cached_news_url', KNOWN)
        _RecordingSession.urls = []
        pages = {KNOWN: listing_page((5, 20, 41))}
        crawler = FakeCrawler(lambda url, n: pages.get(url.rstrip('/'), failed(404)))

        async def wp_engine(host):
            return on_wp_engine

        with mock.patch.object(wc, 'AsyncWebCrawler', lambda config=None: crawler), \
                mock.patch.object(wc.aiohttp, 'ClientSession', _RecordingSession), \
                mock.patch.object(wc, 'is_safe_url', return_value=True), \
                mock.patch.object(wc, '_news_browser_config', return_value=None), \
                mock.patch.object(wc, '_on_wp_engine', side_effect=wp_engine), \
                mock.patch.object(wc, 'WP_ENGINE_GAP_S', 0):
            items, _successful = asyncio.run(wc.crawl_html_news_pages(SITE, months=3, **kwargs))
        return [c.rstrip('/') for c in crawler.calls], list(_RecordingSession.urls), items

    def test_on_wp_engine_only_wordpress_is_probed_and_the_known_page_comes_first(self):
        calls, api_urls, items = self.sweep(True)
        self.assertEqual(calls[0], KNOWN)
        self.assertFalse([c for c in calls if c.endswith('.aspx')], calls)
        for page in (f'{SITE}/investors/regulatory-news-alerts', f'{SITE}/investors/news'):
            self.assertNotIn(page, calls[:5])
        self.assertTrue(any('/wp-json/wp/v2/' in u for u in api_urls))
        self.assertFalse([u for u in api_urls if is_strapi_probe(u) or 'blog-feed.xml' in u], api_urls)
        self.assertEqual(len(items), 3)

    def test_a_news_url_on_wp_engine_is_read(self):
        # Juggernaut, trial of 2026-11-24: the skipped BrighterIR probe had
        # held the function's `import re as regex`, which the news_url's year
        # handling reads, and the crawl died with UnboundLocalError.
        calls, _api_urls, items = self.sweep(True, custom_news_url=KNOWN, cached_news_url=None)
        self.assertEqual(calls[0], KNOWN)
        self.assertEqual(len(items), 3)

    def test_elsewhere_every_probe_still_runs(self):
        calls, api_urls, _items = self.sweep(False)
        self.assertEqual(calls[0], KNOWN)            # the known page first everywhere
        self.assertIn(f'{SITE}/news/default.aspx', calls)
        self.assertTrue(any(is_strapi_probe(u) for u in api_urls))
