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


class ConsolidationBandTests(TestCase):
    """A step under 5x is listed only beside a consolidation headline
    (2026-12-06: Nevada King's 4.78x sat unrestated for seven months)."""

    def setUp(self):
        self.co = Company.objects.create(name='Stepwise Gold Corp.', ticker_symbol='STEP', exchange='tsxv',
                                         is_active=True, status='public')
        self.other = Company.objects.create(name='Plain Silver Corp.', ticker_symbol='PLN', exchange='tsxv',
                                            is_active=True, status='public')

    def closes(self, company, values, start=TODAY - timedelta(days=40)):
        for i, v in enumerate(values):
            StockPrice.objects.create(company=company, date=start + timedelta(days=i), close_price=Decimal(v))

    def release(self, company, title, days_ago):
        from core.models import NewsRelease
        return NewsRelease.objects.create(company=company, title=title, url=f'https://x.test/{company.id}/{days_ago}',
                                          release_date=TODAY - timedelta(days=days_ago))

    def test_a_three_to_one_step_beside_its_headline_is_listed(self):
        self.closes(self.co, ['0.050', '0.052', '0.160', '0.158'])      # 3.08x on day 2
        self.release(self.co, 'Stepwise Gold Announces 3-for-1 Share Consolidation', 55)
        found = unrestated_jumps(Company.objects.all(), today=TODAY)
        self.assertEqual([j['company_id'] for j in found], [self.co.id])
        self.assertIn('consolidation headline', format_jump(found[0]))
        self.assertIn('up 3.1x', format_jump(found[0]))

    def test_the_same_step_with_no_headline_is_not(self):
        self.closes(self.co, ['0.050', '0.052', '0.160', '0.158'])
        self.release(self.co, 'Stepwise Gold Reports Drill Results', 55)
        self.assertEqual(unrestated_jumps(Company.objects.all(), today=TODAY), [])

    def test_a_headline_a_later_one_calls_off_does_not_count(self):
        self.closes(self.co, ['0.050', '0.052', '0.160', '0.158'])
        self.release(self.co, 'Stepwise Gold Proposes Share Consolidation', 70)
        self.release(self.co, 'Stepwise Gold Will Not Proceed With Share Consolidation', 60)
        self.assertEqual(unrestated_jumps(Company.objects.all(), today=TODAY), [])

    def test_a_headline_far_from_the_step_does_not_count_nor_does_a_fall_or_a_small_move(self):
        self.closes(self.co, ['0.050', '0.052', '0.160', '0.158'])
        self.release(self.co, 'Stepwise Gold Announces 3-for-1 Share Consolidation', 200)
        self.closes(self.other, ['0.50', '0.52', '0.40', '0.62'])        # a fall, then 1.55x
        self.release(self.other, 'Plain Silver Announces Share Consolidation', 55)
        self.assertEqual(unrestated_jumps(Company.objects.all(), today=TODAY), [])

    def test_a_step_of_five_or_more_is_listed_once_with_no_headline_needed(self):
        self.closes(self.co, ['0.020', '0.021', '0.200', '0.210'])
        self.release(self.co, 'Stepwise Gold Announces 10-for-1 Share Consolidation', 55)
        found = unrestated_jumps(Company.objects.all(), today=TODAY)
        self.assertEqual(len(found), 1)
        self.assertNotIn('headline', found[0])

    def test_a_move_accepted_on_the_index_page_is_left_out(self):
        self.closes(self.co, ['0.050', '0.160'])
        self.release(self.co, 'Stepwise Gold Announces 3-for-1 Share Consolidation', 39)
        index, _ = IndexDefinition.objects.get_or_create(code='jmi', defaults={'name': 'Junior Mining Index'})
        IndexEvent.objects.create(index=index, date=TODAY - timedelta(days=39), kind='accept',
                                  detail={'company_id': self.co.id})
        self.assertEqual(unrestated_jumps(Company.objects.all(), today=TODAY), [])

    def test_a_consolidation_already_on_record_is_not_listed_again(self):
        from core.models import ShareConsolidation
        self.closes(self.co, ['0.050', '0.052', '0.160', '0.158'])
        self.release(self.co, 'Stepwise Gold Announces 3-for-1 Share Consolidation', 55)
        ShareConsolidation.objects.create(company=self.co, old_shares=3, new_shares=1,
                                          last_old_day=TODAY - timedelta(days=40))
        self.assertEqual(unrestated_jumps(Company.objects.all(), today=TODAY), [])

    def test_a_tick_that_flips_back_is_not_a_step(self):
        self.closes(self.co, ['0.050', '0.100', '0.050', '0.100', '0.050'])
        self.release(self.co, 'Stepwise Gold Announces Share Consolidation', 55)
        self.assertEqual(unrestated_jumps(Company.objects.all(), today=TODAY), [])
