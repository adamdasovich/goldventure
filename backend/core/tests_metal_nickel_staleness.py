"""Nickel from Westmetall and the stale-metal alarm (2026-12-06)."""
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase

from core.metal_staleness import alert_stale_metals, stale_metals, weekdays_between
from core.models import MetalPrice
from mcp_servers import base_metals_scraper as scraper

PAGE = """<table><thead><tr><th>date</th><th>LME Nickel Cash-Settlement</th><th>3-month</th><th>stock</th></tr></thead>
<tbody>
<tr><td>04. December 2026</td><td>15,430.00</td><td>15,620.00</td><td>278,010</td></tr>
<tr><td>03. December 2026</td><td>15,625.00</td><td>15,850.00</td><td>278,040</td></tr>
<tr class="shaded"><th>date</th><th>LME Nickel Cash-Settlement</th><th>3-month</th><th>stock</th></tr>
<tr><td>30. November 2026</td><td>15,720.00</td><td>15,850.00</td><td>275,604</td></tr>
<tr><td>27. November 2026</td><td>15,745.00</td><td>15,845.00</td><td>275,604</td></tr>
</tbody></table>"""


class _Response:
    text = PAGE

    def raise_for_status(self):
        pass


class WestmetallParse(SimpleTestCase):
    def test_dates(self):
        self.assertEqual(scraper._parse_westmetall_date('04. December 2026'), date(2026, 12, 4))
        self.assertEqual(scraper._parse_westmetall_date('09. November 2026'), date(2026, 11, 9))
        self.assertIsNone(scraper._parse_westmetall_date('date'))
        self.assertIsNone(scraper._parse_westmetall_date('31. February 2026'))

    def test_rows_oldest_first_and_the_repeated_header_is_skipped(self):
        with mock.patch.object(scraper.requests, 'get', return_value=_Response()):
            rows = scraper._westmetall_nickel_rows()
        self.assertEqual([r['date'] for r in rows],
                         [date(2026, 11, 27), date(2026, 11, 30), date(2026, 12, 3), date(2026, 12, 4)])
        self.assertEqual(rows[-1]['cash'], 15430.0)


class NickelFetch(TestCase):
    def _stored(self, day, price='16010.00'):
        return MetalPrice.objects.create(
            metal='NI', bid_price=Decimal(price), ask_price=Decimal(price), unit='T', source='Trading Economics',
            scraped_at=datetime(day.year, day.month, day.day, 21, 0, tzinfo=dt_timezone.utc))

    def test_the_gap_after_the_last_stored_price_is_filled_once(self):
        self._stored(date(2026, 11, 27), '15745.00')
        with mock.patch.object(scraper.requests, 'get', return_value=_Response()):
            first = scraper.fetch_daily_nickel()
            second = scraper.fetch_daily_nickel()
        self.assertEqual([s['date'] for s in first['saved']], ['2026-11-30', '2026-12-03', '2026-12-04'])
        self.assertEqual(second['saved'], [])
        latest = MetalPrice.objects.filter(metal='NI').order_by('-scraped_at').first()
        self.assertEqual(latest.bid_price, Decimal('15430.00'))
        self.assertEqual(latest.change_amount, Decimal('-195.00'))        # against 03 December's 15,625
        self.assertEqual(latest.unit, 'T')
        self.assertEqual(latest.source, 'Westmetall (LME)')
        self.assertEqual(MetalPrice.objects.filter(metal='NI').count(), 4)

    def test_a_failed_request_stores_nothing_and_says_so(self):
        with mock.patch.object(scraper.requests, 'get', side_effect=OSError('down')):
            result = scraper.fetch_daily_nickel()
        self.assertFalse(result['success'])
        self.assertEqual(MetalPrice.objects.count(), 0)


class Staleness(TestCase):
    def setUp(self):
        cache.clear()

    def _price(self, metal, day):
        return MetalPrice.objects.create(
            metal=metal, bid_price=Decimal('1'), ask_price=Decimal('1'), unit='T', source='test',
            scraped_at=datetime(day.year, day.month, day.day, 17, 0, tzinfo=dt_timezone.utc))

    def test_weekdays(self):
        self.assertEqual(weekdays_between(date(2026, 12, 4), date(2026, 12, 7)), 1)    # Friday to Monday
        self.assertEqual(weekdays_between(date(2026, 11, 12), date(2026, 12, 4)), 16)
        self.assertEqual(weekdays_between(date(2026, 12, 4), date(2026, 12, 4)), 0)

    def test_a_metal_behind_by_more_than_three_weekdays_is_named(self):
        today = date(2026, 12, 7)
        self._price('NI', date(2026, 12, 4))     # a weekend back: fine
        self._price('U', date(2026, 11, 12))     # three weeks
        self._price('CU', date(2026, 12, 2))     # three weekdays: fine
        stale = stale_metals(today)
        self.assertEqual([r['metal'] for r in stale], ['U'])
        self.assertEqual(stale[0]['weekdays'], 17)

    def test_one_mail_a_week_per_stale_metal(self):
        today = date(2026, 12, 7)
        self._price('U', date(2026, 11, 12))
        self._price('LI', date(2026, 11, 12))
        sent = []
        send = lambda subject, text: sent.append((subject, text)) or True      # noqa: E731
        first = alert_stale_metals(today, send=send)
        self.assertEqual({r['metal'] for r in first}, {'U', 'LI'})
        self.assertEqual(len(sent), 1)
        self.assertIn('Uranium', sent[0][1])
        self.assertEqual(alert_stale_metals(today, send=send), [])               # not again this week
        self.assertEqual(len(sent), 1)

    def test_a_mail_that_fails_is_tried_again_and_a_check_that_breaks_raises_nothing(self):
        self._price('U', date(2026, 11, 12))
        today = date(2026, 12, 7)
        self.assertEqual(alert_stale_metals(today, send=lambda s, t: False), [])
        sent = []
        self.assertEqual(len(alert_stale_metals(today, send=lambda s, t: sent.append(s) or True)), 1)
        with mock.patch('core.metal_staleness.stale_metals', side_effect=RuntimeError('boom')):
            self.assertEqual(alert_stale_metals(today, send=lambda s, t: True), [])
