"""A Strapi news API read by the crawler (strategy STRAPI-API). No database, no network.

Q-Gold's /api/news (2026-11-29) names each item's UID `unique`, and the reader
knew `slug` and `Slug` only: every item was skipped, and the crawl saw the
dozen its page draws. The API also answers 25 items unless asked for more, in
no date order.
"""

from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

BASE = 'https://www.qgoldresources.com'


def item(day, title, **uid):
    return {'id': '123', 'documentId': 'r5p06y9nqiv3sqgjfjhki660', 'Title': title, 'Date': day,
            'CategoryName': 'News', 'Content': '<p>TORONTO, ONTARIO</p>', **uid}


BOARD = item('2025-12-03', 'QGold Strengthens Board of Directors with Appointment of Jamsheed Mehta',
             unique='q-gold-strengthens-board-of-directors-with-appointment-of-jamsheed-mehta')
DRILLS = item('2026-02-18', 'QGold Reports Results from Its Drilling Campaigns at Its Mine Centre Gold Project',
              unique='q-gold-reports-results-from-its-drilling-campaigns-at-its-mine-centre-gold-project')


class StrapiItemTests(SimpleTestCase):
    def test_the_unique_field_is_the_items_address(self):
        rows = wc._strapi_news_items({'data': [BOARD, DRILLS]}, BASE)
        self.assertEqual([(r['url'], r['date']) for r in rows], [
            (BASE + '/news/q-gold-strengthens-board-of-directors-with-appointment-of-jamsheed-mehta', '2025-12-03'),
            (BASE + '/news/q-gold-reports-results-from-its-drilling-campaigns-at-its-mine-centre-gold-project',
             '2026-02-18')])
        self.assertEqual(rows[0]['document_type'], 'news_release')

    def test_slug_and_a_v4_answer_still_read(self):
        flat = dict(BOARD, slug='board-appointment')
        flat.pop('unique')
        nested = {'id': 7, 'attributes': {'Title': DRILLS['Title'], 'Date': '2026-02-18', 'Slug': '/drill-results/'}}
        self.assertEqual([r['url'] for r in wc._strapi_news_items({'data': [flat]}, BASE)],
                         [BASE + '/news/board-appointment'])
        self.assertEqual([r['url'] for r in wc._strapi_news_items({'data': [nested]}, BASE)],
                         [BASE + '/news/drill-results'])

    def test_an_item_without_a_uid_or_a_headline_is_left_out(self):
        no_uid = item('2026-01-15', 'QGold Engages ICP Securities Inc. for Automated Market Making Services')
        short = item('2026-01-16', 'Webinar', unique='webinar')
        blank = dict(BOARD, unique='  /  ')
        self.assertEqual(wc._strapi_news_items({'data': [no_uid, short, blank, 'x', DRILLS]}, BASE),
                         wc._strapi_news_items({'data': [DRILLS]}, BASE))

    def test_an_answer_of_another_shape_gives_nothing(self):
        for payload in (None, {}, {'data': []}, {'data': [{'name': 'x', 'date': '2026-01-01'}]}, ['x'], {'data': 'x'}):
            self.assertEqual(wc._strapi_news_items(payload, BASE), [], payload)

    def test_pages(self):
        self.assertEqual(wc._strapi_page_url(BASE + '/api/news', 2),
                         BASE + '/api/news?pagination[pageSize]=100&pagination[page]=2')
        self.assertEqual(wc._strapi_page_count({'meta': {'pagination': {'page': 1, 'pageCount': 3, 'total': 51}}}), 3)
        for payload in (None, {}, {'meta': None}, {'meta': {'pagination': {'pageCount': 'x'}}}, {'data': []}):
            self.assertEqual(wc._strapi_page_count(payload), 1, payload)
