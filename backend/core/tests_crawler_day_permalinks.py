"""Headings linked to a WordPress day permalink (2026-11-25, Carolina Rush).
No database.

Its list shows a release as a heading linked to /2026/10/06/<slug>/ beside a
date split into "06" and "Oct": no year on the page, and no "news" in the
address, so the crawl read nothing from it.
"""

from datetime import datetime, timedelta

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

SITE = 'https://thecarolinarush.test'
LISTING = f'{SITE}/category/corporate-news'
TODAY = datetime.now()


def card(n, href=None, title=None, level='h4'):
    day = TODAY - timedelta(days=20 * n + 3)
    href = href or f'{SITE}/{day:%Y/%m/%d}/carolina-rush-reports-drill-results-hole-{n}/'
    title = title or f'Carolina Rush Reports Drill Results from Hole {n} at Brewer'
    return (f'<div class="item-blog"><div class="date-time"><span class="date">{day:%d}</span> '
            f'<span class="month">{day:%b}</span></div><div class="blog-text">'
            f'<{level}><a href="{href}">{title}</a></{level}><p>Toronto, Ontario - an excerpt ...</p>'
            f'<a href="{href}" class="readmore">[ read more ]</a></div></div>')


def page(*cards):
    return BeautifulSoup('<html><body><nav><a href="/">Home</a></nav>' + ''.join(cards) + '</body></html>',
                         'html.parser')


class DayPermalinkTests(SimpleTestCase):
    def test_each_heading_gives_its_headline_and_the_permalinks_day(self):
        items = wc._day_permalink_items(page(card(0), card(1), card(2)), LISTING)
        self.assertEqual(len(items), 3)
        day = TODAY - timedelta(days=3)
        self.assertEqual(items[0]['date'], f'{day:%Y-%m-%d}')
        self.assertEqual(items[0]['url'], f'{SITE}/{day:%Y/%m/%d}/carolina-rush-reports-drill-results-hole-0/')
        self.assertEqual(items[0]['title'], 'Carolina Rush Reports Drill Results from Hole 0 at Brewer')

    def test_fewer_than_three_is_not_a_list(self):
        self.assertEqual(wc._day_permalink_items(page(card(0), card(1)), LISTING), [])

    def test_what_is_not_a_post_of_the_companys_own(self):
        other_host = card(3, href='https://newswire.test/2026/10/06/carolina-rush-reports-results-hole-3/')
        month_only = card(4, href=f'{SITE}/2026/10/carolina-rush-reports-drill-results-hole-4/')
        upload = card(5, href=f'{SITE}/wp-content/uploads/2026/10/06/carolina-rush-presentation.pdf')
        short = card(6, title='Update')
        items = wc._day_permalink_items(page(card(0), card(1), card(2), other_host, month_only, upload, short),
                                        LISTING)
        self.assertEqual(len(items), 3)

    def test_a_day_ahead_of_today_is_refused(self):
        ahead = TODAY + timedelta(days=40)
        future = card(7, href=f'{SITE}/{ahead:%Y/%m/%d}/carolina-rush-to-host-annual-meeting/')
        self.assertEqual(len(wc._day_permalink_items(page(card(0), card(1), card(2), future), LISTING)), 3)

    def test_a_language_directory_and_the_www_twin_are_the_same_site(self):
        cards = [card(n, href=f'https://www.thecarolinarush.test/en/2026/0{n + 1}/15/carolina-rush-release-number-{n}/')
                 for n in range(3)]
        items = wc._day_permalink_items(page(*cards), LISTING)
        self.assertEqual([i['date'] for i in items], ['2026-01-15', '2026-02-15', '2026-03-15'])

    def test_through_the_shared_gate_an_item_already_dated_keeps_its_date(self):
        wc._seen_slugs.set({})
        wc._dated_seen.set([0, 0])
        wc._non_release_urls.set(set())
        collected = {}
        cutoff = TODAY - timedelta(days=2000)
        item = wc._day_permalink_items(page(card(0), card(1), card(2)), LISTING)[0]
        earlier = dict(item, date='2026-01-01')
        self.assertTrue(wc._add_news_item(collected, earlier, cutoff, 'ITEM'))
        self.assertFalse(wc._add_news_item(collected, dict(item), cutoff, 'DAY-PERMALINK'))
        self.assertEqual(list(collected.values())[0]['date'][:4], '2026')
