"""Buttons that read "Aug 18 - Headline" under a heading that is only the
year (2026-11-25, Inventus Mining). No database.

Inventus's /news is one Squarespace Fluid Engine grid: an <h1> per year and
a button per release, to a PDF whose name often carries no date. A block's
place there is its grid row, not its place in the markup: the "Nov 25"
button of 2024 comes before the "2024" heading in the document and sits
under it on the page. Until this change the reader took headline and date
from the file name alone, so "IVS_PR_2026-10-28_Final.pdf" left the title
"IVS PR" and was skipped, and 25 of the 49 buttons came back undated.
"""

from datetime import datetime

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

PAGE = 'https://www.inventusmining.com/news'
HEADLINE = 'Inventus Selects SRK Consulting to Complete Maiden Mineral Resource Estimate at Pardo'


def heading(year):
    return f'<h1>{year}</h1>'


def button(text, name):
    return f'<a class="sqs-block-button-element" href="/s/{name}.pdf">{text}</a>'


def fluid(blocks, second_grid=()):
    """A Fluid Engine page. `blocks` are (id, desktop row, html) in document
    order; the phone layout, written first as Squarespace writes it, runs the
    other way, so a reader that took the first rule would get every year
    wrong."""
    everything = list(blocks) + list(second_grid)
    css = [f'.fe-block-{name} {{ grid-area: {900 - row}/2/{903 - row}/10; z-index: 1; '
           f'@media (max-width: 767px) {{ }} }}' for name, row, _ in everything]
    css.append('@media (min-width: 768px) {')
    css += [f'.fe-block-{name} {{ grid-area: {row}/2/{row + 3}/26; z-index: 1; }}' for name, row, _ in everything]
    css.append('}')
    grids = ''
    for group in (blocks, second_grid):
        if group:
            grids += '<div class="fluid-engine fe-1">' + ''.join(
                f'<div class="fe-block fe-block-{name}"><div class="sqs-block">{inner}</div></div>'
                for name, _, inner in group) + '</div>'
    return f'<html><head><style>{" ".join(css)}</style></head><body>{grids}</body></html>'


def plain(parts):
    return '<html><body><div>' + ''.join(f'<div>{inner}</div>' for inner in parts) + '</div></body></html>'


def read(html, page=PAGE):
    soup = BeautifulSoup(html, 'html.parser')
    links = soup.select('a[href$=".pdf"]')
    years = wc._years_over_links(soup, links, page)
    rows = wc._lead_rows_under_year_headings(soup, links, page)
    name = lambda link: link['href'].rsplit('/', 1)[-1][:-4]  # noqa: E731
    return ({name(link): years[id(link)] for link in links if id(link) in years},
            {name(link): rows[id(link)] for link in links if id(link) in rows})


# Inventus's own order: the 2024 button written before its heading.
INVENTUS = [
    ('h26', 2, heading(2026)),
    ('a1', 3, button('November 9 - Inventus raises $1.3 million through exercise of warrants', 'IVS_PR_2026-11-09_Final')),
    ('a2', 23, button('Aug 18 - ' + HEADLINE, 'Inventus-selects-SRK-Consulting')),
    ('h25', 61, heading(2025)),
    ('a3', 62, button('Dec 1 - Inventus Recovers 427 Ounces of Gold from 007 North', 'IVS_PR_2025-12-01_Final_V2')),
    ('a4', 105, button('Mar 25 - Inventus Mining Reports Positive Results From Its 80-Hole Drill Program',
                       'IVS_PR_2025-03-24_Final')),
    ('a5', 114, button('Nov 25 - Inventus Mining Commences 80-Hole Drill Program at Pardo', 'IVS_PR_2024-11-25')),
    ('h24', 113, heading(2024)),
    ('a6', 122, button('Oct 21 - Inventus Mining Announces Private Placement with Investment by McEwen', 'IVS_Oct_21_2024')),
]


class YearsOverLinksTests(SimpleTestCase):
    def test_a_button_takes_the_year_of_the_heading_it_sits_under_on_the_page(self):
        years, rows = read(fluid(INVENTUS))
        self.assertEqual(years, {
            'IVS_PR_2026-11-09_Final': '2026', 'Inventus-selects-SRK-Consulting': '2026',
            'IVS_PR_2025-12-01_Final_V2': '2025', 'IVS_PR_2025-03-24_Final': '2025',
            'IVS_PR_2024-11-25': '2024', 'IVS_Oct_21_2024': '2024'})
        # The one no file name dates, with its lead off the headline.
        self.assertEqual(rows['Inventus-selects-SRK-Consulting'], ('2026-08-18', HEADLINE))
        self.assertEqual(rows['IVS_PR_2024-11-25'][0], '2024-11-25')

    def test_the_day_is_the_pages_when_the_file_was_named_the_day_before(self):
        _, rows = read(fluid(INVENTUS))
        self.assertEqual(rows['IVS_PR_2025-03-24_Final'],
                         ('2025-03-25', 'Inventus Mining Reports Positive Results From Its 80-Hole Drill Program'))

    def test_in_the_order_of_the_markup_the_same_page_contradicts_itself_and_gives_nothing(self):
        # No grid: "Nov 25", in a file named for 2024, follows the 2025 heading.
        years, rows = read(plain([inner for _, _, inner in INVENTUS]))
        self.assertEqual((years, rows), ({}, {}))

    def test_a_block_without_a_grid_row_sends_the_page_back_to_the_markup_order(self):
        html = fluid(INVENTUS).replace('.fe-block-h24 {', '.fe-block-other {')
        self.assertEqual(read(html), ({}, {}))

    def test_the_markup_order_serves_a_page_that_has_no_grid(self):
        years, rows = read(plain([
            heading(2026),
            button('November 9 - Inventus raises $1.3 million through exercise of warrants', 'IVS_PR_2026-11-09_Final'),
            button('Aug 18 - ' + HEADLINE, 'srk'),
            heading(2025),
            button('Nov 6 - Inventus Announces Bulk Sample Processing Underway at Pardo', 'bulk-sample'),
        ]))
        self.assertEqual(years, {'IVS_PR_2026-11-09_Final': '2026', 'srk': '2026', 'bulk-sample': '2025'})
        self.assertEqual(rows['bulk-sample'][0], '2025-11-06')

    def test_headings_alone_are_not_taken_at_their_word(self):
        parts = [heading(2022),
                 button('Dec 14 - Inventus Completes Private Placement Financing', 'IVS-Dec-14'),
                 button('Nov 8 - Inventus Announces New Director', 'IVS_Nov_8')]
        self.assertEqual(read(plain(parts)), ({}, {}))
        # The page's address names the page's only year.
        years, rows = read(plain(parts), 'https://www.inventusmining.com/news-2022')
        self.assertEqual(years, {'IVS-Dec-14': '2022', 'IVS_Nov_8': '2022'})
        self.assertEqual(rows['IVS-Dec-14'], ('2022-12-14', 'Inventus Completes Private Placement Financing'))
        # An address does not settle two headings.
        two = parts + [heading(2021), button('Dec 2 - Inventus Closes Flow-Through Financing', 'IVS-Dec-2')]
        self.assertEqual(read(plain(two), 'https://www.inventusmining.com/news-2022'), ({}, {}))

    def test_a_button_above_the_first_heading_has_no_year(self):
        years, _ = read(plain([
            button('Jan 5 - Inventus Starts Drilling at Cobalt Hill IP Target', 'IVS_Jan_5'),
            heading(2023),
            button('Oct 18 - Inventus Provides Exploration Results from the Dorland Project', 'IVS_PR_2023-10-18_Final'),
        ]))
        self.assertEqual(years, {'IVS_PR_2023-10-18_Final': '2023'})

    def test_a_year_does_not_carry_into_another_grid(self):
        years, _ = read(fluid(INVENTUS[:2], second_grid=[
            ('b1', 1, button('Jan 5 - Inventus Starts Drilling at Cobalt Hill IP Target', 'IVS_Jan_5'))]))
        self.assertEqual(years, {'IVS_PR_2026-11-09_Final': '2026'})

    def test_only_a_heading_that_is_a_year_and_only_a_link_that_opens_with_a_day(self):
        years, rows = read(plain([
            '<h2>2023 News</h2>',
            button('Oct 18 - Inventus Provides Exploration Results from the Dorland Project', 'IVS_PR_2023-10-18_Final'),
        ]))
        self.assertEqual((years, rows), ({}, {}))
        years, rows = read(plain([
            heading(2023),
            button('Oct 18 - Inventus Provides Exploration Results from the Dorland Project', 'IVS_PR_2023-10-18_Final'),
            button('Corporate Presentation of the Third Quarter', 'deck'),
            button('Oct 3 - Update', 'short'),
        ]))
        self.assertEqual(years, {'IVS_PR_2023-10-18_Final': '2023', 'deck': '2023', 'short': '2023'})
        self.assertEqual(list(rows), ['IVS_PR_2023-10-18_Final'])

    def test_a_date_past_today_is_refused(self):
        ahead = datetime.now().year + 1
        years, rows = read(plain([
            heading(ahead), button('Jan 5 - Inventus Starts Drilling at Cobalt Hill IP Target', 'IVS_Jan_5'),
        ]), f'https://www.inventusmining.com/news-{ahead}')
        self.assertEqual((years, rows), ({'IVS_Jan_5': str(ahead)}, {}))


class SharedGateTests(SimpleTestCase):
    def setUp(self):
        wc._seen_slugs.set({})
        wc._dated_seen.set([0, 0])
        wc._non_release_urls.set(set())

    def test_the_row_goes_through_the_gate_with_its_date_and_headline(self):
        soup = BeautifulSoup(fluid(INVENTUS), 'html.parser')
        links = soup.select('a[href$=".pdf"]')
        rows = wc._lead_rows_under_year_headings(soup, links, PAGE)
        link = next(a for a in links if 'SRK' in a['href'])
        day, headline = rows[id(link)]
        item = {'title': wc.clean_news_title(headline, link['href']), 'date': day, 'year': day[:4],
                'url': 'https://www.inventusmining.com' + link['href'], 'document_type': 'news_release'}
        collected = {}
        self.assertTrue(wc._add_news_item(collected, item, datetime(2022, 1, 1), 'YEAR-HEADING'))
        self.assertEqual((item['date'], item['title']), ('2026-08-18', HEADLINE))
