"""2026-11-15, from the onboarding of 22 companies:

- Fortune Bay's news page is a list of <article> cards (a bare date, an
  unlinked heading, a "View Release" button) that no strategy read;
- Silver Dollar's Joomla list writes its dates "07-10-26", which the date
  parser took only with dots.
"""

from datetime import datetime
from unittest import mock

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

BASE = 'https://fortunebaycorp.com/news'
CARDS = [
    ("June 16, 2026", "fortune-bay-and-manhattan-uranium-commence-drilling-at-murmac",
     "Fortune Bay and Manhattan Uranium Commence Drilling at the Murmac Uranium Project"),
    ("June 4, 2026", "fortune-bay-and-manhattan-plan-fully-funded-drill-program",
     "Fortune Bay and Manhattan Plan Fully Funded 5,000 Metre Drill Program"),
    ("May 21, 2026", "fortune-bay-advances-goldfields-pre-feasibility-work-programs",
     "Fortune Bay Advances Goldfields Pre-Feasibility Work Programs"),
]


def _card(date, slug, title, before='', button='View Release', heading=None):
    heading = heading or f'<h1>{title}</h1>'
    return (f'<article>{before}<span>{date}</span>{heading}<p>Fortune Bay Corp. is pleased to announce.</p>'
            f'<a href="https://fortunebaycorp.com/news/post/{slug}" class="btn">{button}</a></article>')


def _page(*cards):
    return BeautifulSoup('<html><body>' + ''.join(cards) + '</body></html>', 'html.parser')


class FrozenNow(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 11, 15, 12, 0, 0)


class ArticleButtonTests(SimpleTestCase):
    def setUp(self):
        patcher = mock.patch.object(wc, 'datetime', FrozenNow)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_fortune_bays_news_page(self):
        items = wc._article_button_items(_page(*[_card(*c) for c in CARDS]), BASE)
        self.assertEqual([i['date'] for i in items], ['2026-06-16', '2026-06-04', '2026-05-21'])
        self.assertEqual(items[2]['url'],
                         'https://fortunebaycorp.com/news/post/fortune-bay-advances-goldfields-pre-feasibility-work-programs')
        self.assertEqual(items[2]['title'], 'Fortune Bay Advances Goldfields Pre-Feasibility Work Programs')

    def test_they_pass_the_shared_gates(self):
        wc._seen_slugs.set({})
        news_by_url = {}
        for news in wc._article_button_items(_page(*[_card(*c) for c in CARDS]), BASE):
            wc._add_news_item(news_by_url, news, datetime(2026, 1, 1), "ARTICLE-BTN")
        self.assertEqual(len(news_by_url), 3)

    def test_two_cards_are_not_a_news_list(self):
        self.assertEqual(wc._article_button_items(_page(*[_card(*c) for c in CARDS[:2]]), BASE), [])

    def test_a_page_wrapper_is_not_a_card(self):
        # One <article> around the whole page: its heading is the page's,
        # and the first date and button belong to the first release.
        inner = ''.join(_card(*c) for c in CARDS)
        wrapper = _page(f'<article class="page"><h1>News Releases 2026</h1>{inner}</article>')
        titles = [i['title'] for i in wc._article_button_items(wrapper, BASE)]
        self.assertEqual(len(titles), 3)
        self.assertNotIn('News Releases 2026', titles)
        flat = _page('<article class="page"><h1>News Releases 2026</h1>'
                     + ''.join(f'<span>{d}</span><a class="btn" href="/news/post/{s}">View Release</a>'
                               for d, s, _ in CARDS) + '</article>')
        self.assertEqual(wc._article_button_items(flat, BASE), [])

    def test_a_badge_before_the_date_is_passed_over(self):
        cards = [_card(*c, before='<span class="tag">News</span>') for c in CARDS]
        self.assertEqual([i['date'] for i in wc._article_button_items(_page(*cards), BASE)],
                         ['2026-06-16', '2026-06-04', '2026-05-21'])

    def test_other_buttons_are_not_the_release(self):
        # A download button beside the release button: the release's.
        extra = '<a class="btn" href="/files/nr.pdf">Download PDF</a>'
        cards = [_card(*c, before=extra) for c in CARDS]
        urls = [i['url'] for i in wc._article_button_items(_page(*cards), BASE)]
        self.assertTrue(all('/news/post/' in u for u in urls))
        # Only a download button: nothing.
        only = [_card(*c, button='Download PDF') for c in CARDS]
        self.assertEqual(wc._article_button_items(_page(*only), BASE), [])

    def test_linked_headings_are_left_to_other_strategies(self):
        inside = [_card(d, s, t, heading=f'<h2><a href="/news/{s}">{t}</a></h2>') for d, s, t in CARDS]
        self.assertEqual(wc._article_button_items(_page(*inside), BASE), [])
        around = [_card(d, s, t, heading=f'<a href="/news/{s}"><h2>{t}</h2></a>') for d, s, t in CARDS]
        self.assertEqual(wc._article_button_items(_page(*around), BASE), [])


class DashedDateTests(SimpleTestCase):
    def setUp(self):
        patcher = mock.patch.object(wc, 'datetime', FrozenNow)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_day_above_twelve_is_day_first(self):
        self.assertEqual(wc.parse_date_standalone('22-09-26'), '2026-09-22')
        self.assertEqual(wc.parse_date_standalone('30-12-25'), '2025-12-30')
        self.assertEqual(wc.parse_date_standalone('22-09-2026'), '2026-09-22')

    def test_year_first_short_form(self):
        # 26 November 2005 or 5 November 2026: the recent one.
        self.assertEqual(wc.parse_date_standalone('26-11-05'), '2026-11-05')
        self.assertEqual(wc.parse_date_standalone('26-03-05'), '2026-03-05')

    def test_ambiguous_dashes_read_like_dots_and_can_be_settled(self):
        dashed = wc.parse_date_standalone('07-10-26')
        self.assertEqual(dashed, wc.parse_date_standalone('07.10.26'))
        self.assertIsInstance(dashed, wc.AmbiguousDate)
        # Silver Dollar's page: 22-09-26 shows the site writes the day first.
        items = [{'date': dashed, 'year': dashed[:4]}]
        self.assertEqual(wc.resolve_ambiguous_dates(items, {'dmy': 1, 'mdy': 0}), 1)
        self.assertEqual(items[0]['date'], '2026-10-07')

    def test_mixed_separators_are_not_a_date(self):
        self.assertIsNone(wc.parse_date_standalone('07-10.26'))

    def test_dots_are_unchanged(self):
        self.assertEqual(wc.parse_date_standalone('22.01.2026'), '2026-01-22')
        self.assertEqual(wc.parse_date_standalone('01.22.2026'), '2026-01-22')
