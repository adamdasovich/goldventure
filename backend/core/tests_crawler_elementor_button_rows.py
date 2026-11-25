"""Rows an Elementor page builds from a headline widget, a date widget and a
"Read More" button (2026-11-25, Omega Pacific). No database.

The button's own words are "Read More" and it leads to the release at the
company's newswire, so the link pass had no headline and the company had no
release on file.
"""

from datetime import datetime, timedelta

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

PAGE = 'https://omega.test/news/'
TODAY = datetime.now()


def widget(inner, kind='text-editor'):
    return (f'<div class="elementor-element elementor-widget elementor-widget-{kind}">'
            f'<div class="elementor-widget-container">{inner}</div></div>')


def row(n, headline=None, date=None, button='Read More', href=None, extra=''):
    day = TODAY - timedelta(days=10 * n + 1)
    headline = headline if headline is not None else f'Omega Pacific Reports Drill Results from Hole {n} at Williams'
    date = date if date is not None else f'{day:%B} {day.day}, {day.year}'
    href = href or f'https://www.newsfilecorp.com/release/3238{n:02d}/Omega-Pacific-Release-{n}'
    return ('<section class="elementor-section elementor-inner-section"><div class="elementor-container">'
            '<div class="elementor-column elementor-col-50"><div class="elementor-widget-wrap">'
            + widget(f'<p>{headline}</p>') + widget(f'<p>{date}</p>') + extra +
            '</div></div><div class="elementor-column elementor-col-50"><div class="elementor-widget-wrap">'
            + widget(f'<div class="elementor-button-wrapper"><a class="elementor-button elementor-button-link" '
                     f'href="{href}"><span class="elementor-button-text">{button}</span></a></div>', 'button') +
            '</div></div></div></section>')


def page(*rows, before=''):
    return BeautifulSoup('<html><body><section class="elementor-section elementor-top-section">'
                         + widget('<h2>Press releases</h2>', 'heading') + before + ''.join(rows)
                         + '</section></body></html>', 'html.parser')


class ElementorButtonRowTests(SimpleTestCase):
    def test_each_row_gives_its_headline_date_and_the_buttons_address(self):
        items = wc._elementor_button_row_items(page(row(0), row(1), row(2), row(3)), PAGE)
        self.assertEqual(len(items), 4)
        first = items[0]
        self.assertEqual(first['title'], 'Omega Pacific Reports Drill Results from Hole 0 at Williams')
        self.assertEqual(first['url'], 'https://www.newsfilecorp.com/release/323800/Omega-Pacific-Release-0')
        self.assertEqual(first['date'], f'{TODAY - timedelta(days=1):%Y-%m-%d}')
        self.assertEqual(len({i['date'] for i in items}), 4)   # no row borrows another's date

    def test_fewer_than_three_rows_is_not_a_news_list(self):
        self.assertEqual(wc._elementor_button_row_items(page(row(0), row(1)), PAGE), [])

    def test_a_button_with_other_words_is_not_a_release(self):
        rows = [row(n, button='Subscribe') for n in range(4)]
        self.assertEqual(wc._elementor_button_row_items(page(*rows), PAGE), [])

    def test_a_row_without_a_date_or_with_two_headlines_is_left(self):
        undated = row(5, date='Coming soon')
        crowded = row(6, extra=widget('<p>A second paragraph long enough to be a headline too.</p>'))
        items = wc._elementor_button_row_items(page(row(0), row(1), row(2), undated, crowded), PAGE)
        self.assertEqual(len(items), 3)

    def test_the_same_release_linked_twice_is_one_item(self):
        twice = row(0) + row(0)
        self.assertEqual(len(wc._elementor_button_row_items(page(twice, row(1), row(2)), PAGE)), 3)

    def test_a_relative_address_is_joined_to_the_page(self):
        rows = [row(n, href=f'/news/release-number-{n}-drill-results') for n in range(3)]
        items = wc._elementor_button_row_items(page(*rows), PAGE)
        self.assertEqual(items[0]['url'], 'https://omega.test/news/release-number-0-drill-results')

    def test_a_page_wide_button_does_not_make_rows_of_the_page(self):
        # A "Read more" button in the page's intro, whose nearest date would be a release's.
        intro = widget('<div class="elementor-button-wrapper"><a class="elementor-button" '
                       'href="https://omega.test/investors/">Read More</a></div>', 'button')
        items = wc._elementor_button_row_items(page(row(0), row(1), row(2), before=intro), PAGE)
        self.assertEqual([i['url'].rsplit('-', 1)[-1] for i in items], ['0', '1', '2'])
