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
        self.addCleanup(wc._seen_slugs.reset, wc._seen_slugs.set({}))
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

    def test_a_new_years_list_with_one_release(self):
        # January: one row, and the generic pass would store its dead URL.
        items = wc._dated_slug_row_items(_page(rows=ROWS[:1]), LISTING)
        self.assertEqual([i['url'] for i in items],
                         ['https://www.metalsourcemining.com/' + ROWS[0][1]])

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

    def test_a_utc_stamp_keeps_the_day_the_page_shows(self):
        link = BeautifulSoup('<a href="/news/x"><time datetime="2025-11-13T03:00:00Z">Nov 12</time>'
                             '<h3>A headline of some length</h3></a>', 'html.parser').a
        self.assertEqual(wc._date_inside_link(link), '2025-11-12')
        link = BeautifulSoup('<a href="/news/x"><time datetime="2026-01-01T02:00:00Z">Dec 31</time>'
                             '<h3>A headline of some length</h3></a>', 'html.parser').a
        self.assertEqual(wc._date_inside_link(link), '2025-12-31')

    def test_a_future_or_impossible_stamp_is_refused(self):
        for stamp in ('2027-03-01', '2026-02-31'):
            link = BeautifulSoup(f'<a href="/news/x"><time datetime="{stamp}"></time>'
                                 '<h3>Company to present at a conference</h3></a>', 'html.parser').a
            self.assertIsNone(wc._date_inside_link(link), stamp)

    def test_a_date_in_bold_inside_the_headline_is_not_the_rows(self):
        link = BeautifulSoup('<a href="/news/agm"><h3>Results of Meeting Held <strong>May 5, 2026</strong></h3></a>',
                             'html.parser').a
        self.assertIsNone(wc._date_inside_link(link))

    def test_a_cards_image_link_and_title_link_are_one_row(self):
        card = BeautifulSoup('<div><a href="/news/x"><span class="date">Nov 1, 2026</span><img src="a.png"></a>'
                             '<h3><a href="/news/x">Company Announces Drill Results</a></h3></div>', 'html.parser')
        title_link = card.h3.a
        self.assertFalse(wc._in_another_link(card.find('span', class_='date'), title_link))
        self.assertFalse(wc._holds_dated_links(card.div, title_link))

    def test_one_row_whose_excerpt_names_three_dates_is_not_a_list(self):
        row = BeautifulSoup('<div class="post">November 12, 2026 <a href="/news/x">Company Closes Private Placement</a>'
                            '<p>closing on December 1, 2026, record date November 20, 2026, holes at 5-1.25 m</p>'
                            '<a href="/files/x.pdf">PDF</a></div>', 'html.parser')
        self.assertFalse(wc._holds_dated_links(row.div, row.a))

    def test_the_list_verdict_is_the_same_from_the_cache(self):
        soup = _page()
        links = soup.find_all('a', class_='item')
        parent = links[0].find_parent('div')
        cache = {}
        first = [wc._holds_dated_links(parent, a, cache) for a in links]
        self.assertEqual(first, [wc._holds_dated_links(parent, a) for a in links])
        self.assertEqual(first, [wc._holds_dated_links(parent, a, cache) for a in links])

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
        # Stored by the 2026-11-23 crawl.
        self.assertTrue(wc.is_gambling_spam('JW8 Official Website Bonus Guide for Bangladeshi Players',
                                            'https://www.bulgold.com/jw8-official-website-bonus-guide-for-bangladeshi-players/'))

    def test_mining_headlines_are_not_spam(self):
        for title in ('Western Copper and Gold Announces Casino Project Feasibility Study',
                      'Company Stakes the Poker Flats Claims in Nevada',
                      'Drilling Extends the Blackjack Zone by 200 Metres',
                      'Sitka Gold Drills 150 m Step-Out East of Blackjack Zone',
                      'Western Copper and Gold Provides Update on Casino Review Panel',
                      'BULGOLD Announces Closing of Private Placement'):
            self.assertFalse(wc.is_gambling_spam(title), title)


# ── The same site's rows since November 2026: a <time> beside a heading ─────

def _heading_row(day, label, slug, title):
    return (f'<div class="nr-row" data-reveal="up"><time class="nr-date" datetime="{day}">{label}</time>'
            f'<h3 class="nr-title"><a href="{slug}">{title}</a></h3>'
            f'<div class="nr-actions"><a class="nr-btn nr-btn--read" href="{slug}" aria-label="Read release">Read</a>'
            f'<a class="nr-btn" href="/pdf/{slug}.pdf">PDF</a></div></div>')


HEADING_ROWS = [
    ('2026-11-12', 'Nov 12, 2026', '20261112-metalsource-mining-announces-management-transition',
     'Metalsource Mining Announces Management Transition as Silver Hill Exploration Advances'),
    ('2026-03-06', 'Mar 6, 2026', '20260306-metalsource-mining-closes-6-million-private-placement',
     'Metalsource Mining Closes $6 Million Private Placement'),
    ('2026-02-10', 'Feb 10, 2026', '20260210-metalsource-mining-announces-increase-to-private-placement',
     'Metalsource Mining Announces Increase to Private Placement'),
]
YEAR_MENU = ('<nav class="nr-years"><a href="news-2026" class="is-active">2026</a><a href="news-2025">2025</a>'
             '<a href="news-2024">2024</a></nav>')


def _heading_page(rows=HEADING_ROWS, menu=YEAR_MENU):
    return BeautifulSoup(
        f'<html><body>{menu}<div class="nr-list">' + ''.join(_heading_row(*r) for r in rows) + '</div></body></html>',
        'html.parser')


class HeadingRowTests(Frozen):
    def test_each_row_is_read_once_with_its_own_date_and_a_root_url(self):
        items = wc._dated_slug_row_items(_heading_page(), 'https://www.metalsourcemining.com/news')
        self.assertEqual([i['date'] for i in items], ['2026-11-12', '2026-03-06', '2026-02-10'])
        self.assertEqual(items[1]['url'], 'https://www.metalsourcemining.com/'
                                          '20260306-metalsource-mining-closes-6-million-private-placement')
        self.assertEqual(items[1]['title'], 'Metalsource Mining Closes $6 Million Private Placement')

    def test_a_year_page_and_the_directory_address_give_root_urls_too(self):
        at_news = [i['url'] for i in wc._dated_slug_row_items(_heading_page(), 'https://www.metalsourcemining.com/news')]
        for address in ('https://www.metalsourcemining.com/news-2025', LISTING):
            self.assertEqual([i['url'] for i in wc._dated_slug_row_items(_heading_page(), address)], at_news)

    def test_the_read_button_alone_is_not_a_row(self):
        html = ('<html><body>' + YEAR_MENU + '<div class="nr-row"><time datetime="2026-03-06">Mar 6</time>'
                '<a class="nr-btn" href="20260306-metalsource-mining-closes-6-million-private-placement">Read</a>'
                '</div></body></html>')
        self.assertEqual(wc._dated_slug_row_items(BeautifulSoup(html, 'html.parser'), LISTING), [])

    def test_a_heading_with_no_time_of_its_own_borrows_none(self):
        # Two releases in one block: the block's <time> belongs to neither for sure.
        html = ('<html><body>' + YEAR_MENU + '<div class="nr-list"><time datetime="2026-03-06">Mar 6</time>'
                '<h3><a href="20260306-metalsource-mining-closes-6-million-private-placement">Metalsource Mining '
                'Closes $6 Million Private Placement</a></h3>'
                '<h3><a href="20260210-metalsource-mining-announces-increase-to-private-placement">Metalsource '
                'Mining Announces Increase to Private Placement</a></h3></div></body></html>')
        self.assertEqual(wc._dated_slug_row_items(BeautifulSoup(html, 'html.parser'), LISTING), [])

    def test_the_old_rows_are_read_as_before(self):
        items = wc._dated_slug_row_items(_page(), LISTING)
        self.assertEqual([i['date'] for i in items], ['2026-11-12', '2026-03-06', '2026-02-10', '2026-02-10'])
