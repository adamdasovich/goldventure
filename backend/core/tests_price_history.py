"""
Yahoo as a price source (2026-10-14): the daily fallback for listings
Stockwatch does not quote (ASX, AIM, US venues), and the history backfill
that lets a newly ticker'd name reach the JMI's 60 closes.

The chart payloads here are cut down from real responses for NME.AX and DC.
"""
from datetime import date
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from core.models import Company, MarketData, StockPrice
from mcp_servers.stock_price_scraper import StockPriceScraper


def chart(symbol, currency, tz, stamps, closes, volumes=None, opens=None):
    n = len(stamps)
    volumes = volumes or [1000] * n
    opens = opens or closes
    return {'chart': {'result': [{
        'meta': {'symbol': symbol, 'currency': currency, 'exchangeTimezoneName': tz},
        'timestamp': stamps,
        'indicators': {'quote': [{
            'open': opens, 'high': closes, 'low': closes, 'close': closes, 'volume': volumes,
        }]},
    }], 'error': None}}


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        return self.payload

    def raise_for_status(self):
        pass



class YahooSymbolTests(SimpleTestCase):
    def setUp(self):
        self.s = StockPriceScraper()

    def test_suffix_per_exchange(self):
        self.assertEqual(self.s.yahoo_symbol('QGR', 'tsxv'), 'QGR.V')
        self.assertEqual(self.s.yahoo_symbol('NME', 'asx'), 'NME.AX')
        self.assertEqual(self.s.yahoo_symbol('DC', 'nyse_american'), 'DC')
        self.assertEqual(self.s.yahoo_symbol('aba.v', 'tsxv'), 'ABA.V')

    def test_unknown_venue_gets_no_symbol(self):
        # A bare symbol on Yahoo is a US listing; never guess for OTC/other.
        self.assertIsNone(self.s.yahoo_symbol('RSG', 'otc'))
        self.assertIsNone(self.s.yahoo_symbol('RSG', 'other'))
        self.assertIsNone(self.s.yahoo_symbol('RSG', ''))
        self.assertIsNone(self.s.yahoo_symbol('', 'tsx'))


class YahooBarsTests(SimpleTestCase):
    def setUp(self):
        self.s = StockPriceScraper()

    def test_bars_are_dated_in_the_exchange_timezone(self):
        # 1791932400 is 2026-10-14 10:00 Sydney = 2026-10-13 23:00 UTC.
        payload = chart('NME.AX', 'AUD', 'Australia/Sydney',
                        [1791846000, 1791932400], [0.011, 0.012], volumes=[0, 500])
        with patch.object(self.s.session, 'get', return_value=FakeResponse(payload)):
            bars = self.s.fetch_yahoo_bars('NME', 'asx')
        self.assertEqual([b['date'] for b in bars], ['2026-10-13', '2026-10-14'])
        self.assertEqual(bars[-1]['close'], Decimal('0.012'))
        self.assertEqual(bars[-1]['currency'], 'AUD')
        self.assertEqual(bars[-1]['source'], 'Yahoo')
        self.assertEqual(bars[0]['volume'], 0)

    def test_null_close_rows_are_dropped(self):
        payload = chart('DC', 'USD', 'America/New_York',
                        [1791898200, 1791984600, 1792071000], [5.7, None, 5.32])
        with patch.object(self.s.session, 'get', return_value=FakeResponse(payload)):
            bars = self.s.fetch_yahoo_bars('DC', 'nyse_american')
            latest = self.s.fetch_quote_yahoo('DC', 'nyse_american')
        self.assertEqual(len(bars), 2)
        self.assertEqual(latest['close'], Decimal('5.32'))

    def test_unknown_symbol_is_empty(self):
        payload = {'chart': {'result': None, 'error': {'code': 'Not Found'}}}
        with patch.object(self.s.session, 'get', return_value=FakeResponse(payload, 404)):
            self.assertEqual(self.s.fetch_yahoo_bars('ZZZZ', 'tsxv'), [])
        with patch.object(self.s.session, 'get', return_value=FakeResponse(payload, 200)):
            self.assertEqual(self.s.fetch_yahoo_bars('ZZZZ', 'tsxv'), [])

    def test_otc_is_never_fetched(self):
        with patch.object(self.s.session, 'get') as get:
            self.assertEqual(self.s.fetch_yahoo_bars('RSG', 'otc'), [])
        get.assert_not_called()


class FetchCompanyPriceOrderTests(TestCase):
    """Canadian listings ask Stockwatch first; the rest go straight to Yahoo."""

    def setUp(self):
        self.s = StockPriceScraper()
        self.dc = Company.objects.create(name='Dakota Gold', ticker_symbol='DC',
                                         exchange='nyse_american', status='public')
        self.qgr = Company.objects.create(name='Q-Gold', ticker_symbol='QGR',
                                          exchange='tsxv', status='public')

    def test_us_listing_skips_stockwatch(self):
        quote = {'ticker': 'DC', 'close': Decimal('5.32'), 'date': '2026-10-13',
                 'volume': 10, 'currency': 'USD', 'source': 'Yahoo'}
        with patch.object(self.s, 'fetch_quote_stockwatch') as sw, \
                patch.object(self.s, 'fetch_quote_yahoo', return_value=quote):
            self.assertEqual(self.s.fetch_company_price(self.dc)['source'], 'Yahoo')
        sw.assert_not_called()

    def _canadian(self, stockwatch_problem, yahoo_quote):
        """fetch_company_price for QGR with Stockwatch missing and Yahoo answering."""
        def miss(ticker, exchange):
            self.s.last_problem = stockwatch_problem
            return None
        with patch('mcp_servers.stock_price_scraper.today_et', return_value=date(2026, 10, 14)), \
                patch.object(self.s, 'fetch_quote_stockwatch', side_effect=miss) as sw, \
                patch.object(self.s, 'fetch_quote_yahoo', return_value=yahoo_quote) as yahoo, \
                patch.object(self.s, 'fetch_quote_alpha_vantage', return_value=None) as av:
            result = self.s.fetch_company_price(self.qgr)
        sw.assert_called_once()
        return result, yahoo, av

    def test_canadian_listing_falls_back_to_yahoo_on_a_transport_miss(self):
        quote = {'ticker': 'QGR', 'close': Decimal('0.19'), 'date': '2026-10-14',
                 'volume': 10, 'currency': 'CAD', 'source': 'Yahoo'}
        result, yahoo, av = self._canadian(None, quote)
        self.assertEqual(result['source'], 'Yahoo')
        av.assert_not_called()

    def test_stockwatch_no_quote_verdict_is_not_second_guessed(self):
        # Urano UE: no bid/ask on Stockwatch, Yahoo carries the May close
        # forward every day. The guard must keep minting nothing.
        quote = {'ticker': 'QGR', 'close': Decimal('0.19'), 'date': '2026-10-14',
                 'volume': 0, 'currency': 'CAD', 'source': 'Yahoo'}
        for kind in ('no_quote', 'defunct'):
            result, yahoo, _ = self._canadian((kind, 'x'), quote)
            self.assertIsNone(result)
            yahoo.assert_not_called()

    def test_yesterdays_yahoo_bar_does_not_replace_stockwatchs_row(self):
        # Yahoo has not posted today's bar yet; its last bar is a day
        # Stockwatch already stored exactly.
        quote = {'ticker': 'QGR', 'close': Decimal('0.15'), 'date': '2026-10-13',
                 'volume': 321100, 'currency': 'CAD', 'source': 'Yahoo'}
        result, _, _ = self._canadian(None, quote)
        self.assertIsNone(result)

    def test_a_zero_volume_yahoo_bar_is_no_fallback(self):
        quote = {'ticker': 'QGR', 'close': Decimal('0.19'), 'date': '2026-10-14',
                 'volume': 0, 'currency': 'CAD', 'source': 'Yahoo'}
        result, _, _ = self._canadian(None, quote)
        self.assertIsNone(result)

    def test_alpha_vantage_is_held_to_the_same_rule(self):
        # AV's GLOBAL_QUOTE carries a "latest trading day" that can be
        # months old; it must not rewrite that day's row either.
        old = {'ticker': 'QGR', 'close': Decimal('0.19'), 'date': '2026-05-12',
               'volume': 5000, 'source': 'Alpha Vantage'}
        with patch('mcp_servers.stock_price_scraper.today_et', return_value=date(2026, 10, 14)), \
                patch.object(self.s, 'fetch_quote_stockwatch', return_value=None), \
                patch.object(self.s, 'fetch_quote_yahoo', return_value=None), \
                patch.object(self.s, 'fetch_quote_alpha_vantage', return_value=old):
            self.assertIsNone(self.s.fetch_company_price(self.qgr))
        # On a verdict neither fallback is asked.
        def no_quote(ticker, exchange):
            self.s.last_problem = ('no_quote', 'no bid/ask on Stockwatch')
            return None
        with patch.object(self.s, 'fetch_quote_stockwatch', side_effect=no_quote), \
                patch.object(self.s, 'fetch_quote_yahoo') as yahoo, \
                patch.object(self.s, 'fetch_quote_alpha_vantage') as av:
            self.assertIsNone(self.s.fetch_company_price(self.qgr))
        yahoo.assert_not_called()
        av.assert_not_called()

    def test_yahoo_requests_are_spaced_and_retried_once_on_429(self):
        payload = chart('DC', 'USD', 'America/New_York', [1791984600], [5.32])
        responses = [FakeResponse({}, 429), FakeResponse(payload)]
        with patch.object(self.s.session, 'get', side_effect=responses) as get, \
                patch('mcp_servers.stock_price_scraper.time.sleep') as sleep:
            bars = self.s.fetch_yahoo_bars('DC', 'nyse_american')
        self.assertEqual(len(bars), 1)
        self.assertEqual(get.call_count, 2)
        self.assertTrue(sleep.called)

    def test_two_timeouts_open_the_breaker(self):
        import requests
        with patch.object(self.s.session, 'get', side_effect=requests.Timeout('slow')) as get, \
                patch('mcp_servers.stock_price_scraper.time.sleep'):
            self.assertEqual(self.s.fetch_yahoo_bars('DC', 'nyse_american'), [])
            self.assertEqual(self.s.fetch_yahoo_bars('UEC', 'nyse_american'), [])
            self.assertEqual(self.s.fetch_yahoo_bars('QGR', 'tsxv'), [])
        self.assertEqual(get.call_count, 2)

    def test_two_429s_open_the_breaker_for_the_rest_of_the_run(self):
        with patch.object(self.s.session, 'get', return_value=FakeResponse({}, 429)) as get, \
                patch('mcp_servers.stock_price_scraper.time.sleep'):
            self.assertEqual(self.s.fetch_yahoo_bars('DC', 'nyse_american'), [])
            self.assertEqual(get.call_count, 2)
            # The next symbols do not go out at all.
            self.assertEqual(self.s.fetch_yahoo_bars('UEC', 'nyse_american'), [])
            self.assertEqual(self.s.fetch_yahoo_bars('QGR', 'tsxv'), [])
            self.assertEqual(get.call_count, 2)
        # A fresh scraper (the next run) asks again.
        payload = chart('DC', 'USD', 'America/New_York', [1791984600], [5.32])
        fresh = StockPriceScraper()
        with patch.object(fresh.session, 'get', return_value=FakeResponse(payload)):
            self.assertEqual(len(fresh.fetch_yahoo_bars('DC', 'nyse_american')), 1)

    def test_save_price_keeps_the_quote_currency(self):
        quote = {'ticker': 'DC', 'close': Decimal('5.32'), 'date': '2026-10-13',
                 'volume': 10, 'currency': 'AUD', 'source': 'Yahoo'}
        with patch.object(self.s, 'fx_to_usd', return_value=None):
            self.assertTrue(self.s.save_price(self.dc, quote))
        self.assertEqual(StockPrice.objects.get(company=self.dc).currency, 'AUD')
        self.assertEqual(MarketData.objects.get(company=self.dc).currency, 'AUD')

    def test_row_currency_defaults_by_exchange_when_the_source_states_none(self):
        quote = {'close': Decimal('0.19'), 'volume': 10, 'source': 'Stockwatch'}
        stock, market = StockPriceScraper.price_row_fields(self.qgr, quote, None)
        self.assertEqual((stock['currency'], market['currency']), ('CAD', 'CAD'))
        stock, _ = StockPriceScraper.price_row_fields(self.dc, quote, None)
        self.assertEqual(stock['currency'], 'USD')

    def test_a_halted_foreign_listing_gets_no_row_and_a_recorded_problem(self):
        from mcp_servers.stock_price_scraper import get_price_problem
        from django.core.cache import cache
        cache.clear()
        quote = {'ticker': 'DC', 'close': Decimal('0.011'), 'date': '2026-10-14',
                 'volume': 0, 'currency': 'AUD', 'source': 'Yahoo'}
        with patch.object(self.s, 'fetch_quote_yahoo', return_value=quote), \
                patch.object(self.s, 'fetch_quote_alpha_vantage', return_value=None):
            self.assertIsNone(self.s.fetch_company_price(self.dc))
        self.assertEqual(get_price_problem(self.dc.id)['kind'], 'no_quote')

    def test_save_price_stamps_the_days_market_cap(self):
        self.dc.shares_outstanding = 134_172_991
        self.dc.save(update_fields=['shares_outstanding'])
        quote = {'ticker': 'DC', 'close': Decimal('5.24'), 'date': '2026-10-14',
                 'volume': 10, 'currency': 'USD', 'source': 'Yahoo'}
        with patch.object(self.s, 'fx_to_usd', return_value=Decimal('1')) as fx:
            self.assertTrue(self.s.save_price(self.dc, quote))
        fx.assert_called_once_with('USD')
        cap = Decimal('5.24') * 134_172_991
        self.assertEqual(MarketData.objects.get(company=self.dc).market_cap_usd, cap)
        self.dc.refresh_from_db()
        self.assertEqual(self.dc.market_cap_usd, cap)
        # No rate: the cap is left alone rather than guessed.
        with patch.object(self.s, 'fx_to_usd', return_value=None):
            self.assertTrue(self.s.save_price(self.qgr, dict(quote, currency='CAD')))
        self.assertIsNone(MarketData.objects.get(company=self.qgr).market_cap_usd)

    def test_fx_rate_is_fetched_once_per_run(self):
        payload = {'chart': {'result': [{'meta': {'regularMarketPrice': 0.7006}}]}}
        with patch.object(self.s.session, 'get', return_value=FakeResponse(payload)) as get:
            self.assertEqual(self.s.fx_to_usd('CAD'), Decimal('0.7006'))
            self.assertEqual(self.s.fx_to_usd('CAD'), Decimal('0.7006'))
            self.assertEqual(self.s.fx_to_usd('USD'), Decimal('1'))
        self.assertEqual(get.call_count, 1)


class BackfillPriceHistoryTests(TestCase):
    def setUp(self):
        self.c = Company.objects.create(name='Q-Gold', ticker_symbol='QGR',
                                        exchange='tsxv', status='public')
        StockPrice.objects.create(company=self.c, date=date(2026, 10, 14),
                                  close_price=Decimal('0.19'), volume=600700, source='Stockwatch')
        self.bars = [
            {'ticker': 'QGR', 'date': '2026-10-09', 'open': Decimal('0.2'), 'high': Decimal('0.2'),
             'low': Decimal('0.2'), 'close': Decimal('0.20'), 'volume': 100,
             'currency': 'CAD', 'source': 'Yahoo'},
            {'ticker': 'QGR', 'date': '2026-10-13', 'open': None, 'high': None,
             'low': None, 'close': Decimal('0.21'), 'volume': 200,
             'currency': 'CAD', 'source': 'Yahoo'},
            {'ticker': 'QGR', 'date': '2026-10-14', 'open': Decimal('0.19'), 'high': Decimal('0.2'),
             'low': Decimal('0.19'), 'close': Decimal('0.19'), 'volume': 600700,
             'currency': 'CAD', 'source': 'Yahoo'},
        ]

    def run_cmd(self, *args, today=date(2026, 10, 15)):
        out = StringIO()
        with patch('core.management.commands.backfill_price_history.today_et', return_value=today):
            call_command('backfill_price_history', *args, stdout=out, stderr=out)
        return out.getvalue()

    def test_dry_run_writes_nothing(self):
        with patch.object(StockPriceScraper, 'fetch_yahoo_bars', return_value=self.bars):
            out = self.run_cmd('--delay', '0')
        self.assertIn('2 missing', out)
        self.assertIn('Dry run', out)
        self.assertEqual(StockPrice.objects.filter(company=self.c).count(), 1)

    def test_todays_bar_is_left_to_the_daily_task(self):
        # Run during the session: Yahoo's last bar is the trade so far.
        StockPrice.objects.filter(company=self.c).delete()
        with patch.object(StockPriceScraper, 'fetch_yahoo_bars', return_value=self.bars):
            out = self.run_cmd('--delay', '0', '--apply', today=date(2026, 10, 14))
        self.assertIn('rows written=2', out)
        self.assertEqual(sorted(StockPrice.objects.filter(company=self.c).values_list('date', flat=True)),
                         [date(2026, 10, 9), date(2026, 10, 13)])
        # A name listed today has only today's bar: say so, not "no bars".
        with patch.object(StockPriceScraper, 'fetch_yahoo_bars', return_value=self.bars[-1:]):
            out = self.run_cmd('--delay', '0', '--company', str(self.c.id), today=date(2026, 10, 14))
        self.assertIn("only today's bar", out)
        self.assertNotIn('no bars', out)

    def test_apply_fills_only_the_missing_days(self):
        with patch.object(StockPriceScraper, 'fetch_yahoo_bars', return_value=self.bars):
            out = self.run_cmd('--delay', '0', '--apply')
        self.assertIn('rows written=2', out)
        rows = {r.date: r for r in StockPrice.objects.filter(company=self.c)}
        self.assertEqual(sorted(rows), [date(2026, 10, 9), date(2026, 10, 13), date(2026, 10, 14)])
        # The day we already had keeps its own source and the existing row.
        self.assertEqual(rows[date(2026, 10, 14)].source, 'Stockwatch')
        self.assertEqual(rows[date(2026, 10, 13)].source, 'Yahoo')
        self.assertEqual(rows[date(2026, 10, 13)].change_amount, Decimal('0.0100'))
        self.assertEqual(rows[date(2026, 10, 13)].change_percent, Decimal('5.00'))
        # MarketData needs non-null OHLC, so a bar without them uses the close.
        md = MarketData.objects.get(company=self.c, date=date(2026, 10, 13))
        self.assertEqual(md.open_price, Decimal('0.21'))
        self.assertEqual(MarketData.objects.filter(company=self.c).count(), 2)

    def test_the_stored_row_after_a_filled_gap_gets_its_change_recomputed(self):
        # Q-Gold's first Stockwatch close was saved with change 0: no
        # earlier row. Once 2026-10-13 exists, 10-14 is 0.19 after 0.21.
        with patch.object(StockPriceScraper, 'fetch_yahoo_bars', return_value=self.bars):
            self.run_cmd('--delay', '0', '--apply')
        row = StockPrice.objects.get(company=self.c, date=date(2026, 10, 14))
        self.assertEqual((row.change_amount, row.change_percent), (Decimal('-0.0200'), Decimal('-9.52')))
        self.assertEqual(row.source, 'Stockwatch')
        self.assertEqual(row.close_price, Decimal('0.19'))

    def test_a_consolidation_inside_the_range_is_refused_unless_since_is_given(self):
        # 10:1 consolidation between 10-09 and 10-13.
        bars = [dict(self.bars[0], close=Decimal('0.02')), self.bars[1], self.bars[2]]
        with patch.object(StockPriceScraper, 'fetch_yahoo_bars', return_value=bars):
            out = self.run_cmd('--delay', '0', '--apply')
            self.assertIn('REFUSED: 0.02 on 2026-10-09 -> 0.21 on 2026-10-13', out)
            self.assertIn('--since 2026-10-13', out)
            self.assertEqual(StockPrice.objects.filter(company=self.c).count(), 1)
            out = self.run_cmd('--delay', '0', '--apply', '--since', '2026-10-13')
        self.assertIn('rows written=1', out)
        self.assertEqual(sorted(StockPrice.objects.filter(company=self.c).values_list('date', flat=True)),
                         [date(2026, 10, 13), date(2026, 10, 14)])

    def test_a_history_far_from_our_close_is_refused(self):
        bars = [dict(self.bars[-1], close=Decimal('219.53'))]
        with patch.object(StockPriceScraper, 'fetch_yahoo_bars', return_value=bars):
            out = self.run_cmd('--delay', '0', '--apply')
        self.assertIn('REFUSED', out)
        self.assertEqual(StockPrice.objects.filter(company=self.c).count(), 1)

    def test_long_histories_are_skipped_unless_named(self):
        with patch.object(StockPriceScraper, 'fetch_yahoo_bars', return_value=self.bars) as fetch:
            self.run_cmd('--delay', '0', '--min-closes', '1')
            fetch.assert_not_called()
            self.run_cmd('--delay', '0', '--min-closes', '1', '--company', str(self.c.id))
            fetch.assert_called_once()
