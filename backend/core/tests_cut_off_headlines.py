"""
Headlines a listing cut off with an ellipsis (core.news_bodies:
whole_headline, is_cut_off_form, complete_cut_off_headline; and
NewsRelease.keeps_headline). 194 rows carried one on 2026-12-03, among them
NiCan's 'NiCAN Announces Closing of Non-Brokered Private Placement for Gross
Proceeds of $4...', whose own text states the whole headline.

No network.
"""
from datetime import date

from django.test import SimpleTestCase, TestCase

from core.models import Company, NewsRelease
from core.news_bodies import complete_cut_off_headline, is_cut_off_form, whole_headline

CUT = 'NiCAN Announces Closing of Non-Brokered Private Placement for Gross Proceeds of $4...'
WHOLE = 'NiCAN Announces Closing of Non-Brokered Private Placement for Gross Proceeds of $4,050,000'
TEXT = ('NiCAN Limited 130 King St West, Suite 3680\nToronto, ON M5X 1B1\n'
        f'{WHOLE}\n'
        'Toronto, Ontario – November 4, 2026 – NiCAN Limited ("NiCAN" or the "Company") (TSX-V:NICN) is pleased '
        'to announce that it has closed its non-brokered private placement ...\n')


class WholeHeadlineTests(SimpleTestCase):
    def test_the_line_followed_by_the_dateline_is_the_headline(self):
        self.assertEqual(whole_headline(CUT, TEXT), WHOLE)

    def test_a_unicode_ellipsis_and_a_cut_word(self):
        title = 'NiCAN Confirms Historical Results at the Wine Project 20.36 Meters of 2.09% Nick…'
        text = ('NiCAN Confirms Historical Results at the Wine Project 20.36 Meters of 2.09% Nickel Equivalent\n'
                'Toronto, Ontario – August 23, 2022 – NiCAN Limited has received assays ...')
        self.assertEqual(whole_headline(title, text),
                         'NiCAN Confirms Historical Results at the Wine Project 20.36 Meters of 2.09% Nickel Equivalent')

    def test_a_line_that_goes_on_over_the_next_is_not_taken(self):
        title = 'NiCAN Announces Initial Set of Assays from 2024 Drilling, including 45.5 Meters at...'
        text = ('NiCAN Announces Initial Set of Assays from 2024 Drilling, including 45.5 Meters at 1.55% NiEq\n'
                'at the Wine Project, Manitoba\nToronto, Ontario – May 6, 2024 – NiCAN Limited ...')
        self.assertIsNone(whole_headline(title, text))

    def test_a_blank_line_or_the_listing_after_it_counts(self):
        title = 'Kuya Silver Advances Resource Definition At Umm Hadid With Multiple Shallow Silver-Gold Intercepts, ...'
        text = ('Kuya Silver Advances Resource Definition at Umm Hadid with Multiple Shallow Silver-Gold Intercepts, '
                'Reporting up to 77.8 g/t Silver over 26.1 Metres\n\nNew drillhole assays include ...')
        self.assertTrue(whole_headline(title, text).endswith('over 26.1 Metres'))
        title = 'Gunnison Copper Announces Updated Preliminary Economic Assessment of Its Flagship...'
        text = ('Gunnison Copper Announces Updated Preliminary Economic Assessment of Its Flagship Gunnison Copper '
                'Project\nGunnison Copper Corp. (TSX: GCU) ("Gunnison") is pleased to announce ...')
        self.assertTrue(whole_headline(title, text).endswith('Gunnison Copper Project'))

    def test_a_legend_highlights_or_a_release_number_after_it_count(self):
        title = 'NiCAN Intersects Broad Zones of Gold Mineralization at Pipy South, Thompson, Manit...'
        line = 'NiCAN Intersects Broad Zones of Gold Mineralization at Pipy South, Thompson, Manitoba'
        for after in ('• 75m at 0.65g/t Gold and 30m at 0.9g/t Gold', 'NOT FOR DISTRIBUTION TO U.S. NEWSWIRE SERVICES',
                      'THIS NEWS RELEASE IS INTENDED FOR DISTRIBUTION IN CANADA ONLY', 'NR-23-20'):
            self.assertEqual(whole_headline(title, f'{line}\n{after}\nmore'), line, after)
        # A subtitle reads like more headline, and is left.
        self.assertIsNone(whole_headline(title, f'{line}\nPositioned to Rapidly Expand Copper Production\n'))

    def test_a_cut_headline_run_into_its_cut_subtitle(self):
        title = ('Kuya Silver Reports Q2, 2026 Financial Results - Advances Bethania Mine Development and Drilling '
                 'Pro...Kuya Silver to hold a conference call webinar on...')
        text = ('Kuya Silver Reports Q2, 2026 Financial Results - Advances Bethania Mine Development and Drilling '
                'Program\nKuya Silver to hold a conference call webinar on August 17, 2026 to discuss results\n'
                'Toronto, Ontario--(Newsfile Corp. - August 17, 2026) - Kuya Silver ...')
        self.assertEqual(whole_headline(title, text), 'Kuya Silver Reports Q2, 2026 Financial Results - Advances '
                                                      'Bethania Mine Development and Drilling Program')
        self.assertTrue(is_cut_off_form(title.split('...')[0] + '...', whole_headline(title, text)))
        # A next line that is not the listing's subtitle is still refused.
        other = text.replace('Kuya Silver to hold a conference call webinar on August 17, 2026 to discuss results',
                             'And Exploration at the Silver Kings Project')
        self.assertIsNone(whole_headline(title, other))

    def test_a_whole_headline_glued_to_its_subtitle_then_cut(self):
        title = ('Kuya Announces Closing of Brokered Private Placement for $25 MillionCapital to be Specifically '
                 'Allocated to...')
        text = ('Kuya Announces Closing of Brokered Private Placement for $25 Million\n'
                'Capital to be Specifically Allocated to Enhancing Processing Capabilities in Peru\n'
                'Toronto, Ontario - January 15, 2026 - ...')
        self.assertEqual(whole_headline(title, text),
                         'Kuya Announces Closing of Brokered Private Placement for $25 Million')
        # The glued part must open the next line.
        self.assertIsNone(whole_headline(title, text.replace('Capital to be', 'Funds to be')))

    def test_the_titles_opening_quote_is_kept(self):
        title = '"Title to the Metal" Financing Structure for Silver Producti...'
        text = 'Title to the Metal" Financing Structure for Silver Production Under Evaluation\n\nNord ...'
        self.assertEqual(whole_headline(title, text),
                         '"Title to the Metal" Financing Structure for Silver Production Under Evaluation')

    def test_capitals_under_a_mixed_case_headline_are_left(self):
        title = 'Tartisan Nickel Corp. Completes Airborne Surveys at the Kenbridge Project; Interpretation…'
        text = ('TARTISAN NICKEL CORP. COMPLETES AIRBORNE SURVEYS AT THE KENBRIDGE PROJECT; INTERPRETATION UNDERWAY\n'
                'Toronto, Ontario, July 9, 2026 ...')
        self.assertIsNone(whole_headline(title, text))

    def test_nothing_without_an_ellipsis_a_text_or_four_words(self):
        self.assertIsNone(whole_headline(WHOLE, TEXT))
        self.assertIsNone(whole_headline(CUT, ''))
        self.assertIsNone(whole_headline('Drill Results...', 'Drill Results from Hole 7\n\nToronto ...'))

    def test_is_cut_off_form(self):
        self.assertTrue(is_cut_off_form(CUT, WHOLE))
        self.assertTrue(is_cut_off_form('NiCAN Intersects Zones at the Wine Project in Manito…',
                                        'NiCAN Intersects Zones at the Wine Project in Manitoba'))
        self.assertFalse(is_cut_off_form(WHOLE, CUT))
        self.assertFalse(is_cut_off_form(CUT, 'Another Company Closes Its Placement'))
        self.assertFalse(is_cut_off_form('Update...', 'Update on the Wine Project'))


class StoreTests(TestCase):
    def setUp(self):
        self.co = Company.objects.create(name='NiCan Ltd', slug='nican')
        self.url = 'https://www.nicanltd.com/_resources/news/20261104-closing.pdf'

    def test_a_read_text_completes_the_headline(self):
        r = NewsRelease.objects.create(company=self.co, title=CUT, url=self.url, release_type='financing',
                                       release_date=date(2026, 11, 4))
        self.assertTrue(complete_cut_off_headline(r, TEXT))
        self.assertEqual(NewsRelease.objects.get(pk=r.pk).title, WHOLE)
        self.assertEqual(r.title, WHOLE)
        self.assertFalse(complete_cut_off_headline(r, TEXT))

    def test_the_crawl_does_not_cut_it_again(self):
        r = NewsRelease.objects.create(company=self.co, title=WHOLE, url=self.url, release_type='financing',
                                       release_date=date(2026, 11, 4), full_text=TEXT)
        NewsRelease.upsert_from_scrape(self.co, self.url, defaults={'title': CUT},
                                       create_defaults={'release_date': date(2026, 11, 4)})
        self.assertEqual(NewsRelease.objects.get(pk=r.pk).title, WHOLE)
        # Even with no text on file.
        NewsRelease.objects.filter(pk=r.pk).update(full_text='')
        NewsRelease.upsert_from_scrape(self.co, self.url, defaults={'title': CUT},
                                       create_defaults={'release_date': date(2026, 11, 4)})
        self.assertEqual(NewsRelease.objects.get(pk=r.pk).title, WHOLE)


class NoReleaseSentenceTests(SimpleTestCase):
    """A rendered release page that holds the headline, its date and the page
    around them, and no sentence of the release (news_bodies.
    no_release_sentence, one of _weak_refusal's tests; Cerro de Pasco's 24
    stored stubs, 2026-12-03)."""

    TITLE = 'Cerro de Pasco Resources Reports Additional Results from the Quiulacocha Silver-Zinc-Lead Zone'
    STUB = ('We use cookies\nThis website uses cookies and other tracking technologies to improve your browsing '
            'experience for the following purposes:\nto enable basic functionality of the website\n,\nPrivacy Policy\n'
            'I agree\nI decline\nChange my preferences\n\nNews Releases\n\n View Presentation\n\n View Factsheet\n\n'
            f'{TITLE}\n\n Share:\n\nDecember 18, 2024\n\nUnlocking One the World’s Largest\n Above-Ground Mineral '
            'Assets\n\nSubscribe to our Newsletter\n\nclose\n\nI agree to and consent to receive news, updates, and '
            'other communications by way of commercial electronic messages (including email) from Cerro de Pasco '
            'Resources Inc. I understand I may withdraw consent at any time by clicking the unsubscribe link.\n\n'
            'newsalert@pascoresources.com\n\nContinue\n')

    def test_a_page_stub_holds_no_release(self):
        from core.news_bodies import no_release_sentence
        self.assertTrue(no_release_sentence(self.TITLE, self.STUB))

    def test_a_short_release_sentence_counts(self):
        from core.news_bodies import no_release_sentence
        text = ('Legacy Gold Announces Non-Brokered Private Placement\nFeb 23, 2026\nLegacy Gold Mines Ltd. (TSXV: '
                'LEGY) announces that it intends to complete a non-brokered private placement of up to 13.33 million '
                'common shares at a price of $0.15 per share.\n')
        self.assertFalse(no_release_sentence('Legacy Gold Announces Non-Brokered Private Placement', text))
        self.assertFalse(no_release_sentence(self.TITLE, self.STUB.replace(
            'Subscribe to our Newsletter', 'The Company reports assays from twelve holes drilled into the tailings')))

    def test_a_release_on_one_line_is_never_refused(self):
        from core.news_bodies import no_release_sentence
        line = ' '.join(['We use cookies on our site.'] + ['The company drilled twelve holes at the project.'] * 20)
        self.assertFalse(no_release_sentence(self.TITLE, line))

    # Pelangio's release pages (2026-12-04): the headline, its date and the
    # PDF's name, then GDPR Cookie Compliance's settings panel after them.
    PELANGIO = ('News\nPelangio Exploration Grants Stock Options\nJuly 20, 2026\nPelangioExplorationJuly202026\n'
                'Download\n2026\n2025\nHome\nContact Info\nSubscribe\nGDPR Cookie Banner\nWe are using cookies to give '
                'you the best experience on our website.\nYou can find out more about which cookies we are using or '
                'switch them off in \nsettings\n.\nAccept\nPrivacy Overview\nThis website uses cookies so that we can '
                'provide you with the best user experience possible. Cookie information is stored in your browser.\n'
                'Analytics\nThis website uses Google Analytics to collect anonymous information such as the number of '
                'visitors to the site, and the most popular pages.\nKeeping this cookie enabled helps us to improve our '
                'website.\nEnable All\nSave Settings\n')

    def test_a_banner_after_the_page_is_furniture(self):
        from core.news_bodies import no_release_sentence
        self.assertTrue(no_release_sentence('Pelangio Exploration Grants Stock Options', self.PELANGIO))
        # Complianz's purposes, and a sign-up box.
        self.assertTrue(no_release_sentence('Some Headline', (
            'Some Headline\nMay 1, 2026\nThe technical storage or access that is used exclusively for anonymous '
            'statistical purposes.\nAdd your details and we will keep you posted on company news. The presentation '
            'opens either way.\n')))
        # A release sentence beside the banner still counts.
        self.assertFalse(no_release_sentence('Pelangio Exploration Grants Stock Options', self.PELANGIO.replace(
            'Download\n', 'Pelangio has granted 1,500,000 stock options to directors and officers of the company.\n')))

    def test_the_neighbouring_posts_are_not_sentences(self):
        from core.news_bodies import no_release_sentence
        title = 'Headwater Gold Appoints Fraser MacCorquodale as Director'
        stub = (f'{title}\n11th April 2024\nDownload the PDF\n{title}\nPrevious Post\nHeadwater Gold Announces Planned '
                '2024 Drill Programs on Spring Peak and Lodestar Projects, Nevada\nNext Post\nHeadwater Gold '
                'Significantly Expands Land Position at Spring Peak and Lodestar Projects and Commences District-Scale '
                'Exploration Program\n')
        self.assertTrue(no_release_sentence(title, stub))
        # RPX's theme: "Prev", "Previous", then the headline.
        self.assertTrue(no_release_sentence('RPX Gold Accelerates Drilling', (
            'RPX Gold Accelerates Drilling\nJuly 14, 2026\nDownload\nPrev\nPrevious\nRed Pine to Acquire Remaining '
            'Interest in Wawa Gold Project, Announces Financing and Share Consolidation\nNext\nRPX GOLD ANNOUNCES '
            'POSITIVE METALLURGICAL TEST RESULTS AT THE WAWA GOLD PROJECT TODAY\nNext\n')))
        # Only the line right after the link: a release sentence later counts.
        self.assertFalse(no_release_sentence(title, stub + 'Headwater Gold Inc. is pleased to announce the '
                                             'appointment of Fraser MacCorquodale to its board of directors.\n'))
