"""One trade reported by several insiders is counted once (2026-11-29).

Galleon Gold's round of 2026-10-19 read "C$84.1M, 100% of the round, 16
insiders": Pan American Silver's C$7.0M purchase was filed by Pan American
and by eleven of its directors and officers.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.test import SimpleTestCase, TestCase

from core.insider_duplicates import HOLDER, duplicate_ids, mark
from core.models import Company, Financing, InsiderFiling
from core.trading_calendar import today_et

DSO = 'Director or Senior Officer of 10% Security Holder'
DAY = date(2026, 11, 3)


def row(i, insider, relationship, ownership, amount=6250000, price='1.12', day=DAY, company=1):
    return {'id': i, 'company_id': company, 'transaction_date': day, 'amount': Decimal(amount),
            'unit_price': Decimal(price), 'insider_number': insider, 'relationship': relationship,
            'ownership_type': ownership, 'tmx_transaction_id': 1000 + i}


class RuleTests(SimpleTestCase):
    def test_a_holder_and_its_board(self):
        rows = [row(1, 'PAAS', HOLDER, 'Direct')] + [row(i, f'D{i}', DSO, 'Combo') for i in range(2, 13)]
        rows.append(row(13, 'K', 'Director of Issuer', 'Direct', amount=45000))   # his own trade
        self.assertEqual(duplicate_ids(rows), set(range(2, 13)))

    def test_a_holder_and_whoever_controls_it(self):
        rows = [row(1, '2176423', HOLDER, 'Direct'), row(2, 'SPROTT', HOLDER, 'Indirect')]
        self.assertEqual(duplicate_ids(rows), {2})

    def test_no_direct_filing_keeps_the_holders(self):
        rows = [row(1, 'D1', DSO, 'Combo'), row(2, 'SVM', HOLDER, 'Indirect'), row(3, 'D2', DSO, 'Combo'),
                row(4, 'HOYLES', 'Senior Officer of Issuer', 'Combo')]
        self.assertEqual(duplicate_ids(rows), {1, 3, 4})

    def test_a_director_who_controls_the_holder(self):
        rows = [row(1, 'FUND', HOLDER, 'Direct'), row(2, 'DIR', 'Director of Issuer', 'Combo')]
        self.assertEqual(duplicate_ids(rows), {2})

    def test_no_holder_in_the_group_is_left_alone(self):
        # two directors each taking 100,000 units, one through a company
        rows = [row(1, 'A', 'Director of Issuer', 'Direct', amount=100000),
                row(2, 'B', 'Director of Issuer', 'Indirect', amount=100000)]
        self.assertEqual(duplicate_ids(rows), set())

    def test_two_direct_holders_are_two_trades(self):
        rows = [row(1, 'F1', HOLDER, 'Direct'), row(2, 'F2', HOLDER, 'Direct')]
        self.assertEqual(duplicate_ids(rows), set())

    def test_another_day_amount_or_price_is_another_trade(self):
        rows = [row(1, 'PAAS', HOLDER, 'Direct'), row(2, 'D', DSO, 'Combo', day=DAY + timedelta(days=1)),
                row(3, 'E', DSO, 'Combo', price='1.13'), row(4, 'F', DSO, 'Combo', amount=6250001),
                row(5, 'G', DSO, 'Combo', company=2)]
        self.assertEqual(duplicate_ids(rows), set())

    def test_one_insider_filing_twice_is_not_judged_here(self):
        rows = [row(1, 'PAAS', HOLDER, 'Direct'), row(2, 'PAAS', HOLDER, 'Indirect')]
        self.assertEqual(duplicate_ids(rows), set())


class MarkTests(TestCase):
    def setUp(self):
        self.co = Company.objects.create(name='Galleon Gold Test Corp', ticker_symbol='GGT', exchange='tsxv',
                                         current_price=Decimal('1.30'))
        when = today_et() - timedelta(days=20)

        def filing(tid, insider, relationship, ownership, amount, category='private', code=7):
            return InsiderFiling.objects.create(
                company=self.co, tmx_transaction_id=tid, tmx_type_code=code, category=category,
                insider_number=insider, insider_name=insider, relationship=relationship, ownership_type=ownership,
                transaction_date=when, filing_date=when, security_designation='Common Shares',
                amount=Decimal(amount), unit_price=Decimal('1.12'), price_currency='CAD',
                market_value=abs(Decimal(amount) * Decimal('1.12')))

        self.holder = filing(1, 'PAAS', HOLDER, 'Direct', 6250000)
        self.board = [filing(i, f'D{i}', DSO, 'Combo', 6250000) for i in range(2, 13)]
        self.own = filing(13, 'KOFMAN', 'Director of Issuer', 'Direct', 45000)
        self.fin = Financing.objects.create(company=self.co, financing_type='private_placement',
                                            announced_date=when - timedelta(days=15), closing_date=when,
                                            price_per_share=Decimal('1.12'), amount_raised_usd=Decimal('30000000'))

    def test_dry_run_then_apply_then_the_sums(self):
        from core.insider_signals import participation_by_financing
        before = participation_by_financing([self.fin])[self.fin.id]
        self.assertEqual(before['insiders'], 13)
        out = mark([self.co.id])
        self.assertEqual((out['to_mark'], out['to_clear']), (11, 0))
        self.assertFalse(InsiderFiling.objects.filter(duplicate_report=True).exists())   # dry run
        mark([self.co.id], apply=True)
        self.assertEqual(InsiderFiling.objects.filter(duplicate_report=True).count(), 11)
        self.assertEqual(set(InsiderFiling.objects.placements()), {self.holder, self.own})
        after = participation_by_financing([self.fin])[self.fin.id]
        self.assertEqual(after['value'], Decimal('7050400.00'))
        self.assertEqual(after['insiders'], 2)
        self.assertEqual(mark([self.co.id])['to_mark'], 0)   # idempotent

    def test_a_flag_the_rule_no_longer_supports_is_cleared(self):
        mark([self.co.id], apply=True)
        self.holder.delete()   # the group loses its holder filing: one director filing stands for the trade
        out = mark([self.co.id], apply=True)
        self.assertEqual(out['to_clear'], 1)
        self.assertEqual(InsiderFiling.objects.filter(duplicate_report=True).count(), 10)
