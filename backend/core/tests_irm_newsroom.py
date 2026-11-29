"""An announcements list IRM's newsroom script draws (2026-11-29, Southern Cross Gold). No database, no network.

The company's page names the list in a `data-newsroomurl` attribute; the
list is plain HTML on IRM's host, a year at a time, ten rows a page.
"""

import asyncio
from datetime import datetime
from unittest import mock

from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc
from mcp_servers import irm_newsroom

PAGE_URL = 'https://www.southerncrossgold.com/investor/announcements'
PAGE = ('<html><head><script src="https://SXG.live.irmau.com/js/Newsroom.js"></script></head><body>'
        '<div class="w-embed" data-newsroomurl="https://SXG.live.irmau.com/ShowListPage.aspx?CategoryID=674"></div>'
        '</body></html>')
LIST = 'https://sxg.live.irmau.com/ShowListPageXml.aspx?CategoryID=674'


def row(day, title, uuid):
    href = f'https://SXG.irmau.com/pdf/{uuid}/Platform/ListPage/{title.replace(" ", "-")}.pdf'
    return (f'<div id="list-item-id-1" class="list-item"><div class="list-date">{day}</div>'
            f'<div class="list-title"><a href="{href}" class="list-url" target="_blank">{title}</a></div>'
            f'<a href="{href}" class="list-url"><img class="list-image" src="https://SXG.irmau.com/showcat.aspx" /></a></div>')


def answer(*rows, pages=()):
    pager = ''.join(f"<a href='https://SXG.irmau.com/ShowListPageXml.aspx?CategoryID=674&year=latestyear&Page={n}'>{n}</a>"
                    for n in pages)
    return f'<div class="FilterB"><a href="...&year=2025">2025</a></div><div id="divListItems">{"".join(rows)}</div>{pager}'


HOLDING = row('November 27, 2026', 'Change in substantial holding', '239334da')
WELCOME = row('November 24, 2026', "Southern Cross Gold Welcomes the Launch of 'From Mine to Prime', Case Study", 'aa11')
DRILLS = row('October 07, 2026', 'SXG Drills 3.2 m @ 41.5 g/t Au at Rising Sun', 'bb22')
OLD = row('December 18, 2024', 'Sunday Creek Drilling Update', 'cc33')


class ListAddressTests(SimpleTestCase):
    def test_the_list_the_page_names(self):
        self.assertEqual(irm_newsroom.list_urls(PAGE), [LIST])
        self.assertEqual(irm_newsroom.list_urls(PAGE.encode()), [LIST])
        self.assertEqual(irm_newsroom.page_url(LIST, 2024, 2), LIST + '&year=2024&Page=2')

    def test_only_an_irm_list_with_a_category(self):
        for value in ('https://evil.test/ShowListPage.aspx?CategoryID=674',
                      'https://SXG.live.irmau.com/Other.aspx?CategoryID=674',
                      'https://SXG.live.irmau.com/ShowListPage.aspx?CategoryID=abc',
                      'javascript:alert(1)'):
            self.assertEqual(irm_newsroom.list_urls(f'<div data-newsroomurl="{value}"></div>'), [], value)
        self.assertEqual(irm_newsroom.list_urls('<html><body>Announcements</body></html>'), [])
        self.assertEqual(irm_newsroom.list_urls(None), [])


class RowTests(SimpleTestCase):
    def test_headline_address_day_and_form(self):
        rows = irm_newsroom.items(answer(HOLDING, WELCOME))
        self.assertEqual([(r['date'], r['title'], r['is_form']) for r in rows], [
            ('2026-11-27', 'Change in substantial holding', True),
            ('2026-11-24', "Southern Cross Gold Welcomes the Launch of 'From Mine to Prime', Case Study", False)])
        self.assertEqual(rows[1]['href'], 'https://SXG.irmau.com/pdf/aa11/Platform/ListPage/Southern-Cross-Gold-Welcomes-'
                                          "the-Launch-of-'From-Mine-to-Prime',-Case-Study.pdf")

    def test_a_row_without_a_date_or_a_link_is_left_out(self):
        undated = row('soon', 'Sunday Creek Drilling Update', 'dd44')
        unlinked = '<div class="list-item"><div class="list-date">November 2, 2026</div><div class="list-title">x</div></div>'
        self.assertEqual(irm_newsroom.items(answer(undated, unlinked)), [])
        self.assertEqual(irm_newsroom.items(''), [])

    def test_the_pager(self):
        html = answer(HOLDING, pages=(2, 3))
        self.assertTrue(irm_newsroom.has_page(html, 2))
        self.assertTrue(irm_newsroom.has_page(html, 3))
        self.assertFalse(irm_newsroom.has_page(html, 4))
        self.assertFalse(irm_newsroom.has_page(html, 1))


class FakeResponse:
    def __init__(self, text, status=200):
        self.status, self.headers, self.url = status, {'Content-Type': 'text/html'}, 'https://x.test/'
        self.charset = 'utf-8'
        self._body = text.encode()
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


class _Today(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 11, 29)


class CrawlerReadTests(SimpleTestCase):
    def setUp(self):
        wc._irm_read.set(set())
        wc._irm_requests.set([0])
        wc._non_release_urls.set(set())
        for patcher in (mock.patch.object(wc, 'is_safe_url', return_value=True),
                        mock.patch.object(wc, 'datetime', _Today)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def read(self, session, cutoff=datetime(2026, 9, 1)):
        return asyncio.run(wc._irm_items(session, PAGE, PAGE_URL, cutoff))

    def test_forms_are_left_out_and_named(self):
        session = FakeSession(FakeResponse(answer(HOLDING, WELCOME, DRILLS)))
        items = self.read(session)
        self.assertEqual([(i['date'], i['url'].split('/')[4]) for i in items], [('2026-11-24', 'aa11'),
                                                                                ('2026-10-07', 'bb22')])
        self.assertEqual(session.asked, [LIST + '&year=2026&Page=1'])
        self.assertTrue(wc._is_named_non_release(
            'https://SXG.irmau.com/pdf/239334da/Platform/ListPage/Change-in-substantial-holding.pdf'))

    def test_a_page_is_read_while_the_one_before_ended_inside_the_window(self):
        session = FakeSession(FakeResponse(answer(WELCOME, pages=(2,))), FakeResponse(answer(DRILLS)))
        self.assertEqual(len(self.read(session)), 2)
        self.assertEqual(session.asked, [LIST + '&year=2026&Page=1', LIST + '&year=2026&Page=2'])

    def test_a_page_that_ends_before_the_window_ends_the_read(self):
        session = FakeSession(FakeResponse(answer(WELCOME, OLD, pages=(2,))))
        self.assertEqual([i['date'] for i in self.read(session)], ['2026-11-24', '2024-12-18'])
        self.assertEqual(len(session.asked), 1)

    def test_older_years_down_to_the_windows_first(self):
        march = row('March 03, 2025', 'Sunday Creek Resource Update', 'ee55')
        session = FakeSession(FakeResponse(answer(WELCOME)), FakeResponse(answer(march)), FakeResponse(answer(OLD)))
        items = self.read(session, cutoff=datetime(2024, 11, 1))
        self.assertEqual([i['date'] for i in items], ['2026-11-24', '2025-03-03', '2024-12-18'])
        self.assertEqual(session.asked, [LIST + f'&year={y}&Page=1' for y in (2026, 2025, 2024)])

    def test_the_page_budget_is_the_crawls_whichever_list(self):
        wc._irm_requests.set([irm_newsroom.MAX_REQUESTS - 1])
        session = FakeSession(FakeResponse(answer(WELCOME, pages=(2,))))
        self.assertEqual(len(self.read(session)), 1)
        self.assertEqual(len(session.asked), 1)
        other = FakeSession()
        html = PAGE.replace('CategoryID=674', 'CategoryID=671')
        self.assertEqual(asyncio.run(wc._irm_items(other, html, PAGE_URL, datetime(2026, 9, 1))), [])
        self.assertEqual(other.asked, [])

    def test_a_refusal_ends_the_read(self):
        session = FakeSession(FakeResponse('', status=403))
        self.assertEqual(self.read(session, cutoff=datetime(2023, 1, 1)), [])
        self.assertEqual(len(session.asked), 1)

    def test_once_a_crawl_and_nothing_for_a_page_without_a_list(self):
        session = FakeSession(FakeResponse(answer(WELCOME)))
        self.read(session)
        self.assertEqual(self.read(session), [])
        self.assertEqual(len(session.asked), 1)
        other = FakeSession()
        self.assertEqual(asyncio.run(wc._irm_items(other, '<html></html>', PAGE_URL, datetime(2026, 9, 1))), [])
        self.assertEqual(other.asked, [])
