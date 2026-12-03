"""The headline of an anchor built as a card with no heading tag (2026-12-03,
Karus Mining). No database.

Karus's news page opens with a featured card: one <a> holding a label span
("Latest · December 2, 2026"), the headline in a <p> and a button span ("Read
release"). The link pass took the anchor's whole text and the release was
stored as "Latest · December 2, 2026Karus Hits 4.6 Metres ... ProjectRead
release".
"""

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

HEADLINE = ('Karus Hits 4.6 Metres of 8.2 g/t Gold Confirming High-Grade Structural Controls Within Broad '
            'Mineralized Envelope at FG Gold Project')
FEATURED = (
    '<a href="/news/karus-hits-4-6-metres-of-8-2-g-t-gold-2026-12-02-qm-6274492365124831" class="group mt-9 block">'
    '<span class="inline-flex items-center gap-2 text-xs font-bold uppercase">'
    '<span class="h-1.5 w-1.5 rounded-full"></span>Latest · <!-- -->December 2, 2026</span>'
    f'<p class="mt-2 text-white text-xl font-semibold leading-snug">{HEADLINE}</p>'
    '<span class="mt-3 inline-flex items-center gap-1.5 text-sm font-semibold">Read release'
    '<svg width="15" height="15" viewBox="0 0 24 24"><path d="M5 12h14M13 6l6 6-6 6"></path></svg></span></a>')


def anchor(html):
    return BeautifulSoup(html, 'html.parser').find('a')


class CardHeadlineTests(SimpleTestCase):
    def test_the_featured_card_gives_its_headline(self):
        link = anchor(FEATURED)
        # What the link pass had: label, date, headline and button run together.
        self.assertTrue(wc.link_headline(link).startswith('Latest · December 2, 2026Karus Hits'))
        self.assertEqual(wc.card_headline(link), HEADLINE)

    def test_a_card_with_a_heading_is_link_headlines(self):
        link = anchor(f'<a href="/news/x"><span>Exploration</span><div>December 2, 2026</div><h3>{HEADLINE}</h3></a>')
        self.assertEqual(wc.card_headline(link), '')
        self.assertEqual(wc.link_headline(link), HEADLINE)

    def test_a_plain_link_is_not_a_card(self):
        self.assertEqual(wc.card_headline(anchor(f'<a href="/news/x">{HEADLINE}</a>')), '')
        # Words of the anchor's own beside a child: running text.
        self.assertEqual(wc.card_headline(anchor(
            f'<a href="/news/x"><span class="date">December 2, 2026</span> {HEADLINE}</a>')), '')
        # One block only.
        self.assertEqual(wc.card_headline(anchor(f'<a href="/news/x"><span>{HEADLINE}</span></a>')), '')

    def test_a_card_with_an_excerpt_is_left_alone(self):
        excerpt = 'Vancouver, British Columbia. Karus Mining is pleased to report assay results from eleven holes.'
        link = anchor(f'<a href="/news/x"><span>December 2, 2026</span><p>{HEADLINE}</p><p>{excerpt}</p></a>')
        self.assertEqual(wc.card_headline(link), '')

    def test_a_long_block_built_of_blocks_is_looked_into(self):
        # Strikepoint: the label beside a div that holds the headline and
        # the button; and a list card with the category chip in that div.
        title = 'StrikePoint Gold Engages Market Maker'
        featured = anchor('<a href="/news/x"><span>Latest · December 1, 2026</span>'
                          f'<div><p>{title}</p><span>Read the release</span></div></a>')
        self.assertEqual(wc.card_headline(featured), title)
        row = anchor(f'<a href="/news/x"><div>December 1, 2026</div><div><p>{title}</p><span>Corporate</span></div></a>')
        self.assertEqual(wc.card_headline(row), title)

    def test_a_long_block_that_holds_headline_and_excerpt_is_left_alone(self):
        # Coyote Copper: one div with the headline and the excerpt.
        excerpt = 'Coyote Copper announces $5 million ($5,000,000) non-brokered private placement of units.'
        link = anchor('<a href="/news/x"><span>April 13, 2026</span><div>'
                      f'<p>Coyote Copper Mines Inc. Announces $5 Million Non-Brokered Financing</p><p>{excerpt}</p>'
                      '</div></a>')
        self.assertEqual(wc.card_headline(link), '')

    def test_a_wrapper_round_the_card(self):
        link = anchor('<a href="/news/x"><div><span>Latest · December 2, 2026</span>'
                      f'<p>{HEADLINE}</p><span>Read release</span></div></a>')
        self.assertEqual(wc.card_headline(link), HEADLINE)

    def test_short_blocks_prove_nothing(self):
        link = anchor('<a href="/news/x"><span>September 30, 2026</span><span>Q3 Results</span></a>')
        self.assertEqual(wc.card_headline(link), '')

    def test_a_date_block_and_a_headline_block(self):
        # The date is still read from the whole text by the link pass; the
        # headline is the long block.
        link = anchor(f'<a href="/news/x"><span>Dec 2, 2026</span><span>{HEADLINE}</span></a>')
        self.assertEqual(wc.card_headline(link), HEADLINE)
        date_str, _ = wc.parse_date_comprehensive(wc.link_headline(link))
        self.assertEqual(date_str, '2026-12-02')
