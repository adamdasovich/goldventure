"""A row dated by month and day takes the year of the tab it sits in (2026-11-30, Skyharbour). No database.

Skyharbour's /news-media/news/ puts each year in a tab (<div id="tab-2026" data-id="2026" data-title="2026">) and
dates each row "Feb 13". Every parser gave such a date the most recent year, so once its links resolved, its
releases of 2007 to 2025 read as releases of the past six months.
"""

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc


def row(month, day, slug):
    return (f'<div class="list-item"><div class="date"><div class="month">{month}</div><div class="day">{day}</div>'
            f'</div><div class="text"><div class="title"><a href="{slug}">{slug}</a></div></div></div>')


def tab(attrs, *rows):
    return f'<div {attrs} class="tab-content"><div class="news-listing">{"".join(rows)}</div></div>'


def dates(page):
    return [' '.join(d.get_text(' ').split()) for d in page.select('div.date')]


class YearTabTests(SimpleTestCase):
    def test_each_tab_gives_its_year(self):
        page = BeautifulSoup(tab('id="tab-2026" data-id="2026" data-title="2026"', row('Nov', '25', 'a'))
                             + tab('id="tab-2008" data-id="2008" data-title="2008"', row('Feb', '13', 'b'),
                                   row('Jan', ' 2', 'c')), 'html.parser')
        self.assertEqual(wc._apply_year_tabs(page), 3)
        self.assertEqual(dates(page), ['Nov 25 2026', 'Feb 13 2008', 'Jan 2 2008'])
        self.assertEqual(wc.parse_date_standalone(dates(page)[1]), '2008-02-13')

    def test_the_markers_a_tab_is_known_by(self):
        for attrs, year in (('data-year="2019"', '2019'), ('id="year-2019"', '2019'), ('id="tab_2019"', '2019'),
                            ('data-id="2019" data-title="2019"', '2019')):
            page = BeautifulSoup(tab(attrs, row('Mar', '4', 'a')), 'html.parser')
            self.assertEqual(wc._apply_year_tabs(page), 1, attrs)
            self.assertEqual(dates(page), [f'Mar 4 {year}'], attrs)

    def test_a_lone_number_is_not_a_tab(self):
        # a post whose database id happens to be 2019
        for attrs in ('data-id="2019"', 'id="2019"', 'data-id="2019" data-title="2020"'):
            page = BeautifulSoup(tab(attrs, row('Mar', '4', 'a')), 'html.parser')
            self.assertEqual(wc._apply_year_tabs(page), 0, attrs)

    def test_a_full_date_or_no_tab_is_left(self):
        page = BeautifulSoup(tab('id="tab-2008"', '<div class="date">February 13, 2008</div>',
                                 '<span class="post-date">13 Feb 2009</span>', '<div class="date">Read more</div>')
                             + '<div class="date">Feb 13</div>', 'html.parser')
        self.assertEqual(wc._apply_year_tabs(page), 0)
        self.assertEqual([' '.join(d.get_text(' ').split()) for d in page.select('.date, .post-date')],
                         ['February 13, 2008', '13 Feb 2009', 'Read more', 'Feb 13'])

    def test_other_date_forms_and_the_time_tag(self):
        page = BeautifulSoup(tab('data-year="2012"', '<time>14th March</time>', '<p class="news-date">Sept. 9</p>'),
                             'html.parser')
        self.assertEqual(wc._apply_year_tabs(page), 2)
        self.assertEqual([' '.join(t.get_text(' ').split()) for t in page.select('time, .news-date')],
                         ['14th March 2012', 'Sept. 9 2012'])

    def test_the_nearest_tab_wins_and_a_nested_date_is_done_once(self):
        inner = '<div class="date"><span class="date-month">Jul</span> <span class="date-day">7</span></div>'
        page = BeautifulSoup(f'<div data-year="2020">{tab("data-year=2015", inner)}</div>', 'html.parser')
        self.assertEqual(wc._apply_year_tabs(page), 1)
        self.assertEqual(dates(page), ['Jul 7 2015'])
