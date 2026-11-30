"""A listing's relative links resolve against the address it was served from (2026-11-30). No database.

Aztec's, Tectonic's, White Gold's and Silverco's listings are known as /news, which redirects to /news/, and link
each release as "<slug>". A browser goes to /news/<slug>; the crawler joined the link to /news and stored /<slug>,
which those sites answer 404 for.
"""

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

ASKED = 'https://aztecminerals.com/news'
LANDED = 'https://aztecminerals.com/news/'
SLUG = 'aztec-drills-701-meters-of-080-gt-aueq-049-gt-au-and-1685-gt-ag-from-surface-in-tr26-54-at-the-tombstone-project-arizona'


def soup(body, head=''):
    return BeautifulSoup(f'<html><head>{head}</head><body>{body}</body></html>', 'html.parser')


def hrefs(page):
    return [a['href'] for a in page.find_all('a', href=True)]


class FinalAddressTests(SimpleTestCase):
    def test_a_slash_the_redirect_added(self):
        page = soup(f'<a href="{SLUG}">Aztec Drills 70.1 Meters</a><a href="page/2">Older</a>')
        self.assertEqual(wc._apply_final_address(page, ASKED, LANDED), 2)
        self.assertEqual(hrefs(page), [f'https://aztecminerals.com/news/{SLUG}', 'https://aztecminerals.com/news/page/2'])

    def test_the_requested_host_is_kept(self):
        # Silverco: www.silvercomining.com/news redirects to silvercomining.com/news/
        page = soup('<a href="silverco-mining-announces-filing">Filing</a>')
        self.assertEqual(wc._apply_final_address(page, 'https://www.silvercomining.com/news',
                                                 'https://silvercomining.com/news/'), 1)
        self.assertEqual(hrefs(page), ['https://www.silvercomining.com/news/silverco-mining-announces-filing'])

    def test_links_that_are_not_relative_paths_are_left(self):
        body = ('<a href="/news/x">rooted</a><a href="https://newswire.test/x">absolute</a><a href="#top">top</a>'
                '<a href="?page=2">query</a><a href="mailto:ir@aztec.test">mail</a><a href="//cdn.test/a.pdf">cdn</a>')
        page = soup(body)
        before = hrefs(page)
        self.assertEqual(wc._apply_final_address(page, ASKED, LANDED), 0)
        self.assertEqual(hrefs(page), before)

    def test_no_redirect_or_only_the_host_changed(self):
        for landed in ('', ASKED, 'https://www.aztecminerals.com/news', 'http://aztecminerals.com/news'):
            page = soup(f'<a href="{SLUG}">x</a>')
            self.assertEqual(wc._apply_final_address(page, ASKED, landed), 0, landed)
            self.assertEqual(hrefs(page), [SLUG])

    def test_another_site_is_left(self):
        page = soup(f'<a href="{SLUG}">x</a>')
        self.assertEqual(wc._apply_final_address(page, 'https://discoverysilver.com/news',
                                                 'https://dsvmining.com/news/'), 0)

    def test_a_base_wins(self):
        page = soup(f'<a href="{SLUG}">x</a>', head='<base href="https://aztecminerals.com/">')
        self.assertEqual(wc._apply_final_address(page, ASKED, LANDED), 0)

    def test_a_redirect_to_another_path(self):
        page = soup('<a href="2026/a-release">A release</a>')
        self.assertEqual(wc._apply_final_address(page, 'https://x.test/news', 'https://x.test/investors/news/'), 1)
        self.assertEqual(hrefs(page), ['https://x.test/investors/news/2026/a-release'])
