"""A page's relative links resolve against its <base href> (2026-11-24, Kobo
Resources). No database.

Kobo's /en/news declares <base href="https://www.koboresources.com" /> and
links each release as "en/news/press-releases/<slug>". Joined to the page's
own address that is /en/en/news/press-releases/<slug>, a 404.
"""

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

PAGE = 'https://www.koboresources.com/en/news'


def soup(head, body):
    return BeautifulSoup(f'<html><head>{head}</head><body>{body}</body></html>', 'html.parser')


def hrefs(page):
    return [a['href'] for a in page.find_all('a', href=True)]


class BaseHrefTests(SimpleTestCase):
    def test_relative_links_take_the_base(self):
        page = soup('<base href="https://www.koboresources.com" />',
                    '<a href="en/news/press-releases/kobo-completes-reverse-takeover">Kobo Completes</a>'
                    '<a href="en/investors">Investors</a>')
        self.assertEqual(wc._apply_base_href(page, PAGE), 2)
        self.assertEqual(hrefs(page), ['https://www.koboresources.com/en/news/press-releases/kobo-completes-reverse-takeover',
                                       'https://www.koboresources.com/en/investors'])

    def test_a_root_base_written_as_a_slash(self):
        page = soup('<base href="/">', '<a href="news/2026/a-release">A release</a>')
        self.assertEqual(wc._apply_base_href(page, 'https://x.test/investors/news/'), 1)
        self.assertEqual(hrefs(page), ['https://x.test/news/2026/a-release'])

    def test_links_that_are_not_relative_paths_are_left(self):
        body = ('<a href="/en/news/x">rooted</a><a href="https://newswire.test/x">absolute</a>'
                '<a href="#top">anchor</a><a href="?page=2">query</a><a href="mailto:ir@x.test">mail</a>'
                '<a href="//cdn.x.test/a.pdf">protocol</a><a href="javascript:void(0)">script</a>')
        page = soup('<base href="https://www.koboresources.com" />', body)
        before = hrefs(page)
        self.assertEqual(wc._apply_base_href(page, PAGE), 0)
        self.assertEqual(hrefs(page), before)

    def test_no_base_or_one_that_changes_nothing(self):
        plain = soup('', '<a href="press-releases/x">x</a>')
        self.assertEqual(wc._apply_base_href(plain, PAGE), 0)
        self.assertEqual(hrefs(plain), ['press-releases/x'])
        same = soup('<base href="https://www.koboresources.com/en/">', '<a href="press-releases/x">x</a>')
        self.assertEqual(wc._apply_base_href(same, PAGE), 0)

    def test_a_base_on_another_host_is_not_followed(self):
        page = soup('<base href="https://cdn.elsewhere.test/">', '<a href="news/x">x</a>')
        self.assertEqual(wc._apply_base_href(page, PAGE), 0)
        self.assertEqual(hrefs(page), ['news/x'])

    def test_the_older_pages_of_a_listing_are_found_through_the_base(self):
        page = soup('<base href="https://x.test">', '<a href="en/news?page=2">2</a>')
        wc._apply_base_href(page, 'https://x.test/en/news')
        links = wc._archive_links(page, 'https://x.test/en/news')
        self.assertEqual([url for url, _place in links], ['https://x.test/en/news?page=2'])


class MediaSiblingTests(SimpleTestCase):
    """One page, a news section with its releases in a directory of their own
    and media coverage beside them under "news" (Kobo)."""

    def setUp(self):
        wc._non_release_urls.set(set())

    def page(self, releases=4, media=2, section='en/news'):
        links = ''.join(f'<a href="https://x.test/{section}/press-releases/release-number-{n}">Release {n}</a>'
                        for n in range(releases))
        links += ''.join(f'<a href="https://x.test/{section}/news/coverage-piece-{n}">Coverage {n}</a>'
                         for n in range(media))
        return soup('', links)

    def test_the_coverage_beside_a_releases_directory_is_named(self):
        self.assertEqual(wc._name_media_siblings(self.page(), 'https://x.test/en/news'), 2)
        self.assertTrue(wc._is_named_non_release('https://x.test/en/news/news/coverage-piece-0'))
        self.assertTrue(wc._is_named_non_release('https://x.test/en/news/news/coverage-piece-1/'))
        self.assertFalse(wc._is_named_non_release('https://x.test/en/news/press-releases/release-number-0'))

    def test_a_site_that_files_its_releases_under_news_news_keeps_them(self):
        # Kuya: /news/news/<slug> are the releases; there is no releases directory beside them.
        self.assertEqual(wc._name_media_siblings(self.page(releases=0, media=6, section='news'),
                                                 'https://x.test/news'), 0)
        self.assertFalse(wc._is_named_non_release('https://x.test/news/news/coverage-piece-0'))

    def test_one_or_two_release_links_are_not_a_directory_of_them(self):
        self.assertEqual(wc._name_media_siblings(self.page(releases=2), 'https://x.test/en/news'), 0)

    def test_only_a_section_called_news_is_read_this_way(self):
        self.assertEqual(wc._name_media_siblings(self.page(section='investors'), 'https://x.test/investors'), 0)

    def test_through_the_base_href(self):
        page = soup('<base href="https://x.test">',
                    ''.join(f'<a href="en/news/press-releases/release-number-{n}">R{n}</a>' for n in range(3))
                    + '<a href="en/news/news/coverage-piece">C</a>')
        wc._apply_base_href(page, 'https://x.test/en/news')
        self.assertEqual(wc._name_media_siblings(page, 'https://x.test/en/news'), 1)
        self.assertTrue(wc._is_named_non_release('https://x.test/en/news/news/coverage-piece'))
