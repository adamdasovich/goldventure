"""2026-11-16, MetalSource Mining (a JR X Media site):

- every row of its news list is one <a href="YYYYMMDD-slug"> around a date
  div and a title div. The generic link pass found no date in the anchor's
  text ("Feb 10th, 2026 ..." has an ordinal), looked in the anchor's parent,
  which is the whole list, and gave all 30 releases the first row's date;
- the site serves the list at /news and /news-releases/ with hrefs written
  from the site root, so read at /news-releases/ every URL was a "This
  release cannot be found" page answered with a 200.
"""

from datetime import datetime
from unittest import mock

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

LISTING = 'https://www.metalsourcemining.com/news-releases/'
ROWS = [
    ('Nov 12th, 2026', '20261112-metalsource-mining-announces-management-transition',
     'METALSOURCE MINING ANNOUNCES MANAGEMENT TRANSITION AS SILVER HILL EXPLORATION ADVANCES'),
    ('Mar 6th, 2026', '20260306-metalsource-mining-closes-6-million-private-placement',
     'Metalsource Mining Closes $6 Million Private Placement'),
    ('Feb 10th, 2026', '20260210-metalsource-mining-announces-increase-to-private-placement',
     'Metalsource Mining Announces Increase to Private Placement'),
    ('Feb 10th, 2026', '20260210-metalsource-mining-announces-7-5-million-private-placement',
     'Metalsource Mining Announces $7.5 Million Private Placement'),
]
MENU = '<nav><a href="news">News</a><a href="news-2025">2025</a></nav>'


def _row(date, slug, title):
    return (f'<a class="item rel" href="{slug}"><div class="ogimage rel"><div class="under"></div></div>'
            f'<div class="date">{date}</div><div class="title">{title}</div></a>')


def _page(rows=ROWS, menu=MENU):
    return BeautifulSoup(
        f'<html><body>{menu}<div class="newslist">' + ''.join(_row(*r) for r in rows) + '</div></body></html>',
        'html.parser')


class FrozenNow(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 11, 16, 12, 0, 0)


class Frozen(SimpleTestCase):
    def setUp(self):
        patcher = mock.patch.object(wc, 'datetime', FrozenNow)
        patcher.start()
        self.addCleanup(patcher.stop)


class DatedSlugRowTests(Frozen):
    def test_each_row_has_its_own_date_and_a_root_url(self):
        items = wc._dated_slug_row_items(_page(), LISTING)
        self.assertEqual([i['date'] for i in items], ['2026-11-12', '2026-03-06', '2026-02-10', '2026-02-10'])
        self.assertEqual(items[2]['url'], 'https://www.metalsourcemining.com/'
                                          '20260210-metalsource-mining-announces-increase-to-private-placement')
        self.assertEqual(items[2]['title'], 'Metalsource Mining Announces Increase to Private Placement')

    def test_the_same_list_read_at_news_gives_the_same_urls(self):
        at_news = wc._dated_slug_row_items(_page(), 'https://www.metalsourcemining.com/news')
        self.assertEqual([i['url'] for i in at_news],
                         [i['url'] for i in wc._dated_slug_row_items(_page(), LISTING)])

    def test_they_pass_the_shared_gates_and_win_the_slug(self):
        wc._seen_slugs.set({})
        news_by_url = {}
        for news in wc._dated_slug_row_items(_page(), LISTING):
            wc._add_news_item(news_by_url, news, datetime(2026, 1, 1), "DATED-SLUG")
        self.assertEqual(len(news_by_url), 4)
        # The generic link pass meets the same row under /news-releases/.
        dead = {'title': ROWS[1][2], 'url': LISTING + ROWS[1][1], 'date': '2026-03-06',
                'document_type': 'news_release', 'year': '2026'}
        self.assertFalse(wc._add_news_item(news_by_url, dead, datetime(2026, 1, 1), "LINK"))
        self.assertEqual(len(news_by_url), 4)

    def test_a_list_in_a_directory_is_left_alone(self):
        # No bare link to "news": the hrefs may well mean this directory.
        self.assertEqual(wc._dated_slug_row_items(_page(menu='<nav><a href="/news">News</a></nav>'), LISTING), [])

    def test_two_rows_are_not_a_news_list(self):
        self.assertEqual(wc._dated_slug_row_items(_page(rows=ROWS[:2]), LISTING), [])

    def test_rooted_and_undated_hrefs_are_not_these_rows(self):
        rows = [(d, '/news/' + s, t) for d, s, t in ROWS]
        self.assertEqual(wc._dated_slug_row_items(_page(rows=rows), LISTING), [])
        rows = [(d, s[9:], t) for d, s, t in ROWS]
        self.assertEqual(wc._dated_slug_row_items(_page(rows=rows), LISTING), [])


class LinkDateTests(Frozen):
    def test_the_date_inside_the_anchor(self):
        links = _page().find_all('a', class_='item')
        self.assertEqual([wc._date_inside_link(a) for a in links],
                         ['2026-11-12', '2026-03-06', '2026-02-10', '2026-02-10'])

    def test_an_anchor_without_one(self):
        link = BeautifulSoup('<a href="/news/x"><h3>A headline of some length</h3></a>', 'html.parser').a
        self.assertIsNone(wc._date_inside_link(link))

    def test_a_short_element_that_is_only_a_date(self):
        # Bold Ventures: no class names the date.
        rows = ''.join(
            f'<a class="x-col" href="/news/{slug}/"><article><div><span class="x-text-content-text-subheadline">'
            f'{d}</span>\n<h2 class="x-text-content-text-primary">{t}</h2></div></article></a>'
            for d, slug, t in [('Nov. 11, 2026', 'a', 'Bold Ventures Closes Sale of 42 Claim Units at Burchell'),
                               ('Nov. 02, 2026', 'b', 'Bold Ventures and Gold X2 Sign Definitive Agreement'),
                               ('Oct. 28, 2026', 'c', 'Bold Ventures Samples High Grade Gold at Traxxin')])
        soup = BeautifulSoup(f'<div class="x-row-inner">{rows}</div>', 'html.parser')
        links = soup.find_all('a')
        self.assertEqual([wc._date_inside_link(a) for a in links], ['2026-11-11', '2026-11-02', '2026-10-28'])
        # And the list's text is no one row's date.
        self.assertTrue(wc._holds_dated_links(soup.div, links[2]))

    def test_a_time_elements_machine_date_wins_over_its_text(self):
        # Forte Minerals: the visible text has no year.
        link = BeautifulSoup('<a class="news-release-row" href="/news/forte-minerals-attends-92nd-annual-pdac/">'
                             '<time dateTime="2024-02-28">Feb 28</time>'
                             '<h3>Forte Minerals Attends 92nd Annual PDAC</h3></a>', 'html.parser').a
        self.assertEqual(wc._date_inside_link(link), '2024-02-28')

    def test_a_headline_is_not_read_as_a_date(self):
        link = BeautifulSoup('<a href="/news/x"><span>Results of the May 5, 2026 Meeting</span></a>', 'html.parser').a
        self.assertIsNone(wc._date_inside_link(link))

    def test_another_rows_date_is_not_borrowed(self):
        soup = _page()
        links = soup.find_all('a', class_='item')
        parent = links[2].find_parent('div')
        first_date = parent.find('div', class_='date')
        self.assertTrue(wc._in_another_link(first_date, links[2]))
        self.assertFalse(wc._in_another_link(first_date, links[0]))
        self.assertTrue(wc._holds_dated_links(parent, links[2]))

    def test_a_row_with_the_date_beside_the_link_is_unchanged(self):
        row = BeautifulSoup('<li><span class="date">March 6, 2026</span>'
                            '<a href="/news/a-release">A release headline here</a>'
                            '<a href="/files/a.pdf">PDF</a></li>', 'html.parser')
        link = row.find('a')
        date_el = row.find('span', class_='date')
        self.assertFalse(wc._in_another_link(date_el, link))
        self.assertFalse(wc._holds_dated_links(row.li, link))


class OrdinalDateTests(Frozen):
    def test_leading_date_with_an_ordinal(self):
        self.assertEqual(
            wc.parse_date_comprehensive('Feb 10th, 2026 Metalsource Mining Announces Increase to Private Placement'),
            ('2026-02-10', 'Metalsource Mining Announces Increase to Private Placement'))
        self.assertEqual(wc.parse_date_comprehensive('March 3rd, 2026 - Company Announces Drill Results'),
                         ('2026-03-03', 'Company Announces Drill Results'))

    def test_a_date_with_an_ordinal_inside_the_text(self):
        text = 'Company Announces Results Dated November 21st, 2025 for the Project'
        self.assertEqual(wc.parse_date_comprehensive(text), ('2025-11-21', text))

    def test_plain_forms_are_unchanged(self):
        self.assertEqual(wc.parse_date_comprehensive('Jan 26 2023 Title of a release here')[0], '2023-01-26')
        self.assertEqual(wc.parse_date_comprehensive('Dec. 17, 2025 Title of a release')[0], '2025-12-17')
        self.assertEqual(wc.parse_date_comprehensive('January 5, 2026Lavras Gold Reports')[0], '2026-01-05')


class GamblingSpamTests(SimpleTestCase):
    """2026-11-16: BULGOLD's and American Lithium's compromised sites."""

    def test_spam_in_other_languages(self):
        for title in ('Roulette un peu Sans aucun frais Distraire pour ma galet Gratuitement',
                      'Kostenlose Spielbank Spiele bloß Einzahlung freie Spins auf extra cash',
                      'Vulkan Vegas 50 Giros Gratuito: La última parada de giros gratis',
                      'VegasBerry Gambling enterprise Comment Ensure you get your bonus',
                      'Что отличает 1win казино от других онлайн-казино?',
                      'Learn American Roulette Canada', 'Free Online Blackjack Game',
                      'Real Money Canada Bingo Online'):
            self.assertTrue(wc.is_gambling_spam(title), title)
        self.assertTrue(wc.is_gambling_spam('Pinco', 'https://www.bulgold.com/pinko-kazino-ofitsialnyi-sait/'))

    def test_mining_headlines_are_not_spam(self):
        for title in ('Western Copper and Gold Announces Casino Project Feasibility Study',
                      'Company Stakes the Poker Flats Claims in Nevada',
                      'Drilling Extends the Blackjack Zone by 200 Metres',
                      'BULGOLD Announces Closing of Private Placement'):
            self.assertFalse(wc.is_gambling_spam(title), title)
