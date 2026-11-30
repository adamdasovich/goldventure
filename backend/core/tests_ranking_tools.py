"""Socrates' two ranking tools over the tool pages' own data (2026-11-28).

insights_liquidity reads the Liquidity Screener's computation; the chip had no
tool and became a how-it-is-measured question. insiders_placement_takeup reads
the Insider Placement Tracker's; its chip took 25 tool calls and named different
rounds on each of three asks.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from core.models import Company, Financing, InsiderFiling, MarketData


def _bars(company, dollar_volume, n=10):
    today = timezone.now().date()
    for i in range(n):
        MarketData.objects.create(company=company, date=today - timedelta(days=i + 1),
                                  open_price=1, high_price=1, low_price=1, close_price=Decimal('1.00'),
                                  volume=int(dollar_volume))


class LiquidityToolTests(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.thin = Company.objects.create(name='Thin Rock Corp', ticker_symbol='THR', exchange='cse')
        self.mid = Company.objects.create(name='Mid Vein Corp', ticker_symbol='MVN', exchange='tsxv')
        self.deep = Company.objects.create(name='Deep Pool Corp', ticker_symbol='DPL', exchange='tsx')
        _bars(self.thin, 800)
        _bars(self.mid, 20000)
        _bars(self.deep, 500000)

    def run_tool(self, **params):
        from mcp_servers.insights_tools import InsightsToolsServer
        return InsightsToolsServer().execute_tool('insights_liquidity', params)

    def test_ranked_most_liquid_first(self):
        out = self.run_tool()
        self.assertEqual([r['ticker'] for r in out['results']], ['DPL', 'MVN', 'THR'])
        self.assertEqual(out['results'][2]['band'], 'untradeable')

    def test_least_liquid_and_filters(self):
        self.assertEqual(self.run_tool(order='least_liquid')['results'][0]['ticker'], 'THR')
        self.assertEqual([r['ticker'] for r in self.run_tool(exchange='tsxv')['results']], ['MVN'])
        self.assertEqual([r['ticker'] for r in self.run_tool(band='thin')['results']], ['MVN'])

    def test_one_company(self):
        out = self.run_tool(company_name='Mid Vein Corp', position=40000)
        self.assertEqual(out['company']['ticker'], 'MVN')
        self.assertEqual(out['rank_most_liquid'], 2)
        # 20,000 a day, 20% of it tradeable: 40,000 takes 10 sessions
        self.assertEqual(out['company']['days_to_exit'], 10.0)

    def test_evidence_links_the_page_and_the_companies(self):
        from claude_integration.socrates import extract_sources
        rows = extract_sources('insights_liquidity', {}, self.run_tool())
        urls = [r['url'] for r in rows]
        self.assertIn(self.deep.profile_path, urls)   # /companies/<id>-<slug>, as every source links it
        self.assertTrue(any(u.startswith('/investor-tools/liquidity-screener?') for u in urls))


class PlacementTakeupToolTests(TestCase):
    def setUp(self):
        today = timezone.localdate()
        self.a = Company.objects.create(name='Alpha Ridge Corp', ticker_symbol='ARC', exchange='tsxv',
                                        current_price=Decimal('0.50'))
        self.b = Company.objects.create(name='Beta Lake Corp', ticker_symbol='BLC', exchange='cse',
                                        current_price=Decimal('0.20'))
        self.fa = Financing.objects.create(company=self.a, financing_type='private_placement',
                                           announced_date=today - timedelta(days=40),
                                           closing_date=today - timedelta(days=30),
                                           price_per_share=Decimal('0.50'), amount_raised_usd=Decimal('1000000'))
        self.fb = Financing.objects.create(company=self.b, financing_type='private_placement',
                                           announced_date=today - timedelta(days=50),
                                           closing_date=today - timedelta(days=45),
                                           price_per_share=Decimal('0.20'), amount_raised_usd=Decimal('100000'))
        for tid, co, amount, price, days in ((1, self.a, 400000, '0.50', 30), (2, self.b, 300000, '0.20', 45)):
            when = today - timedelta(days=days)
            InsiderFiling.objects.create(
                company=co, tmx_transaction_id=tid, tmx_type_code=7, category='private',
                insider_number=f'N{tid}', insider_name=f'Holder {tid}', relationship='Director',
                transaction_date=when, filing_date=when, security_designation='Common Shares',
                amount=Decimal(amount), unit_price=Decimal(price), price_currency='CAD',
                market_value=Decimal(amount) * Decimal(price))

    def run_tool(self, **params):
        from mcp_servers.insiders_tools import InsidersToolsServer
        return InsidersToolsServer().execute_tool('insiders_placement_takeup', params)

    def test_ranked_by_value_and_by_share(self):
        by_value = self.run_tool()
        self.assertEqual(by_value['rounds_with_insider_take_up'], 2)
        self.assertEqual([r['ticker'] for r in by_value['rounds']], ['ARC', 'BLC'])
        self.assertEqual(by_value['rounds'][0]['insider_value_cad'], 200000.0)
        by_share = self.run_tool(sort='share')
        # 60,000 of 100,000 against 200,000 of 1,000,000
        self.assertEqual([r['ticker'] for r in by_share['rounds']], ['BLC', 'ARC'])

    def test_registered_and_gated_like_its_page(self):
        from mcp_servers.tool_gates import RULES
        from mcp_servers.tool_registry import get_registry
        reg = get_registry()
        for name in ('insiders_placement_takeup', 'insights_liquidity'):
            self.assertTrue(reg.is_chat_tool(name), name)
            self.assertIn(name, RULES)

    def test_a_filing_is_one_rounds_take_up(self):
        # A second round of Alpha Ridge, announced a week after the first, at the
        # same price: the one filing used to count for both.
        today = timezone.localdate()
        second = Financing.objects.create(company=self.a, financing_type='private_placement',
                                          announced_date=today - timedelta(days=33),
                                          closing_date=today - timedelta(days=31),
                                          price_per_share=Decimal('0.50'), amount_raised_usd=Decimal('500000'))
        rounds = self.run_tool()['rounds']
        arc = [r for r in rounds if r['ticker'] == 'ARC']
        self.assertEqual(len(arc), 1)
        # the filing of 30 days ago is the first round's: it closed that day
        # (the second closed 31 days ago)
        self.assertEqual(arc[0]['financing_id'], self.fa.id)
        from core.insider_signals import participation_by_financing
        # the same answer when only the second round is asked about
        self.assertEqual(participation_by_financing([second]), {})
