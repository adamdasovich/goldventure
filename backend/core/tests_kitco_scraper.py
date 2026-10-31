"""
Kitco precious-metals row parser (mcp_servers/kitco_scraper.py).

The grid parser has been re-broken by four page-format changes (silver
without a thousands comma, rhodium with no change cell, direction as a CSS
class, a signed change cell). Each observed row shape is pinned here from
core/test_data/kitco_rows_2026-10-30.txt, the live page of that evening.
No network, no database.
"""

from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from mcp_servers import kitco_scraper
from mcp_servers.kitco_scraper import KitcoScraper

FIXTURE = Path(__file__).parent / 'test_data' / 'kitco_rows_2026-10-30.txt'

# The shape before 2026-10-30: unsigned text, direction only as a CSS class.
ROW_2025 = (
    '<div class="BidAskGrid_gridifier__l1T1o"><span class="BidAskGrid_bold__vjdF5">'
    '<a class="BidAskGrid_bold__vjdF5" href="/charts/gold">GOLD</a></span>'
    '<span>Dec 30, 2025</span><span>11:36</span><span class="">4,366.10</span>'
    '<span class="">4,368.10</span><div class="BidAskGrid_changeRow__407Qp">'
    '<div class="BidAskGrid_change__ALV4Z"><div class="BidAskGrid_changeUp__abc12">34.700</div></div>'
    '<div class="BidAskGrid_change__ALV4Z"><div class="BidAskGrid_changeUp__abc12">0.80%</div></div>'
    '</div><span class="">4,323.80</span><span class="">4,404.70</span></div>'
)


def _rows():
    return FIXTURE.read_text(encoding='utf-8')


def _desktop_only(html):
    """The fixture without its mobile row."""
    return '\n'.join(line for line in html.splitlines() if 'BidAskGridMobile' not in line)


def _mobile_only(html):
    return '\n'.join(line for line in html.splitlines() if 'BidAskGrid_gridifier' not in line)


def _extract(html, metal='gold', symbol='XAU'):
    return KitcoScraper()._extract_metal_price(BeautifulSoup(html, 'html.parser'), metal, symbol)


class GridRowTests(SimpleTestCase):
    def test_signed_down_row_2026_10_30(self):
        d = _extract(_desktop_only(_rows()))
        self.assertEqual(d['bid_price'], Decimal('3874.40'))
        self.assertEqual(d['ask_price'], Decimal('3876.40'))
        self.assertEqual(d['change_amount'], Decimal('-146.100'))
        self.assertEqual(d['change_percent'], Decimal('-3.63'))
        self.assertEqual(d['low_price'], Decimal('3869.30'))
        self.assertEqual(d['high_price'], Decimal('4027.30'))

    def test_silver_has_no_thousands_comma(self):
        d = _extract(_desktop_only(_rows()), 'silver', 'XAG')
        self.assertEqual(d['bid_price'], Decimal('49.00'))
        self.assertEqual(d['ask_price'], Decimal('49.25'))
        self.assertEqual(d['change_amount'], Decimal('-3.040'))
        self.assertEqual(d['change_percent'], Decimal('-5.84'))
        self.assertEqual(d['low_price'], Decimal('48.74'))
        self.assertEqual(d['high_price'], Decimal('53.13'))

    def test_rhodium_has_no_change_cell(self):
        d = _extract(_desktop_only(_rows()), 'rhodium', 'XRH')
        self.assertEqual(d['bid_price'], Decimal('8550.00'))
        self.assertEqual(d['ask_price'], Decimal('9550.00'))
        self.assertEqual(d['change_amount'], Decimal('0'))
        self.assertEqual(d['change_percent'], Decimal('0'))
        self.assertEqual(d['low_price'], Decimal('7200.00'))
        self.assertEqual(d['high_price'], Decimal('10600.00'))

    def test_unsigned_text_down_class(self):
        html = _desktop_only(_rows()).replace('>-146.100<', '>146.100<').replace('>-3.63%<', '>3.63%<')
        self.assertNotEqual(html, _desktop_only(_rows()))
        d = _extract(html)
        self.assertEqual(d['change_amount'], Decimal('-146.100'))
        self.assertEqual(d['change_percent'], Decimal('-3.63'))

    def test_unsigned_text_up_class_2025_shape(self):
        d = _extract(ROW_2025)
        self.assertEqual(d['bid_price'], Decimal('4366.10'))
        self.assertEqual(d['ask_price'], Decimal('4368.10'))
        self.assertEqual(d['change_amount'], Decimal('34.700'))
        self.assertEqual(d['change_percent'], Decimal('0.80'))
        self.assertEqual(d['low_price'], Decimal('4323.80'))
        self.assertEqual(d['high_price'], Decimal('4404.70'))

    def test_signed_positive_text_is_not_flipped(self):
        html = (_desktop_only(_rows())
                .replace('>-146.100<', '>+146.100<').replace('>-3.63%<', '>+3.63%<')
                .replace('BidAskGrid_changeDown__D1Ohp', 'BidAskGrid_changeUp__abc12'))
        d = _extract(html)
        self.assertEqual(d['change_amount'], Decimal('146.100'))
        self.assertEqual(d['change_percent'], Decimal('3.63'))

    def test_typographic_minus_and_en_dash(self):
        for sign in ('−', '–'):
            html = (_desktop_only(_rows())
                    .replace('>-146.100<', f'>{sign}146.100<').replace('>-3.63%<', f'>{sign}3.63%<'))
            d = _extract(html)
            self.assertEqual(d['change_amount'], Decimal('-146.100'), sign)
            self.assertEqual(d['change_percent'], Decimal('-3.63'), sign)

    def test_two_decimal_change_is_zeroed_not_stored_as_percent(self):
        # The drift that would otherwise put the dollar move in the percent
        # column again: the change regex misses, the percent regex is
        # anchored so it reads the change, and the guard throws both away.
        html = _desktop_only(_rows()).replace('>-146.100<', '>-146.10<')
        with self.assertLogs('mcp_servers.kitco_scraper', level='WARNING'):
            d = _extract(html)
        self.assertEqual(d['bid_price'], Decimal('3874.40'))
        self.assertEqual(d['change_amount'], Decimal('0'))
        self.assertEqual(d['change_percent'], Decimal('0'))

    def test_two_decimal_change_on_a_small_move_is_zeroed(self):
        # Silver: the dollar move (-3.04) is inside MAX_DAY_PERCENT, so only
        # the leftover "-5.84" after the misread percent gives it away.
        html = _desktop_only(_rows()).replace('>-3.040<', '>-3.04<')
        with self.assertLogs('mcp_servers.kitco_scraper', level='WARNING'):
            d = _extract(html, 'silver', 'XAG')
        self.assertEqual(d['bid_price'], Decimal('49.00'))
        self.assertEqual(d['change_amount'], Decimal('0'))
        self.assertEqual(d['change_percent'], Decimal('0'))

    def test_inconsistent_change_and_percent_are_zeroed(self):
        html = _desktop_only(_rows()).replace('>-3.63%<', '>-13.63%<')
        with self.assertLogs('mcp_servers.kitco_scraper', level='WARNING'):
            d = _extract(html)
        self.assertEqual(d['change_amount'], Decimal('0'))
        self.assertEqual(d['change_percent'], Decimal('0'))


class MobileRowTests(SimpleTestCase):
    def test_mobile_row_2026_signed(self):
        d = _extract(_mobile_only(_rows()))
        self.assertEqual(d['bid_price'], Decimal('3874.40'))
        self.assertEqual(d['change_amount'], Decimal('-146.100'))
        self.assertEqual(d['change_percent'], Decimal('-3.63'))
        self.assertEqual(d['ask_price'], Decimal('3874.40') * Decimal('1.0005'))

    def test_mobile_row_legacy_unsigned_up(self):
        html = '<div class="BidAskGridMobile_gridder__x"><span>Gold</span><span>4364.50</span><span class="changeUp">33.10(0.76%)</span></div>'
        d = _extract(html)
        self.assertEqual(d['bid_price'], Decimal('4364.50'))
        self.assertEqual(d['change_amount'], Decimal('33.10'))
        self.assertEqual(d['change_percent'], Decimal('0.76'))

    def test_mobile_row_legacy_unsigned_down_class(self):
        html = '<div class="BidAskGridMobile_gridder__x"><span>Gold</span><span>4364.50</span><span class="changeDown">33.10(0.75%)</span></div>'
        d = _extract(html)
        self.assertEqual(d['change_amount'], Decimal('-33.10'))
        self.assertEqual(d['change_percent'], Decimal('-0.75'))

    def test_mobile_row_with_percent_only_keeps_the_percent(self):
        # The dollar group is optional in MOBILE_ROW_RE; a printed percent
        # is the page's reading and is stored, not zeroed as a misread.
        html = '<div class="BidAskGridMobile_gridder__x"><span>Gold</span><span>4364.50</span><span class="changeUp">(0.76%)</span></div>'
        d = _extract(html)
        self.assertEqual(d['bid_price'], Decimal('4364.50'))
        self.assertEqual(d['change_amount'], Decimal('0'))
        self.assertEqual(d['change_percent'], Decimal('0.76'))

    def test_mobile_row_without_change_keeps_bid(self):
        html = '<div class="BidAskGridMobile_rowGrid__x"><span>Gold</span><span>3,874.40</span></div>'
        d = _extract(html)
        self.assertEqual(d['bid_price'], Decimal('3874.40'))
        self.assertEqual(d['change_amount'], Decimal('0'))


class FallbackTests(SimpleTestCase):
    def test_partial_scrape_is_kept_and_logged(self):
        three = [{'metal': 'XAU'}, {'metal': 'XPT'}, {'metal': 'XPD'}]
        scraper = KitcoScraper()
        with patch.object(scraper, 'scrape_all_prices', return_value=three), \
                patch.object(scraper.session, 'get') as get, \
                self.assertLogs('mcp_servers.kitco_scraper', level='WARNING'):
            self.assertEqual(scraper.scrape_with_fallback(), three)
        get.assert_not_called()

    def test_failed_scrape_is_an_empty_list(self):
        scraper = KitcoScraper()
        with patch.object(scraper, 'scrape_all_prices', return_value=None), \
                self.assertLogs('mcp_servers.kitco_scraper', level='WARNING'):
            self.assertEqual(scraper.scrape_with_fallback(), [])


class HelperTests(SimpleTestCase):
    def test_dec_accepts_every_sign_and_commas(self):
        self.assertEqual(kitco_scraper._dec('1,234.500'), Decimal('1234.500'))
        self.assertEqual(kitco_scraper._dec('-1,234.50'), Decimal('-1234.50'))
        self.assertEqual(kitco_scraper._dec('−3.63'), Decimal('-3.63'))
        self.assertEqual(kitco_scraper._dec('–3.63'), Decimal('-3.63'))
        self.assertEqual(kitco_scraper._dec('+3.63'), Decimal('3.63'))

    def test_apply_direction_never_negates_twice(self):
        self.assertEqual(kitco_scraper._apply_direction(Decimal('-1'), Decimal('-2'), True),
                         (Decimal('-1'), Decimal('-2')))
        self.assertEqual(kitco_scraper._apply_direction(Decimal('1'), Decimal('2'), True),
                         (Decimal('-1'), Decimal('-2')))
        self.assertEqual(kitco_scraper._apply_direction(Decimal('1'), Decimal('2'), False),
                         (Decimal('1'), Decimal('2')))

    def test_sane_change_accepts_the_four_2026_10_30_rows(self):
        for amount, percent, bid in (('-146.100', '-3.63', '3874.40'), ('-3.040', '-5.84', '49.00'),
                                     ('-53.000', '-3.58', '1429.00'), ('-25.000', '-2.54', '961.00')):
            self.assertEqual(
                kitco_scraper._sane_change(Decimal(amount), Decimal(percent), Decimal(bid), 'x'),
                (Decimal(amount), Decimal(percent)))

    def test_sane_change_keeps_a_tiny_move_that_rounds_to_zero_percent(self):
        self.assertEqual(
            kitco_scraper._sane_change(Decimal('0.100'), Decimal('0'), Decimal('3874.40'), 'x'),
            (Decimal('0.100'), Decimal('0')))

    def test_sane_change_rejects_a_dollar_move_in_the_percent_column(self):
        with self.assertLogs('mcp_servers.kitco_scraper', level='WARNING'):
            self.assertEqual(
                kitco_scraper._sane_change(Decimal('0'), Decimal('-143.00'), Decimal('3877.50'), 'x'),
                (Decimal('0'), Decimal('0')))
