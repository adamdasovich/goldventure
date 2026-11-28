"""core/briefing_prices.py and the headline's periods. No database, except
the last class (the index's session and the builder).

The closes are 1911 Gold's, Adyton's and 55 North's of November 2026: on
Tuesday the 24th the briefing called 1911 Gold "down 15.4% this week" the
morning after it closed up 4.8%, and quoted JMI Gold over three spans.
"""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase, TestCase

from core.briefing_prices import (
    index_session, move_pct, price_block, read_window, session_date, window_closes,
)

MON_16, TUE_17, WED_18, THU_19, FRI_20, MON_23, TUE_24 = (
    date(2026, 11, d) for d in (16, 17, 18, 19, 20, 23, 24)
)


def closes(*pairs):
    return [SimpleNamespace(date=d, close_price=Decimal(p), currency='CAD') for d, p in pairs]


AUMB = closes((date(2026, 11, 13), '0.56'), (MON_16, '0.52'), (TUE_17, '0.52'), (WED_18, '0.49'),
              (THU_19, '0.46'), (FRI_20, '0.42'), (MON_23, '0.44'))
ADY = closes((MON_16, '0.345'), (TUE_17, '0.34'), (WED_18, '0.3225'), (THU_19, '0.32'),
             (FRI_20, '0.305'), (MON_23, '0.32'))
# No trade on Tuesday the 17th: no row.
FFF = closes((date(2026, 11, 13), '0.195'), (MON_16, '0.20'), (WED_18, '0.195'), (THU_19, '0.195'),
             (FRI_20, '0.15'), (MON_23, '0.20'))


def block(rows, session=MON_23):
    return price_block(read_window(rows, session, 7))


class PriceBlockTests(SimpleTestCase):

    def test_the_session_and_the_seven_days_are_two_figures(self):
        b = block(AUMB)
        self.assertEqual((b['as_of'], b['previous_date']), ('2026-11-23', '2026-11-20'))
        self.assertTrue(b['traded_in_session'])
        self.assertEqual(b['day_change_pct'], 4.76)       # Monday: 0.42 -> 0.44
        self.assertEqual(b['change_pct'], -15.38)         # 0.52 -> 0.44
        self.assertEqual(b['week_from'], '2026-11-16')

    def test_the_window_starts_at_the_close_before_it_not_the_first_inside(self):
        # Read on Tuesday morning the old window began at Tuesday the
        # 17th's close and left that day's move out: -5.88.
        self.assertEqual(block(ADY)['change_pct'], -7.25)
        self.assertEqual(block(ADY)['week_from'], '2026-11-16')

    def test_a_skipped_day_does_not_move_the_start(self):
        # 55 North was flat from the 16th's close to the 23rd's. Its first
        # row inside the old window was the 18th's, which printed +2.56.
        b = block(FFF)
        self.assertEqual(b['change_pct'], 0.0)
        self.assertEqual(b['week_from'], '2026-11-16')
        self.assertEqual(b['day_change_pct'], 33.33)
        w = read_window(FFF, MON_23, 7)
        self.assertEqual(w.start, MON_16)                 # where its index is read from

    def test_no_trade_in_the_session(self):
        b = block(FFF[:-1])                               # last close Friday the 20th
        self.assertFalse(b['traded_in_session'])
        self.assertIsNone(b['day_change_pct'])            # Friday's fall is not Monday's
        self.assertEqual(b['as_of'], '2026-11-20')
        self.assertEqual(b['change_pct'], -25.0)          # 0.20 on the 16th -> 0.15 carried

    def test_a_close_after_the_session_is_not_read(self):
        rows = AUMB + closes((TUE_24, '0.50'))            # stamped today, session still Monday
        self.assertEqual(block(rows), block(AUMB))

    def test_a_history_that_starts_inside_the_window(self):
        rows = closes((THU_19, '1.00'), (FRI_20, '1.10'), (MON_23, '1.21'))
        w = read_window(rows, MON_23, 7)
        self.assertEqual(w.start, THU_19)
        b = price_block(w)
        self.assertEqual((b['change_pct'], b['week_from']), (21.0, '2026-11-19'))
        self.assertEqual(b['day_change_pct'], 10.0)

    def test_one_close_and_none(self):
        b = block(closes((MON_23, '1.00')))
        self.assertIsNone(b['change_pct'])
        self.assertIsNone(b['day_change_pct'])
        self.assertIsNone(block([]))
        self.assertIsNone(block(closes((TUE_24, '1.00'))))   # nothing on or before the session

    def test_a_close_older_than_the_window_is_carried_flat(self):
        b = block(closes((date(2026, 11, 10), '0.30'), (date(2026, 11, 12), '0.33')))
        self.assertEqual((b['change_pct'], b['week_from']), (0.0, '2026-11-12'))
        self.assertFalse(b['traded_in_session'])

    def test_a_print_outside_the_feed_band_is_no_move(self):
        self.assertIsNone(move_pct(Decimal('5.00'), Decimal('1.00')))
        self.assertIsNone(move_pct(Decimal('0.20'), Decimal('1.00')))
        self.assertEqual(move_pct(Decimal('4.99'), Decimal('1.00')), 399.0)
        self.assertIsNone(move_pct(Decimal('1.00'), None))
        self.assertIsNone(move_pct(Decimal('1.00'), Decimal('0')))


class WindowClosesTests(SimpleTestCase):
    """The days a window's change is made of (Socrates' watchlist briefing)."""

    def test_a_flat_week_shows_the_fall_and_the_recovery(self):
        self.assertEqual(window_closes(FFF, read_window(FFF, MON_23, 7), 10), [
            {'date': '2026-11-16', 'close': 0.20},                        # the close it is measured from
            {'date': '2026-11-18', 'close': 0.195, 'change_pct': -2.5},   # no row for the 17th: no trade
            {'date': '2026-11-19', 'close': 0.195, 'change_pct': 0.0},
            {'date': '2026-11-20', 'close': 0.15, 'change_pct': -23.08},
            {'date': '2026-11-23', 'close': 0.20, 'change_pct': 33.33},
        ])

    def test_the_newest_when_there_are_more_than_the_limit(self):
        rows = window_closes(AUMB, read_window(AUMB, MON_23, 7), 3)
        self.assertEqual([r['date'] for r in rows], ['2026-11-19', '2026-11-20', '2026-11-23'])
        # Cut from the front, so the first row is no longer the base and
        # carries its change against the close before it.
        self.assertEqual(rows[0]['change_pct'], -6.12)

    def test_nothing_after_the_session_and_nothing_before_the_base(self):
        rows = window_closes(AUMB + closes((TUE_24, '0.50')), read_window(AUMB, MON_23, 7), 10)
        self.assertEqual((rows[0]['date'], rows[-1]['date']), ('2026-11-16', '2026-11-23'))
        self.assertNotIn('change_pct', rows[0])

    def test_no_trade_in_the_window_is_the_one_carried_close(self):
        stale = closes((date(2026, 11, 10), '0.30'), (date(2026, 11, 12), '0.33'))
        self.assertEqual(window_closes(stale, read_window(stale, MON_23, 7), 10),
                         [{'date': '2026-11-12', 'close': 0.33}])

    def test_no_window_and_no_room(self):
        self.assertEqual(window_closes([], None, 10), [])
        self.assertEqual(window_closes(FFF, read_window(FFF, MON_23, 7), 0), [])


class SessionDateTests(SimpleTestCase):

    def test_the_strip_names_the_session(self):
        self.assertEqual(session_date({1: AUMB, 2: FFF}, TUE_24, MON_23), MON_23)

    def test_a_close_stamped_today_waits_for_the_index(self):
        # Mid-fetch, or an onboarding quote before the close.
        early = {1: AUMB + closes((TUE_24, '0.45')), 2: FFF}
        self.assertEqual(session_date(early, TUE_24, MON_23), MON_23)
        self.assertEqual(session_date(early, TUE_24, TUE_24), TUE_24)

    def test_a_day_the_index_missed_still_counts(self):
        self.assertEqual(session_date({1: AUMB}, TUE_24, FRI_20), MON_23)

    def test_without_a_strip_the_newest_close(self):
        self.assertEqual(session_date({1: AUMB[:-1], 2: FFF}, TUE_24), MON_23)
        self.assertEqual(session_date({1: AUMB + closes((TUE_24, '0.45'))}, TUE_24), TUE_24)
        self.assertIsNone(session_date({}, TUE_24))
        self.assertIsNone(session_date({1: []}, TUE_24))

    def test_no_watched_close_at_all_takes_the_strip(self):
        self.assertEqual(session_date({}, TUE_24, MON_23), MON_23)


class HeadlinePeriodTests(SimpleTestCase):
    """The deterministic headline (core/views/dashboard.py): the session
    first on the dashboard, the week alone in the Saturday email."""

    STATS = {
        'news_count': 1, 'financing_count': 0,
        'top_day_gainer': {'company_id': 36, 'ticker': 'FFF.CSE', 'change_pct': 33.33, 'week_change_pct': 0.0},
        'top_day_loser': None,
        'top_gainer': None,
        'top_loser': {'company_id': 2, 'ticker': 'AUMB.TSXV', 'change_pct': -15.38},
    }
    INDEXES = [{'code': 'jmi', 'day_change_pct': 5.3, 'week_change_pct': -10.59}]

    def test_the_dashboard_names_the_session_then_the_seven_days(self):
        from core.views.dashboard import _build_headline
        text = _build_headline([], self.STATS, 3, self.INDEXES, session=MON_23)
        self.assertEqual(
            text,
            'FFF.CSE led your watchlist on Monday, up 33.3%. '
            'Over the past seven days AUMB.TSXV is down 15.4%, the most on your watchlist. '
            '1 news release across your companies. '
            'The JMI Junior Mining Index was up 5.3% on Monday and is down 10.6% over seven days.',
        )
        self.assertNotIn('this week', text)

    def test_the_saturday_email_keeps_the_week(self):
        from core.views.dashboard import _build_headline
        text = _build_headline([], self.STATS, 3, self.INDEXES, session=FRI_20, weekly=True)
        self.assertEqual(
            text,
            'AUMB.TSXV had the roughest week on your watchlist, down 15.4%. '
            '1 news release across your companies. '
            'The JMI Junior Mining Index is down 10.6% on the week.',
        )

    def test_a_quiet_dashboard_does_not_call_seven_days_a_week(self):
        from core.views.dashboard import _build_headline, _index_headline
        still = {'news_count': 0, 'financing_count': 0, 'top_gainer': None, 'top_loser': None,
                 'top_day_gainer': None, 'top_day_loser': None}
        self.assertTrue(_build_headline([], still, 3, [], session=MON_23).startswith(
            'A quiet seven days across your 3 watched companies'))
        self.assertTrue(_build_headline([], still, 3, [], session=FRI_20, weekly=True).startswith(
            'A quiet week across your 3 watched companies'))
        busy = dict(still, news_count=2)
        self.assertEqual(_build_headline([], busy, 3, [], session=MON_23),
                         'A steady seven days across your watchlist. 2 news releases across your companies.')
        self.assertEqual(_build_headline([], busy, 3, [], session=FRI_20, weekly=True),
                         'A steady week across your watchlist. 2 news releases across your companies.')
        # An index with no day move to give (its first day) is still not
        # "on the week" on the dashboard.
        first_day = [{'code': 'jmi', 'date': '2026-11-23', 'day_change_pct': None, 'week_change_pct': 1.25}]
        self.assertEqual(_index_headline(first_day, {}, [], MON_23),
                         'The JMI Junior Mining Index is up 1.2% over seven days.')

    def test_a_flat_session_for_the_index(self):
        from core.views.dashboard import _index_headline
        self.assertEqual(
            _index_headline([{'code': 'jmi', 'day_change_pct': 0.02, 'week_change_pct': 1.25}], {}, [], MON_23),
            'The JMI Junior Mining Index was flat on Monday and is up 1.2% over seven days.',
        )

    def test_a_change_that_rounds_to_nothing_is_flat(self):
        # The verb was chosen on the raw sign: "is up 0.0% on the week".
        from core.views.dashboard import _index_headline
        self.assertEqual(
            _index_headline([{'code': 'jmi', 'week_change_pct': 0.04}], {}, []),
            'The JMI Junior Mining Index is flat on the week.',
        )
        self.assertEqual(
            _index_headline([{'code': 'jmi', 'day_change_pct': 5.3, 'week_change_pct': -0.04,
                              'date': '2026-11-23'}], {}, [], MON_23),
            'The JMI Junior Mining Index was up 5.3% on Monday and is flat over seven days.',
        )

    def test_an_index_level_of_another_day_is_not_given_the_sessions_weekday(self):
        # The index run missed Monday: Friday's +5.3% is not Monday's, and
        # the seven days end on Friday. No standout clause either.
        from core.views.dashboard import _index_headline
        stale = [{'code': 'jmi', 'date': '2026-11-20', 'day_change_pct': 5.3, 'week_change_pct': -10.59}]
        stats = {'top_loser': {'company_id': 2, 'ticker': 'AUMB.TSXV', 'change_pct': -15.38}}
        blocks = [{'company_id': 2, 'ticker': 'AUMB.TSXV',
                   'index': {'code': 'jmi-gold', 'short_name': 'JMI Gold', 'company_pct': -15.38, 'index_pct': -9.98}}]
        self.assertEqual(
            _index_headline(stale, stats, blocks, MON_23),
            'The JMI Junior Mining Index is down 10.6% over the seven days to Friday, November 20.',
        )
        # The Saturday email reads no session and keeps its sentence.
        self.assertTrue(_index_headline(stale, stats, blocks).startswith(
            'The JMI Junior Mining Index is down 10.6% on the week. AUMB.TSXV finished'))


class AiHeadlineEndTests(SimpleTestCase):
    """The written headline (_generate_ai_briefing): one cut at max_tokens is
    dropped for the template, never shown mid-sentence."""

    STATS = {'top_gainer': None, 'top_loser': None, 'movers_up': 2, 'movers_down': 1,
             'news_count': 1, 'financing_count': 0, 'document_count': 0}

    def _write(self, stop_reason, text):
        import anthropic
        from core.views import dashboard
        client = mock.MagicMock()
        client.messages.create.return_value = SimpleNamespace(
            stop_reason=stop_reason, content=[SimpleNamespace(type='text', text=text)])
        with mock.patch.object(anthropic, 'Anthropic', return_value=client):
            return dashboard._generate_ai_briefing([], self.STATS, 3, weekly=True)

    def test_a_finished_headline_is_used(self):
        self.assertEqual(self._write('end_turn', ' Your watchlist had a steady week. '),
                         'Your watchlist had a steady week.')

    def test_a_headline_cut_at_the_ceiling_falls_back(self):
        with self.assertLogs('core.views.dashboard', level='INFO'):
            self.assertIsNone(self._write('max_tokens', 'Your watchlist had a steady week, with AUMB'))


class IndexSessionAndBuilderTests(TestCase):
    """The day the index vouches for, and what the builder does with it."""

    @classmethod
    def setUpTestData(cls):
        from core.models import Company, IndexDefinition, User, Watchlist
        from core.models.indexes import ensure_definitions
        ensure_definitions()
        cls.master = IndexDefinition.objects.get(code='jmi')
        cls.user = User.objects.create_user(username='briefed', email='briefed@x.test', password='x' * 16)
        cls.company = Company.objects.create(name='Friday Mover', ticker_symbol='FRM', exchange='tsxv',
                                             is_active=True, status='public')
        watchlist = Watchlist.objects.create(user=cls.user, name='Mine', is_default=True)
        watchlist.companies.add(cls.company)

    def level(self, day, status='published'):
        from core.models.indexes import IndexValue
        return IndexValue.objects.create(index=self.master, date=day, level=Decimal('500'),
                                         divisor=Decimal('1'), divisor_after=Decimal('1'), status=status)

    def test_a_carried_day_is_not_a_session(self):
        self.assertIsNone(index_session())
        self.level(FRI_20)
        row = self.level(MON_23, status='carried')        # under 90% of weight had a close
        self.assertEqual(index_session(), FRI_20)
        row.status = 'held'                               # closes in, level held back
        row.save()
        self.assertEqual(index_session(), MON_23)
        row.status = 'published'
        row.save()
        self.assertEqual(index_session(), MON_23)

    def build(self, **kwargs):
        from core.views import dashboard
        with mock.patch.object(dashboard, 'today_et', return_value=date(2026, 11, 21)), \
                mock.patch.object(dashboard, '_generate_ai_briefing', return_value=None):
            data = dashboard.build_briefing(self.user, **kwargs)
        return data, data['companies'][0]

    def test_a_session_move_is_activity_on_the_dashboard_only(self):
        from core.models import StockPrice
        # Flat on the week (1.00 on the 13th, 1.00 on the 20th), +6.4% on Friday.
        for day, close in ((date(2026, 11, 13), '1.00'), (THU_19, '0.94'), (FRI_20, '1.00')):
            StockPrice.objects.create(company=self.company, date=day, close_price=Decimal(close), volume=1000)
        data, card = self.build()
        self.assertEqual(data['session_date'], '2026-11-20')
        self.assertEqual((card['price']['day_change_pct'], card['price']['change_pct']), (6.38, 0.0))
        self.assertTrue(card['has_activity'])
        # The Saturday email prints the week's figure alone: a flat week
        # with nothing under it is not a row.
        data, card = self.build(weekly=True)
        self.assertFalse(card['has_activity'])
        self.assertEqual(card['activity_score'], 0)

    def test_a_base_older_than_the_closes_read_is_fetched(self):
        from core.briefing_prices import add_carried_bases, closes_by_company
        from core.models import StockPrice
        from core.views import dashboard
        # A thin name: one close in October, then two in the window. The
        # Saturday row is not a session and must not be taken for the base.
        for day, close in ((date(2026, 10, 20), '0.10'), (date(2026, 10, 24), '0.50'),
                           (WED_18, '0.12'), (MON_23, '0.13')):
            StockPrice.objects.create(company=self.company, date=day, close_price=Decimal(close), volume=1000)
        loaded = closes_by_company([self.company.id], TUE_24, 7)
        rows = loaded[self.company.id]
        self.assertEqual([r.date for r in rows], [WED_18, MON_23])       # 30 days back: from October 25
        # As read: measured from its first close inside the window.
        self.assertEqual(price_block(read_window(rows, MON_23, 7))['change_pct'], 8.33)
        add_carried_bases(loaded, MON_23, 7)
        self.assertEqual([r.date for r in rows], [date(2026, 10, 20), WED_18, MON_23])
        b = price_block(read_window(rows, MON_23, 7))
        self.assertEqual((b['change_pct'], b['week_from']), (30.0, '2026-10-20'))
        # A company that has its base is not asked about again.
        with self.assertNumQueries(0):
            add_carried_bases(loaded, MON_23, 7)
        # And through the builder.
        with mock.patch.object(dashboard, 'today_et', return_value=TUE_24), \
                mock.patch.object(dashboard, '_generate_ai_briefing', return_value=None):
            card = dashboard.build_briefing(self.user)['companies'][0]
        self.assertEqual((card['price']['change_pct'], card['price']['week_from']), (30.0, '2026-10-20'))
        self.assertEqual(card['price']['day_change_pct'], 8.33)          # the 23rd against the 18th

    def test_a_carried_index_day_leaves_the_session_on_the_day_before(self):
        from core.models import StockPrice
        from core.views import dashboard
        for day, close in ((THU_19, '1.00'), (FRI_20, '1.10'), (MON_23, '1.21')):
            StockPrice.objects.create(company=self.company, date=day, close_price=Decimal(close), volume=1000)
        self.level(FRI_20)
        self.level(MON_23, status='carried')
        with mock.patch.object(dashboard, 'today_et', return_value=MON_23), \
                mock.patch.object(dashboard, '_generate_ai_briefing', return_value=None):
            data = dashboard.build_briefing(self.user)
        # Monday's close is on file for this company, but the day's fetch
        # is not vouched for: the briefing stays on Friday.
        self.assertEqual(data['session_date'], '2026-11-20')
        self.assertEqual(data['companies'][0]['price']['as_of'], '2026-11-20')


class StockComparisonWindowTests(TestCase):
    """insights_compare_stock_performance reads the briefing's window: every
    company over one span, weekend rows left out. Until 2026-11-28 each was
    measured from its own first close inside the window."""

    def test_two_companies_over_the_same_span(self):
        from core.models import Company, StockPrice
        from mcp_servers.insights_tools import InsightsToolsServer

        def company(name, ticker, closes):
            c = Company.objects.create(name=name, ticker_symbol=ticker, exchange='tsxv', is_active=True,
                                       status='public')
            for d, p in closes:
                StockPrice.objects.create(company=c, date=d, open_price=Decimal(p), high_price=Decimal(p),
                                          low_price=Decimal(p), close_price=Decimal(p), volume=1000, currency='CAD')
            return c

        company('Every Day Gold', 'EDG', [(date(2026, 11, 13), '1.00'), (MON_16, '1.10'), (FRI_20, '1.20'),
                                          (MON_23, '1.32')])
        # No close from the 13th to the 18th, and a row stamped Saturday the 21st.
        company('Thin Gold', 'THN', [(date(2026, 11, 13), '0.50'), (WED_18, '0.55'), (date(2026, 11, 21), '0.70'),
                                     (MON_23, '0.60')])
        with mock.patch('core.trading_calendar.today_et', return_value=TUE_24):
            out = InsightsToolsServer()._compare_stock_performance({'companies': ['EDG', 'THN'], 'days': 7})
        rows = {r['ticker'].split('.')[0].split(':')[-1]: r for r in out['results']}
        self.assertEqual((out['session'], out['window_start']), ('2026-11-23', '2026-11-16'))
        self.assertEqual((rows['EDG']['start_date'], rows['EDG']['pct_change']), ('2026-11-16', 20.0))
        # The close carried into the window, not the first one inside it
        # (0.55 on the 18th gave +9.1%); the Saturday row is not a session.
        self.assertEqual((rows['THN']['start_date'], rows['THN']['pct_change']), ('2026-11-13', 20.0))
        self.assertEqual(rows['THN']['data_points'], 3)
