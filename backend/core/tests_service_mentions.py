"""
The service directory's pure parts: sentence splitting, alias matching, role
cues, the binary-body guard (core/service_mentions.py), the category roles
(core/service_catalog.py) and the onboarding's page-support checks
(core/service_onboarding.py). No database.

The sentences are shaped on releases the 2026-11-09 production dry run read.
"""

from django.test import SimpleTestCase

from core import service_catalog as sc
from core import service_mentions as sm
from core.service_onboarding import SitePage, aliases_for, candidate_links, clean_extraction, strip_legal_suffix

LAB = sc.roles_for('service', ['geochemical-assaying'])
CONSULTANT = sc.roles_for('service', ['resource-estimation'])
DEALER = sc.roles_for('dealer', ['underwriting'])
GOLDSPOT = sc.roles_for('service', ['exploration-services', 'airborne-geophysics'])

PATTERNS = sm.compile_patterns([
    (1, 'ALS Global', False, LAB), (1, 'ALS Canada', False, LAB), (1, 'ALS', True, LAB),
    (2, 'SRK Consulting', False, CONSULTANT), (2, 'SRK', True, CONSULTANT),
    (3, 'Red Cloud Securities', False, DEALER),
    (4, 'Haywood Securities', False, DEALER),
    (5, 'ALS GoldSpot', False, GOLDSPOT),
    (6, 'P&E', True, CONSULTANT),
])


def by_provider(found):
    return {(f.provider_id, f.role): f for f in found}


class SplitSentencesTests(SimpleTestCase):
    def test_company_suffix_does_not_end_a_sentence(self):
        text = 'The Offering is led by Red Cloud Securities Inc. (the "Agent") as lead agent. Closing is expected soon.'
        self.assertEqual(sm.split_sentences(text), [
            'The Offering is led by Red Cloud Securities Inc. (the "Agent") as lead agent.',
            'Closing is expected soon.',
        ])

    def test_initials_and_designations(self):
        text = 'John A. Smith, P.Geo. is the Qualified Person. He approved this release.'
        self.assertEqual(len(sm.split_sentences(text)), 2)

    def test_paragraphs_split(self):
        self.assertEqual(len(sm.split_sentences('First line\n\nSecond line')), 2)


class FindMentionsTests(SimpleTestCase):
    def test_lab_in_a_sampling_sentence(self):
        found = by_provider(sm.find_mentions(
            'Core samples were cut in half and sent to the ALS Global preparation facility in Sudbury.', PATTERNS))
        self.assertIn((1, 'assay_lab'), found)
        self.assertEqual(found[(1, 'assay_lab')].confidence, sm.RELEASE_CONFIDENCE)

    def test_analytical_work_counts_for_a_lab(self):
        found = by_provider(sm.find_mentions('Analytical work was completed by ALS Canada Ltd. in Vancouver.',
                                             PATTERNS))
        self.assertIn((1, 'assay_lab'), found)

    def test_bare_name_is_not_a_mention(self):
        self.assertEqual(sm.find_mentions('Shares of ALS rose on the ASX today.', PATTERNS), [])

    def test_acronym_is_case_sensitive(self):
        self.assertEqual(sm.find_mentions('Patients with als were sampled at the clinic laboratory.', PATTERNS), [])

    def test_dealer_roles(self):
        found = by_provider(sm.find_mentions(
            'The Company entered into an agreement with Haywood Securities Inc., as lead underwriter. '
            'Finder fees were paid to Red Cloud Securities Inc. in connection with the placement.', PATTERNS))
        self.assertIn((4, 'lead_agent'), found)
        self.assertIn((3, 'finder'), found)

    def test_a_lab_is_never_a_lead_agent(self):
        found = sm.find_mentions('ALS acted as agent for the shipment.', PATTERNS)
        self.assertFalse(any(f.role == 'lead_agent' for f in found))

    def test_longer_alias_of_another_firm_wins(self):
        found = by_provider(sm.find_mentions(
            'An airborne geophysical survey was conducted by ALS GoldSpot Discoveries Ltd.', PATTERNS))
        self.assertIn((5, 'geophysics'), found)
        self.assertNotIn((1, 'assay_lab'), found)

    def test_report_author_and_neighbour_confidence(self):
        found = by_provider(sm.find_mentions(
            'The PEA was prepared in accordance with NI 43-101 by SRK Consulting (Canada) Inc.', PATTERNS))
        self.assertEqual(found[(2, 'report_author')].confidence, sm.RELEASE_CONFIDENCE)
        near = by_provider(sm.find_mentions(
            'The mineral resource estimate has an effective date of May 1. It was prepared by SRK.', PATTERNS))
        self.assertIn((2, 'report_author'), near)
        self.assertEqual(near[(2, 'report_author')].confidence, sm.NEIGHBOUR_CONFIDENCE)

    def test_firm_name_does_not_supply_its_own_cue(self):
        pats = sm.compile_patterns([(9, 'Major Drilling', False, sc.roles_for('service', ['diamond-drilling']))])
        self.assertEqual(sm.find_mentions('Major Drilling Group reported quarterly earnings.', pats), [])
        found = sm.find_mentions('The drill program was carried out by Major Drilling using two rigs.', pats)
        self.assertEqual([f.role for f in found], ['driller'])

    def test_ampersand_alias(self):
        found = by_provider(sm.find_mentions(
            'The mineral resource estimate was prepared by P&E (independent consultants).', PATTERNS))
        self.assertIn((6, 'report_author'), found)

    def test_binary_body_is_skipped(self):
        body = 'samples sent to ALS Global ' + '�\x01' * 400
        self.assertTrue(sm.looks_binary(body))
        self.assertEqual(sm.find_mentions(body, PATTERNS), [])


class LeadAgentFieldTests(SimpleTestCase):
    def test_several_dealers(self):
        found = sm.find_in_lead_agent('Red Cloud Securities Inc. (with Haywood Securities Inc.)', PATTERNS)
        self.assertEqual({(f.provider_id, f.role) for f in found}, {(3, 'lead_agent'), (4, 'lead_agent')})

    def test_finder(self):
        found = sm.find_in_lead_agent('Haywood Securities Inc. (finder)', PATTERNS)
        self.assertEqual([(f.provider_id, f.role) for f in found], [(4, 'finder')])


class CatalogTests(SimpleTestCase):
    def test_roles_by_category(self):
        self.assertEqual(sc.roles_for('service', ['geochemical-assaying']), ('assay_lab',))
        self.assertEqual(sc.roles_for('dealer', []), ('lead_agent', 'finder'))
        self.assertEqual(sc.roles_for('service', []), ('consultant',))

    def test_domain_of(self):
        self.assertEqual(sc.domain_of('https://www.ALSglobal.com/en/'), 'alsglobal.com')
        self.assertEqual(sc.domain_of('sgs.com'), 'sgs.com')
        self.assertEqual(sc.domain_of(''), '')

    def test_seed_categories_exist(self):
        slugs = set(sc.all_category_slugs())
        for name, kind, cats, aliases in sc.SEED_FIRMS:
            self.assertTrue(set(cats) <= slugs, name)
            self.assertTrue(aliases, name)


class OnboardingPureTests(SimpleTestCase):
    PAGES = [SitePage('https://lab.example.com/', 'Acme Labs Inc. Acme Labs is an ISO/IEC 17025 accredited '
                      'laboratory in Timmins, Ontario. Contact info@lab.example.com or 705-555-0100. '
                      'COR certified field crews.')]

    def test_keeps_only_what_the_pages_support(self):
        clean, notes = clean_extraction({
            'name': 'Acme Labs', 'kind': 'service', 'description': 'A lab we made up from nothing at all.',
            'offices': [{'city': 'Timmins', 'region': 'CA-ON', 'country': 'Canada'},
                        {'city': 'Lima', 'region': '', 'country': 'Peru'}],
            'certifications': [{'standard': 'ISO/IEC 17025'}, {'standard': 'ISO 9001'}, {'standard': 'COR'}],
            'general_email': 'info@lab.example.com', 'phone': '705-555-0100',
            'categories': ['geochemical-assaying', 'not-a-category'],
        }, self.PAGES)
        self.assertEqual(clean['description'], '')
        self.assertEqual([o['city'] for o in clean['offices']], ['Timmins'])
        self.assertEqual([c['standard'] for c in clean['certifications']], ['ISO/IEC 17025', 'COR'])
        self.assertEqual(clean['general_email'], 'info@lab.example.com')
        self.assertEqual(clean['categories'], ['geochemical-assaying'])
        self.assertTrue(notes)

    def test_word_must_be_whole(self):
        pages = [SitePage('https://x.example.com/', 'Our corporate office is in Toronto.')]
        clean, _ = clean_extraction({'name': 'X', 'certifications': [{'standard': 'COR'}]}, pages)
        self.assertEqual(clean['certifications'], [])

    def test_aliases(self):
        self.assertEqual(strip_legal_suffix('Acme Labs Inc.'), 'Acme Labs')
        aliases = dict(aliases_for('SGS', 'SGS Canada Inc.'))
        self.assertTrue(aliases['SGS'])          # acronym: case-sensitive
        self.assertIn('SGS Canada', aliases)
        self.assertEqual(aliases_for('Abc'), [])  # a short single word matches prose

    def test_candidate_links(self):
        html = ('<a href="/about-us">About us</a><a href="/services/assaying">Services</a>'
                '<a href="/news/2026/05/result">News</a><a href="https://other.com/about">About</a>'
                '<a href="/fr/a-propos">À propos</a><a href="/brochure.pdf">Brochure</a>')
        links = candidate_links(html, 'https://lab.example.com/', 'lab.example.com')
        self.assertEqual(set(links), {'https://lab.example.com/about-us', 'https://lab.example.com/services/assaying'})
