"""
Share counts from the exchange (2026-10-14): the TMX quote parse, the
change rules, the issuer-name guard, the admin hold, the lock, and the
weekly refresh's writes and provenance.

The TMX payloads are cut down from real answers for CUAU:CNX, GENM and
CUEX on 2026-10-14.
"""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase

from core.models import Company, InsiderCoverageState, StockPrice
from core.tasks_share_counts import (LOCK_KEY, admin_count_holds, classify, format_report,
                                     names_agree, refresh_share_counts)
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
        if isinstance(answer, int):
            return FakeResponse({}, answer)
        return FakeResponse(answer)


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


class NamesAgreeTests(SimpleTestCase):
    def test_same_company_in_different_spellings(self):
        for ours, theirs in [
            ('Strike Point Gold', 'Strikepoint Gold Inc.'),
            ('CopperEx', 'CopperEx Resources Corporation'),
            ('Meta Critical Minerals Inc.', 'Meta Critical Minerals Inc Com'),
            ('Q-Gold', 'Q-Gold Resources Ltd.'),
            ('Metals Group', 'Metals Group Inc'),
            ('Bunker Hill Mining Corp.', 'Bunker Hill Mining Corp.'),
            ('Awalé Resources', 'Awale Resources Limited'),
            ('Ørsted Minerals', 'Orsted Minerals Inc'),
            ('Gold-Bull Resources', 'Gold Bull Resources Ltd.'),
            ('Q-Gold', 'Q-Gold Resources Ltd.'),
            ('Generation Mining', ''),
        ]:
            self.assertTrue(names_agree(ours, theirs), (ours, theirs))

    def test_another_issuer_under_the_symbol(self):
        for ours, theirs in [
            ('Laiva Gold', 'Edgemont Gold Corp.'),
            ('Generation Mining', 'X Corp'),
            ('Silver Spruce Resources', 'Aurora Copper Ltd.'),
            ('West Mining Corp', 'Western Copper and Gold'),       # a four-letter prefix is not a match
            ('Gold Resources Corp', 'Gold Mining Inc'),             # all generic: word for word or nothing
            ('Q-Gold', 'Gold Mountain Mining Corp'),                # 'qgold' is the distinctive word
        ]:
            self.assertFalse(names_agree(ours, theirs), (ours, theirs))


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
        cache.clear()
        self.genm = Company.objects.create(name='Generation Mining', ticker_symbol='GENM', exchange='tsx',
                                           status='public', shares_outstanding=322_722_573)
        self.cuau = Company.objects.create(name='Forte Minerals', ticker_symbol='CUAU', exchange='cse',
                                           status='public', shares_outstanding=78_200_058)
        self.cuex = Company.objects.create(name='CopperEx', ticker_symbol='CUEX', exchange='tsxv',
                                           status='public', shares_outstanding=31_833_014)
        StockPrice.objects.create(company=self.cuex, date=date(2026, 9, 17), close_price=Decimal('0.045'))
        self.private = Company.objects.create(name='Private Co', ticker_symbol='', exchange='', status='private')
        self.answers = {
            'GENM': tmx_quote('GENM', 697_840_243, 0.46, name='Generation Mining Limited'),
            'CUAU:CNX': tmx_quote('CUAU:CNX', 78_200_058, 1.6, name='Forte Minerals Corp.'),
            'CUEX': tmx_quote('CUEX', 3_183_301, 0.45, name='CopperEx Resources Corporation'),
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

    def test_another_issuers_count_is_refused_by_name(self):
        # The symbol fell through to the other venue's spelling and found a
        # different company there.
        answers = {'GENM:CNX': tmx_quote('GENM:CNX', 48_000_000, 0.1, name='Genmark Diagnostics Corp.')}
        report, session = self.run_refresh(apply=True, answers=answers, company_ids=[self.genm.id])
        self.assertEqual(session.calls, ['GENM', 'GENM:CNX'])
        self.assertEqual(len(report['mismatch']), 1)
        self.assertIn('Genmark Diagnostics', report['mismatch'][0])
        self.assertEqual(report['changes'], [])
        self.genm.refresh_from_db()
        self.assertEqual(self.genm.shares_outstanding, 322_722_573)
        self.assertIn('Name mismatches', format_report(report))

    def test_the_legal_and_former_names_count_too(self):
        # Eastplats is 'Eastern Platinum Limited' on the exchange.
        elr = Company.objects.create(name='Eastplats', legal_name='Eastern Platinum Limited',
                                     ticker_symbol='ELR', exchange='tsx', status='public',
                                     shares_outstanding=205_991_426)
        answers = {'ELR': tmx_quote('ELR', 205_991_426, 0.275, name='Eastern Platinum Limited')}
        report, _ = self.run_refresh(answers=answers, company_ids=[elr.id])
        self.assertEqual((report['mismatch'], report['unchanged']), ([], 1))
        # A company renamed here keeps matching the exchange's old name.
        grg = Company.objects.create(name='GRG Resources Corp.', former_names='Golden Arrow Resources Corp.',
                                     ticker_symbol='GRG', exchange='tsxv', status='public',
                                     shares_outstanding=169_666_596)
        answers = {'GRG': tmx_quote('GRG', 169_666_596, 0.095, name='Golden Arrow Resources Corp.')}
        report, _ = self.run_refresh(answers=answers, company_ids=[grg.id])
        self.assertEqual((report['mismatch'], report['unchanged']), ([], 1))

    def test_a_recent_admin_count_outranks_the_exchange(self):
        # Strikepoint: TMX lagged the receipt conversion; the hand-set
        # 102.2M must survive the Saturday refresh, for a month.
        skp = Company.objects.create(name='Strike Point Gold', ticker_symbol='SKP', exchange='tsxv',
                                     status='public', shares_outstanding=102_239_241,
                                     shares_outstanding_source='admin',
                                     shares_outstanding_as_of=date(2026, 10, 15))
        answers = {'SKP': tmx_quote('SKP', 7_239_241, 1.7, name='Strikepoint Gold Inc.')}
        report, _ = self.run_refresh(apply=True, answers=answers, company_ids=[skp.id])
        skp.refresh_from_db()
        self.assertEqual((skp.shares_outstanding, skp.shares_outstanding_source), (102_239_241, 'admin'))
        self.assertEqual(report['held'], 1)
        self.assertEqual(report['changes'][0]['kind'], 'held')
        self.assertIn('held (admin count kept)', format_report(report))
        # TMX agreeing one Saturday must not strip the hold.
        answers = {'SKP': tmx_quote('SKP', 102_239_241, 1.7, name='Strikepoint Gold Inc.')}
        report, _ = self.run_refresh(apply=True, answers=answers, company_ids=[skp.id])
        skp.refresh_from_db()
        self.assertEqual((skp.shares_outstanding_source, skp.shares_outstanding_as_of),
                         ('admin', date(2026, 10, 15)))
        self.assertEqual(report['unchanged'], 1)
        # A month on, the exchange's figure resumes.
        skp.shares_outstanding_as_of = date(2026, 9, 1)
        skp.save(update_fields=['shares_outstanding_as_of'])
        self.assertFalse(admin_count_holds(skp, date(2026, 10, 18)))
        answers = {'SKP': tmx_quote('SKP', 7_239_241, 1.7, name='Strikepoint Gold Inc.')}
        report, _ = self.run_refresh(apply=True, answers=answers, company_ids=[skp.id])
        skp.refresh_from_db()
        self.assertEqual((skp.shares_outstanding, skp.shares_outstanding_source), (7_239_241, 'tmx'))

    def test_the_insider_feeds_symbol_override_is_honoured(self):
        InsiderCoverageState.objects.create(company=self.genm, symbol_override='GENM.A')
        answers = {'GENM.A': tmx_quote('GENM.A', 500, 1.0, name='Generation Mining Limited')}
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

    def test_an_unexpected_answer_costs_one_company_not_the_run(self):
        # A share count TMX formats as a string: int() fails inside the parse.
        bad = tmx_quote('GENM', 697_840_243, 0.46, name='Generation Mining Limited')
        bad['data']['getQuoteBySymbol']['totalSharesOutStanding'] = '697,840,243'
        answers = dict(self.answers, GENM=bad)
        report, _ = self.run_refresh(apply=True, answers=answers)
        self.assertEqual(report['checked'], 3)
        self.assertEqual(len(report['errors']), 1)
        self.assertIn('GENM', report['errors'][0])
        self.assertFalse(report['stopped'])
        self.cuex.refresh_from_db()
        self.assertEqual(self.cuex.shares_outstanding, 3_183_301)

    def test_one_run_at_a_time(self):
        cache.add(LOCK_KEY, 'running', 60)
        report, session = self.run_refresh(apply=True)
        self.assertTrue(report['locked'])
        self.assertEqual(session.calls, [])
        self.assertIn('another share-count refresh is running', format_report(report))
        cache.delete(LOCK_KEY)
        report, _ = self.run_refresh()
        self.assertFalse(report['locked'])
        self.assertIsNone(cache.get(LOCK_KEY))   # released afterwards

    def test_foreign_listings_come_from_yahoo_without_fx(self):
        dc = Company.objects.create(name='Dakota Gold', ticker_symbol='DC', exchange='nyse_american',
                                    status='public', shares_outstanding=134_172_991)
        with patch('mcp_servers.yahoo_quotes.YahooQuoteClient.quote',
                   return_value=(134_500_000, None, 'USD', 5.24)) as quote:
            report, session = self.run_refresh(apply=True, company_ids=[dc.id])
        quote.assert_called_once_with('DC', want_mcap=False)
        self.assertEqual(session.calls, [])
        dc.refresh_from_db()
        self.assertEqual((dc.shares_outstanding, dc.shares_outstanding_source), (134_500_000, 'yahoo'))
        self.assertEqual(report['updated'], 1)


class BackfillMarketCapTests(TestCase):
    def test_a_count_from_the_exchange_or_an_admin_is_not_replaced_by_yahoo(self):
        from core.management.commands.backfill_market_cap import Command
        tmx = Company.objects.create(name='A', ticker_symbol='AAA', exchange='tsxv', status='public',
                                     shares_outstanding=100, shares_outstanding_source='tmx')
        fresh = Company.objects.create(name='B', ticker_symbol='BBB', exchange='tsxv', status='public')
        Command._save(tmx, 999, 5_000_000, 0.5)
        Command._save(fresh, 999, 5_000_000, 0.5)
        tmx.refresh_from_db()
        fresh.refresh_from_db()
        self.assertEqual((tmx.shares_outstanding, tmx.shares_outstanding_source), (100, 'tmx'))
        # Yahoo's cap is its own count x price: not written beside a count it did not set.
        self.assertIsNone(tmx.market_cap_usd)
        self.assertEqual(tmx.current_price, Decimal('0.5'))
        self.assertEqual((fresh.shares_outstanding, fresh.shares_outstanding_source), (999, 'yahoo'))
        self.assertEqual(fresh.market_cap_usd, Decimal('5000000'))
