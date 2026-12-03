"""link_headline takes the words a reader sees in an anchor (2026-12-03,
Copper Quest). No database.

Copper Quest's "Download News Release" buttons hold an inline SVG icon with
a <style> element. link_headline walked every string under the anchor, the
stylesheet's included, and each release's PDF was stored as a second row
under ".cls-1 { fill: #fff; } .cls-2 { fill: #322d33; } Download News
Release".
"""

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

HEADLINE = 'Copper Quest Announces Closing of Non-Brokered Private Placement'
ICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><defs><style>.cls-1 { fill: #fff; } '
        '.cls-2 { fill: #322d33; }</style></defs><title>Download icon</title>'
        '<path class="cls-1" d="M5 12h14"></path></svg>')
BUTTON = f'<a class="btn" href="/site/assets/files/1234/nr-2026-05-12.pdf">{ICON} Download News Release</a>'


def anchor(html):
    return BeautifulSoup(html, 'html.parser').find('a')


class LinkHeadlineWordsTests(SimpleTestCase):
    def test_a_stylesheet_inside_the_icon_is_not_the_headline(self):
        text = wc.link_headline(anchor(BUTTON))
        self.assertEqual(text, 'Download News Release')
        # What is left is link furniture, and the link pass drops it.
        self.assertFalse(wc.is_valid_news_title(wc.clean_news_title(text, 'https://example.com/nr.pdf')))

    def test_the_icons_own_name_is_not_taken(self):
        link = anchor(f'<a href="/news/x"><span>{HEADLINE}</span>'
                      '<svg viewBox="0 0 8 8"><title>Arrow Right</title><path d="M0 0"></path></svg></a>')
        self.assertEqual(wc.link_headline(link), HEADLINE)

    def test_a_script_and_a_comment_are_left_out(self):
        link = anchor(f'<a href="/news/x"><!-- featured -->{HEADLINE}'
                      '<script>window.track("click");</script><template><b>Loading</b></template></a>')
        self.assertEqual(wc.link_headline(link), HEADLINE)

    def test_a_comment_between_two_words_adds_nothing(self):
        # React writes <!-- --> between adjacent strings; a browser shows them joined.
        link = anchor('<a href="/news/x">Latest · <!-- -->December 2, 2026: Copper Quest Drills 120 Metres</a>')
        self.assertEqual(wc.link_headline(link), 'Latest · December 2, 2026: Copper Quest Drills 120 Metres')

    def test_plain_links_chips_and_headings_read_as_before(self):
        self.assertEqual(wc.link_headline(anchor(f'<a href="/n/2">{HEADLINE}</a>')), HEADLINE)
        self.assertEqual(wc.link_headline(anchor(
            f'<a href="/n/2"><span class="badge">Financing</span> {HEADLINE}</a>')), HEADLINE)
        self.assertEqual(wc.link_headline(anchor(
            f'<a href="/n/2"><span>May 12, 2026</span>{ICON}<h3>{HEADLINE}</h3></a>')), HEADLINE)
        # Inline markup inside a word stays joined with no space.
        self.assertEqual(wc.link_headline(anchor(
            '<a href="/n/3">Copper Quest Intersects 1.2% CuEq<sup>1</sup> over 40 m at Stars</a>')),
            'Copper Quest Intersects 1.2% CuEq1 over 40 m at Stars')

    def test_an_anchor_that_is_only_an_icon_falls_back_to_its_text(self):
        link = anchor('<a href="/x.pdf"><svg><title>Download PDF</title></svg></a>')
        self.assertEqual(wc.link_headline(link), 'Download PDF')

    def test_the_stored_copper_quest_title_is_not_made_again(self):
        soup = BeautifulSoup(f'<div class="news-row"><a href="/news/2026/closing/">{HEADLINE}</a>{BUTTON}</div>',
                             'html.parser')
        titles = [wc.link_headline(a) for a in soup.find_all('a')]
        self.assertEqual(titles, [HEADLINE, 'Download News Release'])
        self.assertFalse(any('cls-1' in t for t in titles))
