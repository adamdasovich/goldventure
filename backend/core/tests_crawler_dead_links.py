"""
A dead link retried under the listing it was read from
(website_crawler._retry_dead_links_under_listing, DEAD-LINK, 2026-12-03).

Amerigo's /investors/news/ links each of its three newest releases twice:
as /news/<slug>, which answers 404 in every form, and relative to the page,
/investors/news/<slug>, the release. The slug de-duplication keeps the first
it meets, the dead one, and the store moved the three rows back onto it every
morning after they had been repointed by hand. No database, no network.
"""

import asyncio
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from mcp_servers import website_crawler as wc

LISTING = 'https://www.amerigoresources.com/investors/news'
DEAD = 'https://www.amerigoresources.com/news/amerigo-renews-normal-course-issuer-bid-ncib-20261130'
LIVE = 'https://www.amerigoresources.com/investors/news/amerigo-renews-normal-course-issuer-bid-ncib-20261130'
TITLE = 'Amerigo Renews Normal Course Issuer Bid ("NCIB")'
PAGE = (f'<html><body><nav>Investors News</nav><h1>{TITLE}</h1>'
        '<p>Vancouver, November 30, 2026 - Amerigo Resources Ltd. announces ...</p></body></html>')


class _Response:
    def __init__(self, status, body=''):
        self.status = status
        self.headers = {'Content-Type': 'text/html'}
        self.url = 'fake'
        self.charset = 'utf-8'
        self._body = body.encode()
        self.content = SimpleNamespace(iter_chunked=self._chunks)

    async def _chunks(self, _size):
        yield self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _session(pages, asked):
    """An aiohttp session answering `pages` ({url: (status, html)}) and 404
    for anything else; every address asked is appended to `asked`."""
    class Session:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def get(self, url, *args, **kwargs):
            asked.append(url)
            status, html = pages.get(url, (404, ''))
            return _Response(status, html)
    return Session


class CandidateTests(SimpleTestCase):
    def test_a_link_that_dropped_the_listings_leading_directory(self):
        self.assertEqual(wc._dropped_prefix_candidate(DEAD, LISTING), LIVE)
        self.assertEqual(wc._dropped_prefix_candidate(DEAD, LISTING + '/'), LIVE)

    def test_the_www_twin_of_the_listing_counts_as_its_host(self):
        listing = 'https://amerigoresources.com/investors/news/'
        self.assertEqual(wc._dropped_prefix_candidate(DEAD, listing), LIVE)

    def test_other_shapes_are_not_candidates(self):
        for item, listing in (
                (LIVE, LISTING),  # already under the listing
                ('https://www.amerigoresources.com/amerigo-renews-ncib', LISTING),  # the site's root
                ('https://other.com/news/amerigo-renews-ncib', LISTING),  # another host
                ('https://www.amerigoresources.com/media/amerigo-renews-ncib', LISTING),  # not a tail
                ('https://www.amerigoresources.com/news/release?id=12', LISTING),  # a query
                ('https://www.amerigoresources.com/news/', LISTING)):  # no slug
            self.assertIsNone(wc._dropped_prefix_candidate(item, listing), item)

    def test_a_page_must_name_the_headline(self):
        self.assertTrue(wc._page_names_headline(PAGE, TITLE))
        self.assertFalse(wc._page_names_headline('<h1>Page not found</h1>', TITLE))


class RetryTests(SimpleTestCase):
    def run_pass(self, items, pages, listings=(LISTING,)):
        asked = []
        with mock.patch.object(wc.aiohttp, 'ClientSession', _session(pages, asked)), \
                mock.patch.object(wc, 'is_safe_url', return_value=True):
            moved = asyncio.run(wc._retry_dead_links_under_listing(items, listings))
        return moved, asked

    def test_a_dead_link_moves_under_the_listing(self):
        items = [{'url': DEAD, 'title': TITLE, 'date': '2026-11-30'}]
        moved, asked = self.run_pass(items, {LIVE: (200, PAGE)})
        self.assertEqual(moved, 1)
        self.assertEqual(items[0]['url'], LIVE)
        self.assertEqual(asked, [DEAD, LIVE])

    def test_a_working_link_stays_and_costs_one_request(self):
        sterling = 'https://www.sterlingmetals.ca/news/sterling-metals-announces-upsize'
        items = [{'url': sterling, 'title': 'Sterling Metals Announces Upsize', 'date': '2026-11-20'}]
        moved, asked = self.run_pass(items, {sterling: (200, '<h1>Sterling Metals Announces Upsize</h1>')},
                                     listings=('https://www.sterlingmetals.ca/investors/news',))
        self.assertEqual(moved, 0)
        self.assertEqual(items[0]['url'], sterling)
        self.assertEqual(asked, [sterling])

    def test_a_candidate_that_does_not_name_the_headline_is_not_taken(self):
        items = [{'url': DEAD, 'title': TITLE, 'date': '2026-11-30'}]
        moved, _ = self.run_pass(items, {LIVE: (200, '<h1>Sorry, nothing here</h1>')})
        self.assertEqual(moved, 0)
        self.assertEqual(items[0]['url'], DEAD)

    def test_a_dead_candidate_is_not_taken(self):
        items = [{'url': DEAD, 'title': TITLE, 'date': '2026-11-30'}]
        moved, _ = self.run_pass(items, {})
        self.assertEqual(moved, 0)
        self.assertEqual(items[0]['url'], DEAD)

    def test_items_of_other_shapes_cost_no_request(self):
        items = [{'url': LIVE, 'title': TITLE, 'date': '2026-11-30'}]
        moved, asked = self.run_pass(items, {})
        self.assertEqual((moved, asked), (0, []))

    def test_at_most_the_cap_is_checked(self):
        items = [{'url': f'https://www.amerigoresources.com/news/release-number-{i}', 'title': f'Release {i}',
                  'date': '2026-11-30'} for i in range(10)]
        _, asked = self.run_pass(items, {})
        self.assertEqual(len(asked), wc.DEAD_LINK_CHECKS_MAX * 2)
