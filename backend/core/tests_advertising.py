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
