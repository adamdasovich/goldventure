"""Rows whose link is their date and whose words open the release itself
(2026-11-25, Metals Creek). No database, no network.

Metals Creek's /news lists ten releases a page over 47 pages. Each row's
only link reads "November 16, 2026" and its paragraph runs the headline
straight into the dateline: "... at the Ogden Gold Project Thunder Bay
Ontario, November 16, 2026 - Metals Creek Resources Corp. (the ...". No
reader took the page, the crawl lived off the three rows of the home page
("11/16/2026 Metals Creek Reports ...") and only 2026 was on file.
"""

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

NEWS = 'https://www.metalscreek.com/news'
HEADLINE = 'Metals Creek Reports Encouraging Visuals in First Hole at the Ogden Gold Project'
TEASER = (HEADLINE + ' Thunder Bay Ontario, November 16, 2026 - Metals Creek Resources Corp. (the “Company” or '
          'Metals Creek, TSXV: MEK, FRA:M1C1) is pleased to announce the Company intersects visible gold (VG) in the '
          'first diamond ...')


def row(day, slug, teaser):
    return (f'<article class="news-post"><p class="news-post-title"><a href="/{slug}" class="news-post-link">{day}</a>'
            f'</p> <p class="news-post-content">{teaser}</p></article>')


def listing(*rows):
    return BeautifulSoup('<html><body><h1>News Updates</h1><div class="news">' + ''.join(rows) + '</div>'
                         '<ul class="pagination"><li><a href="/news?page=1">2</a></li></ul></body></html>', 'html.parser')


ROWS = (row('November 16, 2026', 'november-16-2026', TEASER),
        row('November 9, 2026', 'november-9-2026',
            'Metals Creek Resources Corp. Closes $800,000 Flow-Through Private Placement Thunder Bay Ontario, '
            'November 9, 2026 - Metals Creek Resources Corp. (the ...'),
        row('September 15, 2026', 'september-15-2026',
            'Metals Creek and Benton Announce Approval of Property Acquisitions Thunder Bay, ON, September 15, 2026 '
            '– Metals Creek Resources Corp. ...'))


def release_page(h1, title='Metals Creek Resources', own_heading='', extra=''):
    """A release's page: the name the page was given, and further down the
    release's own headline when the page has one."""
    own = f'<h6><strong>{own_heading}</strong></h6>' if own_heading else ''
    return (f'<html><head><title>{title}</title></head><body><header><h1>{h1}</h1></header>{extra}'
            f'<section>{own}<p><strong>Thunder Bay Ontario, November 16, 2026</strong>'
            f'</p><p>is pleased to announce ...</p></section></body></html>')


class TeaserRowTests(SimpleTestCase):
    def test_the_address_the_date_and_the_teaser_of_each_row(self):
        rows = wc._date_link_teaser_rows(listing(*ROWS), NEWS)
        self.assertEqual([(r['url'], r['date']) for r in rows], [
            ('https://www.metalscreek.com/november-16-2026', '2026-11-16'),
            ('https://www.metalscreek.com/november-9-2026', '2026-11-09'),
            ('https://www.metalscreek.com/september-15-2026', '2026-09-15')])
        self.assertEqual(rows[0]['teaser'], TEASER)

    def test_fewer_than_three_rows_is_not_a_list(self):
        self.assertEqual(wc._date_link_teaser_rows(listing(*ROWS[:2]), NEWS), [])

    def test_rows_that_are_another_readers_or_nobodys(self):
        same_block = '<article><p><a href="/s/DEX-10-21-26.pdf">October 21st, 2026</a><br>Almadex Expands Claim Block</p></article>'
        two_links = ROWS[0].replace('</p></article>', ' <a href="/x.pdf">PDF</a></p></article>')
        no_words = row('November 5, 2026', 'november-5-2026', 'Read more')
        not_a_date = row('Annual General Meeting', 'agm', TEASER)
        self.assertEqual(wc._date_link_teaser_rows(listing(same_block, two_links, no_words, not_a_date), NEWS), [])
        # Beside three real rows they are still left out.
        rows = wc._date_link_teaser_rows(listing(same_block, two_links, no_words, not_a_date, *ROWS), NEWS)
        self.assertEqual(len(rows), 3)


class HeadlineOnPageTests(SimpleTestCase):
    def test_the_heading_the_teaser_opens_with(self):
        self.assertEqual(wc.headline_on_page(release_page(HEADLINE), TEASER, '2026-11-16'), HEADLINE)

    def test_a_heading_that_is_the_sections_name_is_not_the_headline(self):
        # The headline is still found, in the page's <title> past the site's name.
        page = release_page('News Updates', title='Metals Creek Resources - ' + HEADLINE)
        self.assertEqual(wc.headline_on_page(page, TEASER, '2026-11-16'), HEADLINE)
        # Nowhere on the page: nothing, not the section's name and not a cut of the teaser.
        self.assertEqual(wc.headline_on_page(release_page('News Updates'), TEASER, '2026-11-16'), '')

    def test_the_releases_own_heading_and_not_the_shorter_name_of_its_page(self):
        full = 'Metals Creek and Benton Options Bay of Islands Hydrogen Property to Brutus Mining Inc.'
        teaser = full + ' Thunder Bay Ontario, November 05, 2026, - Metals Creek Resources Corp. (the ...'
        page = release_page('Metals Creek and Benton Options Bay of Islands Hydrogen Property', own_heading=full)
        self.assertEqual(wc.headline_on_page(page, teaser, '2026-11-05'), full)

    def test_a_page_named_with_the_teasers_first_hundred_characters(self):
        headline = 'Metals Creek and Benton Announce Approval of Property Acquisitions'
        teaser = headline + ' Thunder Bay, ON, September 15, 2026 – Metals Creek Resources Corp. (“Metals Creek”) ...'
        named = headline + ' Thunder Bay, ON, September 15'
        self.assertEqual(wc.headline_on_page(release_page(named, own_heading=headline), teaser, '2026-09-15'), headline)
        # With no heading of its own the page has no headline: its name carries the dateline.
        self.assertEqual(wc.headline_on_page(release_page(named), teaser, '2026-09-15'), '')

    def test_the_company_name_is_not_a_headline(self):
        teaser = ('Metals Creek Resources Corp. Closes $800,000 Flow-Through Private Placement Thunder Bay Ontario, '
                  'November 9, 2026 - Metals Creek Resources Corp. (the ...')
        page = release_page('Private Placement', title='Metals Creek Resources Corp. | News',
                            extra='<h2>Metals Creek Resources Corp.</h2>')
        self.assertEqual(wc.headline_on_page(page, teaser, '2026-11-09'), '')

    def test_a_headline_set_on_two_lines_that_are_a_heading_each(self):
        teaser = ('Metals Creek Resources Corp. Files with the TSXV, Closes First Tranche of Private Placement Thunder '
                  'Bay Ontario, 18 November 2025 - Metals Creek Resources Corp. (the ...')
        lines = ('<h6><strong>Metals Creek Resources Corp. Files with the TSXV,</strong></h6> '
                 '<h6><strong>Closes First Tranche of Private Placement</strong></h6> <h6></h6>')
        page = release_page('Metals Creek Closes First Tranche of Private Placement', extra=lines)
        self.assertEqual(wc.headline_on_page(page, teaser, '2025-11-18'),
                         'Metals Creek Resources Corp. Files with the TSXV, Closes First Tranche of Private Placement')
        # The first line alone stops at a comma: no headline.
        alone = release_page('News', extra='<h6>Metals Creek Resources Corp. Files with the TSXV,</h6><p>Text.</p>')
        self.assertEqual(wc.headline_on_page(alone, teaser, '2025-11-18'), '')

    def test_a_headline_that_is_a_bold_paragraph(self):
        headline = 'Metals Creek Samples 2.3% Antimony at Careless Cove in Newfoundland'
        teaser = headline + ' Thunder Bay Ontario, November 4, 2025 - Metals Creek Resources Corp. (the ...'
        # As the site writes it: two bold runs, neither of them the headline.
        bold = ('<p style="text-align: center;"><strong style="font-size: 20px;">Metals Creek Samples 2.3% Antimony&nbsp;'
                '</strong><strong style="font-size: 20px;">at Careless Cove in Newfoundland</strong></p><p><strong>Thunder '
                'Bay Ontario, November 4, 2025 - Metals Creek Resources Corp. (the Company or Metals Creek)</strong> is ...</p>')
        page = release_page('Metals Creek Samples 2.3% Antimony at Careless Cove, NL', extra=bold)
        self.assertEqual(wc.headline_on_page(page, teaser, '2025-11-04'), headline)
        # A bold run inside a sentence is not a paragraph that is all bold.
        partly = release_page('News', extra='<p><strong>Metals Creek Samples 2.3% Antimony</strong> at Careless Cove.</p>')
        self.assertEqual(wc.headline_on_page(partly, teaser, '2025-11-04'), '')

    def test_a_superscript_reads_as_the_listing_writes_it(self):
        page = release_page('News', extra='<h6>Metals Creek Receives 1<sup>st</sup> Anniversary Payment for Yellow Fox</h6>')
        for written in ('1st', '1 st'):
            teaser = f'Metals Creek Receives {written} Anniversary Payment for Yellow Fox Thunder Bay Ontario, February 10, 2026 - ...'
            self.assertEqual(wc.headline_on_page(page, teaser, '2026-02-10'),
                             'Metals Creek Receives 1st Anniversary Payment for Yellow Fox', written)

    def test_a_heading_must_be_whole_words_of_the_teasers_opening(self):
        self.assertEqual(wc.headline_on_page(release_page('Metals Creek Reports Encouraging Visuals in Fir'), TEASER), '')

    def test_punctuation_and_case_do_not_matter(self):
        shouted = 'METALS CREEK REPORTS ENCOURAGING VISUALS IN FIRST HOLE AT THE OGDEN GOLD PROJECT'
        self.assertEqual(wc.headline_on_page(release_page(shouted), TEASER, '2026-11-16'), shouted)

    def test_a_teaser_cut_inside_a_long_headline(self):
        long_headline = ('Metals Creek Returns Additional High-Grade Mineralization with 7.25 g/t Gold over 7.45 meters at '
                         'Ogden Gold Project in Timmins, Ontario and Footwall Intermediate Dike Returns 1.15 g/t Au over 4.65m')
        cut = long_headline[:120] + ' ...'
        self.assertEqual(wc.headline_on_page(release_page(long_headline), cut, '2026-08-11'), long_headline)

    def test_nothing_to_go_by(self):
        for page, teaser in (('', TEASER), (None, TEASER), (release_page(HEADLINE), ''), ('<html></html>', TEASER)):
            self.assertEqual(wc.headline_on_page(page, teaser), '')
