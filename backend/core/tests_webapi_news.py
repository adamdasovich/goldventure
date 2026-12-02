"""A news list a site's `<news-list>` component draws from its web API (2026-11-29, Altiplano Metals). No database,
no network.

Every page of the list draws the same answer whatever year its address names,
so the crawler's archive walk read the newest twenty; the answer itself holds
every release the site has.
"""

import asyncio
import json
from unittest import mock

from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc
from mcp_servers import webapi_news

PAGE_URL = 'https://apnmetals.com/news/2025/'
PAGE = ('<html><body data-template="news-list"><div id="app"><section id="news-releases">'
        '<news-list></news-list><ul class="uk-pagination"><li><a href="/news/2025/page2">2</a></li></ul>'
        '</section></div></body></html>')


def record(day, title, slug):
    return {'id': 1, 'name': slug, 'year': day[-4:], 'title': title, 'altTitle': '', 'url': f'/news/{slug}/',
            'publishFrom': day, 'attachments': None}


NEWEST = record('November 23, 2026', 'Altiplano Announces Results of Annual General and Special Meeting',
                'altiplano-announces-results-of-annual-general-and-special-meeting')
OLDEST = record('January 3, 2017', 'Altiplano Announces Joint Venture With Comet to Explore High Grade Cu-Au',
                'altiplano-announces-joint-venture-with-comet')
ANSWER = {'news': {'data': [NEWEST, OLDEST]}}


class ListAddressTests(SimpleTestCase):
    def test_the_component_names_the_sites_own_api(self):
        self.assertEqual(webapi_news.list_url(PAGE, PAGE_URL), 'https://apnmetals.com/webapi/news/list/')
        self.assertEqual(webapi_news.list_url(PAGE.encode(), PAGE_URL), 'https://apnmetals.com/webapi/news/list/')

    def test_the_browsers_copy_where_vue_has_drawn_the_list(self):
        # The crawler reads the rendered page: the element is gone, the body's template is left.
        rendered = ('<html><body data-template="news-list" class="pwcmb-active"><div id="app">'
                    '<section id="news-releases"><div><h5>Search Press Releases</h5></div></section></div></body></html>')
        self.assertEqual(webapi_news.list_url(rendered, PAGE_URL), 'https://apnmetals.com/webapi/news/list/')

    def test_the_template_alone_counts_only_when_asked(self):
        # Viva Gold, Velocity, Faraday: the agency's template on a list the server sends whole, no API (2026-12-01).
        rendered = '<html><body data-template="news-list"><a href="/news/x/">x</a></body></html>'
        self.assertEqual(webapi_news.list_url(rendered, PAGE_URL, template_counts=False), '')
        self.assertEqual(webapi_news.list_url(PAGE, PAGE_URL, template_counts=False),
                         'https://apnmetals.com/webapi/news/list/')

    def test_a_page_without_the_component(self):
        for html in ('', None, '<html><body><news-latest></news-latest></body></html>',
                     '<html><body><p>news-list</p></body></html>',
                     '<html><body data-template="home"><p>data-template="news-list"</p></body></html>'):
            self.assertEqual(webapi_news.list_url(html, PAGE_URL), '', html)


class ItemTests(SimpleTestCase):
    def test_headline_address_and_day(self):
        self.assertEqual(webapi_news.items(ANSWER), [
            {'title': 'Altiplano Announces Results of Annual General and Special Meeting',
             'href': '/news/altiplano-announces-results-of-annual-general-and-special-meeting/', 'date': '2026-11-23'},
            {'title': 'Altiplano Announces Joint Venture With Comet to Explore High Grade Cu-Au',
             'href': '/news/altiplano-announces-joint-venture-with-comet/', 'date': '2017-01-03'}])

    def test_a_record_without_a_headline_an_address_or_a_date(self):
        bad = [dict(NEWEST, title=''), dict(NEWEST, url=None), dict(NEWEST, publishFrom='soon'), 'x']
        self.assertEqual(webapi_news.items({'news': {'data': bad + [OLDEST]}}), webapi_news.items({'news': {'data': [OLDEST]}}))
        for payload in (None, [], {}, {'news': None}, {'news': {'data': 'x'}}):
            self.assertEqual(webapi_news.items(payload), [])


class FakeResponse:
    def __init__(self, payload, status=200, kind='application/json'):
        self.status, self.headers, self.url = status, {'Content-Type': kind}, 'https://x.test/'
        self._body = json.dumps(payload).encode()
        self.content = self

    async def iter_chunked(self, size):
        yield self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeSession:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def get(self, url, **kwargs):
        self.asked.append(url)
        return self.answers[len(self.asked) - 1]


class CrawlerReadTests(SimpleTestCase):
    def setUp(self):
        wc._webapi_read.set(set())
        patcher = mock.patch.object(wc, 'is_safe_url', return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def read(self, session, html=PAGE):
        return asyncio.run(wc._webapi_news_items(session, html, PAGE_URL))

    def test_every_release_on_the_pages_host_once_a_crawl(self):
        session = FakeSession(FakeResponse(ANSWER))
        items = self.read(session)
        self.assertEqual([(i['url'], i['date']) for i in items], [
            ('https://apnmetals.com/news/altiplano-announces-results-of-annual-general-and-special-meeting/', '2026-11-23'),
            ('https://apnmetals.com/news/altiplano-announces-joint-venture-with-comet/', '2017-01-03')])
        self.assertEqual(self.read(session), [])
        self.assertEqual(session.asked, ['https://apnmetals.com/webapi/news/list/'])

    def test_an_answer_that_is_not_the_list(self):
        for response in (FakeResponse({}, status=404), FakeResponse({}, kind='text/html'), FakeResponse({'news': {}})):
            wc._webapi_read.set(set())
            self.assertEqual(self.read(FakeSession(response)), [])

    def test_a_page_without_the_component_asks_for_nothing(self):
        session = FakeSession()
        self.assertEqual(self.read(session, html='<html><body><a href="/news/x">x</a></body></html>'), [])
        self.assertEqual(session.asked, [])

    def test_the_daily_crawl_asks_only_a_page_with_the_element(self):
        rendered = '<html><body data-template="news-list"><a href="/news/x/">x</a></body></html>'
        session = FakeSession(FakeResponse(ANSWER))
        self.assertEqual(asyncio.run(wc._webapi_news_items(session, rendered, PAGE_URL, history=False)), [])
        self.assertEqual(session.asked, [])
        items = asyncio.run(wc._webapi_news_items(session, PAGE, PAGE_URL, history=False))
        self.assertEqual(len(items), 2)
        self.assertEqual(session.asked, ['https://apnmetals.com/webapi/news/list/'])
