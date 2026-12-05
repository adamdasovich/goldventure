"""The liquidity note on a Liquidity Screener row (core/liquidity_notes.py)
and the fields `liquidity_data` hands it.

The templates are the "Socrates Personality Layer" doc's (section 6): pinned
here word for word, with the conditions each one is said under.
"""
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from core import liquidity_notes as notes
from core.trading_calendar import is_trading_day, today_et


def _row(days, **kw):
    row = dict(days_to_exit=days, sessions_sampled=48, sessions_in_span=48, currency='CAD',
               exchange='tsxv', median_daily_dollar_volume=12_500.0)
    row.update(kw)
    return row


class TemplateTests(SimpleTestCase):
    """The doc's five rows and their small print, as written."""

    def note(self, days, position=25_000.0, participation=0.20, **kw):
        return notes.liquidity_note(_row(days, **kw), position, participation)

    def test_the_doc_sentences_word_for_word(self):
        self.assertEqual(
            self.note(0.4)['text'],
            "C$25,000 is under one day's sellable volume at the median of the last 48 sessions. "
            "Liquidity is not the constraint at this size.")
        self.assertEqual(
            self.note(3.2)['text'],
            "About 3 sessions to sell C$25,000, taking a fifth of each day's trading.")
        self.assertEqual(
            self.note(13.2)['text'],
            "13 sessions to exit C$25,000 at the recent median, if nobody else is selling those days.")
        self.assertEqual(
            self.note(35.2)['text'],
            "35 sessions, about 7 weeks, to exit C$25,000. At this volume a seller's own order is much "
            "of the day's market. Plan accordingly.")
        self.assertEqual(
            self.note(110.0, median_daily_dollar_volume=1_136.4)['text'],
            "110 sessions: longer than a quarter. The median session trades C$1,136.")
        self.assertEqual(
            self.note(13.2)['small'],
            "Median of 48 sessions with a trade. Assumes 20% of each session's volume.")

    def test_plan_accordingly_closes_the_20_to_63_row_only(self):
        for days in (0.4, 3.2, 13.2, 110.0):
            self.assertNotIn("Plan accordingly", self.note(days)['text'])
        self.assertTrue(self.note(20.0)['text'].endswith("Plan accordingly."))
        self.assertTrue(self.note(63.0)['text'].endswith("Plan accordingly."))

    def test_band_edges(self):
        self.assertEqual([notes.band_of(d) for d in (None, 0.0, 0.9, 1.0, 4.9, 5.0, 19.9, 20.0, 63.0, 63.1)],
                         [None, 'under_1', 'under_1', '1_to_5', '1_to_5', '5_to_20', '5_to_20',
                          '20_to_63', '20_to_63', 'over_63'])
        self.assertIsNone(self.note(None))

    def test_whole_sessions_are_rounded_half_up_and_agree_in_number(self):
        self.assertTrue(self.note(1.0)['text'].startswith("About 1 session to sell"))
        self.assertTrue(self.note(1.4)['text'].startswith("About 1 session to sell"))
        self.assertTrue(self.note(1.5)['text'].startswith("About 2 sessions to sell"))
        self.assertTrue(self.note(2.5)['text'].startswith("About 3 sessions to sell"))   # not the even 2
        self.assertTrue(self.note(4.9)['text'].startswith("About 5 sessions to sell"))
        self.assertTrue(self.note(19.6)['text'].startswith("20 sessions to exit"))

    def test_63_sessions_are_never_called_longer_than_a_quarter(self):
        self.assertTrue(self.note(63.0)['text'].startswith("63 sessions, about 13 weeks"))
        self.assertTrue(self.note(63.1)['text'].startswith("64 sessions: longer than a quarter."))
        self.assertTrue(self.note(2121.3)['text'].startswith("2,122 sessions: longer than a quarter."))

    def test_the_symbol_is_the_listings_own(self):
        self.assertTrue(self.note(0.4, currency='AUD', exchange='asx')['text'].startswith("A$25,000 is under"))
        self.assertTrue(self.note(0.4, currency='USD', exchange='nyse_american')['text'].startswith("US$25,000"))
        self.assertIn("trades A$862.", self.note(145.1, currency='AUD', exchange='asx',
                                                  median_daily_dollar_volume=861.6)['text'])

    def test_no_note_where_the_currency_is_not_known(self):
        self.assertIsNone(self.note(3.2, currency=None))                          # two currencies in the sample
        self.assertIsNone(self.note(3.2, currency='USD'))                         # not what the TSX-V trades in
        self.assertIsNone(self.note(3.2, currency='CAD', exchange='asx'))
        self.assertIsNone(self.note(3.2, currency='GBP', exchange='aim'))         # no symbol here
        self.assertIsNone(self.note(3.2, exchange=''))

    def test_no_note_at_another_participation_rate(self):
        # "A fifth of each day's trading" is the 20% the page uses.
        self.assertIsNone(self.note(3.2, participation=0.10))
        self.assertIsNone(self.note(3.2, participation=0.25))
        self.assertIsNotNone(self.note(3.2, participation=0.2))

    def test_the_position_is_the_readers(self):
        self.assertIn("to sell C$5,000,", self.note(3.2, position=5_000.0)['text'])
        self.assertIn("to exit C$250,000 at", self.note(13.2, position=250_000.0)['text'])


class IrregularTradingTests(SimpleTestCase):
    """A session is a session with a trade. Where a stock misses some, the
    small print says so and the figures that depend on it follow."""

    def note(self, days, sessions, span, **kw):
        return notes.liquidity_note(_row(days, sessions_sampled=sessions, sessions_in_span=span, **kw),
                                    25_000.0, 0.20)

    def test_the_small_print_counts_both(self):
        self.assertEqual(
            self.note(13.2, 39, 48)['small'],
            "Median of 39 sessions with a trade, of the last 48. Assumes 20% of each session's volume.")
        self.assertEqual(
            self.note(13.2, 48, 48)['small'],
            "Median of 48 sessions with a trade. Assumes 20% of each session's volume.")
        # A span shorter than the stock's own count (a bar stamped on a holiday) is its count.
        self.assertEqual(self.note(13.2, 48, 47)['small'],
                         "Median of 48 sessions with a trade. Assumes 20% of each session's volume.")

    def test_weeks_are_at_the_stocks_own_rate(self):
        self.assertIn("37 sessions, about 7 weeks,", self.note(36.7, 48, 48)['text'])
        # 15 sessions with a trade in 47: 37 of them take about 23 weeks.
        self.assertIn("37 sessions, about 23 weeks,", self.note(36.5, 15, 47)['text'])
        self.assertIn("47 sessions, about 12 weeks,", self.note(46.8, 37, 48)['text'])

    def test_liquidity_is_not_the_constraint_only_of_a_stock_that_trades_most_days(self):
        first = "C$25,000 is under one day's sellable volume at the median of the last 49 sessions."
        self.assertEqual(self.note(0.1, 49, 72)['text'], first)
        self.assertEqual(self.note(0.1, 49, 54)['text'], first + " Liquidity is not the constraint at this size.")
        self.assertEqual(notes.REGULAR_SHARE, 0.90)

    def test_no_note_that_would_print_a_median_of_nothing(self):
        self.assertIsNone(self.note(90000.0, 12, 48, median_daily_dollar_volume=0.3))
        self.assertIsNone(self.note(3.2, 0, 0))


class AnnotateTests(SimpleTestCase):
    def test_rows_get_their_note_or_none(self):
        data = {'summary': {'position_size': 25_000.0, 'participation_rate': 0.2},
                'results': [_row(3.2), _row(3.2, currency=None)]}
        out = notes.annotate(data)
        self.assertEqual(out['results'][0]['note'],
                         "About 3 sessions to sell C$25,000, taking a fifth of each day's trading.")
        self.assertTrue(out['results'][0]['note_small'].startswith("Median of 48 sessions"))
        self.assertIsNone(out['results'][1]['note'])
        self.assertIsNone(out['results'][1]['note_small'])


class ScreenerRowTests(TestCase):
    """`liquidity_data` hands the note what it needs: the currency of the
    sampled bars and the sessions the exchange held in the sample's span."""

    def setUp(self):
        cache.clear()
        self.days = []
        d = today_et()
        while len(self.days) < 12:
            if is_trading_day(d):
                self.days.append(d)
            d -= timedelta(days=1)

    def _company(self, name, ticker, exchange='tsxv'):
        from core.models import Company
        return Company.objects.create(name=name, status='public', exchange=exchange, ticker_symbol=ticker,
                                      is_active=True, current_price=Decimal('0.50'))

    def _bar(self, company, day, volume=10_000, currency='CAD', close='0.50'):
        from core.models import MarketData
        price = Decimal(close)
        return MarketData.objects.create(company=company, date=day, open_price=price, high_price=price,
                                         low_price=price, close_price=price, volume=volume, currency=currency)

    def _rows(self, position=25_000.0):
        from core.views.market_quality import PARTICIPATION_RATE, liquidity_data
        return {r['ticker']: r for r in liquidity_data(position, PARTICIPATION_RATE)['results']}

    def test_sessions_in_span_are_the_exchanges_own(self):
        daily = self._company("Daily Trader Corp", "DTC")
        gappy = self._company("Gappy Trader Corp", "GTC")
        for day in self.days:
            self._bar(daily, day)
        for day in self.days[::2]:                       # every other session, from the newest back
            self._bar(gappy, day)
        rows = self._rows()
        self.assertEqual((rows['DTC']['sessions_sampled'], rows['DTC']['sessions_in_span']), (12, 12))
        # Six sessions with a trade; the oldest is the eleventh back, so eleven were held.
        self.assertEqual((rows['GTC']['sessions_sampled'], rows['GTC']['sessions_in_span']), (6, 11))
        self.assertEqual(rows['DTC']['currency'], 'CAD')

    def test_a_weekend_bar_is_no_session(self):
        daily = self._company("Daily Trader Corp", "DTC")
        for day in self.days:
            self._bar(daily, day)
        saturday = self.days[-1]
        while saturday.weekday() != 5:
            saturday -= timedelta(days=1)
        other = self._company("Stamped On A Saturday Inc", "SAT")
        for day in self.days[:5]:
            self._bar(other, day)
        self._bar(other, saturday)                        # a bar stamped with a fetch day
        rows = self._rows()
        self.assertEqual(rows['DTC']['sessions_in_span'], 12)
        self.assertEqual(rows['SAT']['sessions_sampled'], 6)

    def test_two_currencies_in_the_sample_give_none(self):
        mixed = self._company("Mixed Currency Mines", "MCM", exchange='nyse_american')
        for i, day in enumerate(self.days[:8]):
            self._bar(mixed, day, currency='USD' if i < 4 else 'CAD')
        rows = self._rows()
        self.assertIsNone(rows['MCM']['currency'])

    def test_the_endpoint_carries_the_note_and_socrates_tool_rows_do_not(self):
        daily = self._company("Daily Trader Corp", "DTC")
        for day in self.days:
            self._bar(daily, day)                          # 10,000 x 0.50 = C$5,000 a session; C$1,000 sellable
        self.assertNotIn('note', self._rows()['DTC'])
        with mock.patch('core.entitlements.meets_tier', return_value=True):
            resp = APIClient().get('/api/tools/liquidity-screener/?position=25000')
        self.assertEqual(resp.status_code, 200)
        row = resp.data['results'][0]
        self.assertEqual(row['days_to_exit'], 25.0)
        self.assertEqual(
            row['note'],
            "25 sessions, about 5 weeks, to exit C$25,000. At this volume a seller's own order is much "
            "of the day's market. Plan accordingly.")
        self.assertEqual(row['note_small'],
                         "Median of 12 sessions with a trade. Assumes 20% of each session's volume.")

    def test_a_visitors_withheld_rows_carry_no_note(self):
        from core.entitlements import FREE_PREVIEW_COUNT
        for n in range(FREE_PREVIEW_COUNT + 2):
            c = self._company(f"Company Number {n}", f"C{n}")
            for day in self.days[:6]:
                self._bar(c, day, volume=1_000 * (n + 1))
        resp = APIClient().get('/api/tools/liquidity-screener/?position=25000')
        self.assertEqual(resp.status_code, 200)
        rows = resp.data['results']
        self.assertTrue(all(r['note'] for r in rows[:FREE_PREVIEW_COUNT]))
        self.assertTrue(all(r['note'] is None for r in rows[FREE_PREVIEW_COUNT:]))
