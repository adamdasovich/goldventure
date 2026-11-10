"""core/advertising.py: the media kit's month and rate card. No database."""

from datetime import date

from django.test import SimpleTestCase

from core import advertising as ad


class AdvertisingTests(SimpleTestCase):
    def test_last_full_month(self):
        self.assertEqual(ad.last_full_month(date(2026, 11, 9)), (date(2026, 10, 1), date(2026, 10, 31)))
        self.assertEqual(ad.last_full_month(date(2026, 3, 1)), (date(2026, 2, 1), date(2026, 2, 28)))
        self.assertEqual(ad.last_full_month(date(2027, 1, 15)), (date(2026, 12, 1), date(2026, 12, 31)))

    def test_rate_card(self):
        card = ad.rate_card()
        self.assertEqual(card['currency'], 'CAD')
        self.assertEqual([r['term'] for r in card['core_shack']], ['Week', 'Month', 'Quarter', 'Year'])
        for r in card['core_shack']:
            self.assertLess(r['founding'], r['list'], r['term'])

    def test_rate_card_reads_the_row(self):
        class Row:
            core_shack = {'Week': {'founding': 200, 'list': 600}}
            make_good_impressions = 100
            list_rate_engaged_sessions = 5000
            directory_founding = 250

        card = ad.rate_card(Row())
        week = card['core_shack'][0]
        self.assertEqual((week['founding'], week['list']), (200, 600))
        self.assertEqual(card['core_shack'][1]['founding'], 500)  # Month: default
        self.assertEqual((card['make_good_impressions'], card['list_rate_engaged_sessions'],
                          card['directory_founding']), (100, 5000, 250))
        self.assertEqual(ad.rate_card()['directory_founding'], ad.DIRECTORY_FOUNDING)

    def test_validate_rates(self):
        current = ad.rate_card()
        changes, errors = ad.validate_rates(
            {'core_shack': [{'term': 'Week', 'founding': '175', 'list': '1,000'}],
             'make_good_impressions': 120, 'unknown': 1}, current)
        self.assertEqual(errors, {})
        self.assertEqual(changes['core_shack']['Week'], {'founding': 175, 'list': 1000})
        self.assertEqual(changes['core_shack']['Year'], {'founding': 1300, 'list': 4200})
        self.assertEqual(changes['make_good_impressions'], 120)
        self.assertNotIn('unknown', changes)

        _, errors = ad.validate_rates({'core_shack': [{'term': 'Week', 'founding': 900}]}, current)
        self.assertIn('Week.founding', errors)  # above the list price
        _, errors = ad.validate_rates({'core_shack': [{'term': 'Week', 'list': -1}]}, current)
        self.assertIn('Week.list', errors)
        _, errors = ad.validate_rates({'core_shack': [{'term': 'Day', 'list': 10}]}, current)
        self.assertIn('core_shack', errors)
        _, errors = ad.validate_rates({'list_rate_engaged_sessions': 'lots', 'directory_founding': True}, current)
        self.assertEqual(set(errors), {'list_rate_engaged_sessions', 'directory_founding'})

    def test_feature_weeks(self):
        self.assertEqual(ad.feature_weeks(date(2026, 11, 16), date(2026, 11, 22)), 1)
        self.assertEqual(ad.feature_weeks(date(2026, 11, 16), date(2026, 11, 16)), 1)
        self.assertEqual(ad.feature_weeks(date(2026, 11, 16), date(2026, 11, 23)), 2)
        self.assertEqual(ad.feature_weeks(date(2026, 11, 16), date(2026, 11, 29)), 2)

    def test_rate_card_names_the_plan_weeks(self):
        card = ad.rate_card()
        self.assertEqual(card['company_plan_weeks'], ad.COMPANY_PLAN_CORE_SHACK_WEEKS)
        self.assertEqual(card['company_plan_annual'], 500)
