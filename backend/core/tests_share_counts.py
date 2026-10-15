"""
Share counts from the exchange (2026-10-14): the TMX quote parse, the
change rules, and the weekly refresh's writes and provenance.

The TMX payloads are cut down from real answers for CUAU:CNX, GENM and
CUEX on 2026-10-14.
"""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

from core.models import Company, InsiderCoverageState, StockPrice
from core.tasks_share_counts import classify, format_report, refresh_share_counts
from mcp_servers.tmx_insider_client import TMXInsiderError, fetch_share_count


def tmx_quote(symbol, shares, price, listed=None, name='X Corp'):
    return {'data': {'getQuoteBySymbol': {
        'symbol': symbol, 'name': name, 'price': price,
        'shareOutStanding': listed or shares, 'totalSharesOutStanding': shares,
        'MarketCapAllClasses': shares * price, 'exchangeName': 'TSX Venture Exchange'}}}


TMX_404 = {'errors': [{'message': "Sorry, we couldn't find any results for \"ZZZZ\". Please try again.",
                       'code': '404'}], 'data': {'getQuoteBySymbol': None}}


class FakeSession:
    def __init__(self, answers):
        self.answers = answers      # symbol -> payload | Exception | int status
        self.calls = []

    def post(self, url, json=None, headers=None, timeout=None):
        symbol = json['variables']['symbol']
        self.calls.append(symbol)
        answer = self.answers.get(symbol, TMX_404)
        if isinstance(answer, Exception):
            raise answer
        resp = FakeResponse(answer)
        if isinstance(answer, int):
            resp = FakeResponse({}, answer)
        return resp


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        return self.payload


class FetchShareCountTests(SimpleTestCase):
    def test_total_shares_and_price_are_read(self):
        s = FakeSession({'CUAU:CNX': tmx_quote('CUAU:CNX', 78_200_058, 1.6, name='Forte Minerals Corp.')})
        q = fetch_share_count('CUAU:CNX', session=s)
        self.assertEqual((q['shares'], q['price'], q['name']), (78_200_058, Decimal('1.6'), 'Forte Minerals Corp.'))

    def test_all_classes_count_wins_over_the_quoted_class(self):
        # Goldgroup: 158M of the quoted class, 169M in all.
        s = FakeSession({'GORO': tmx_quote('GORO', 169_026_945, 4.59, listed=158_159_598)})
        q = fetch_share_count('GORO', session=s)
        self.assertEqual((q['shares'], q['listed_shares']), (169_026_945, 158_159_598))

    def test_unknown_symbol_is_none_not_an_error(self):
        self.assertIsNone(fetch_share_count('ZZZZ', session=FakeSession({})))

    def test_transport_and_protocol_problems_raise(self):
        import requests
        with self.assertRaises(TMXInsiderError):
            fetch_share_count('GENM', session=FakeSession({'GENM': requests.ConnectionError('down')}))
        with self.assertRaises(TMXInsiderError):
            fetch_share_count('GENM', session=FakeSession({'GENM': 503}))
        other = {'errors': [{'message': 'Internal error'}], 'data': {'getQuoteBySymbol': None}}
        with self.assertRaises(TMXInsiderError):
            fetch_share_count('GENM', session=FakeSession({'GENM': other}))


class ClassifyTests(SimpleTestCase):
    def test_plain_cases(self):
        self.assertEqual(classify(None, 100, None, None)[0], 'filled')
        self.assertEqual(classify(100, 100, None, None)[0], 'unchanged')
        self.assertEqual(classify(322_722_573, 340_000_000, None, None), ('updated', '+5.4%'))
        self.assertEqual(classify(322_722_573, 697_840_243, None, None)[0], 'large_rise')

    def test_a_consolidation_is_told_from_a_plain_drop_by_the_price(self):
        # CopperEx 10:1: 31.8M -> 3.18M; the exchange prints 0.45, our feed
        # last stored 0.045 before the consolidation.
        kind, note = classify(31_833_014, 3_183_301, Decimal('0.45'), Decimal('0.045'))
        self.assertEqual(kind, 'consolidation')
        self.assertIn('10.0:1', note)
        self.assertIn('adjust_price_history', note)
        # Same count change with the feed already on the new price: just a drop to look at.
        self.assertEqual(classify(31_833_014, 3_183_301, Decimal('0.45'), Decimal('0.45'))[0], 'large_drop')
        self.assertEqual(classify(31_833_014, 3_183_301, None, Decimal('0.045'))[0], 'large_drop')


class RefreshTests(TestCase):
    def setUp(self):
        self.genm = Company.objects.create(name='Generation Mining', ticker_symbol='GENM', exchange='tsx',
                                           status='public', shares_outstanding=322_722_573)
        self.cuau = Company.objects.create(name='Forte Minerals', ticker_symbol='CUAU', exchange='cse',
                                           status='public', shares_outstanding=78_200_058)
        self.cuex = Company.objects.create(name='CopperEx', ticker_symbol='CUEX', exchange='tsxv',
                                           status='public', shares_outstanding=31_833_014)
        StockPrice.objects.create(company=self.cuex, date=date(2026, 9, 17), close_price=Decimal('0.045'))
        self.private = Company.objects.create(name='Private Co', ticker_symbol='', exchange='', status='private')
        self.answers = {
            'GENM': tmx_quote('GENM', 697_840_243, 0.46),
            'CUAU:CNX': tmx_quote('CUAU:CNX', 78_200_058, 1.6),
            'CUEX': tmx_quote('CUEX', 3_183_301, 0.45),
        }

    def run_refresh(self, apply=False, answers=None, **kw):
        session = FakeSession(answers if answers is not None else self.answers)
        with patch('core.tasks_share_counts.today_et', return_value=date(2026, 10, 18)):
            report = refresh_share_counts(apply=apply, delay=0, session=session, **kw)
        return report, session

    def test_dry_run_reports_and_writes_nothing(self):
        report, session = self.run_refresh()
        self.assertEqual((report['checked'], report['unchanged'], report['flagged']), (3, 1, 2))
        kinds = {c['ticker']: c['kind'] for c in report['changes']}
        self.assertEqual(kinds, {'GENM': 'large_rise', 'CUEX': 'consolidation'})
        self.genm.refresh_from_db()
        self.assertEqual(self.genm.shares_outstanding, 322_722_573)
        self.assertEqual(self.genm.shares_outstanding_source, '')
        # CSE symbols go to TMX with the :CNX suffix first.
        self.assertIn('CUAU:CNX', session.calls)
        self.assertNotIn('', session.calls)
        text = format_report(report)
        self.assertIn('dry run', text)
        self.assertIn('Needs a look', text)
        self.assertIn('10.0:1 consolidation', text)

    def test_apply_writes_the_count_with_its_provenance(self):
        report, _ = self.run_refresh(apply=True)
        for c in (self.genm, self.cuau, self.cuex):
            c.refresh_from_db()
        self.assertEqual(self.genm.shares_outstanding, 697_840_243)
        self.assertEqual(self.cuex.shares_outstanding, 3_183_301)
        # An unchanged count still gets today's confirmation stamped.
        self.assertEqual(self.cuau.shares_outstanding, 78_200_058)
        self.assertEqual((self.cuau.shares_outstanding_source, self.cuau.shares_outstanding_as_of),
                         ('tmx', date(2026, 10, 18)))
        self.assertEqual(self.genm.shares_outstanding_source, 'tmx')

    def test_a_recent_admin_count_outranks_the_exchange(self):
        # Strikepoint: TMX lagged the receipt conversion; the hand-set
        # 102.2M must survive the Saturday refresh, for a month.
        skp = Company.objects.create(name='Strikepoint', ticker_symbol='SKP', exchange='tsxv', status='public',
                                     shares_outstanding=102_239_241, shares_outstanding_source='admin',
                                     shares_outstanding_as_of=date(2026, 10, 15))
        answers = {'SKP': tmx_quote('SKP', 7_239_241, 1.7)}
        report, _ = self.run_refresh(apply=True, answers=answers, company_ids=[skp.id])
        skp.refresh_from_db()
        self.assertEqual((skp.shares_outstanding, skp.shares_outstanding_source), (102_239_241, 'admin'))
        self.assertEqual(report['held'], 1)
        self.assertEqual(report['changes'][0]['kind'], 'held')
        self.assertIn('held (admin count kept)', format_report(report))
        # A month on, the exchange's figure resumes.
        skp.shares_outstanding_as_of = date(2026, 9, 1)
        skp.save(update_fields=['shares_outstanding_as_of'])
        report, _ = self.run_refresh(apply=True, answers=answers, company_ids=[skp.id])
        skp.refresh_from_db()
        self.assertEqual((skp.shares_outstanding, skp.shares_outstanding_source), (7_239_241, 'tmx'))

    def test_the_insider_feeds_symbol_override_is_honoured(self):
        InsiderCoverageState.objects.create(company=self.genm, symbol_override='GENM.A')
        answers = dict(self.answers, **{'GENM.A': tmx_quote('GENM.A', 500, 1.0)})
        report, session = self.run_refresh(answers=answers, company_ids=[self.genm.id])
        self.assertEqual(session.calls, ['GENM.A'])
        self.assertEqual(report['changes'][0]['new'], 500)

    def test_a_name_tmx_does_not_know_is_reported_not_guessed(self):
        report, _ = self.run_refresh(answers={}, company_ids=[self.genm.id])
        self.assertEqual(report['no_data'], ['GENM (tsx)'])
        self.assertEqual(report['changes'], [])

    def test_five_errors_in_a_row_stop_the_run(self):
        import requests
        down = {t: requests.ConnectionError('down') for t in ('GENM', 'CUAU:CNX', 'CUAU', 'CUEX')}
        for i in range(3):
            Company.objects.create(name=f'More {i}', ticker_symbol=f'MR{i}', exchange='tsxv', status='public')
            down[f'MR{i}'] = requests.ConnectionError('down')
        report, session = self.run_refresh(answers=down)
        self.assertTrue(report['stopped'])
        self.assertEqual(len(report['errors']), 5)
        self.assertLess(report['checked'], 6)

    def test_foreign_listings_come_from_yahoo(self):
        dc = Company.objects.create(name='Dakota Gold', ticker_symbol='DC', exchange='nyse_american',
                                    status='public', shares_outstanding=134_172_991)
        with patch('mcp_servers.yahoo_quotes.YahooQuoteClient.quote',
                   return_value=(134_500_000, 700_000_000, 'USD', 5.24)) as quote:
            report, session = self.run_refresh(apply=True, company_ids=[dc.id])
        quote.assert_called_once_with('DC')
        self.assertEqual(session.calls, [])
        dc.refresh_from_db()
        self.assertEqual((dc.shares_outstanding, dc.shares_outstanding_source), (134_500_000, 'yahoo'))
        self.assertEqual(report['updated'], 1)
