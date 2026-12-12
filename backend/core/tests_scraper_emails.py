"""Contact addresses read by onboarding (company_scraper.clean_email, 2026-12-11).

Fourteen active companies held an address with text run onto it, because
the contact page was read with soup.get_text() and no separator: a label
('Phone', 'Tel'), phone digits or a postcode beside the address became part
of it. Two were in the December badge emails' drafts. The values below are
the stored ones.
"""
from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from mcp_servers.company_scraper import _EMAIL_IN_TEXT, clean_email


class CleanEmailTests(SimpleTestCase):
    def test_glued_text_is_refused(self):
        for raw in ('info@getchellgold.comPhone', 'IR@bigridgegold.comTel',
                    'Canadadanweir@coyotecopper.comInvestor', 'info@southpacificmetals.ca604',
                    'addressinvestors@exploits.goldOfficeAddress52', '83815info@scoutdiscoveries.com1',
                    '1-604-620-1300EMAILinfo@redparamount.caSocial', 'info@q2metals.comTel'):
            self.assertEqual(clean_email(raw), '', raw)

    def test_plain_addresses_pass(self):
        for raw in ('info@q2metals.com', 'IR@bigridgegold.com', 'investors@exploits.gold',
                    'ask@freegoldventures.com', 'Info@Company.Com', 'ir@western-uranium.com'):
            self.assertEqual(clean_email(raw), raw)

    def test_escapes_lists_and_punctuation(self):
        self.assertEqual(clean_email('ir@thundergoldcorp.com%20'), 'ir@thundergoldcorp.com')
        self.assertEqual(clean_email('info@metaleromining.com, robl@metaleromining.com'),
                         'info@metaleromining.com')
        self.assertEqual(clean_email('info@ruagold.com.'), 'info@ruagold.com')
        self.assertEqual(clean_email(''), '')
        self.assertEqual(clean_email('not an address'), '')


class PageTextTests(SimpleTestCase):
    def test_a_label_in_the_next_element_stays_out(self):
        html = ('<div><span>Email</span><a>info@getchellgold.com</a><span>Phone</span>'
                '<span>1-888-570-4420</span><span>info@metallic-minerals.com</span><span>Yukon</span></div>')
        text = BeautifulSoup(html, 'html.parser').get_text(' ')
        found = [clean_email(m) for m in _EMAIL_IN_TEXT.findall(text)]
        self.assertEqual(found, ['info@getchellgold.com', 'info@metallic-minerals.com'])

    def test_text_glued_in_one_node_gives_nothing(self):
        found = [clean_email(m) for m in _EMAIL_IN_TEXT.findall('Contact 83815info@scoutdiscoveries.com1 now')]
        self.assertEqual([f for f in found if f], [])
