"""industry_get_metal_prices hands each metal's change over the past 7 days
(2026-11-27). It gave the day's change only: asked how the JMI indexes and the
metals had moved in the past 7 days, Socrates gave the indexes over 7 days
and the metals over a day."""

from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.test import TestCase

from core.models import MetalPrice
from mcp_servers.industry_data import CHANGE_7D_SLACK_DAYS, IndustryDataServer

TORONTO = ZoneInfo('America/Toronto')


def at(day, hour=16, minute=0):
    """A Toronto wall-clock time on a day of November 2026."""
    return datetime(2026, 11, day, hour, minute, tzinfo=TORONTO)


def price(metal, bid, when, change='0.50'):
    return MetalPrice.objects.create(metal=metal, bid_price=Decimal(bid), ask_price=Decimal(bid),
                                     change_amount=Decimal('1.00'), change_percent=Decimal(change),
                                     unit='oz', scraped_at=when)


class MetalPriceSevenDayChangeTests(TestCase):
    def row(self, metal):
        out = IndustryDataServer().execute_tool('industry_get_metal_prices', {'metal': metal})
        self.assertTrue(out['found'], out)
        return out['prices'][0], out

    def test_the_change_runs_from_the_last_price_of_the_day_seven_days_earlier(self):
        price('XAU', '3600.00', at(19, 16))
        price('XAU', '3500.00', at(20, 9))
        price('XAU', '3516.70', at(20, 16))       # the day's last price: the base
        price('XAU', '3550.00', at(21, 9))        # inside the window, not the base
        price('XAU', '3647.80', at(27, 9), change='2.31')
        row, out = self.row('gold')
        self.assertEqual(row['change_percent'], 2.31)
        self.assertEqual(row['bid_7d_ago'], 3516.7)
        self.assertEqual(row['change_7d_from'], '2026-11-20')
        self.assertEqual(row['change_7d_percent'], 3.73)
        self.assertIn('change_7d_percent', out['note'])
        # The chat client's result filter cuts a string at 400 characters.
        self.assertLess(len(out['note']), 400)

    def test_an_evening_price_belongs_to_its_toronto_day(self):
        # 21:30 in Toronto on the 20th is the 21st in UTC: still the 20th's price.
        price('XAG', '40.72', at(20, 21, 30))
        price('XAG', '43.68', at(27, 9))
        row, _ = self.row('silver')
        self.assertEqual((row['change_7d_from'], row['bid_7d_ago']), ('2026-11-20', 40.72))
        self.assertEqual(row['change_7d_percent'], 7.27)

    def test_a_day_with_no_price_takes_the_one_before_it_within_the_slack(self):
        price('CU', '5.61', at(20 - CHANGE_7D_SLACK_DAYS, 16))
        price('CU', '5.43', at(27, 9))
        row, _ = self.row('copper')
        self.assertEqual(row['change_7d_from'], f'2026-11-{20 - CHANGE_7D_SLACK_DAYS}')
        self.assertEqual(row['change_7d_percent'], -3.21)

    def test_no_figure_when_the_nearest_price_is_older_than_the_slack(self):
        price('NI', '16200.00', at(20 - CHANGE_7D_SLACK_DAYS - 1, 16))
        price('NI', '16215.00', at(27, 9))
        row, _ = self.row('nickel')
        self.assertEqual((row['change_7d_percent'], row['bid_7d_ago'], row['change_7d_from']), (None, None, None))
        self.assertEqual(row['bid'], 16215.0)

    def test_a_metal_not_quoted_lately_is_measured_to_its_own_last_price(self):
        # Last quoted on the 12th: the 7 days are the 5th to the 12th, and
        # as_of says how old the figure is.
        price('U', '90.95', at(5, 16))
        price('U', '90.55', at(12, 16))
        row, _ = self.row('uranium')
        self.assertEqual(row['change_7d_from'], '2026-11-05')
        self.assertEqual(row['change_7d_percent'], -0.44)
        self.assertTrue(row['as_of'].startswith('2026-11-12'))

    def test_a_single_price_has_no_change_and_every_metal_carries_the_keys(self):
        price('XPT', '1327.00', at(27, 9))
        price('XAU', '3516.70', at(20, 16))
        price('XAU', '3647.80', at(27, 9))
        out = IndustryDataServer().execute_tool('industry_get_metal_prices', {})
        rows = {r['code']: r for r in out['prices']}
        self.assertEqual(set(rows), {'XAU', 'XPT'})
        self.assertIsNone(rows['XPT']['change_7d_percent'])
        self.assertEqual(rows['XAU']['change_7d_percent'], 3.73)
        for r in rows.values():
            self.assertTrue({'change_7d_percent', 'bid_7d_ago', 'change_7d_from'} <= set(r))
