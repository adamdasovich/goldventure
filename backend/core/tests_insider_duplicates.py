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


def rep(i, balance, day=DAY, amount=10000, price='0.45', code=1, filed=None, insider='KUZ',
        ownership='Direct', security='Common Shares', relationship='Director of Issuer'):
    """One insider's own filing, with the fields the second pass reads."""
    return {**row(i, insider, relationship, ownership, amount=amount, price=price, day=day),
            'balance_after': Decimal(balance) if balance is not None else None,
            'security_designation': security, 'tmx_type_code': code, 'filing_date': filed or day}


BEFORE = DAY - timedelta(days=30)
AFTER = DAY + timedelta(days=7)


class RepeatTests(SimpleTestCase):
    """One insider's own report listed more than once (the second pass)."""

    def test_the_same_balance_twice_is_one_report(self):
        # Gandel at Alkane: -6,000,000 four times, each with the balance 7,311,747
        rows = [rep(i, '7311747', amount=-6000000, price='1.03', ownership='Indirect') for i in range(1, 5)]
        self.assertEqual(duplicate_ids(rows), {1, 2, 3})   # the highest transaction id stands
        # the balance before the day agrees: 13,311,747 less one sale of 6,000,000
        before = rep(9, '13311747', day=BEFORE, amount=-1000, price='1.00', ownership='Indirect')
        self.assertEqual(duplicate_ids(rows + [before]), {1, 2, 3})

    def test_the_closing_balance_on_each_of_n_trades_stays(self):
        # 20,000 before; two 10,000 buys, each filed with the day's closing balance 40,000: two trades
        rows = [rep(1, '20000', day=BEFORE), rep(2, '40000'), rep(3, '40000')]
        self.assertEqual(duplicate_ids(rows), set())

    def test_some_of_the_same_balance_are_trades(self):
        # 20,000 before and 40,000 shown three times: two trades and one copy; the oldest filed is the copy
        rows = [rep(1, '20000', day=BEFORE), rep(2, '40000', filed=DAY), rep(3, '40000', filed=DAY + timedelta(days=1)),
                rep(4, '40000', filed=DAY + timedelta(days=2))]
        self.assertEqual(duplicate_ids(rows), {2})

    def test_no_insider_number_is_not_judged(self):
        # blank numbers may be different people: their balances are not one history
        rows = [rep(1, '10000', day=BEFORE, insider=''), rep(2, None, insider=''), rep(3, '20000', insider=''),
                rep(4, '25000', day=AFTER, amount=5000, insider=''), rep(5, '7700', insider=''),
                rep(6, '7700', insider='')]
        self.assertEqual(duplicate_ids(rows), set())

    def test_a_blank_copy_the_balance_proves(self):
        # Kuzmich at Athena: 10,000 before, one 10,000 buy filed twice, the second time with the balance;
        # his next buy (5,000) starts from the 20,000 shown
        rows = [rep(1, '10000', day=BEFORE), rep(2, None), rep(3, '20000', filed=DAY + timedelta(days=1)),
                rep(4, '25000', day=AFTER, amount=5000)]
        self.assertEqual(duplicate_ids(rows), {2})

    def test_two_trades_by_the_balance_stay(self):
        # 20,000 before and 40,000 after two 10,000 buys: two trades, one reported without its balance
        rows = [rep(1, '20000', day=BEFORE), rep(2, None), rep(3, '40000')]
        self.assertEqual(duplicate_ids(rows), set())

    def test_a_second_trade_after_the_one_shown_stays(self):
        # 20,000 before; the first 10,000 buy filed with 30,000, the second blank. The test before the day
        # passes (20,000 + 10,000 = 30,000); the next filing starts from 40,000, so the blank one was a trade.
        rows = [rep(1, '20000', day=BEFORE), rep(2, '30000'), rep(3, None),
                rep(4, '45000', day=AFTER, amount=5000)]
        self.assertEqual(duplicate_ids(rows), set())

    def test_no_earlier_balance_no_proof(self):
        self.assertEqual(duplicate_ids([rep(2, None), rep(3, '20000'), rep(4, '25000', day=AFTER, amount=5000)]),
                         set())

    def test_no_later_balance_no_proof(self):
        # the balance shown may be the first of two trades that day: nothing after it says which
        self.assertEqual(duplicate_ids([rep(1, '10000', day=BEFORE), rep(2, None), rep(3, '20000')]), set())

    def test_balances_that_differ_are_separate_trades(self):
        # Robillard: two 2,000-share buys the same day, the balance moving by 2,000
        rows = [rep(1, '1257498', amount=2000), rep(2, '1259498', amount=2000)]
        self.assertEqual(duplicate_ids(rows), set())

    def test_every_copy_blank_stays(self):
        self.assertEqual(duplicate_ids([rep(1, '10000', day=BEFORE), rep(2, None), rep(3, None)]), set())

    def test_two_type_codes_are_not_one_report_here(self):
        # an exercise beside an open-market buy of the same size is not a repeat of one report: the
        # second pass leaves it, and rule C (ThirdPassTests) marks the blank open-market copy
        from core.insider_duplicates import repeat_ids
        rows = [rep(1, '10000', day=BEFORE), rep(2, None, code=1), rep(3, '20000', code=22),
                rep(4, '25000', day=AFTER, amount=5000)]
        self.assertEqual(repeat_ids(rows), set())
        self.assertEqual(duplicate_ids(rows), {2})

    def test_another_security_or_holding_is_another_trade(self):
        rows = [rep(1, '7700000', security='Warrants'), rep(2, '7700000'),
                rep(3, '50000', ownership='Indirect'), rep(4, '50000', ownership='Direct')]
        self.assertEqual(duplicate_ids(rows), set())

    def test_the_first_rules_keeper_is_never_marked(self):
        # No Direct holder filing: the first rule keeps the holder's Indirect filing 2 and marks 1 and 5;
        # the holder's second Indirect copy (5) is already marked, so 2 stands alone and stays.
        rows = [rep(1, '0', insider='D1', ownership='Combo', relationship=DSO),
                rep(2, '900000', insider='SVM', ownership='Indirect', relationship=HOLDER),
                rep(5, '900000', insider='SVM', ownership='Indirect', relationship=HOLDER)]
        self.assertEqual(duplicate_ids(rows), {1, 5})


class ThirdPassTests(SimpleTestCase):
    """Reports filed again that the second pass cannot prove (2026-11-30)."""

    def gayton(self):
        # Amerigo, 2026-03-03: four sells chaining 293,740 -> 273,740 -> 253,740 -> 213,740 -> 193,740,
        # filed blank on Mar 4, blank again on Mar 5 (some twice), then with the balances
        rows = [rep(1, '293740', day=BEFORE, amount=87669, price='1.60', insider='GAY')]
        trades = [(-20000, '5.69', '273740'), (-20000, '5.70', '253740'), (-40000, '5.70', '213740'),
                  (-20000, '5.68', '193740')]
        i = 10
        for _batch in ('Mar 4', 'Mar 5'):
            for amount, price, _ in trades:
                rows.append(rep(i, None, amount=amount, price=price, insider='GAY')); i += 1
        for amount, price, _ in trades[:2]:
            rows.append(rep(i, None, amount=amount, price=price, insider='GAY')); i += 1
        shown = []
        for amount, price, balance in trades:
            rows.append(rep(i, balance, amount=amount, price=price, insider='GAY')); shown.append(i); i += 1
        blanks = {r['id'] for r in rows if r['balance_after'] is None}
        return rows, blanks, shown

    def test_a_days_report_filed_again(self):
        rows, blanks, shown = self.gayton()
        self.assertEqual(len(blanks), 10)
        self.assertEqual(duplicate_ids(rows), blanks)

    def test_the_chain_may_run_in_any_order(self):
        rows, blanks, shown = self.gayton()
        for n, i in enumerate(reversed(shown)):   # the balance filings listed last first
            next(r for r in rows if r['id'] == i)['tmx_transaction_id'] = 5000 + n
        self.assertEqual(duplicate_ids(rows), blanks)

    def test_a_blank_that_is_none_of_the_days_trades_keeps_the_day(self):
        rows, blanks, shown = self.gayton()
        rows.append(rep(99, None, amount=-30000, price='5.70', insider='GAY'))   # a fifth sale, no balance
        self.assertEqual(duplicate_ids(rows), set())

    def test_a_trade_with_no_copy_keeps_the_day(self):
        rows, blanks, shown = self.gayton()
        # the 5.68 sale's blank copies gone: three trades have copies, one has none
        rows = [r for r in rows if not (r['balance_after'] is None and r['unit_price'] == Decimal('5.68'))]
        self.assertEqual(duplicate_ids(rows), set())

    def test_balances_that_do_not_chain_keep_the_day(self):
        rows, blanks, shown = self.gayton()
        next(r for r in rows if r['id'] == shown[2])['balance_after'] = Decimal('200000')
        self.assertEqual(duplicate_ids(rows), set())

    def test_no_balance_before_the_day_keeps_it(self):
        rows, blanks, shown = self.gayton()
        rows = [r for r in rows if r['id'] != 1]
        self.assertEqual(duplicate_ids(rows), set())

    def test_a_first_holding_filed_twice(self):
        # FCG's DeLuca: 100,000 bought, his first shares in that holding, filed blank and with 100,000
        rows = [rep(1, None, amount=100000, code=7, insider='DEL'), rep(2, '100000', amount=100000, code=7,
                                                                     insider='DEL')]
        self.assertEqual(duplicate_ids(rows), {1})

    def test_a_first_holding_whose_balance_is_not_the_amount_stays(self):
        rows = [rep(1, None, amount=100000, insider='DEL'), rep(2, '150000', amount=100000, insider='DEL')]
        self.assertEqual(duplicate_ids(rows), set())

    def test_an_exercise_filed_again_as_an_open_market_buy(self):
        # Discovery's William John: 500,000 @ 2.05 exercised (code 22, with its balance) and filed blank as
        # an open-market buy (code 1); and a short sale code (33) is open market too
        rows = [rep(1, '520000', amount=500000, price='2.05', code=22, insider='WJ'),
                rep(2, None, amount=500000, price='2.05', code=1, insider='WJ'),
                rep(3, '5604500', amount=1875000, price='0.08', code=7, insider='RL', day=AFTER),
                rep(4, None, amount=1875000, price='0.08', code=33, insider='RL', day=AFTER)]
        self.assertEqual(duplicate_ids(rows), {2, 4})

    def test_an_open_market_filing_with_the_balance_stays(self):
        # which of the two is wrong is not clear: both stand
        rows = [rep(1, None, amount=500000, price='2.05', code=22, insider='WJ'),
                rep(2, '520000', amount=500000, price='2.05', code=1, insider='WJ')]
        self.assertEqual(duplicate_ids(rows), set())

    def test_a_balance_bearing_filing_is_never_marked(self):
        rows, blanks, shown = self.gayton()
        rows += [rep(50, '100000', amount=100000, code=7, insider='DEL'), rep(51, None, amount=100000, code=7,
                                                                           insider='DEL'),
                 rep(60, '520000', amount=500000, price='2.05', code=22, insider='WJ'),
                 rep(61, None, amount=500000, price='2.05', code=1, insider='WJ')]
        marked = duplicate_ids(rows)
        self.assertFalse(marked & {r['id'] for r in rows if r['balance_after'] is not None})
        self.assertEqual(marked, blanks | {51, 61})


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

    def test_a_repeated_open_market_buy_is_summed_once(self):
        when = today_et() - timedelta(days=10)

        def buy(tid, balance, day=when):
            return InsiderFiling.objects.create(
                company=self.co, tmx_transaction_id=tid, tmx_type_code=1, category='open_market',
                insider_number='KUZ', insider_name='Kuzmich', relationship='Director of Issuer',
                ownership_type='Direct', transaction_date=day, filing_date=day,
                security_designation='Common Shares', amount=Decimal('10000'), unit_price=Decimal('0.45'),
                price_currency='CAD', market_value=Decimal('4500'),
                balance_after=Decimal(balance) if balance is not None else None)

        buy(101, '10000', day=when - timedelta(days=40))
        copy, kept = buy(102, None), buy(103, '20000')
        buy(104, '30000', day=when + timedelta(days=3))   # the next buy starts from the 20,000 shown
        out = mark([self.co.id], apply=True)
        self.assertIn(copy.id, out['marked_ids'])
        self.assertEqual(set(InsiderFiling.objects.signal().filter(transaction_date=when)), {kept})

    def test_a_flag_the_rule_no_longer_supports_is_cleared(self):
        mark([self.co.id], apply=True)
        self.holder.delete()   # the group loses its holder filing: one director filing stands for the trade
        out = mark([self.co.id], apply=True)
        self.assertEqual(out['to_clear'], 1)
        self.assertEqual(InsiderFiling.objects.filter(duplicate_report=True).count(), 10)
