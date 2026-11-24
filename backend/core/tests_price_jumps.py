"""
The Saturday mail's scan for closes that moved 5x or more in a day
(core/price_jumps.py, 2026-11-23): six consolidations stayed unrestated for
months, found only from an answer that quoted the move.
"""

from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase

from core.models import Company, IndexDefinition, IndexEvent, StockPrice
from core.price_jumps import format_jump, unrestated_jumps

TODAY = date(2026, 11, 23)


class PriceJumpTests(TestCase):
    def setUp(self):
        self.oreterra = Company.objects.create(name='Oreterra Metals Corp.', ticker_symbol='OTMC', exchange='tsxv',
                                               is_active=True, status='public')
        self.quiet = Company.objects.create(name='Quiet Gold Corp.', ticker_symbol='QGC', exchange='tsxv',
                                            is_active=True, status='public')

    def closes(self, company, values, start=TODAY - timedelta(days=40)):
        for i, v in enumerate(values):
            StockPrice.objects.create(company=company, date=start + timedelta(days=i), close_price=Decimal(v))

    def test_a_consolidation_left_unrestated_is_listed(self):
        self.closes(self.oreterra, ['0.020', '0.021', '0.200', '0.210'])   # 10:1 not restated
        self.closes(self.quiet, ['0.50', '0.55', '0.48', '0.52'])
        found = unrestated_jumps(Company.objects.all(), today=TODAY)
        self.assertEqual([j['company_id'] for j in found], [self.oreterra.id])
        self.assertIn('up 9.5x', format_jump(found[0]))

    def test_a_fall_counts_too_and_older_than_the_window_does_not(self):
        self.closes(self.oreterra, ['1.00', '0.15'])
        self.closes(self.quiet, ['1.00', '0.10'], start=TODAY - timedelta(days=500))
        found = unrestated_jumps(Company.objects.all(), today=TODAY)
        self.assertEqual([(j['company_id'], j['ratio'] < 1) for j in found], [(self.oreterra.id, True)])

    def test_a_move_accepted_on_the_index_page_is_left_out(self):
        self.closes(self.oreterra, ['0.020', '0.200'])
        jump_day = TODAY - timedelta(days=39)
        index, _ = IndexDefinition.objects.get_or_create(code='jmi', defaults={'name': 'Junior Mining Index'})
        IndexEvent.objects.create(index=index, date=jump_day, kind='accept',
                                  detail={'company_id': self.oreterra.id})
        self.assertEqual(unrestated_jumps(Company.objects.all(), today=TODAY), [])
