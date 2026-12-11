"""A private trade between holders is not a placement; a typo'd price is in no sum (2026-11-28).

New Found Gold's C$3.2M of 12-month "placements" was SEDI code 5 ("carried out
privately"): Sprott buying from Dundee at $4.00, matching no round. Metals
Creek's code-5 row of 2,500,000 shares at C$125,000 was C$312.5 billion.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase

from core.models import Company, Financing, InsiderFiling
from core.tasks_insiders import company_insider_summary
from core.trading_calendar import today_et


def _filing(company, tid, code, amount, price, days_ago=20, designation='Common Shares', category='private'):
    when = today_et() - timedelta(days=days_ago)
    return InsiderFiling.objects.create(
        company=company, tmx_transaction_id=tid, tmx_type_code=code, category=category,
        insider_number=f'N{tid}', insider_name=f'Holder {tid}', relationship='10% Security Holder',
        transaction_date=when, filing_date=when, security_designation=designation,
        amount=Decimal(amount), unit_price=Decimal(price), price_currency='CAD',
        market_value=abs(Decimal(amount) * Decimal(price)))


class PrivateTradeTests(TestCase):
    def setUp(self):
        self.co = Company.objects.create(name='Found Gold Test Corp', ticker_symbol='FGT', exchange='tsxv',
                                         current_price=Decimal('4.10'))
        self.placement = _filing(self.co, 1, 7, 500000, '3.00')       # under an exemption
        self.private = _filing(self.co, 2, 5, 400000, '4.00')         # bought from another holder
        self.typo = _filing(self.co, 3, 5, 2500000, '125000')         # a mistyped price
        self.buy = _filing(self.co, 4, 1, 10000, '4.05', category='open_market')
        self.typo_buy = _filing(self.co, 5, 1, 10000, '90000', category='open_market')

    def test_querysets(self):
        self.assertEqual(set(InsiderFiling.objects.placements()), {self.placement})
        self.assertEqual(set(InsiderFiling.objects.placements(private_trades=True)),
                         {self.placement, self.private})
        self.assertEqual(set(InsiderFiling.objects.private_purchases()), {self.private})
        self.assertEqual(set(InsiderFiling.objects.signal()), {self.buy})

    def test_no_price_to_judge_by_keeps_the_row(self):
        Company.objects.filter(pk=self.co.pk).update(current_price=None)
        self.assertIn(self.typo_buy, set(InsiderFiling.objects.signal()))

    def test_the_company_summary(self):
        w = company_insider_summary(self.co.id)['windows']['365']
        self.assertEqual(w['placements']['count'], 1)
        self.assertEqual(w['placements']['value'], Decimal('1500000.00'))
        self.assertEqual(w['private_purchases']['count'], 1)
        self.assertEqual(w['private_purchases']['value'], Decimal('1600000.00'))
        self.assertEqual(w['buys']['count'], 1)

    def test_a_private_trade_that_matches_a_round_is_take_up(self):
        from core.insider_signals import participation_by_financing
        fin = Financing.objects.create(company=self.co, financing_type='private_placement',
                                       announced_date=today_et() - timedelta(days=30),
                                       closing_date=today_et() - timedelta(days=21),
                                       price_per_share=Decimal('4.00'),
                                       amount_raised_usd=Decimal('5000000'))
        out = participation_by_financing([fin])
        self.assertIn(fin.id, out)
        # the $4.00 private trade matches the round's price; the $3.00 exemption filing does not
        self.assertEqual(out[fin.id]['value'], Decimal('1600000.00'))

    def test_the_summary_counts_a_private_trade_that_matches_a_round_as_a_placement(self):
        Financing.objects.create(company=self.co, financing_type='private_placement',
                                 announced_date=today_et() - timedelta(days=30),
                                 closing_date=today_et() - timedelta(days=21),
                                 price_per_share=Decimal('4.00'), amount_raised_usd=Decimal('5000000'))
        w = company_insider_summary(self.co.id)['windows']['365']
        self.assertEqual(w['placements']['count'], 2)
        self.assertEqual(w['placements']['value'], Decimal('3100000.00'))
        self.assertEqual(w['private_purchases']['count'], 0)

    def test_the_briefing_rows_carry_no_value_for_a_typo(self):
        from core.insider_signals import filings_in_window
        rows = filings_in_window([self.co.id], today_et() - timedelta(days=60), today_et())[self.co.id]
        by_id = {r['id']: r for r in rows}
        self.assertIsNone(by_id[self.typo_buy.id]['value'])
        self.assertIsNone(by_id[self.typo.id]['value'])
        self.assertEqual(by_id[self.buy.id]['value'], Decimal('40500.00'))
        self.assertTrue(by_id[self.private.id]['private_trade'])
        self.assertFalse(by_id[self.placement.id]['private_trade'])

    def test_filing_lists_show_no_value_for_a_typo(self):
        # 2026-11-29: the lists that show filings one by one (the profile's
        # Insiders tab, a person's page, insiders_company_summary's latest
        # filings) keep the row as filed and give no value.
        from unittest import mock

        from core.serializers.insiders import InsiderFilingSerializer
        from mcp_servers.insiders_tools import InsidersToolsServer
        rows = {r['id']: r for r in InsiderFilingSerializer(
            InsiderFiling.objects.filter(company=self.co).with_price_ok(), many=True).data}
        self.assertIsNone(rows[self.typo_buy.id]['market_value'])
        self.assertTrue(rows[self.typo_buy.id]['price_implausible'])
        self.assertEqual(Decimal(rows[self.typo_buy.id]['unit_price']), Decimal('90000'))  # as filed
        self.assertIsNotNone(rows[self.buy.id]['market_value'])
        self.assertFalse(rows[self.buy.id]['price_implausible'])
        # unmarked rows keep the filed value
        plain = InsiderFilingSerializer(InsiderFiling.objects.get(pk=self.typo_buy.pk)).data
        self.assertIsNotNone(plain['market_value'])

        server = InsidersToolsServer()
        with mock.patch.object(InsidersToolsServer, 'entitled', new_callable=mock.PropertyMock, return_value=True):
            out = server._company_summary('Found Gold Test Corp', limit=10)
        by_units = {(f['units'], f['unit_price']): f for f in out['latest_filings']}
        self.assertIsNone(by_units[(10000.0, 90000.0)]['value'])
        self.assertEqual(by_units[(10000.0, 4.05)]['value'], 40500.0)

    def test_the_monthly_export_counts_a_private_trade_that_matches_a_round(self):
        # 2026-11-29: the data export's 'Placement Take-up (CAD)' uses the
        # summary's match, so a code-5 trade at a round's price in its window
        # is take-up there too; one that matches no round is not.
        from core.data_exports.catalog import build_insiders

        def take_up():
            header, rows = build_insiders({'view': 'monthly', 'companies': [self.co.id]}, None)
            col = header.index('Placement Take-up (CAD)')
            return sum((r[col] or 0) for r in rows)

        self.assertEqual(take_up(), Decimal('1500000.00'))   # the exemption filing alone
        Financing.objects.create(company=self.co, financing_type='private_placement',
                                 announced_date=today_et() - timedelta(days=30),
                                 closing_date=today_et() - timedelta(days=21),
                                 price_per_share=Decimal('4.00'),
                                 amount_raised_usd=Decimal('5000000'))
        self.assertEqual(take_up(), Decimal('3100000.00'))   # plus the $4.00 private trade


class ClassPriceTests(TestCase):
    """A round of two classes sells them at two prices; a filing carries the
    price of the class it bought (2026-12-11). Sitka's C$83.3M (#629) sold
    AngloGold flat shares at C$0.95 and flow-through at C$1.35, and the
    C$1.35 filing, compared with C$0.95 alone, read as a C$35.5M purchase
    from another holder."""

    def setUp(self):
        self.co = Company.objects.create(name='Class Price Test Corp', ticker_symbol='CPT', exchange='tsxv',
                                         current_price=Decimal('3.20'))
        self.flat = _filing(self.co, 11, 7, 500000, '3.00')    # the flat class, under an exemption
        self.ft = _filing(self.co, 12, 5, 400000, '4.00')      # the flow-through class, filed as private

    def _two_class_round(self, **kw):
        from core.models import FinancingStructure
        fin = Financing.objects.create(company=self.co, financing_type='private_placement',
                                       announced_date=kw.get('announced', today_et() - timedelta(days=30)),
                                       closing_date=kw.get('closed', today_et() - timedelta(days=21)),
                                       price_per_share=Decimal('3.00'), amount_raised_usd=Decimal('5000000'))
        FinancingStructure.objects.create(financing=fin, kind='wc_shares', price=Decimal('3.00'),
                                          amount=Decimal('3000000'), securities_count=1000000, sort_order=0)
        FinancingStructure.objects.create(financing=fin, kind='ft_shares', price=Decimal('4.00'),
                                          amount=Decimal('2000000'), securities_count=500000, sort_order=1)
        Financing.objects.filter(pk=fin.pk).update(price_per_share=Decimal('3.00'))
        return fin

    def test_a_private_trade_at_a_class_price_is_take_up_not_a_purchase(self):
        self._two_class_round()
        w = company_insider_summary(self.co.id)['windows']['365']
        self.assertEqual(w['private_purchases']['count'], 0)
        self.assertEqual(w['placements']['count'], 2)
        self.assertEqual(w['placements']['value'], Decimal('3100000.00'))

    def test_take_up_counts_both_classes(self):
        from core.insider_signals import participation_by_financing
        fin = self._two_class_round()
        out = participation_by_financing([fin])
        self.assertEqual(out[fin.id]['filings'], 2)
        self.assertEqual(out[fin.id]['value'], Decimal('3100000.00'))

    def test_a_filing_goes_to_the_round_that_sold_its_class(self):
        # A flat-only round closed nearer the filings does not take the
        # flow-through filing: only the two-class round sold at $4.00.
        from core.insider_signals import participation_by_financing
        flat_only = Financing.objects.create(company=self.co, financing_type='private_placement',
                                             announced_date=today_et() - timedelta(days=25),
                                             closing_date=today_et() - timedelta(days=20),
                                             price_per_share=Decimal('3.00'),
                                             amount_raised_usd=Decimal('3000000'))
        two = self._two_class_round(announced=today_et() - timedelta(days=60),
                                    closed=today_et() - timedelta(days=45))
        out = participation_by_financing([flat_only, two])
        self.assertEqual(out[two.id]['value'], Decimal('1600000.00'))
        self.assertEqual(out[flat_only.id]['value'], Decimal('1500000.00'))
