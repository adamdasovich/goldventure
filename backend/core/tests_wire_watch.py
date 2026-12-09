"""core/wire_watch.py: the weekly list of wire releases not on file. No network,
no database: the classification, the on-file match and the mail."""
from datetime import date

from django.test import SimpleTestCase

from core import wire_watch as ww


def item(headline, day=date(2026, 11, 20), source='GlobeNewswire'):
    return {'headline': headline, 'date': day, 'source': source, 'newsid': '1'}


class NoiseTests(SimpleTestCase):
    def test_classes_from_the_measure(self):
        cases = {
            'Canadian Investment Regulatory Organization Trading Halt - CUEX': 'halt or resumption notice',
            'Dryden Gold to Present at the Red Cloud Fall Mining Showcase 2026': 'conference or presentation',
            "CEO.CA's Inside the Boardroom: Dryden Gold Hits Gold in Every Hole": 'paid feature',
            'Silvercorp Metals Investigation Notice: Levi & Korsinsky Notifies Investors': 'law-firm notice',
            'Eric Sprott Announces Changes to His Holdings in Galleon Gold Corp.': "holder's early-warning report",
            'Kopernik Global Investors, LLC Files Early Warning Report in Respect of Northern Dynasty':
                "holder's early-warning report",
            'New Found Gold Corporation (NFGC) Opens the Market': 'exchange or research item',
            '/C O R R E C T I O N - Silvercorp Metals Inc./': 'exchange or research item',
        }
        for headline, want in cases.items():
            self.assertEqual(ww.noise_reason(headline, 'Some Company Inc.'), want, headline)

    def test_company_name_is_taken_out_first(self):
        # "Summit" in Sun Summit's own name is not a conference.
        h = 'Eagle Plains Partner Sun Summit Completes 2026 Program at the Theory Project'
        self.assertIsNone(ww.noise_reason(h, 'Sun Summit Minerals Corp.'))
        self.assertEqual(ww.noise_reason('Sun Summit to Attend the New Orleans Investment Conference',
                                         'Sun Summit Minerals Corp.'), 'conference or presentation')

    def test_releases_stay(self):
        for h in ('Axo Metals Announces Closing of $63,250,621 Bought Deal Financing',
                  'Vizsla Copper Intersects 307.5 g/t Silver Equivalent Over 21.2 Meters at Palmer',
                  'Kirkland Lake Discoveries Closes Upsized $20M Brokered Private Placement with Participation '
                  'of Eric Sprott'):
            self.assertIsNone(ww.noise_reason(h, 'Axo Metals Corp.'), h)


class NamesCompanyTests(SimpleTestCase):
    def test_other_issuers_news_on_a_colliding_symbol(self):
        self.assertFalse(ww.names_company('AAR prices offering of $955 million of senior notes',
                                          'Clean Air Metals Inc.', 'AIR'))
        self.assertFalse(ww.names_company('Terex Reports Third Quarter 2026 Results', 'Targa Exploration', 'TEX'))

    def test_the_company_by_name_or_ticker(self):
        self.assertTrue(ww.names_company('Silver Tiger Announces Closing of C$100,050,000 Bought Deal',
                                         'Silver Tiger Metals Inc.', 'SLVR'))
        self.assertTrue(ww.names_company('Homeland Appoints Heida Mani as Chair of Advisory Board',
                                         'Homeland Nickel', 'SHL'))
        self.assertTrue(ww.names_company('MSM Reports New Drill Holes', 'MetalSource Mining', 'MSM:CNX'))


class OnFileTests(SimpleTestCase):
    def test_same_release_other_wording_a_few_days_off(self):
        stored = [('Searchlight Begins Airborne Surveys On The Mari Lake Gold Project', date(2026, 7, 21)),
                  ('Tectonic Metals Intersects 561 Gt Au Over 4115 M Including 1294 Gt Au', date(2026, 11, 2))]
        self.assertTrue(ww.on_file('Tectonic Metals Intersects 5.61 g/t Au Over 41.15 m, Including 12.94 g/t Au',
                                   date(2026, 11, 2), stored))
        # A July release on the same project is not the October one.
        self.assertFalse(ww.on_file('Searchlight Completes Airborne Magnetic Survey at Mari Lake Gold Project',
                                    date(2026, 10, 28), stored))

    def test_a_recurring_headline_months_apart_is_a_new_release(self):
        # Silver Tiger's prospectus filings of February and October 2026: two deals.
        stored = [('Silver Tiger Announces Filing of Final Short Form Prospectus', date(2026, 2, 12))]
        self.assertFalse(ww.on_file('Silver Tiger Announces Filing of Final Short Form Prospectus',
                                    date(2026, 10, 8), stored))
        self.assertTrue(ww.on_file('Silver Tiger Announces Filing of Final Short Form Prospectus',
                                   date(2026, 2, 14), stored))


class ClassifyTests(SimpleTestCase):
    def test_order_media_then_file_then_noise_then_name(self):
        stored = [('Axo Metals Drilling Intercepts 48.0 Metres of 1.18 g/t Au', date(2026, 10, 20))]
        self.assertEqual(ww.classify(item('Ellis Martin Report: Axo Metals'), 'Axo Metals Corp.', 'AXO', stored),
                         'media')
        self.assertEqual(ww.classify(item('Axo Metals Drilling Intercepts 48.0 Metres of 1.18 g/t Au',
                                          date(2026, 10, 21)), 'Axo Metals Corp.', 'AXO', stored), 'on_file')
        self.assertEqual(ww.classify(item('Axo Metals to Attend the PDAC Convention'), 'Axo Metals Corp.', 'AXO',
                                     stored), 'conference or presentation')
        self.assertEqual(ww.classify(item('Mothballed Mills Move Back Into Silver Plans'), 'Axo Metals Corp.', 'AXO',
                                     stored), 'unnamed')
        self.assertEqual(ww.classify(item('Axo Metals Announces $50M Bought Deal Financing of Common Shares'),
                                     'Axo Metals Corp.', 'AXO', stored), 'listed')

    def test_repeats_are_one_release_recurring_headlines_are_not(self):
        cnw = item('1911 Gold Files NI 43-101 Technical Report', date(2026, 9, 24), 'Canada Newswire')
        prn = item('1911 Gold Files NI 43-101 Technical Report', date(2026, 9, 24), 'PR Newswire')
        self.assertTrue(ww.is_repeat(prn, [cnw]))
        first = item('Homeland And Westwin Sign Binding Offtake Agreement At Red Flat', date(2026, 9, 28))
        again = item('RETRANSMISSION: Homeland and Westwin Sign Binding Offtake Agreement at Red Flat',
                     date(2026, 10, 1))
        self.assertTrue(ww.is_repeat(again, [first]))
        nov5 = item('Orosur Mining Inc. Director Purchase of Shares', date(2026, 11, 5))
        nov20 = item('Orosur Mining Inc. Director Purchase of Shares', date(2026, 11, 20))
        self.assertFalse(ww.is_repeat(nov20, [nov5]))

    def test_window_ends_lag_days_ago(self):
        self.assertEqual(ww.window(date(2026, 12, 7)), (date(2026, 11, 29), date(2026, 12, 5)))


class RenderTests(SimpleTestCase):
    def test_financings_first_and_counts(self):
        result = {'start': date(2026, 11, 23), 'end': date(2026, 11, 29), 'stats': {'companies read': 2},
                  'classes': {'listed': 2, 'on_file': 5, 'conference or presentation': 1},
                  'rows': [
                      {'company_id': 76, 'company': 'Axo Metals Corp.', 'symbol': 'AXO', 'date': date(2026, 11, 27),
                       'source': 'GlobeNewswire', 'headline': 'Axo Metals Announces Closing of $63,250,621 Bought Deal',
                       'financing': True, 'newsid': '1'},
                      {'company_id': 432, 'company': 'NevGold Corp.', 'symbol': 'NAU', 'date': date(2026, 11, 27),
                       'source': 'GlobeNewswire', 'headline': 'NevGold Announces Graduation to the TSX',
                       'financing': False, 'newsid': '2'}]}
        subject, text, body = ww.render(result)
        self.assertIn('2 at 2 companies (1 financing)', subject)
        self.assertLess(text.index('Financings (1)'), text.index('Other releases (1)'))
        self.assertIn('/companies/76', body)
        self.assertIn('conference or presentation 1', text)

    def test_empty_week(self):
        result = {'start': date(2026, 11, 23), 'end': date(2026, 11, 29), 'stats': {}, 'classes': {}, 'rows': []}
        subject, text, body = ww.render(result)
        self.assertIn('0 at 0 companies', subject)
        self.assertIn('Nothing to list this week.', text)


class SecondOpinionTests(SimpleTestCase):
    """Jev is asked only about a headline the media pattern took on its words
    and that names the company (2026-12-08)."""

    def _item(self, head, source='GlobeNewswire'):
        from datetime import date
        return {'headline': head, 'source': source, 'date': date(2026, 12, 1)}

    def test_a_release_the_media_words_took_is_rescued(self):
        from core.wire_watch import classify
        yes = lambda *a: True  # noqa: E731
        head = 'Epic Gold Announces SEDAR+ Filing of Mineral Resource Technical Report on the Hawkins Gold Project'
        self.assertEqual(classify(self._item(head), 'Epic Gold Corp.', 'EPIC', [], second_opinion=yes), 'listed')
        self.assertEqual(classify(self._item(head), 'Epic Gold Corp.', 'EPIC', []), 'media')

    def test_never_asked_for_a_media_source_or_an_unnamed_headline(self):
        from core.wire_watch import classify
        asked = []
        ask = lambda *a: asked.append(a) or True  # noqa: E731
        self.assertEqual(classify(self._item('Epic Gold Reports On Drilling', 'Stockhouse'), 'Epic Gold Corp.',
                                  'EPIC', [], second_opinion=ask), 'media')
        self.assertEqual(classify(self._item('A Goldfield Reports On Its New Resource'), 'Epic Gold Corp.',
                                  'EPIC', [], second_opinion=ask), 'media')
        self.assertEqual(asked, [])
