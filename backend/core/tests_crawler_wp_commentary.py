"""
WordPress posts filed only under commentary categories are not releases
(website_crawler._name_wp_commentary, _wp_commentary_categories,
_only_commentary; log tag WP-COMMENTARY, 2026-12-03).

Purepoint lists a weekly "Uranium Spotlight Podcast", "Uranium Spotlight
Briefing" posts and reposted "Proactive Investors" / "Crux Investor"
interviews beside its releases (69 of its newest 100 posts); the WP-ENTRY
reader stored them and the body fetch then judged 18 not a release. A post
with any other category (News, Corporate News, a project) is a release. No
database, no network.
"""

import asyncio
import json
from types import SimpleNamespace
from unittest import mock

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from mcp_servers import website_crawler as wc

SITE = 'https://purepoint.ca'


def entry(post_id, categories, slug, title):
    classes = ' '.join(f'category-{c}' for c in categories)
    return (f'<article id="post-{post_id}" class="standard-article post-{post_id} post type-post status-publish '
            f'hentry {classes} tag-purepoint-uranium">'
            f'<h2 class="entry-title"><a href="{SITE}/{slug}/">{title}</a></h2>'
            f'<a href="{SITE}/category/{categories[0]}/">{categories[0]}</a>'
            f'<a href="{SITE}/{slug}/#more">Read more</a></article>')


PAGE = '<html><body>' + ''.join((
    entry(25001, ['uranium-spotlight-podcast'], 'uraniums-price-floor-rises',
          'Uranium’s Price Floor Rises As Utilities Drive Long-Term Demand'),
    entry(25002, ['crux-investor'], 'uraniums-contracting-freeze', 'Uranium’s Contracting Freeze: What’s Really Holding'),
    entry(24982, ['dorado'], 'purepoint-and-isoenergy-approve-drill-program',
          'Purepoint and IsoEnergy Approve 7,700 Metre Drill Program'),
    entry(24605, ['dorado', 'news'], 'purepoint-reports-winter-2026-assays', 'Purepoint Reports Winter 2026 Assays'),
    entry(24554, ['corporate-news'], 'purepoint-closes-private-placement',
          'Purepoint Uranium Group Inc. Closes Private Placement'),
    entry(25003, ['proactive-investors', 'uranium-spotlight-briefing'], 'ceo-says-utility-contracting',
          'Purepoint Uranium CEO says utility contracting set to drive next Uranium market surge'),
)) + '</body></html>'


class NamedEntriesTests(SimpleTestCase):
    def setUp(self):
        self.token = wc._non_release_urls.set(set())

    def tearDown(self):
        wc._non_release_urls.reset(self.token)

    def test_only_the_commentary_entries_are_named(self):
        count = wc._name_wp_commentary(BeautifulSoup(PAGE, 'html.parser'), f'{SITE}/news/')
        self.assertEqual(count, 3)
        for slug in ('uraniums-price-floor-rises', 'uraniums-contracting-freeze', 'ceo-says-utility-contracting'):
            self.assertTrue(wc._is_named_non_release(f'{SITE}/{slug}/'), slug)
        for slug in ('purepoint-and-isoenergy-approve-drill-program', 'purepoint-reports-winter-2026-assays',
                     'purepoint-closes-private-placement'):
            self.assertFalse(wc._is_named_non_release(f'{SITE}/{slug}/'), slug)
        # A category archive is not the post: it stays readable.
        self.assertFalse(wc._is_named_non_release(f'{SITE}/category/uranium-spotlight-podcast/'))

    def test_a_named_post_is_not_stored_by_any_reader(self):
        wc._name_wp_commentary(BeautifulSoup(PAGE, 'html.parser'), f'{SITE}/news/')
        news_by_url = {}
        token = wc._seen_slugs.set({})
        try:
            added = wc._add_news_item(news_by_url, {
                'title': 'Uranium’s Price Floor Rises As Utilities Drive Long-Term Demand',
                'url': f'{SITE}/uraniums-price-floor-rises/', 'date': '2026-12-01'},
                wc.datetime(2026, 9, 1), 'WP-ENTRY')
            kept = wc._add_news_item(news_by_url, {
                'title': 'Purepoint Uranium Group Inc. Closes Private Placement',
                'url': f'{SITE}/purepoint-closes-private-placement/', 'date': '2026-11-27'},
                wc.datetime(2026, 9, 1), 'WP-ENTRY')
        finally:
            wc._seen_slugs.reset(token)
        self.assertFalse(added)
        self.assertTrue(kept)

    def test_an_entry_whose_categories_are_links(self):
        """Purepoint's year archive (/2026, a Penci theme) leaves the category
        classes off its entries and links the category instead; that page gave
        the daily crawl its podcast rows (WP-ENTRY)."""
        def penci(post_id, cat_slug, cat_name, slug, title):
            return (f'<article id="post-{post_id}" class="item hentry"><div class="header-list-style">'
                    f'<span class="cat"><a class="penci-cat-name" href="{SITE}/category/{cat_slug}/" '
                    f'rel="category tag"><span>{cat_name}</span></a></span>'
                    f'<h2 class="entry-title"><a href="{SITE}/{slug}/">{title}</a></h2>'
                    f'<time class="entry-date published" datetime="2026-12-01T09:32:59-04:00">December 1, 2026</time>'
                    f'</div></article>')
        page = (penci(25057, 'uranium-spotlight-podcast', 'Uranium Spotlight Podcast', 'uraniums-price-floor-rises',
                      'Uranium’s Price Floor Rises As Utilities Drive Long-Term Demand')
                + penci(24982, 'dorado', 'Dorado', 'purepoint-and-isoenergy-approve-drill-program',
                        'Purepoint and IsoEnergy Approve 7,700 Metre Drill Program'))
        self.assertEqual(wc._name_wp_commentary(BeautifulSoup(page, 'html.parser'), f'{SITE}/2026'), 1)
        self.assertTrue(wc._is_named_non_release(f'{SITE}/uraniums-price-floor-rises/'))
        self.assertFalse(wc._is_named_non_release(f'{SITE}/purepoint-and-isoenergy-approve-drill-program/'))

    def test_a_video_or_media_category_is_not_commentary(self):
        page = entry(1, ['videos'], 'peruvian-metals-record-throughput', 'Peruvian Metals Achieves Record Throughput')
        page += entry(2, ['media'], 'company-closes-placement', 'Company Closes Private Placement of Units')
        self.assertEqual(wc._name_wp_commentary(BeautifulSoup(page, 'html.parser'), 'https://x.com/'), 0)


class _Response:
    def __init__(self, status, payload):
        self.status = status
        self.headers = {'Content-Type': 'application/json; charset=UTF-8'}
        self.url = 'fake'
        self.charset = 'utf-8'
        self._body = json.dumps(payload).encode()
        self.content = SimpleNamespace(iter_chunked=self._chunks)

    async def _chunks(self, _size):
        yield self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Session:
    def __init__(self, payload):
        self.payload = payload
        self.asked = []

    def get(self, url, *args, **kwargs):
        self.asked.append(url)
        return _Response(200, self.payload)


CATEGORIES = [{'id': 2, 'name': 'News'}, {'id': 23, 'name': 'Corporate News'}, {'id': 43, 'name': 'Dorado'},
              {'id': 63, 'name': 'Uranium Spotlight Podcast'}, {'id': 89, 'name': 'Proactive Investors'},
              {'id': 90, 'name': 'Crux Investor'}, {'id': 161, 'name': 'Uranium Spotlight Briefing'}]
POSTS = [{'categories': [63]}, {'categories': [43]}, {'categories': [43, 2]}, {'categories': [89]},
         {'categories': [90]}, {'categories': [23]}, {'categories': [161]}, {'categories': [63, 2]}]


class ApiCategoriesTests(SimpleTestCase):
    def test_the_commentary_categories_are_named_from_one_request(self):
        session = _Session(CATEGORIES)
        found = asyncio.run(wc._wp_commentary_categories(session, f'{SITE}/wp-json/wp/v2/posts?per_page=100', POSTS))
        self.assertEqual(found, {63: 'Uranium Spotlight Podcast', 89: 'Proactive Investors', 90: 'Crux Investor',
                                 161: 'Uranium Spotlight Briefing'})
        self.assertEqual(session.asked, [f'{SITE}/wp-json/wp/v2/categories?include=2,23,43,63,89,90,161&per_page=100'])

    def test_a_post_is_left_out_only_when_every_category_is_commentary(self):
        commentary = {63: 'x', 89: 'x', 90: 'x', 161: 'x'}
        self.assertEqual([wc._only_commentary(p, commentary) for p in POSTS],
                         [True, False, False, True, True, False, True, False])
        self.assertFalse(wc._only_commentary({'categories': []}, commentary))
        self.assertFalse(wc._only_commentary({'categories': [63]}, {}))

    def test_posts_under_one_category_cost_no_request(self):
        session = _Session(CATEGORIES)
        found = asyncio.run(wc._wp_commentary_categories(session, f'{SITE}/wp-json/wp/v2/posts?per_page=100',
                                                         [{'categories': [2]}, {'categories': [2]}]))
        self.assertEqual((found, session.asked), ({}, []))
