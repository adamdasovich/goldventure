"""Squarespace pages a list by a cursor (2026-11-24, Palamina). No database.

    <a href="/news?offset=1745812860449" rel="next">Older</a>

The cursor is the time of the last post shown, in milliseconds: the older the
page, the smaller the number. It read as part of another listing's address,
so the older pages of a Squarespace news list were never followed.
"""

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

LISTING = 'https://www.palamina.com/news'
PAGE_2 = 'https://www.palamina.com/news?offset=1745812860449'
PAGE_3 = 'https://www.palamina.com/news?offset=1721000000000'


def soup(html):
    return BeautifulSoup(f'<html><body>{html}</body></html>', 'html.parser')


class CursorPlaceTests(SimpleTestCase):
    def test_a_cursor_page_is_a_numbered_page_of_the_same_listing(self):
        first, second, third = (wc._archive_place(u) for u in (LISTING, PAGE_2, PAGE_3))
        self.assertEqual(second[:4], first[:4])
        self.assertEqual((second.chain, third.chain), ('offset', 'offset'))
        self.assertGreater(second.number, 0)
        self.assertGreater(third.number, second.number)   # older page, larger number

    def test_a_small_offset_is_still_an_item_count(self):
        place = wc._archive_place('https://x.test/news?offset=20')
        self.assertEqual((place.chain, place.number), ('offset', 20))

    def test_a_long_number_under_another_key_is_not_a_cursor(self):
        place = wc._archive_place('https://x.test/news?id=1745812860449')
        self.assertIsNone(place.chain)

    def test_a_cursor_beside_a_page_number_is_no_place(self):
        self.assertIsNone(wc._archive_place('https://x.test/news/page/2?offset=1745812860449'))


class CursorWalkTests(SimpleTestCase):
    def test_the_first_page_leads_to_the_older_one(self):
        page = soup('<a href="/news?offset=1745812860449" rel="next">Older</a>')
        links = wc._archive_links(page, LISTING)
        following = wc._next_pages(links, wc._archive_place(LISTING)) or \
            wc._rel_next_page(page, LISTING, wc._archive_place(LISTING))
        self.assertEqual([url for url, _place in following], [PAGE_2])

    def test_an_older_page_leads_on_and_never_back(self):
        page = soup('<a href="/news?offset=1760000000000&reversePaginate=true" rel="prev">Newer</a>'
                    '<a href="/news?offset=1721000000000" rel="next">Older</a>')
        here = wc._archive_place(PAGE_2)
        following = wc._next_pages(wc._archive_links(page, PAGE_2), here) or wc._rel_next_page(page, PAGE_2, here)
        self.assertEqual([url for url, _place in following], [PAGE_3])

    def test_the_last_page_leads_nowhere(self):
        page = soup('<a href="/news?offset=1760000000000&reversePaginate=true" rel="prev">Newer</a>')
        here = wc._archive_place(PAGE_3)
        following = wc._next_pages(wc._archive_links(page, PAGE_3), here) or wc._rel_next_page(page, PAGE_3, here)
        self.assertEqual(following, [])
