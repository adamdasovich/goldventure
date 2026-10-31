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

    def test_a_zero_volume_bar_is_a_no_trade_day_and_writes_nothing(self):
        # Yahoo repeats the last close with volume 0 on a day the name did not
        # trade; since C29 the daily feed writes no row for such a day, so the
        # backfill must not fill the gap with a copy either.
        quiet = dict(self.bars[1], date='2026-10-10', volume=0)
        with patch.object(StockPriceScraper, 'fetch_yahoo_bars', return_value=self.bars[:1] + [quiet] + self.bars[1:]):
            out = self.run_cmd('--delay', '0', '--apply')
        self.assertIn('rows written=2', out)
        self.assertEqual(sorted(StockPrice.objects.filter(company=self.c).values_list('date', flat=True)),
                         [date(2026, 10, 9), date(2026, 10, 13), date(2026, 10, 14)])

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


# ---------------------------------------------------------------------------
# Trade-date stamping (review 3 C29, 2026-10-31): a Stockwatch row is dated
# the exchange's own last-trade day, and a name that did not trade today
# gets no row today.
# ---------------------------------------------------------------------------

_SW_HEADER = ('<tr class="xheader"><th class="light">Sym-X</th><th colspan="5">Bid - Ask</th><th>Last</th>'
              '<th>Chg</th><th>%Ch</th><th>Vol</th><th>$Vol</th><th>#Tr</th><th>Open-Hi-Lo</th>'
              '<th>Year Hi-Lo</th><th>Last Tr</th><th>News</th><th>Delay</th></tr>')


def _sw_row(last_tr):
    """RPX as served 2026-09-28 (core/tests_fix_h.py), with the Last Tr cell given."""
    return ('<tr><td class="sym">RPX - V</td><td class="bs">56.0</td><td>0.17</td><td>·</td>'
            '<td>0.18</td><td class="as">66.5</td><td class="UpdL">0.175</td><td class="UpdC">-0.005</td>'
            '<td class="UpdCP">-2.8</td><td class="UpdV">506.9</td><td>78</td><td>219</td>'
            '<td><span>0.18</span>  <span>0.18</span>  <span>0.17</span></td><td>0.27  0.125</td>'
            f'<td>{last_tr}</td><td>Sep 16</td><td>15 min</td></tr>')


def _sw_table(last_tr):
    from bs4 import BeautifulSoup
    return BeautifulSoup(f'<table class="Quote">{_SW_HEADER}{_sw_row(last_tr)}</table>',
                         'html.parser').find('table')


class LastTradeDateTests(SimpleTestCase):
    def test_shapes_seen_on_the_quote_page(self):
        from mcp_servers.stock_price_scraper import parse_last_trade
        today = date(2026, 10, 30)                       # a Friday
        self.assertEqual(parse_last_trade('14:30:24', today), today)     # in-session: a time
        self.assertEqual(parse_last_trade('9:31', today), today)
        self.assertEqual(parse_last_trade('Oct 30', today), today)       # the fetch day after the close
        self.assertEqual(parse_last_trade('Sep 28', today), date(2026, 9, 28))
        self.assertEqual(parse_last_trade('May 07', today), date(2026, 5, 7))
        self.assertEqual(parse_last_trade('Sept 28', today), date(2026, 9, 28))
        # No year on the page: the most recent such date on or before today.
        self.assertEqual(parse_last_trade('Dec 30', date(2027, 1, 4)), date(2026, 12, 30))
        self.assertEqual(parse_last_trade('Feb 29', date(2029, 3, 1)), date(2028, 2, 29))

    def test_shapes_read_in_case_the_page_changes(self):
        from mcp_servers.stock_price_scraper import parse_last_trade
        today = date(2026, 10, 30)
        self.assertEqual(parse_last_trade('2026-10-29', today), date(2026, 10, 29))
        self.assertEqual(parse_last_trade('2026-10-29 15:59', today), date(2026, 10, 29))
        self.assertEqual(parse_last_trade('2026-10-29T15:59:48', today), date(2026, 10, 29))
        self.assertEqual(parse_last_trade('Sep 28, 2026', today), date(2026, 9, 28))
        self.assertEqual(parse_last_trade('Sep 28 2026', today), date(2026, 9, 28))

    def test_anything_else_is_none(self):
        from mcp_servers.stock_price_scraper import parse_last_trade
        today = date(2026, 10, 30)
        for text in ('', None, '-', 'n/a', 'Jul 32', 'Feb 30', 'Xyz 12', '2026-13-01', '15 min'):
            self.assertIsNone(parse_last_trade(text, today), text)

    def test_the_parser_carries_the_trade_date(self):
        s = StockPriceScraper()
        with patch('mcp_servers.stock_price_scraper.today_et', return_value=date(2026, 10, 30)):
            self.assertEqual(s._parse_quote_table(_sw_table('14:30:24'), 'RPX', 'V')['trade_date'], '2026-10-30')
            self.assertEqual(s._parse_quote_table(_sw_table('Oct 29'), 'RPX', 'V')['trade_date'], '2026-10-29')
            q = s._parse_quote_table(_sw_table(''), 'RPX', 'V')
            self.assertIsNone(q['trade_date'])
            self.assertEqual(q['date'], '2026-10-30')
            self.assertIsNone(s._parse_quote_table(_sw_table('Jul 32'), 'RPX', 'V')['trade_date'])


class TradeDateStampTests(TestCase):
    TODAY = date(2026, 10, 30)   # a Friday

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.s = StockPriceScraper()
        self.qgr = Company.objects.create(name='Q-Gold', ticker_symbol='QGR',
                                          exchange='tsxv', status='public')

    def quote(self, trade_date):
        return {'ticker': 'QGR', 'close': Decimal('0.19'), 'open': None, 'high': None, 'low': None,
                'volume': 0, 'change': Decimal('0'), 'change_percent': Decimal('0'),
                'last_trade': 'x', 'trade_date': trade_date, 'date': self.TODAY.isoformat(),
                'source': 'Stockwatch'}

    def dates(self):
        return sorted(StockPrice.objects.filter(company=self.qgr).values_list('date', flat=True))

    def test_a_no_trade_day_still_stamps_the_company_price_and_cap(self):
        # Review 2026-10-31: the row is skipped, the company's figure is not.
        q = self.quote('2026-10-29')
        self.qgr.shares_outstanding = 1000
        self.qgr.save(update_fields=['shares_outstanding'])
        with patch.object(self.s, 'fx_to_usd', return_value=Decimal('1')):
            self.assertIsNone(self.s.save_price(self.qgr, q))
        self.assertFalse(MarketData.objects.filter(company=self.qgr, date=self.TODAY).exists())
        self.qgr.refresh_from_db()
        close = Decimal(str(q['close']))
        self.assertEqual(self.qgr.current_price, close)
        self.assertEqual(self.qgr.market_cap_usd, (close * 1000).quantize(Decimal('0.01')))

    def test_yesterdays_last_trade_writes_no_row_today(self):
        from mcp_servers.stock_price_scraper import get_price_quoted
        StockPrice.objects.create(company=self.qgr, date=date(2026, 10, 29), close_price=Decimal('0.19'))
        self.assertIsNone(self.s.save_price(self.qgr, self.quote('2026-10-29')))
        self.assertEqual(self.dates(), [date(2026, 10, 29)])
        self.assertFalse(MarketData.objects.filter(company=self.qgr, date=self.TODAY).exists())
        self.assertEqual(get_price_quoted(self.qgr.id), {'trade_date': '2026-10-29', 'seen': '2026-10-30'})

    def test_an_older_last_trade_with_no_row_stored_writes_nothing_either(self):
        # The past day is the history backfill's: the quote's volume and
        # open-high-low are today's, not that day's.
        self.assertIsNone(self.s.save_price(self.qgr, self.quote('2026-10-27')))
        self.assertEqual(self.dates(), [])

    def test_todays_last_trade_writes_todays_row(self):
        self.assertTrue(self.s.save_price(self.qgr, self.quote('2026-10-30')))
        self.assertEqual(self.dates(), [self.TODAY])
        self.assertTrue(MarketData.objects.filter(company=self.qgr, date=self.TODAY).exists())

    def test_an_unreadable_last_tr_falls_back_to_the_fetch_day(self):
        self.assertTrue(self.s.save_price(self.qgr, self.quote(None)))
        self.assertEqual(self.dates(), [self.TODAY])

    def test_a_trade_date_that_cannot_be_right_is_not_stamped(self):
        # After the fetch day, or a Saturday: the fetch day stands, with a warning.
        with self.assertLogs('mcp_servers.stock_price_scraper', level='WARNING'):
            self.assertTrue(self.s.save_price(self.qgr, self.quote('2026-10-31')))
        self.assertEqual(self.dates(), [self.TODAY])

    def test_a_quote_without_a_trade_date_is_stamped_as_before(self):
        q = self.quote(None)
        del q['trade_date']
        self.assertTrue(self.s.save_price(self.qgr, q))
        self.assertEqual(self.dates(), [self.TODAY])

    def test_the_fetch_counts_a_no_trade_day_as_neither_saved_nor_failed(self):
        with patch('mcp_servers.stock_price_scraper.today_et', return_value=self.TODAY), \
                patch.object(self.s, 'fetch_company_price', return_value=self.quote('2026-10-29')):
            r = self.s.fetch_all_company_prices()
        self.assertEqual((r['successful'], r['failed'], r['skipped'], r['no_trade'], r['success']),
                         (0, 0, 0, 1, True))
        self.assertEqual(self.dates(), [])


class QuotedStaleAlarmTests(TestCase):
    """A name quoted two-sided today but not traded is the market's silence:
    the alarm waits STALE_QUOTED_TRADING_DAYS for it, 3 for everyone else."""
    TODAY = date(2026, 10, 30)   # a Friday

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.thin = Company.objects.create(name='Thin Corp', ticker_symbol='THN',
                                           exchange='tsxv', status='public')

    def stale_ids(self):
        from mcp_servers.stock_price_scraper import find_stale_prices
        return {r['company_id']: r for r in find_stale_prices(today=self.TODAY)}

    def test_a_name_quoted_today_is_not_alarmed_inside_ten_trading_days(self):
        from mcp_servers.stock_price_scraper import record_price_quoted
        StockPrice.objects.create(company=self.thin, date=date(2026, 10, 23), close_price=Decimal('0.10'))
        self.assertIn(self.thin.id, self.stale_ids())             # 5 trading days, no quote recorded
        record_price_quoted(self.thin.id, date(2026, 10, 23), seen=self.TODAY)
        self.assertNotIn(self.thin.id, self.stale_ids())
        # The quote counts on the Saturday the check may run on.
        from mcp_servers.stock_price_scraper import find_stale_prices
        self.assertEqual([r['company_id'] for r in find_stale_prices(today=date(2026, 10, 31))], [])

    def test_a_quote_from_an_earlier_fetch_day_does_not_count(self):
        from mcp_servers.stock_price_scraper import record_price_quoted
        StockPrice.objects.create(company=self.thin, date=date(2026, 10, 23), close_price=Decimal('0.10'))
        record_price_quoted(self.thin.id, date(2026, 10, 23), seen=date(2026, 10, 28))
        rows = self.stale_ids()
        self.assertIn(self.thin.id, rows)
        self.assertIsNone(rows[self.thin.id]['quoted'])

    def test_ten_trading_days_without_a_trade_is_reported_as_quoted(self):
        from mcp_servers.stock_price_scraper import format_price_feed_report, record_price_quoted
        StockPrice.objects.create(company=self.thin, date=date(2026, 10, 16), close_price=Decimal('0.10'))
        record_price_quoted(self.thin.id, date(2026, 10, 16), seen=self.TODAY)
        rows = self.stale_ids()
        self.assertEqual(rows[self.thin.id]['trading_days'], 10)
        self.assertEqual(rows[self.thin.id]['quoted']['trade_date'], '2026-10-16')
        text = format_price_feed_report(list(rows.values()), [])
        self.assertIn('still quoted two-sided on Stockwatch, last trade 2026-10-16', text)
        self.assertIn('10+ while still quoted', text)
