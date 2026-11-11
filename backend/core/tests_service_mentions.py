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


class ReleaseParsingTests(SimpleTestCase):
    """core/service_releases.py: feeds, listing pages, post dates."""

    RSS = b'''<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>
<item><title>Bell Geospace joins Critical Mineral Association</title>
<link>https://www.bellgeo.com/bgblog/bell-geospace-joins-critical-mineral-association</link>
<pubDate>Sat, 04 Jan 2025 10:00:00 GMT</pubDate><description>Short.</description>
<content:encoded><![CDATA[<p>Full body of the post.</p>]]></content:encoded></item>
<item><title>No link</title></item>
</channel></rss>'''

    ATOM = b'''<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Survey season</title>
<link rel="alternate" href="https://lab.example.com/news/survey-season"/>
<published>2026-03-02T09:00:00Z</published><summary>Summary</summary></entry></feed>'''

    def test_rss(self):
        from datetime import date
        from core.service_releases import parse_feed
        items = parse_feed(self.RSS)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['date'], date(2025, 1, 4))
        self.assertIn('Full body', items[0]['content_html'])

    def test_atom(self):
        from datetime import date
        from core.service_releases import parse_feed
        items = parse_feed(self.ATOM)
        self.assertEqual([(i['url'], i['date']) for i in items],
                         [('https://lab.example.com/news/survey-season', date(2026, 3, 2))])

    def test_not_a_feed(self):
        from core.service_releases import parse_feed
        self.assertEqual(parse_feed(b'<html><body>hi</body></html>'), [])
        self.assertEqual(parse_feed(b'not xml at all'), [])

    def test_listing_links_and_paging(self):
        from core.service_releases import listing_links
        html = ('<a href="/bgblog/cornishlithium">Cornish Lithium survey</a>'
                '<a href="/bgblog/page/2">Next</a><a href="/bgblog/tag/gravity">gravity</a>'
                '<a href="/bgblog/rss.xml">RSS</a><a href="https://notbellgeo.com/bgblog/x">Elsewhere</a>'
                '<a href="/solutions">Solutions</a>')
        posts, pages = listing_links(html, 'https://www.bellgeo.com/bgblog', 'https://www.bellgeo.com/bgblog',
                                     'bellgeo.com')
        self.assertEqual(posts, [('https://www.bellgeo.com/bgblog/cornishlithium', 'Cornish Lithium survey')])
        self.assertEqual(pages, ['https://www.bellgeo.com/bgblog/page/2'])

    def test_page_meta_and_feed_links(self):
        from datetime import date
        from core.service_releases import feed_links, page_meta
        html = ('<html><head><meta property="og:title" content="Drill season update">'
                '<meta property="article:published_time" content="2025-06-30T12:00:00Z">'
                '<link rel="alternate" type="application/rss+xml" href="/news/feed/"></head><body></body></html>')
        self.assertEqual(page_meta(html), {'title': 'Drill season update', 'date': date(2025, 6, 30)})
        self.assertEqual(feed_links(html, 'https://lab.example.com/news'), ['https://lab.example.com/news/feed/'])

    def test_on_site(self):
        from core.service_releases import on_site
        self.assertTrue(on_site('https://www.bellgeo.com/x', 'bellgeo.com'))
        self.assertTrue(on_site('https://blog.bellgeo.com/x', 'bellgeo.com'))
        self.assertFalse(on_site('https://notbellgeo.com/x', 'bellgeo.com'))
        self.assertFalse(on_site('https://bellgeo.com.evil.net/x', 'bellgeo.com'))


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


class AuthorshipRoleTests(SimpleTestCase):
    """2026-11-10: author lists named engineering firms and SGS as labs."""
    ENGINEER_LAB = sc.roles_for('service', ['mine-engineering', 'metallurgical-testing'])

    def patterns(self):
        return sm.compile_patterns([
            (7, 'G Mining Services', False, self.ENGINEER_LAB),
            (8, 'SGS Canada', False, LAB),
            (1, 'ALS', True, LAB),
        ])

    def test_engineer_in_a_qp_list_is_the_report_author(self):
        text = ('The Qualified Persons responsible for the technical report include Louis-Pierre Gignac, '
                'P.Eng., G Mining Services Inc., for mining and metallurgical recovery.')
        roles = {f.role for f in sm.find_mentions(text, self.patterns()) if f.provider_id == 7}
        self.assertEqual(roles, {'report_author'})

    def test_lab_only_firm_in_an_author_list_is_not_a_lab(self):
        text = ('Allan Armitage, Ph.D., P.Geo., SGS Canada Inc. - 2025 Mineral Resource Estimate; Ben Eggers, '
                'MAIG, P.Geo., SGS Canada Inc. - 2025 Mineral Resource Estimate; Hind Zniber, P.Eng. - mineral '
                'processing and metallurgical testing.')
        self.assertNotIn(8, {f.provider_id for f in sm.find_mentions(text, self.patterns())})

    def test_lab_named_beside_its_work_in_a_report_sentence_stays_a_lab(self):
        text = ('Samples for the mineral resource estimate were assayed by ALS in Vancouver, an ISO/IEC '
                '17025 accredited laboratory.')
        roles = {f.role for f in sm.find_mentions(text, self.patterns()) if f.provider_id == 1}
        self.assertEqual(roles, {'assay_lab'})

    def test_samples_supporting_an_estimate_are_still_lab_work(self):
        text = ('The diamond drill core samples supporting the Mineral Resource Estimate were prepared and '
                'analyzed by ALS Canada Ltd. at its facilities in North Vancouver, and by MSALABS at its '
                'facilities in Prince George.')
        pats = sm.compile_patterns([(9, 'MSALABS', True, LAB)])
        self.assertEqual({f.role for f in sm.find_mentions(text, pats)}, {'assay_lab'})

    def test_lab_in_a_sentence_ending_with_the_qp_sign_off_stays_a_lab(self):
        text = ('Assay results above came from drill core bagged, tagged and sealed and delivered to AGAT '
                'Laboratories in Val d\'Or where '
                'it was processed for sodium peroxide fusion, as reviewed by John Smith, P.Geo., the Qualified '
                'Person for the Company.')
        pats = sm.compile_patterns([(10, 'AGAT Laboratories', False, LAB)])
        self.assertEqual({f.role for f in sm.find_mentions(text, pats)}, {'assay_lab'})

    def test_engineer_preparing_a_pea_is_the_report_author(self):
        text = ('Moose Mountain Technical Services will manage preparation of the PEA supported by RGC Hydro '
                'Services LLC and Stantec.')
        pats = sm.compile_patterns([(11, 'Moose Mountain Technical Services', False, self.ENGINEER_LAB)])
        self.assertEqual({f.role for f in sm.find_mentions(text, pats)}, {'report_author'})

    def test_financial_analysis_is_not_lab_work(self):
        text = ('The Qualified Persons responsible for the Study include personnel from KCA covering capital and '
                'operating cost estimation, financial analysis, AGP Mining Consultants Inc covering mine '
                'engineering.')
        pats = sm.compile_patterns([(12, 'AGP Mining Consultants', False, self.ENGINEER_LAB)])
        self.assertEqual({f.role for f in sm.find_mentions(text, pats)}, {'report_author'})

    def test_plain_lab_sentence_unchanged(self):
        text = 'Analytical work was completed by ALS Canada Ltd. in North Vancouver.'
        roles = {f.role for f in sm.find_mentions(text, self.patterns()) if f.provider_id == 1}
        self.assertEqual(roles, {'assay_lab'})
