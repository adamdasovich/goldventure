"""
Group H fixes (2026-09-28): weekly report, market data and insiders.

    DB_NAME=goldventure_fix_h ./venv/Scripts/python.exe manage.py test core.tests_fix_h --noinput

Network, SendGrid and Anthropic are mocked throughout.
"""
import json
import tempfile
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest import mock

from asgiref.sync import async_to_sync
from bs4 import BeautifulSoup
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import (
    Company, CompanyPerson, FailedTaskLog, Financing, InsiderCoverageState,
    InsiderFiling, MarketData, NewsArticle, NewsRelease, NewsReleaseFlag,
    NewsScrapeJob, NewsSource, StockPrice,
)


def _company(name='Test Gold Corp', ticker='TGC', exchange='tsxv', **kw):
    kw.setdefault('status', 'public')
    return Company.objects.create(name=name, ticker_symbol=ticker, exchange=exchange, **kw)


def _price(company, day, close, volume=1000, source='Stockwatch', change_percent=0):
    StockPrice.objects.create(company=company, date=day, close_price=Decimal(str(close)),
                              volume=volume, source=source, change_percent=change_percent)


# ---------------------------------------------------------------------------
# Stockwatch quote parsing (b149 volume, b84/b83 feed problems)
# ---------------------------------------------------------------------------

HEADER = ('<tr class="xheader"><th class="light">Sym-X</th><th colspan="5">Bid - Ask</th><th>Last</th>'
          '<th>Chg</th><th>%Ch</th><th>Vol</th><th>$Vol</th><th>#Tr</th><th>Open-Hi-Lo</th>'
          '<th>Year Hi-Lo</th><th>Last Tr</th><th>News</th><th>Delay</th></tr>')

# RPX, as Stockwatch served it on 2026-09-28: ask size 66.5K, volume 506.9K.
RPX_ROW = ('<tr><td class="sym">RPX - V</td><td class="bs">56.0</td><td>0.17</td><td>·</td>'
           '<td>0.18</td><td class="as">66.5</td><td class="UpdL">0.175</td><td class="UpdC">-0.005</td>'
           '<td class="UpdCP">-2.8</td><td class="UpdV">506.9</td><td>78</td><td>219</td>'
           '<td><span>0.18</span>  <span>0.18</span>  <span>0.17</span></td><td>0.27  0.125</td>'
           '<td>14:30:24</td><td>Sep 16</td><td>15 min</td></tr>')
# FFF: the last trade sits 17% under the ask, where the old rule fell through.
FFF_ROW = ('<tr><td class="sym">FFF - C</td><td>22.5</td><td>0.29</td><td>·</td><td>0.35</td>'
           '<td>2.0</td><td>0.29</td><td>+0.105</td><td>56.8</td><td>160.9</td><td>39</td><td>30</td>'
           '<td><span>0.23</span> <span>0.29</span> <span>0.19</span></td><td>0.65  0.17</td>'
           '<td>13:46:21</td><td>Aug 28</td><td>15 min</td></tr>')
GTWO_ROW = ('<tr><td class="sym">GTWO - T</td><td colspan="5">DEFUNCT</td><td>9.68</td><td></td><td></td>'
            '<td></td><td></td><td></td><td></td><td>12.74  2.62</td><td>Jul 30</td><td>Jul 29</td>'
            '<td>15 min</td></tr>')
UE_ROW = ('<tr><td class="sym">UE - C</td><td></td><td></td><td></td><td></td><td></td><td>0.075</td>'
          '<td></td><td></td><td></td><td></td><td></td><td></td><td>0.175  0.065</td><td>May 07</td>'
          '<td>May 08</td><td>15 min</td></tr>')


def _table(row):
    return BeautifulSoup(f'<table class="Quote">{HEADER}{row}</table>', 'html.parser').find('table')


class StockwatchParseTests(TestCase):
    def setUp(self):
        from mcp_servers.stock_price_scraper import StockPriceScraper
        self.scraper = StockPriceScraper()

    def test_volume_is_the_vol_column_not_the_ask_size(self):
        q = self.scraper._parse_quote_table(_table(RPX_ROW), 'RPX')
        self.assertEqual(q['close'], Decimal('0.175'))
        self.assertEqual(q['volume'], 506900)          # the old parse stored 66,500
        self.assertEqual(q['change'], Decimal('-0.005'))
        self.assertEqual(q['change_percent'], Decimal('-2.8'))
        self.assertEqual((q['open'], q['high'], q['low']),
                         (Decimal('0.18'), Decimal('0.18'), Decimal('0.17')))

    def test_last_far_from_the_ask(self):
        q = self.scraper._parse_quote_table(_table(FFF_ROW), 'FFF')
        self.assertEqual(q['close'], Decimal('0.29'))
        self.assertEqual(q['volume'], 160900)

    def test_defunct_symbol_is_no_quote(self):
        self.assertIsNone(self.scraper._parse_quote_table(_table(GTWO_ROW), 'GTWO'))
        self.assertEqual(self.scraper.last_problem[0], 'defunct')

    def test_stale_last_without_bid_ask_is_no_quote(self):
        self.assertIsNone(self.scraper._parse_quote_table(_table(UE_ROW), 'UE'))
        self.assertEqual(self.scraper.last_problem[0], 'no_quote')


# ---------------------------------------------------------------------------
# Feed-break detection (b83, b84)
# ---------------------------------------------------------------------------

class PriceProblemTests(TestCase):
    def setUp(self):
        cache.clear()
        from mcp_servers.stock_price_scraper import StockPriceScraper
        self.scraper = StockPriceScraper()
        self.company = _company('CopperEx', 'CUEX')
        _price(self.company, date(2026, 9, 17), '0.055')

    def test_rejection_is_recorded_with_its_ratio(self):
        from mcp_servers.stock_price_scraper import get_price_problem
        self.assertFalse(self.scraper._is_plausible(self.company, {'close': Decimal('0.55'), 'source': 'Stockwatch'}))
        problem = get_price_problem(self.company.id)
        self.assertEqual(problem['kind'], 'rejected')
        self.assertIn('10.00x', problem['detail'])
        self.assertEqual(problem['days'], 1)

    def test_days_count_distinct_days_only(self):
        from mcp_servers.stock_price_scraper import get_price_problem, record_price_problem
        record_price_problem(self.company.id, 'rejected', 'x', today=date(2026, 9, 21))
        record_price_problem(self.company.id, 'rejected', 'x', today=date(2026, 9, 21))
        record_price_problem(self.company.id, 'rejected', 'x', today=date(2026, 9, 22))
        p = get_price_problem(self.company.id)
        self.assertEqual((p['days'], p['first_seen']), (2, '2026-09-21'))
        record_price_problem(self.company.id, 'defunct', 'y', today=date(2026, 9, 23))
        self.assertEqual(get_price_problem(self.company.id)['days'], 1)

    def test_a_good_quote_clears_the_problem(self):
        from mcp_servers.stock_price_scraper import get_price_problem, record_price_problem
        record_price_problem(self.company.id, 'no_quote', 'x')
        with mock.patch.object(self.scraper, 'fetch_quote_stockwatch',
                               return_value={'close': Decimal('0.06'), 'source': 'Stockwatch'}):
            self.assertIsNotNone(self.scraper.fetch_company_price(self.company))
        self.assertIsNone(get_price_problem(self.company.id))

    def test_a_defunct_miss_is_recorded_by_fetch(self):
        from mcp_servers.stock_price_scraper import get_price_problem

        def defunct(ticker, exchange):
            self.scraper.last_problem = ('defunct', 'Stockwatch marks the symbol DEFUNCT')
            return None
        with mock.patch.object(self.scraper, 'fetch_quote_stockwatch', side_effect=defunct), \
                mock.patch.object(self.scraper, 'fetch_quote_yahoo') as yahoo, \
                mock.patch.object(self.scraper, 'fetch_quote_alpha_vantage', return_value=None):
            self.assertIsNone(self.scraper.fetch_company_price(self.company))
        self.assertEqual(get_price_problem(self.company.id)['kind'], 'defunct')
        # Stockwatch's verdict stands; Yahoo's carried-forward bar is not asked for.
        yahoo.assert_not_called()

    def test_the_first_reason_of_the_day_stands(self):
        from mcp_servers.stock_price_scraper import get_price_problem

        def defunct(ticker, exchange):
            self.scraper.last_problem = ('defunct', 'Stockwatch marks the symbol DEFUNCT')
            return None
        # Stockwatch DEFUNCT, then an Alpha Vantage quote 10x the stored close
        # that the plausibility check rejects: the kind stays 'defunct'.
        av = {'close': Decimal('0.55'), 'source': 'Alpha Vantage'}
        # The scraper reads the exchange's date through today_et (2026-10-14).
        for day in (date(2026, 9, 24), date(2026, 9, 25)):
            with mock.patch('mcp_servers.stock_price_scraper.today_et', return_value=day), \
                    mock.patch.object(self.scraper, 'fetch_quote_stockwatch', side_effect=defunct), \
                    mock.patch.object(self.scraper, 'fetch_quote_yahoo', return_value=None), \
                    mock.patch.object(self.scraper, 'fetch_quote_alpha_vantage', return_value=av):
                self.assertIsNone(self.scraper.fetch_company_price(self.company))
        p = get_price_problem(self.company.id)
        self.assertEqual((p['kind'], p['days'], p['first_seen']), ('defunct', 2, '2026-09-24'))


class StalePriceAlarmTests(TestCase):
    TODAY = date(2026, 9, 28)   # a Monday

    def setUp(self):
        cache.clear()
        self.fresh = _company('Fresh Corp', 'FRS')
        _price(self.fresh, date(2026, 9, 25), '1.00')           # Friday: 1 trading day
        self.stale = _company('G2 Goldfields', 'GTWO', 'tsx')
        _price(self.stale, date(2026, 8, 6), '9.68')
        self.never = _company('Meta Critical', 'MTTA', 'cse')
        # Yahoo feeds the ASX since 2026-10-14, so a halted ASX name (no
        # row: its bar has no volume) is the alarm's to report too.
        self.waratah = _company('Waratah', 'WTM', 'asx')
        _company('Pink Sheet Corp', 'PNKS', 'otc')               # not a feed exchange
        gone = _company('Gone Corp', 'GONE', is_active=False)
        _price(gone, date(2026, 1, 5), '0.10')

    def test_trading_days_since(self):
        from mcp_servers.stock_price_scraper import trading_days_since
        self.assertEqual(trading_days_since(date(2026, 9, 23), self.TODAY), 3)   # Thu, Fri, Mon
        self.assertEqual(trading_days_since(date(2026, 9, 25), self.TODAY), 1)
        self.assertEqual(trading_days_since(date(2026, 9, 28), self.TODAY), 0)
        self.assertEqual(trading_days_since(date(2026, 9, 14), self.TODAY), 10)
        self.assertIsNone(trading_days_since(None, self.TODAY))

    def test_find_stale_prices(self):
        from mcp_servers.stock_price_scraper import find_stale_prices
        rows = find_stale_prices(today=self.TODAY)
        self.assertEqual(sorted(r['company_id'] for r in rows[:2]), sorted([self.never.id, self.waratah.id]))
        g2 = rows[2]
        self.assertEqual((g2['company_id'], g2['last_date'], g2['last_close']),
                         (self.stale.id, '2026-08-06', 9.68))

    def test_emails_only_when_a_company_newly_goes_stale(self):
        from mcp_servers import stock_price_scraper as sps
        with mock.patch.object(sps, '_email_admin', return_value=True) as email:
            first = sps.check_price_feed(today=self.TODAY)
            second = sps.check_price_feed(today=self.TODAY)
            self.assertEqual(email.call_count, 1)
            self.assertIn('G2 Goldfields (TSX:GTWO', email.call_args[0][1])
            self.assertIn('no close ever stored', email.call_args[0][1])
            self.assertIn('Waratah (ASX:WTM', email.call_args[0][1])
            self.assertEqual((first['stale'], len(first['newly_stale']), first['emailed']), (3, 3, True))
            self.assertEqual((second['newly_stale'], second['emailed']), ([], False))
            late = _company('Late Corp', 'LTE')
            _price(late, date(2026, 9, 10), '0.50')
            sps.check_price_feed(today=self.TODAY)
            self.assertEqual(email.call_count, 2)

    def test_a_failed_email_is_retried_next_run(self):
        from mcp_servers import stock_price_scraper as sps
        with mock.patch.object(sps, '_email_admin', return_value=False) as email:
            sps.check_price_feed(today=self.TODAY)
            sps.check_price_feed(today=self.TODAY)
        self.assertEqual(email.call_count, 2)

    def test_email_goes_to_the_alert_recipient_not_the_placeholder(self):
        from mcp_servers import stock_price_scraper as sps
        with mock.patch('core.credential_checks.alert_recipient', return_value=''), \
                mock.patch('core.email_service._get_sendgrid_api_key', return_value='SG.x'):
            self.assertFalse(sps._email_admin('s', 'b'))

    def test_large_moves_carry_the_tmx_split_filing(self):
        from mcp_servers.stock_price_scraper import find_large_moves
        _price(self.fresh, date(2026, 9, 28), '4.00', change_percent=300)
        _price(self.stale, date(2026, 9, 28), '9.70', change_percent=1)
        InsiderFiling.objects.create(company=self.fresh, tmx_transaction_id=1, tmx_type_code=31,
                                     transaction_date=date(2026, 9, 20), amount=-1000)
        moves = find_large_moves()
        self.assertEqual([m['company_id'] for m in moves], [self.fresh.id])
        self.assertEqual(moves[0]['tmx_split_filing'], '2026-09-20')

    def test_a_move_is_mailed_once(self):
        from mcp_servers import stock_price_scraper as sps
        _price(self.fresh, date(2026, 9, 28), '4.00', change_percent=300)
        with mock.patch.object(sps, '_email_admin', return_value=True) as email:
            first = sps.check_price_feed(today=self.TODAY)
            # A second run with no new closes stored reads the same newest day.
            second = sps.check_price_feed(today=self.TODAY)
            self.assertEqual((first['new_large_moves'], second['new_large_moves']), (1, 0))
            self.assertEqual(email.call_count, 1)
            _price(self.fresh, date(2026, 9, 29), '9.00', change_percent=125)
            third = sps.check_price_feed(today=date(2026, 9, 29))
            self.assertEqual((third['new_large_moves'], email.call_count), (1, 2))

    def test_price_task_survives_a_failing_check(self):
        from core.tasks import fetch_stock_prices_task
        result = {'success': True, 'successful': 1, 'failed': 0, 'skipped': 0, 'errors': []}
        with mock.patch('mcp_servers.stock_price_scraper.fetch_and_save_stock_prices', return_value=result), \
                mock.patch('mcp_servers.stock_price_scraper.check_price_feed', side_effect=RuntimeError('boom')):
            out = fetch_stock_prices_task.apply().get()
        self.assertTrue(out['success'])
        self.assertNotIn('price_feed_check', out)

    def test_price_task_retries_once_when_another_fetch_holds_the_lock(self):
        from celery.exceptions import Retry
        from core.tasks import fetch_stock_prices_task
        locked = {'success': False, 'locked': True, 'successful': 0, 'failed': 0, 'skipped': 0, 'errors': []}
        with mock.patch('mcp_servers.stock_price_scraper.fetch_and_save_stock_prices', return_value=locked), \
                mock.patch.object(fetch_stock_prices_task, 'retry', side_effect=Retry('locked')) as retry:
            result = fetch_stock_prices_task.apply()
        self.assertEqual(result.status, 'RETRY')
        # One retry, five minutes out, with a budget that outlasts the lock's TTL;
        # the generic handler must not schedule a second one on top of it.
        self.assertEqual(retry.call_count, 1)
        self.assertEqual(retry.call_args.kwargs, {'countdown': 300, 'max_retries': 4})

    def test_price_task_attaches_the_check(self):
        from core.tasks import fetch_stock_prices_task
        result = {'success': True, 'successful': 1, 'failed': 0, 'skipped': 0, 'errors': []}
        with mock.patch('mcp_servers.stock_price_scraper.fetch_and_save_stock_prices', return_value=result), \
                mock.patch('mcp_servers.stock_price_scraper.check_price_feed', return_value={'stale': 3}):
            out = fetch_stock_prices_task.apply().get()
        self.assertEqual(out['price_feed_check'], {'stale': 3})


# ---------------------------------------------------------------------------
# Industry news scraper (b86, b87)
# ---------------------------------------------------------------------------

class NewsScraperRuleTests(TestCase):
    def test_promotional_titles(self):
        from mcp_servers.news_scraper import is_promotional
        for title in ('Sponsored: Troilus adds scale', 'Sponsored video: Inventus eyes Pardo',
                      'Sponsored Amex bulk sample sets up 2028 mine start', 'JV: Interface pitches IT',
                      'PDAC JV Video: Sun Peak builds', 'London Symposium JV Video: X', 'JV Q&A: Mammoth',
                      'Podcast: Copper tariff decision', 'PDAC Podcast Day 3: Juniors'):
            self.assertTrue(is_promotional(title), title)
        for title in ('Nevada Gold Mines JV: output falls', 'Roundup Video: PJX hunts for source',
                      'Barrick and Newmont extend JV talks', 'Gold: prices rise on Fed'):
            self.assertFalse(is_promotional(title), title)
        self.assertTrue(is_promotional('Troilus adds scale', tags=['News', 'Promoted Content']))
        self.assertTrue(is_promotional('X', url='https://www.northernminer.com/promoted-content/x/1/'))

    def test_tags_drop_the_glued_date(self):
        from mcp_servers.news_scraper import _tags_from_list
        self.assertEqual(_tags_from_list('Latest Videos,News,VideoSeptember 28, 2026'),
                         ['Latest Videos', 'News', 'Video'])

    def test_fit_url(self):
        from mcp_servers.news_scraper import URL_MAX_LENGTH, _fit_url
        self.assertEqual(URL_MAX_LENGTH, 500)  # the column's max_length (migration 0154)
        base = 'https://www.northernminer.com/news/' + 'a' * 420
        self.assertEqual(_fit_url(base), base)
        self.assertEqual(_fit_url(base + '?utm=' + 'x' * 100), base)
        self.assertIsNone(_fit_url(base + 'b' * 100))
        # Resource World's slugs ran past 200 and were skipped (2026-11-30).
        rw = 'https://resourceworld.com/' + 'tudor-gold-drill-results-' * 10
        self.assertGreater(len(rw), 200)
        self.assertEqual(_fit_url(rw), rw)


class NewsScrapeJobTests(TestCase):
    def setUp(self):
        self.source = NewsSource.objects.create(name='The Northern Miner', url='https://www.northernminer.com/')
        self.job = NewsScrapeJob.objects.create(status='pending', is_scheduled=True)

    def _run(self, articles, errors=()):
        from mcp_servers import news_scraper
        results = {'articles': articles, 'sources_processed': 1, 'articles_found': len(articles),
                   'errors': list(errors)}
        # close_old_connections would close the test's transaction; asyncio.run
        # in production has no outer transaction to lose.
        with mock.patch.object(news_scraper, 'scrape_all_sources', mock.AsyncMock(return_value=results)), \
                mock.patch('django.db.close_old_connections'):
            return async_to_sync(news_scraper.run_scrape_job)(job_id=self.job.id)

    def test_the_job_does_not_set_django_up_again(self):
        # A second django.setup() in a Celery child re-runs the logging
        # config, and the new console handler binds to Celery's stderr proxy:
        # that child's lines then reach the log file only (2026-10-09).
        with mock.patch('django.setup') as setup:
            self._run([])
        setup.assert_not_called()

    def test_one_bad_article_no_longer_fails_the_job(self):
        long_url = 'https://www.northernminer.com/news/' + 'x' * 500
        arts = [
            {'source_name': self.source.name, 'title': 'Too long', 'url': long_url},
            {'source_name': self.source.name, 'title': 'Big image', 'url': 'https://www.northernminer.com/a/1/',
             'image_url': 'https://cdn.example.com/' + 'i' * 500 + '.jpg'},
            {'source_name': self.source.name, 'title': 'Sponsored: Trekor ramps up',
             'url': 'https://www.northernminer.com/a/2/'},
            {'source_name': self.source.name, 'title': 'Copper hits a record',
             'url': 'https://www.northernminer.com/a/3/',
             'summary': 'Commodities Markets,NewsSeptember 22, 2026'},
        ]
        out = self._run(arts)
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, 'completed')
        self.assertEqual(out['articles_new'], 3)
        self.assertFalse(NewsArticle.objects.filter(title='Too long').exists())
        self.assertEqual(NewsArticle.objects.get(title='Big image').image_url, '')
        self.assertFalse(NewsArticle.objects.get(title='Sponsored: Trekor ramps up').is_visible)
        copper = NewsArticle.objects.get(title='Copper hits a record')
        self.assertTrue(copper.is_visible)
        self.assertEqual(copper.tags, ['Commodities Markets', 'News'])

    def test_a_failing_insert_is_logged_and_skipped(self):
        from mcp_servers import news_scraper
        arts = [{'source_name': self.source.name, 'title': 'A', 'url': 'https://www.northernminer.com/a/1/'}]
        with mock.patch.object(NewsArticle.objects, 'create', side_effect=ValueError('bad row')):
            out = self._run(arts)
        self.assertEqual(out['articles_new'], 0)
        self.assertTrue(any('bad row' in e for e in out['errors']))
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, 'completed')


class StaleNewsScrapeJobTests(TestCase):
    """A row a stopped worker left pending or running is closed two hours
    after it was created (NewsScrapeJob.close_stale, 2026-11-30)."""

    def _job(self, status, hours_ago):
        job = NewsScrapeJob.objects.create(status=status, is_scheduled=True)
        NewsScrapeJob.objects.filter(id=job.id).update(
            created_at=timezone.now() - timedelta(hours=hours_ago))
        return job

    def test_only_old_unfinished_rows_are_closed(self):
        stale_running = self._job('running', 3)
        stale_pending = self._job('pending', 2.5)
        fresh = self._job('running', 0.5)
        done = self._job('completed', 5)
        self.assertEqual(NewsScrapeJob.close_stale(), 2)
        for job in (stale_running, stale_pending, fresh, done):
            job.refresh_from_db()
        self.assertEqual(stale_running.status, 'failed')
        self.assertIsNotNone(stale_running.completed_at)
        self.assertIn('still running', stale_running.errors[-1])
        self.assertEqual(stale_pending.status, 'failed')
        self.assertEqual(fresh.status, 'running')
        self.assertEqual(done.status, 'completed')
        self.assertEqual(NewsScrapeJob.close_stale(), 0)

    def test_the_cleanup_task_closes_them(self):
        from core.tasks import cleanup_stuck_jobs_task
        job = self._job('running', 3)
        out = cleanup_stuck_jobs_task.apply().get()
        job.refresh_from_db()
        self.assertEqual(job.status, 'failed')
        self.assertEqual(out['news_scrape_jobs_fixed'], 1)

    def test_the_command_is_no_longer_blocked_by_a_dead_row(self):
        dead = self._job('running', 3)
        result = {'status': 'completed', 'sources_processed': 0, 'articles_found': 0,
                  'articles_new': 0, 'errors': []}
        with mock.patch('mcp_servers.news_scraper.run_scrape_job',
                        mock.AsyncMock(return_value=result)) as run:
            call_command('scrape_mining_news', stdout=StringIO())
        run.assert_called_once()
        dead.refresh_from_db()
        self.assertEqual(dead.status, 'failed')

    def test_a_live_row_still_blocks_the_command(self):
        self._job('running', 0.2)
        with mock.patch('mcp_servers.news_scraper.run_scrape_job', mock.AsyncMock()) as run:
            call_command('scrape_mining_news', stdout=StringIO())
        run.assert_not_called()


class RefusedSourceTests(TestCase):
    def test_a_403_source_raises_so_it_is_marked_failed(self):
        from mcp_servers import news_scraper

        class FakeCrawler:
            def __init__(self, config=None):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def arun(self, url, config=None):
                return mock.Mock(success=True, status_code=403, html='<html></html>')

        with mock.patch.object(news_scraper, 'AsyncWebCrawler', FakeCrawler), \
                mock.patch.object(news_scraper, 'is_safe_url', return_value=(True, '')):
            # A source read in the browser: Mining.com, the source this was
            # written for, has been read from its feed since 2026-11-29.
            out = async_to_sync(news_scraper.scrape_all_sources)(
                [{'name': 'Some Miner', 'url': 'https://news.example.com/', 'is_active': True}])
        self.assertEqual(out['articles'], [])
        self.assertTrue(out['errors'][0].startswith('Failed to scrape Some Miner: HTTP 403'))


# ---------------------------------------------------------------------------
# Weekly report (b80, b81, b86 themes, b146, b147, b148, b149 volume)
# ---------------------------------------------------------------------------

WEEK_END = date(2026, 9, 25)   # Friday; the window opens after Friday 2026-09-18


def _release(company, day, title, rtype='other', material=False, url=''):
    return NewsRelease.objects.create(company=company, title=title, release_type=rtype,
                                      release_date=day, is_material=material, url=url or f'https://x/{title[:20]}')


class MoverReleaseTests(TestCase):
    def setUp(self):
        self.co = _company('Vision Lithium', 'VLI')
        for day, close in [(date(2026, 9, 17), 0.10), (date(2026, 9, 18), 0.10), (date(2026, 9, 21), 0.10),
                           (date(2026, 9, 22), 0.15), (date(2026, 9, 23), 0.15), (date(2026, 9, 24), 0.15),
                           (date(2026, 9, 25), 0.15)]:
            _price(self.co, day, close)

    def test_all_types_the_opening_friday_and_the_price_reaction(self):
        from core.reports.weekly_industry import get_mover_releases
        _release(self.co, date(2026, 9, 18), 'Vision Lithium Announces Conference Attendance')
        _release(self.co, date(2026, 9, 22), 'Vision Lithium Options Red Brook Property to Osisko Metals')
        _release(self.co, date(2026, 9, 17), 'Too early')
        rows = get_mover_releases(WEEK_END, [self.co.id])[self.co.id]
        titles = [r['title'] for r in rows]
        self.assertEqual(titles, ['Vision Lithium Options Red Brook Property to Osisko Metals',
                                  'Vision Lithium Announces Conference Attendance'])
        option, conf = rows
        self.assertEqual(option['type_label'], 'Other')
        self.assertEqual(option['day_return_pct'], 50.0)
        self.assertFalse(option['on_opening_day'])
        self.assertTrue(conf['on_opening_day'])

    def test_french_twin_dropped_french_only_kept(self):
        from core.reports.weekly_industry import get_mover_releases
        _release(self.co, date(2026, 9, 22), 'Vision Lithium Announces Drill Results at Sunday Lake')
        _release(self.co, date(2026, 9, 22), 'Vision Lithium annonce des résultats de forage à Sunday Lake')
        _release(self.co, date(2026, 9, 24), 'Vision Lithium annonce la clôture d’un placement privé')
        titles = [r['title'] for r in get_mover_releases(WEEK_END, [self.co.id])[self.co.id]]
        self.assertIn('Vision Lithium Announces Drill Results at Sunday Lake', titles)
        self.assertNotIn('Vision Lithium annonce des résultats de forage à Sunday Lake', titles)
        # French, but with no English copy within a day: kept.
        self.assertIn('Vision Lithium annonce la clôture d’un placement privé', titles)

    def test_english_titles_with_a_french_word_are_not_french(self):
        from core.reports.scoring import looks_french
        self.assertFalse(looks_french('Silver Storm Conducts First Pour of Silver-Gold Doré at La Parrilla'))
        self.assertFalse(looks_french('Generation Mining Receives Credit Approval from EDC and Société Générale'))
        self.assertTrue(looks_french("HARFANG ANNONCE LA CLÔTURE D'UN PLACEMENT PRIVÉ SANS COURTIER"))


class ScoringTests(TestCase):
    def _data(self, material, financings=()):
        mover = {'company_id': 1, 'company_name': 'G', 'ticker': 'GWM', 'weekly_return_pct': 20.0,
                 'avg_weekly_dollar_volume_cad': 1e6, 'market_cap_usd': 1e7}
        return {'stock_movers': [mover], 'material_releases': material,
                'technical_reports': [], 'financings': {'items': list(financings)}}

    def test_financing_catalyst_is_cad_and_dated_by_its_release(self):
        from core.reports.scoring import rank_top_developments
        fin = {'company_id': 1, 'financing_type': 'private_placement', 'amount_raised_usd': 5_000_000,
               'announced_date': '2026-09-23', 'release_date': '2026-09-22', 'currency': 'CAD',
               'is_life': True, 'press_release_url': 'https://x'}
        cat = rank_top_developments(self._data([], [fin]))[0]['catalyst']
        self.assertEqual(cat['title'], 'Private Placement (LIFE): C$5.0M')
        self.assertEqual(cat['date'], '2026-09-22')

    def test_old_snapshot_financing_falls_back(self):
        from core.reports.scoring import rank_top_developments
        fin = {'company_id': 1, 'financing_type': 'bought_deal', 'amount_raised_usd': 2_500_000,
               'announced_date': '2026-09-23'}
        cat = rank_top_developments(self._data([], [fin]))[0]['catalyst']
        self.assertEqual((cat['title'], cat['date']), ('Bought Deal: C$2.5M', '2026-09-23'))

    def test_french_twin_never_becomes_the_catalyst(self):
        from core.reports.scoring import rank_top_developments
        material = [
            {'company_id': 1, 'title': 'RFR annonce des résultats de forage à Kenty', 'release_type': 'drill_results',
             'release_date': '2026-09-22'},
            {'company_id': 1, 'title': 'RFR Reports Drill Results at Kenty', 'release_type': 'drill_results',
             'release_date': '2026-09-22'},
        ]
        cat = rank_top_developments(self._data(material))[0]['catalyst']
        self.assertEqual(cat['title'], 'RFR Reports Drill Results at Kenty')


class NarrativeTests(TestCase):
    def _data(self):
        return {
            'week_ending': '2026-09-25',
            'financings': {'count': 1, 'total_amount_usd': 5e6,
                           'by_commodity': [{'commodity': 'gold', 'count': 1, 'amount_usd': 5e6}]},
            'top_developments': [{
                'company_name': 'Discovery Silver', 'ticker': 'DSV', 'weekly_return_pct': -5.41,
                'start_date': '2026-09-18', 'end_date': '2026-09-25',
                'catalyst': {'kind': 'release', 'title': 'Discovery Named 2026 TSX30',
                             'release_type': 'drill_results', 'date': '2026-09-22', 'url': 'u'},
                'releases_in_window': [{'release_date': '2026-09-22', 'title': 'Discovery Named 2026 TSX30',
                                        'type_label': 'Drill Results', 'day_return_pct': -1.2,
                                        'next_day_return_pct': 0.4, 'on_opening_day': False,
                                        'first_trading_day': '2026-09-22'}],
            }],
        }

    def test_digest_uses_display_words_and_honest_currency(self):
        from core.reports.narrative import _digest_for_prompt
        digest = _digest_for_prompt(self._data())
        dev = digest['top_developments'][0]
        self.assertNotIn('release_type', dev['catalyst'])
        self.assertEqual(dev['catalyst']['type'], 'Drill Results')
        self.assertNotIn('drill_results', json.dumps(digest))
        self.assertEqual(dev['releases_in_window'][0]['day_return_pct'], -1.2)
        self.assertIn('total_amount_cad', digest['financings_summary'])
        self.assertNotIn('usd', json.dumps(digest['financings_summary']))

    def test_prompt_asks_for_timing_not_cause(self):
        from core.reports.narrative import USER_PROMPT_TEMPLATE
        self.assertNotIn('why this company moved', USER_PROMPT_TEMPLATE)
        self.assertNotIn('appears technical', USER_PROMPT_TEMPLATE)
        self.assertIn('Never write that a release caused', USER_PROMPT_TEMPLATE)
        self.assertIn('Listed Issuer Financing Exemption', USER_PROMPT_TEMPLATE)

    @override_settings(ANTHROPIC_API_KEY='sk-test')
    def test_generate_narrative_sends_the_releases(self):
        from core.reports import narrative
        reply = mock.Mock(content=[mock.Mock(type='text', text=json.dumps({
            'executive_summary': 'x', 'development_glosses': [{'rank': 1, 'gloss': 'g'}],
            'theme_note': None, 'filings_note': None}))])
        client = mock.Mock()
        client.messages.create.return_value = reply
        with mock.patch.object(narrative.anthropic, 'Anthropic', return_value=client):
            out = narrative.generate_narrative(self._data())
        self.assertEqual(out['development_glosses'], [{'rank': 1, 'gloss': 'g'}])
        prompt = client.messages.create.call_args.kwargs['messages'][0]['content']
        self.assertIn('releases_in_window', prompt)
        self.assertIn('Discovery Named 2026 TSX30', prompt)

    def _with_uncatalysed_movers(self):
        data = self._data()
        data['top_developments'] += [
            {'company_name': 'Quiet Corp', 'ticker': 'QT', 'weekly_return_pct': 30.0,
             'catalyst': None, 'releases_in_window': []},
            {'company_name': 'Vision Lithium', 'ticker': 'VLI', 'weekly_return_pct': 50.0, 'catalyst': None,
             'releases_in_window': [{'release_date': '2026-09-11', 'type_label': 'Other',
                                     'title': 'Vision Lithium Options Red Brook Property to Osisko Metals',
                                     'on_opening_day': False, 'first_trading_day': '2026-09-11',
                                     'day_return_pct': 0.0, 'next_day_return_pct': 50.0}]},
        ]
        return data

    @override_settings(ANTHROPIC_API_KEY='')
    def test_a_missing_narrative_never_prints_technical(self):
        # render.py falls back to 'move appears technical' for a development
        # with neither a gloss nor a catalyst; the narrative now always
        # supplies one, so the rendered email never says it.
        from core.reports.narrative import NO_RELEASE_GLOSS, attach_narrative
        from core.reports.render import _prepare_template_context
        out = attach_narrative(self._with_uncatalysed_movers())
        html = _prepare_template_context(out)['top_developments_html']
        self.assertNotIn('technical', html)
        self.assertIn(NO_RELEASE_GLOSS, html)
        self.assertIn('Options Red Brook Property to Osisko Metals', html)
        self.assertIn('(2026-09-11); shares +0.0% on 2026-09-11 and +50.0% the session after.', html)
        self.assertIn('Discovery Named 2026 TSX30', html)   # the catalyst line is kept

    @override_settings(ANTHROPIC_API_KEY='sk-test')
    def test_a_skipped_or_failed_gloss_is_filled_in_code(self):
        from core.reports import narrative
        reply = mock.Mock(content=[mock.Mock(type='text', text=json.dumps({
            'executive_summary': 'x',
            'development_glosses': [{'rank': 1, 'gloss': 'g'}, {'rank': 2, 'gloss': ''}],
            'theme_note': None}))])
        client = mock.Mock()
        client.messages.create.return_value = reply
        with mock.patch.object(narrative.anthropic, 'Anthropic', return_value=client):
            glosses = narrative.attach_narrative(self._with_uncatalysed_movers())['narrative']['development_glosses']
        self.assertEqual([g['rank'] for g in glosses], [1, 2, 3])
        self.assertEqual(glosses[0]['gloss'], 'g')
        self.assertEqual(glosses[1]['gloss'], narrative.NO_RELEASE_GLOSS)
        self.assertTrue(glosses[2]['gloss'].startswith('Latest release in the window: "Vision Lithium'))

        client.messages.create.side_effect = RuntimeError('model retired')
        with mock.patch.object(narrative.anthropic, 'Anthropic', return_value=client):
            glosses = narrative.attach_narrative(self._with_uncatalysed_movers())['narrative']['development_glosses']
        self.assertEqual([g['rank'] for g in glosses], [2, 3])   # rank 1 keeps its catalyst line

    def test_opening_day_release_is_qualified(self):
        from core.reports.narrative import fallback_gloss
        text = fallback_gloss({'releases_in_window': [{
            'title': 'Friday Release', 'release_date': '2026-09-18', 'on_opening_day': True,
            'first_trading_day': '2026-09-18', 'day_return_pct': None, 'next_day_return_pct': 12.5}]})
        self.assertEqual(text, 'Latest release in the window: "Friday Release" (2026-09-18), on the opening day, '
                               'so it counts only if issued after that close; shares +12.5% the session after.')


class WeeklyCollectorTests(TestCase):
    def test_financing_items_carry_release_date_currency_and_life(self):
        from core.reports.weekly_industry import get_financings_in_window
        co = _company('Goldwise', 'GWM')
        nr = _release(co, date(2026, 9, 22), 'Goldwise Announces C$5M LIFE Offering', 'financing', True)
        flag = NewsReleaseFlag.objects.create(news_release=nr)
        Financing.objects.create(company=co, financing_type='private_placement', status='announced',
                                 announced_date=date(2026, 9, 23), amount_raised_usd=Decimal('5000000'),
                                 source_news_flag=flag, is_life=True)
        item = get_financings_in_window(WEEK_END)['items'][0]
        self.assertEqual((item['release_date'], item['currency'], item['is_life']), ('2026-09-22', 'CAD', True))

    def test_themes_split_glued_dates_and_skip_hidden_articles(self):
        from core.reports.weekly_industry import _tokens, get_emerging_themes
        self.assertNotIn('investingseptember', _tokens('Stock Markets/InvestingSeptember 22, 2026'))
        self.assertIn('investing', _tokens('Stock Markets/InvestingSeptember 22, 2026'))
        self.assertNotIn('september', _tokens('September rally'))
        src = NewsSource.objects.create(name='TNM', url='https://tnm.example.com/')
        when = timezone.make_aware(datetime(2026, 9, 23, 12))
        for i in range(4):
            NewsArticle.objects.create(title=f'Sponsored: promo {i}', url=f'https://tnm.example.com/s{i}',
                                       source=src, published_at=when, is_visible=False)
            NewsArticle.objects.create(title=f'Tungsten squeeze deepens {i}', url=f'https://tnm.example.com/t{i}',
                                       source=src, published_at=when)
        tokens = [t['token'] for t in get_emerging_themes(WEEK_END)]
        self.assertIn('tungsten', tokens)
        self.assertNotIn('sponsored', tokens)

    def test_volume_multiple_ignores_zero_volume_days(self):
        from core.reports.weekly_industry import get_breadth
        co = _company('Volume Corp', 'VOL')
        day = date(2026, 8, 17)
        n = 0
        while day <= WEEK_END:
            if day.weekday() < 5:
                # Pre-fix rows reset to zero, then real volume from 2026-09-08.
                vol = 0 if day < date(2026, 9, 8) else (3000 if day > date(2026, 9, 18) else 1000)
                _price(co, day, '1.00' if day <= date(2026, 9, 18) else '1.10', volume=vol)
                n += 1
            day += timedelta(days=1)
        ret = get_breadth(WEEK_END)['returns'][str(co.id)]
        self.assertEqual(ret['vol_multiple'], 3.0)

    def test_volume_multiple_needs_five_baseline_days(self):
        from core.reports.weekly_industry import get_breadth
        co = _company('Thin Corp', 'THN')
        for d, v in [(date(2026, 9, 14), 0), (date(2026, 9, 15), 1000), (date(2026, 9, 18), 1000),
                     (date(2026, 9, 22), 5000), (date(2026, 9, 25), 5000)]:
            _price(co, d, '1.00' if d <= date(2026, 9, 18) else '1.20', volume=v)
        self.assertIsNone(get_breadth(WEEK_END)['returns'][str(co.id)]['vol_multiple'])


# ---------------------------------------------------------------------------
# Unusual activity (b149)
# ---------------------------------------------------------------------------

class UnusualActivityTests(TestCase):
    def setUp(self):
        cache.clear()
        self.co = _company('Spike Corp', 'SPK')
        today = timezone.now().date()
        self.spike_day = None
        day, rows = today - timedelta(days=60), []
        while day <= today:
            if day.weekday() < 5:
                rows.append(day)
            day += timedelta(days=1)
        self.spike_day = rows[-5]
        for d in rows:
            _price(self.co, d, '1.00', volume=10000 if d == self.spike_day else 1000)

    def _tool(self):
        from mcp_servers.insights_tools import InsightsToolsServer
        with mock.patch.object(InsightsToolsServer, '_resolve_company', return_value=self.co):
            return InsightsToolsServer()._unusual_activity({'company_name': 'Spike Corp'})

    def _view(self):
        from rest_framework.test import APIRequestFactory
        from core.views.investor_tools import unusual_activity
        cache.clear()
        req = APIRequestFactory().get('/api/tools/unusual-activity/', {'company_id': self.co.id})
        return unusual_activity(req).data

    def test_a_routine_release_does_not_explain_a_spike(self):
        _release(self.co, self.spike_day, 'Spike Corp to Present at Conference', 'corporate', False)
        self.assertEqual(self._tool()['unexplained_count'], 1)
        self.assertEqual(self._view()['summary']['unexplained_days'], 1)

    def test_a_material_release_does(self):
        _release(self.co, self.spike_day, 'Spike Corp Intersects 20 m of 5 g/t', 'drill_results', True)
        self.assertEqual(self._tool()['unexplained_count'], 0)
        self.assertEqual(self._view()['summary']['unexplained_days'], 0)


# ---------------------------------------------------------------------------
# Insider conviction (b85) and TMX codes (b150)
# ---------------------------------------------------------------------------

class InsiderConvictionTests(TestCase):
    def test_first_name_drops_punctuation(self):
        from core.insider_conviction import _first_name
        self.assertEqual(_first_name('Johnson, Blayne, Barry'), 'blayne')
        self.assertEqual(_first_name('Schultz, Blair'), 'blair')
        self.assertEqual(_first_name('B. Schultz'), 'b')

    def test_nicknames_agree(self):
        from core.insider_conviction import _first_names_agree
        self.assertTrue(_first_names_agree('rob', 'robert'))
        self.assertTrue(_first_names_agree('bill', 'william'))
        self.assertFalse(_first_names_agree('robert', 'richard'))

    def test_ceo_from_the_scraped_team_counts(self):
        from core.insider_conviction import compute_conviction
        co = _company('Anthony Gold', 'ANT')
        CompanyPerson.objects.create(company=co, full_name='Todd Anthony', role_type='board_director',
                                     title='President, CEO & Director')
        CompanyPerson.objects.create(company=co, full_name='Jane Roe', role_type='executive',
                                     title='VP Exploration')
        InsiderFiling.objects.create(
            company=co, tmx_transaction_id=10, insider_number='A1', insider_name='Anthony, Todd',
            relationship='Senior Officer of Issuer', transaction_date=date(2026, 9, 10),
            tmx_type_code=1, category='open_market', security_designation='Common Shares',
            amount=Decimal('10000'), unit_price=Decimal('0.50'), price_currency='CAD',
            market_value=Decimal('5000'))
        result = compute_conviction(co, today=date(2026, 9, 28))
        self.assertEqual(result['components']['executive'], 15)

    def test_a_non_executive_does_not(self):
        from core.insider_conviction import _is_executive
        co = _company('Roe Gold', 'ROE')
        CompanyPerson.objects.create(company=co, full_name='Jane Roe', role_type='executive',
                                     title='VP Exploration')
        self.assertFalse(_is_executive('Roe, Jane', co))

    def test_a_former_ceo_does_not(self):
        from core.insider_conviction import _is_executive
        co = _company('Past Gold', 'PST')
        CompanyPerson.objects.create(company=co, full_name='John Past', role_type='board_director',
                                     title='Director; former CEO of Barrick Gold')
        CompanyPerson.objects.create(company=co, full_name='Ann Now', role_type='executive',
                                     title='Interim Chief Executive Officer')
        self.assertFalse(_is_executive('Past, John', co))
        self.assertTrue(_is_executive('Now, Ann', co))


class TmxCodeTests(TestCase):
    def test_split_short_sale_and_property_codes(self):
        from mcp_servers.tmx_insider_client import normalise_row
        base = {'transactionid': 1, 'date': '2026-07-29', 'amount': -1000}
        self.assertEqual(normalise_row({**base, 'transactionTypeCode': 31})['category'], 'corporate')
        self.assertEqual(normalise_row({**base, 'transactionTypeCode': 33})['category'], 'open_market')
        self.assertEqual(normalise_row({**base, 'transactionTypeCode': 11})['category'], 'compensation')
        self.assertEqual(normalise_row({**base, 'transactionTypeCode': 99})['category'], 'other')


# ---------------------------------------------------------------------------
# Remediation commands
# ---------------------------------------------------------------------------

class CommandTestBase(TestCase):
    def setUp(self):
        cache.clear()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.settings_ctx = override_settings(BASE_DIR=Path(self._tmp.name))
        self.settings_ctx.enable()
        self.addCleanup(self.settings_ctx.disable)

    def run_cmd(self, *args):
        out = StringIO()
        call_command(*args, stdout=out)
        return out.getvalue()

    def backups(self, prefix):
        return sorted((Path(self._tmp.name) / 'data_backups').glob(f'{prefix}-*.json'))


class AuditCompanyRecordsTests(CommandTestBase):
    def setUp(self):
        super().setUp()
        self.g2 = _company('G2 Goldfields Inc.', 'GTWO', 'tsx')
        _price(self.g2, date(2026, 8, 6), '9.68')
        _release(self.g2, date(2026, 7, 29), 'G2 Goldfields Announces Completion of Arrangement with OMAI')
        self.rpx = _company('Red Pine Exploration', 'RPX')
        _price(self.rpx, timezone.localdate(), '0.18')
        _release(self.rpx, timezone.localdate() - timedelta(days=200), 'Red Pine Announces Name Change to RPX Gold')
        self.om1 = _company('Omega Pacific Resources Inc', 'OMGA', 'tsxv')
        self.om2 = _company('Omega Pacific Resources', 'OMGA', 'cse')
        InsiderCoverageState.objects.create(company=self.om1, tmx_symbol='OMGA:CNX', status='covered')

    def test_report_sections(self):
        out = self.run_cmd('audit_company_records')
        self.assertIn('G2 Goldfields Inc. (TSX:GTWO): last close 9.68 on 2026-08-06', out)
        self.assertIn('Completion of Arrangement', out)
        self.assertIn('Red Pine Announces Name Change to RPX Gold', out)
        self.assertIn(f'#{self.om1.id} Omega Pacific Resources Inc', out)
        self.assertIn('TMX matched OMGA:CNX (suggests cse)', out)

    def test_changes_are_dry_run_by_default(self):
        out = self.run_cmd('audit_company_records', '--no-report', '--deactivate', str(self.g2.id))
        self.assertIn('would be made', out)
        self.g2.refresh_from_db()
        self.assertTrue(self.g2.is_active)
        self.assertEqual(self.backups('audit_company_records'), [])

    def test_apply_backs_up_then_writes(self):
        self.run_cmd('audit_company_records', '--no-report', '--apply',
                     '--deactivate', str(self.g2.id),
                     '--rename', str(self.rpx.id), 'RPX Gold Inc.',
                     '--set-exchange', str(self.om1.id), 'cse')
        self.g2.refresh_from_db()
        self.rpx.refresh_from_db()
        self.om1.refresh_from_db()
        self.assertFalse(self.g2.is_active)
        self.assertEqual((self.rpx.name, self.rpx.former_names), ('RPX Gold Inc.', 'Red Pine Exploration'))
        self.assertEqual(self.om1.exchange, 'cse')
        [backup] = self.backups('audit_company_records')
        rows = json.loads(backup.read_text(encoding='utf-8'))
        self.assertEqual({(r['company_id'], r['field']) for r in rows},
                         {(self.g2.id, 'is_active'), (self.rpx.id, 'name'), (self.om1.id, 'exchange')})

    def test_bad_exchange_is_refused(self):
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            self.run_cmd('audit_company_records', '--no-report', '--set-exchange', str(self.om1.id), 'moon')


class AdjustPriceHistoryTests(CommandTestBase):
    def setUp(self):
        super().setUp()
        self.co = _company('CopperEx', 'CUEX', current_price=Decimal('0.055'))
        for d in (date(2026, 9, 16), date(2026, 9, 17)):
            _price(self.co, d, '0.055', volume=100000)
            MarketData.objects.create(company=self.co, date=d, open_price=Decimal('0.055'),
                                      high_price=Decimal('0.055'), low_price=Decimal('0.055'),
                                      close_price=Decimal('0.055'), volume=100000, source='Stockwatch')
        _price(self.co, date(2026, 9, 18), '0.055', volume=0)   # a frozen post-change print

    def _args(self, *extra):
        return ('adjust_price_history', '--company', str(self.co.id), '--ratio', '10',
                '--through', '2026-09-17', *extra)

    def test_dry_run_changes_nothing(self):
        out = self.run_cmd(*self._args())
        self.assertIn('StockPrice: 2 row(s) to adjust', out)
        self.assertEqual(StockPrice.objects.get(company=self.co, date=date(2026, 9, 17)).close_price,
                         Decimal('0.055'))

    def test_apply_adjusts_once(self):
        self.run_cmd(*self._args('--delete-from', '2026-09-18', '--apply'))
        sp = StockPrice.objects.get(company=self.co, date=date(2026, 9, 17))
        md = MarketData.objects.get(company=self.co, date=date(2026, 9, 17))
        self.assertEqual((sp.close_price, sp.volume), (Decimal('0.55'), 10000))
        self.assertEqual((md.close_price, md.volume), (Decimal('0.55'), 10000))
        self.assertIn('(split-adj 10:1 to 2026-09-17)', sp.source)
        self.assertFalse(StockPrice.objects.filter(company=self.co, date=date(2026, 9, 18)).exists())
        self.co.refresh_from_db()
        self.assertEqual(self.co.current_price, Decimal('0.55'))
        self.assertEqual(len(self.backups('adjust_price_history')), 1)
        out = self.run_cmd(*self._args('--apply'))
        self.assertIn('Nothing to change', out)
        sp.refresh_from_db()
        self.assertEqual(sp.close_price, Decimal('0.55'))

    def test_the_quote_is_plausible_after_adjustment(self):
        from mcp_servers.stock_price_scraper import StockPriceScraper
        self.run_cmd(*self._args('--delete-from', '2026-09-18', '--apply'))
        self.assertTrue(StockPriceScraper()._is_plausible(self.co, {'close': Decimal('0.55')}))


class HidePromotedNewsTests(CommandTestBase):
    def setUp(self):
        super().setUp()
        src = NewsSource.objects.create(name='TNM', url='https://tnm.example.com/')
        self.promo = NewsArticle.objects.create(title='Sponsored: Troilus adds scale', url='https://tnm.example.com/1',
                                                source=src)
        self.jv = NewsArticle.objects.create(title='Troilus update', url='https://tnm.example.com/2', source=src,
                                             summary='Latest Videos,News,Promoted Content,VideoSeptember 4, 2026')
        self.news = NewsArticle.objects.create(title='Copper record', url='https://tnm.example.com/3', source=src)

    def test_dry_run_apply_and_restore(self):
        out = self.run_cmd('hide_promoted_news_articles')
        self.assertIn('2 visible article(s)', out)
        self.assertTrue(NewsArticle.objects.get(id=self.promo.id).is_visible)
        self.run_cmd('hide_promoted_news_articles', '--apply')
        self.assertEqual(set(NewsArticle.objects.filter(is_visible=False).values_list('id', flat=True)),
                         {self.promo.id, self.jv.id})
        [backup] = self.backups('hide_promoted_news_articles')
        self.run_cmd('hide_promoted_news_articles', '--restore', str(backup), '--apply')
        self.assertEqual(NewsArticle.objects.filter(is_visible=False).count(), 0)


class ResolveFailedTasksTests(CommandTestBase):
    def test_marks_only_the_named_pending_rows(self):
        for i, (task, exc) in enumerate([('core.tasks.scrape_mining_news_task', 'DataError'),
                                         ('core.tasks.scrape_mining_news_task', 'InterfaceError'),
                                         ('core.tasks.scrape_mining_news_task', 'KeyError'),
                                         ('core.tasks.other_task', 'DataError')]):
            FailedTaskLog.objects.create(task_name=task, task_id=f't{i}', exception_type=exc,
                                         exception_message='m', traceback='tb')
        out = self.run_cmd('resolve_failed_tasks')
        self.assertIn('2 pending row(s)', out)
        self.assertEqual(FailedTaskLog.objects.filter(status='pending').count(), 4)
        self.run_cmd('resolve_failed_tasks', '--apply')
        self.assertEqual(set(FailedTaskLog.objects.filter(status='ignored').values_list('task_id', flat=True)),
                         {'t0', 't1'})
        backups = self.backups('resolve_failed_tasks')
        self.assertEqual(len(backups), 1)
        rows = json.loads(Path(backups[0]).read_text(encoding='utf-8'))['rows']
        self.assertEqual({(r['status'], r['review_notes'], r['reviewed_at']) for r in rows},
                         {('pending', '', None)})


class ResetStockwatchVolumeTests(CommandTestBase):
    def test_zeroes_only_stockwatch_rows_before_the_date(self):
        co = _company('Vol Corp', 'VLC')
        _price(co, date(2026, 9, 25), '1', volume=6000)
        _price(co, date(2026, 9, 24), '1', volume=500, source='Stockwatch (split-adj 10:1)')
        _price(co, date(2026, 9, 23), '1', volume=7000, source='Alpha Vantage')
        _price(co, date(2026, 9, 29), '1', volume=506900)
        self.run_cmd('reset_stockwatch_volume', '--before', '2026-09-29')
        self.assertEqual(StockPrice.objects.filter(company=co, volume=0).count(), 0)
        self.run_cmd('reset_stockwatch_volume', '--before', '2026-09-29', '--apply')
        vols = dict(StockPrice.objects.filter(company=co).values_list('date', 'volume'))
        self.assertEqual(vols, {date(2026, 9, 25): 0, date(2026, 9, 24): 0,
                                date(2026, 9, 23): 7000, date(2026, 9, 29): 506900})
