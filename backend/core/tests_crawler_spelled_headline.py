"""A listing that shows a short form of each headline, where the release's
address spells the real one (2026-11-25, Power Metallic). No database.

Power Metallic's /news cards read "Lion extends 25% deeper: 5.70 m @ 14.00%
CuEq Rec in hole 26-125"; the release is headed "Power Metallic Extends
Lion 25% Deeper as Power Metallic Intercepts 5.70 Meters of 14.00% CuEqRec
in Hole 26-125" on its own page. Sixteen stored headlines were replaced
from the releases' texts on 2026-11-23 and the daily crawl wrote the short
forms back over fourteen of them.
"""

from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

URL = ('https://www.powermetallic.com/power_metallic_extends_lion_25_percent_deeper_as_power_metallic_intercepts'
       '_5_70_meters_of_14_00/')
CARD = 'Lion extends 25% deeper: 5.70 m @ 14.00% CuEq Rec in hole 26-125'
HEADLINE = 'Power Metallic Extends Lion 25% Deeper as Power Metallic Intercepts 5.70 Meters of 14.00% CuEqRec1 in Hole 26-125'
BEAL_URL = 'https://www.powermetallic.com/power_metallic_announces_appointment_of_christopher_beal_as_vice_president_of_operations/'
BEAL = 'Power Metallic Announces Appointment of Christopher Beal as Vice President of Operations'


def page(h1, og='', extra=''):
    meta = f'<meta property="og:title" content="{og}">' if og else ''
    return (f'<html><head><title>{og or h1}</title>{meta}</head><body><nav><h2>Critical minerals for a changing '
            f'world of energy</h2></nav><main><p>News Release</p>{h1}{extra}<p>Sep 22, 2026</p><p>TORONTO, Sept. 22, '
            f'2026 - Power Metallic Mines Inc. is pleased to provide ...</p></main></body></html>')


class ShortFormTests(SimpleTestCase):
    def test_a_card_its_address_does_not_spell(self):
        self.assertTrue(wc.is_short_form_of_its_address(CARD, URL))
        self.assertTrue(wc.is_short_form_of_its_address('Christopher Beal appointed VP Operations', BEAL_URL))

    def test_a_headline_its_address_spells_is_left_alone(self):
        self.assertFalse(wc.is_short_form_of_its_address(HEADLINE, URL))
        self.assertFalse(wc.is_short_form_of_its_address(BEAL, BEAL_URL))

    def test_an_address_that_spells_nothing_asks_for_nothing(self):
        for url in ('https://www.metalscreek.com/november-16-2026', 'https://x.test/news/article.aspx?id=17',
                    'https://x.test/s/IVS_PR_2026-10-28_Final.pdf', 'https://x.test/news/', ''):
            self.assertFalse(wc.is_short_form_of_its_address(CARD, url), url)


class SpelledHeadlineTests(SimpleTestCase):
    def test_the_heading_the_address_spells(self):
        html = page(f'<h1>Power Metallic Extends Lion 25% Deeper as Power Metallic Intercepts 5.70 Meters of 14.00% '
                    f'CuEqRec<sup>1</sup> in Hole 26-125</h1>')
        self.assertEqual(wc.headline_spelled_by_address(html, URL), HEADLINE)
        self.assertEqual(wc.headline_spelled_by_address(page(f'<h1>{BEAL}</h1>'), BEAL_URL), BEAL)

    def test_the_sites_motto_and_the_sections_name_are_not_it(self):
        # The page's only headings are the menu's motto and the section's name.
        self.assertEqual(wc.headline_spelled_by_address(page('<h1>News Releases and Media Coverage of the Company</h1>'), URL), '')

    def test_the_longer_of_two_places_that_agree(self):
        html = page(f'<h1>{BEAL}</h1>', og=BEAL[:60])
        self.assertEqual(wc.headline_spelled_by_address(html, BEAL_URL), BEAL)
        # og:title alone, on a page whose heading is something else.
        html = page('<h1>News Release</h1>', og=BEAL)
        self.assertEqual(wc.headline_spelled_by_address(html, BEAL_URL), BEAL)

    def test_nothing_to_go_by(self):
        for html, url in (('', URL), (None, URL), (page(f'<h1>{BEAL}</h1>'), 'https://x.test/news/2026/'),
                          (page(f'<h1>{BEAL}</h1>'), 'https://x.test/november-16-2026')):
            self.assertEqual(wc.headline_spelled_by_address(html, url), '')

    def test_share_of_slug_words_in_order(self):
        words = wc._slug_words(BEAL_URL)
        self.assertEqual(wc._spelled_share(words, BEAL), 1.0)
        self.assertLess(wc._spelled_share(words, 'Christopher Beal appointed VP Operations'), 0.5)
        # The same words in another order are not the address's headline.
        self.assertLess(wc._spelled_share(words, 'Operations President Vice as Beal Christopher of Appointment'), 0.5)
