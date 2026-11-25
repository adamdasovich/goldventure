"""A Duda page whose news list a widget draws from a collection (2026-11-25,
Cosa Resources). No database, no network.

The page's markup holds no release; its script asks Duda's runtime for the
collection "News Releases" and draws the cards afterwards, usually after the
crawler's browser read had returned. The collection is read by itself, from
the address the page's own script would ask.
"""

import asyncio
import json
from datetime import datetime
from unittest import mock

from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc
from mcp_servers import duda_collection

PAGE_URL = 'https://www.cosaresources.ca/news-releases'
# The lines of Cosa's page that the reader goes by, as the site writes them.
PARAMETERS = ("<script>window.Parameters = window.Parameters || { HomeUrl: 'https://www.cosaresources.ca/', "
              "SystemID: 'US_DIRECT_PRODUCTION', SiteAlias: '32b4835a', SiteType: atob('RFVEQU9ORQ=='), };</script>")
LANGUAGE = '<script>window.collections = {}; window.currentLanguage = "ENGLISH" window.isSitePreview = false;</script>'
WIDGET = """<script>
function getArticleUrl(article) { const docLink = article.data['Document Link'];
  const pageUrl = article.page_item_url ? `/news-releases/${article.page_item_url}` : null; return pageUrl || docLink || '#'; }
async function loadData() { const collection = await dmAPI.loadCollectionsAPI();
  const result = await collection.data('News Releases') .orderBy('Published Date', 'desc') .pageSize(PAGE_SIZE) .pageNumber(page) .get(); }
</script>"""


def page(*parts):
    return '<html><head>' + ''.join(parts) + '</head><body><div class="news-widget"></div></body></html>'


COSA = page(PARAMETERS, LANGUAGE, WIDGET)
SPEC = {'alias': '32b4835a', 'collection': 'News Releases', 'sort_field': 'Published Date',
        'link_prefix': '/news-releases/', 'language': 'ENGLISH'}


def value(day, title, slug, **more):
    return {'data': {'Published Date': f'{day}T07:00', 'Title': title, 'Type of News': 'Exploration Update',
                     'body_html': '<p>Text.</p>', 'Year': int(day[:4]), **more}, 'page_item_url': slug}


NEWEST = value('2026-11-24', 'Cosa Identifies Significant Anomalies in Ambient Noise Tomography Survey at Astro',
               'cosa-identifies-significant-ant-anomalies-at-astro')
OLDER = value('2026-11-12', 'Cosa Intersects Anomalous Radioactivity at Darby Joint Venture with Denison Mines',
              'cosa-intersects-anomalous-radioactivity-at-darby')
OLD = value('2022-03-18', 'Cosa Resources Completes Initial Public Offering and Lists on the Canadian Securities Exchange',
            'cosa-resources-completes-initial-public-offering')


def answer(values, pages=1, number=0):
    return {'name': 'News Releases', 'values': values,
            'page': {'pageSize': 25, 'pageNumber': number, 'totalPages': pages, 'totalItems': 0}}


class PageSpecTests(SimpleTestCase):
    def test_everything_is_read_from_the_pages_own_script(self):
        self.assertEqual(duda_collection.page_spec(COSA), SPEC)
        self.assertEqual(duda_collection.page_spec(COSA.encode()), SPEC)

    def test_a_page_that_leaves_one_of_them_unsaid_is_not_read(self):
        for html in ('', None, '<html><body>News</body></html>',
                     page(LANGUAGE, WIDGET),                                             # no site alias
                     page(PARAMETERS, WIDGET.replace("'News Releases'", "'Team Members'")),   # another collection
                     page(PARAMETERS, WIDGET.replace('page_item_url', 'slug')),           # no address for a card
                     page(PARAMETERS, WIDGET.replace('loadCollectionsAPI', 'loadOther'))):
            self.assertIsNone(duda_collection.page_spec(html), html)

    def test_the_sort_field_and_the_language_may_be_missing(self):
        spec = duda_collection.page_spec(page(PARAMETERS, WIDGET.replace(".orderBy('Published Date', 'desc')", '')))
        self.assertEqual((spec['sort_field'], spec['language']), ('', ''))

    def test_an_address_put_together_with_a_plus(self):
        html = page(PARAMETERS, WIDGET.replace('`/news-releases/${article.page_item_url}`',
                                               "'/news/' + article.page_item_url"))
        self.assertEqual(duda_collection.page_spec(html)['link_prefix'], '/news/')


class QueryTests(SimpleTestCase):
    def test_the_address_is_the_one_the_widget_asks(self):
        self.assertEqual(
            duda_collection.query_url(PAGE_URL, SPEC, 1),
            'https://www.cosaresources.ca/rts/collections/public/32b4835a/runtime/collection/News%20Releases/query-data'
            '?pageSize=25&pageNumber=1&query=%28sortBy%3A%21%28%28direction%3Adesc%2Cfield%3A%27Published%20Date%27%29%29%29'
            '&language=ENGLISH')

    def test_without_a_sort_field_or_a_language(self):
        spec = {**SPEC, 'sort_field': '', 'language': ''}
        self.assertEqual(
            duda_collection.query_url(PAGE_URL + '/', spec),
            'https://www.cosaresources.ca/rts/collections/public/32b4835a/runtime/collection/News%20Releases/query-data'
            '?pageSize=25&pageNumber=0')


class ItemTests(SimpleTestCase):
    def test_headline_address_and_day(self):
        self.assertEqual(duda_collection.items(answer([NEWEST, OLD]), SPEC), [
            {'title': 'Cosa Identifies Significant Anomalies in Ambient Noise Tomography Survey at Astro',
             'href': '/news-releases/cosa-identifies-significant-ant-anomalies-at-astro', 'date': '2026-11-24'},
            {'title': 'Cosa Resources Completes Initial Public Offering and Lists on the Canadian Securities Exchange',
             'href': '/news-releases/cosa-resources-completes-initial-public-offering', 'date': '2022-03-18'}])

    def test_a_value_without_a_page_a_headline_or_a_date_is_left(self):
        no_page = {'data': NEWEST['data'], 'page_item_url': None}          # the widget links its PDF instead
        no_title = value('2026-10-19', '  ', 'untitled')
        no_date = {'data': {**OLDER['data'], 'Published Date': 'soon'}, 'page_item_url': 'undated'}
        self.assertEqual(duda_collection.items(answer([no_page, no_title, no_date, 'x', OLDER]), SPEC),
                         duda_collection.items(answer([OLDER]), SPEC))
        for payload in (None, [], {}, {'values': None}, {'values': 'x'}):
            self.assertEqual(duda_collection.items(payload, SPEC), [])

    def test_with_no_sort_field_the_one_field_called_a_date_is_the_day(self):
        spec = {**SPEC, 'sort_field': ''}
        self.assertEqual(duda_collection.items(answer([OLDER]), spec)[0]['date'], '2026-11-12')
        # Two of them, and nothing says which is the release's.
        two = value('2026-11-12', OLDER['data']['Title'], 'two-dates', **{'Meeting Date': '2026-12-10T10:00'})
        self.assertEqual(duda_collection.items(answer([two]), spec), [])
        self.assertEqual(duda_collection.items(answer([two]), SPEC)[0]['date'], '2026-11-12')

    def test_total_pages(self):
        self.assertEqual(duda_collection.total_pages(answer([], pages=5)), 5)
        for payload in (None, {}, {'page': None}, {'page': {'totalPages': 'x'}}):
            self.assertEqual(duda_collection.total_pages(payload), 1)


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
        wc._duda_read.set(set())
        patcher = mock.patch.object(wc, 'is_safe_url', return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def read(self, session, html=COSA, cutoff=datetime(2026, 8, 25)):
        return asyncio.run(wc._duda_collection_items(session, html, PAGE_URL, cutoff))

    def test_the_releases_come_back_as_news_items_on_the_pages_host(self):
        session = FakeSession(FakeResponse(answer([NEWEST, OLDER])))
        self.assertEqual(self.read(session), [
            {'title': 'Cosa Identifies Significant Anomalies in Ambient Noise Tomography Survey at Astro',
             'url': 'https://www.cosaresources.ca/news-releases/cosa-identifies-significant-ant-anomalies-at-astro',
             'date': '2026-11-24', 'document_type': 'news_release', 'year': '2026'},
            {'title': 'Cosa Intersects Anomalous Radioactivity at Darby Joint Venture with Denison Mines',
             'url': 'https://www.cosaresources.ca/news-releases/cosa-intersects-anomalous-radioactivity-at-darby',
             'date': '2026-11-12', 'document_type': 'news_release', 'year': '2026'}])
        self.assertEqual(session.asked, [duda_collection.query_url(PAGE_URL, SPEC, 0)])

    def test_an_older_answer_is_asked_for_only_while_the_last_ended_inside_the_window(self):
        # The first answer ends in 2022, before the window: the second of five is not asked for.
        session = FakeSession(FakeResponse(answer([NEWEST, OLD], pages=5)))
        self.assertEqual(len(self.read(session)), 2)
        self.assertEqual(len(session.asked), 1)
        # It ends inside the window: the next is read, and that is the last there is.
        wc._duda_read.set(set())
        session = FakeSession(FakeResponse(answer([NEWEST, OLDER], pages=2)),
                              FakeResponse(answer([OLDER, OLD], pages=2, number=1)))
        self.assertEqual([item['date'] for item in self.read(session)], ['2026-11-24', '2026-11-12', '2022-03-18'])
        self.assertEqual(session.asked, [duda_collection.query_url(PAGE_URL, SPEC, n) for n in (0, 1)])

    def test_a_collection_is_asked_for_once_a_crawl(self):
        session = FakeSession(FakeResponse(answer([NEWEST])))
        self.assertEqual(len(self.read(session)), 1)
        self.assertEqual(self.read(session), [])
        self.assertEqual(len(session.asked), 1)

    def test_an_answer_that_is_not_the_collection_gives_nothing(self):
        for response in (FakeResponse({}, status=404), FakeResponse({}, kind='text/html'), FakeResponse({'values': []})):
            wc._duda_read.set(set())
            self.assertEqual(self.read(FakeSession(response)), [])

    def test_a_page_that_is_not_such_a_page_asks_for_nothing(self):
        session = FakeSession()
        self.assertEqual(self.read(session, html='<html><body><a href="/news/x">News</a></body></html>'), [])
        self.assertEqual(session.asked, [])
