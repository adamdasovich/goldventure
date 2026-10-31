"""
Kitco precious-metals row parser (mcp_servers/kitco_scraper.py).

The grid parser has been re-broken by four page-format changes (silver
without a thousands comma, rhodium with no change cell, direction as a CSS
class, a signed change cell). Each observed row shape is pinned here from
core/test_data/kitco_rows_2026-10-30.txt, the live page of that evening.
The parser reads the row's cells from the DOM; a row it cannot reconcile is
dropped (None), never stored as a 0.00 change. No network, no database.
"""

from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from mcp_servers import kitco_scraper
from mcp_servers.kitco_scraper import KitcoScraper, scrape_and_save_metals_prices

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

# The grid's header row, which shares the gridifier class on the live page.
HEADER_ROW = (
    '<div class="BidAskGrid_gridifier__l1T1o"><span>Metal</span><span>Date</span>'
    '<span>Time</span><span>Bid</span><span>Ask</span><span>Change</span>'
    '<span>Low</span><span>High</span></div>'
)

# A flat day: Kitco prints 0.000 and 0.00% in the change cells.
ZERO_CHANGE_ROW = (
    '<div class="BidAskGrid_gridifier__l1T1o"><span class="BidAskGrid_bold__vjdF5">'
    '<a class="BidAskGrid_bold__vjdF5" href="/charts/platinum">PLATINUM</a></span>'
    '<span>Oct 31, 2026</span><span>09:00</span><span class="">1,429.00</span>'
    '<span class="">1,439.00</span><div class="BidAskGrid_changeRow__407Qp">'
    '<div class="BidAskGrid_change__ALV4Z"><div class="BidAskGrid_changeNeutral__PHOEM">0.000</div></div>'
    '<div class="BidAskGrid_change__ALV4Z"><div class="BidAskGrid_changeNeutral__PHOEM">0.00%</div></div>'
    '</div><span class="">1,420.00</span><span class="">1,440.00</span></div>'
)

EXPECTED_2026_10_30 = {
    'gold': ('XAU', '3874.40', '3876.40', '-146.100', '-3.63', '3869.30', '4027.30'),
    'silver': ('XAG', '49.00', '49.25', '-3.040', '-5.84', '48.74', '53.13'),
    'rhodium': ('XRH', '8550.00', '9550.00', '0', '0', '7200.00', '10600.00'),
}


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
    def test_every_fixture_row_reads_cell_by_cell(self):
        html = HEADER_ROW + _rows()
        for metal, (symbol, bid, ask, change, pct, low, high) in EXPECTED_2026_10_30.items():
            with self.subTest(metal=metal):
                d = _extract(html, metal, symbol)
                self.assertEqual(d['metal'], symbol)
                self.assertEqual(d['metal_name'], metal.capitalize())
                self.assertEqual(d['bid_price'], Decimal(bid))
                self.assertEqual(d['ask_price'], Decimal(ask))
                self.assertEqual(d['change_amount'], Decimal(change))
                self.assertEqual(d['change_percent'], Decimal(pct))
                self.assertEqual(d['low_price'], Decimal(low))
                self.assertEqual(d['high_price'], Decimal(high))

    def test_return_shape_is_unchanged(self):
        d = _extract(_desktop_only(_rows()))
        self.assertEqual(
            set(d), {'metal', 'metal_name', 'bid_price', 'ask_price', 'change_amount',
                     'change_percent', 'high_price', 'low_price'})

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

    def test_rhodium_empty_change_cell_is_a_genuine_zero(self):
        d = _extract(_desktop_only(_rows()), 'rhodium', 'XRH')
        self.assertEqual(d['bid_price'], Decimal('8550.00'))
        self.assertEqual(d['ask_price'], Decimal('9550.00'))
        self.assertEqual(d['change_amount'], Decimal('0'))
        self.assertEqual(d['change_percent'], Decimal('0'))
        self.assertEqual(d['low_price'], Decimal('7200.00'))
        self.assertEqual(d['high_price'], Decimal('10600.00'))

    def test_printed_zero_change_row_is_kept_as_zero(self):
        d = _extract(ZERO_CHANGE_ROW, 'platinum', 'XPT')
        self.assertIsNotNone(d)
        self.assertEqual(d['bid_price'], Decimal('1429.00'))
        self.assertEqual(d['ask_price'], Decimal('1439.00'))
        self.assertEqual(d['change_amount'], Decimal('0'))
        self.assertEqual(d['change_percent'], Decimal('0'))
        self.assertEqual(d['low_price'], Decimal('1420.00'))
        self.assertEqual(d['high_price'], Decimal('1440.00'))

    def test_header_row_is_not_a_metal(self):
        with self.assertLogs('mcp_servers.kitco_scraper', level='WARNING'):
            self.assertIsNone(_extract(HEADER_ROW, 'gold', 'XAU'))
        d = _extract(HEADER_ROW + ROW_2025)
        self.assertEqual(d['bid_price'], Decimal('4366.10'))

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

    def test_two_decimal_change_cell_reads_as_the_change(self):
        # Each value is its own cell now, so a two-decimal change is not
        # ambiguous with the percent; it is read and reconciled as usual.
        d = _extract(_desktop_only(_rows()).replace('>-146.100<', '>-146.10<'))
        self.assertEqual(d['change_amount'], Decimal('-146.10'))
        self.assertEqual(d['change_percent'], Decimal('-3.63'))

    def test_cells_are_read_by_position_in_the_dom_not_by_text_shape(self):
        # Whitespace and markup inside a cell do not move the values.
        html = (_desktop_only(_rows())
                .replace('<span class="">3,874.40</span>', '<span class=""> <b>3,874.40</b> </span>')
                .replace('>-146.100<', '> -146.100 <'))
        d = _extract(html)
        self.assertEqual(d['bid_price'], Decimal('3874.40'))
        self.assertEqual(d['change_amount'], Decimal('-146.100'))


class DroppedRowTests(SimpleTestCase):
    """A reading the parser cannot reconcile drops the metal, never stores 0."""

    def assertDropped(self, html, metal='gold', symbol='XAU', needle=None):
        with self.assertLogs('mcp_servers.kitco_scraper', level='WARNING') as logs:
            self.assertIsNone(_extract(html, metal, symbol))
        joined = '\n'.join(logs.output)
        self.assertIn(metal, joined)
        if needle:
            self.assertIn(needle, joined)
        return joined

    def test_corrupted_change_cell_is_dropped_not_zeroed(self):
        html = _desktop_only(_rows()).replace('>-146.100<', '>-14x6.100<')
        self.assertDropped(html, needle='-14x6.100')

    def test_dollar_change_in_the_percent_cell_is_dropped(self):
        # The 2026-10-30 breakage: the homepage showed gold down 143%.
        html = _desktop_only(_rows()).replace('>-3.63%<', '>-146.100%<')
        self.assertDropped(html, needle='146.100')

    def test_inconsistent_change_and_percent_are_dropped(self):
        html = _desktop_only(_rows()).replace('>-3.63%<', '>-13.63%<')
        self.assertDropped(html, needle='13.63')

    def test_percent_cell_without_percent_sign_is_dropped(self):
        html = _desktop_only(_rows()).replace('>-3.63%<', '>-3.63<')
        self.assertDropped(html)

    def test_missing_change_cells_are_dropped(self):
        html = _desktop_only(_rows()).replace('BidAskGrid_change__ALV4Z', 'BidAskGrid_cell__ALV4Z')
        self.assertDropped(html, needle='change cells')

    def test_missing_bid_ask_cells_are_dropped(self):
        html = _desktop_only(_rows()).replace('<span class="">3,876.40</span>', '')
        html = html.replace('<span class="">3,874.40</span>', '')
        self.assertDropped(html, needle='bid/ask')

    def test_missing_row_is_dropped(self):
        self.assertDropped(_desktop_only(_rows()), 'platinum', 'XPT')

    def test_mobile_grid_alone_is_not_read(self):
        # The mobile grid is on the same page as the desktop grid and carries
        # no ask, low or high; it is no longer a fallback.
        self.assertDropped(_mobile_only(_rows()))

    def test_silver_misread_leaves_gold_intact(self):
        html = _desktop_only(_rows()).replace('>-5.84%<', '>-15.84%<')
        with self.assertLogs('mcp_servers.kitco_scraper', level='WARNING'):
            self.assertIsNone(_extract(html, 'silver', 'XAG'))
        self.assertEqual(_extract(html)['change_amount'], Decimal('-146.100'))


class FallbackTests(SimpleTestCase):
    def test_partial_scrape_is_kept_and_logged_with_the_missing_metal(self):
        three = [{'metal': 'XAU'}, {'metal': 'XPT'}, {'metal': 'XPD'}]
        scraper = KitcoScraper()
        with patch.object(scraper, 'scrape_all_prices', return_value=three), \
                patch.object(scraper.session, 'get') as get, \
                self.assertLogs('mcp_servers.kitco_scraper', level='WARNING') as logs:
            self.assertEqual(scraper.scrape_with_fallback(), three)
        get.assert_not_called()
        self.assertIn('XAG', logs.output[-1])
        self.assertEqual(scraper.missing_metals(three), ['XAG'])

    def test_failed_scrape_is_an_empty_list(self):
        scraper = KitcoScraper()
        with patch.object(scraper, 'scrape_all_prices', return_value=None), \
                self.assertLogs('mcp_servers.kitco_scraper', level='WARNING'):
            self.assertEqual(scraper.scrape_with_fallback(), [])

    def test_result_lists_the_dropped_metals(self):
        three = [
            {'metal': s, 'metal_name': s, 'bid_price': Decimal('1'), 'ask_price': Decimal('1')}
            for s in ('XAU', 'XPT', 'XPD')
        ]
        with patch.object(KitcoScraper, 'scrape_all_prices', return_value=three), \
                patch.object(KitcoScraper, 'save_to_database', return_value=3), \
                self.assertLogs('mcp_servers.kitco_scraper', level='WARNING'):
            result = scrape_and_save_metals_prices()
        self.assertTrue(result['success'])
        self.assertEqual(result['metals'], ['XAU', 'XPT', 'XPD'])
        self.assertEqual(result['missing'], ['XAG'])

    def test_metals_task_warns_about_the_dropped_metals(self):
        from core.tasks import scrape_metals_prices_task
        result = {'success': True, 'scraped': 3, 'saved': 3, 'timestamp': 't',
                  'metals': ['XAU', 'XPT', 'XPD'], 'missing': ['XAG']}
        with patch('mcp_servers.kitco_scraper.scrape_and_save_metals_prices', return_value=result), \
                self.assertLogs('core.tasks', level='WARNING') as logs:
            self.assertEqual(scrape_metals_prices_task.run(), result)
        self.assertIn('XAG', logs.output[-1])
        self.assertIn('missing', logs.output[-1])

    def test_metals_task_is_quiet_when_every_metal_parsed(self):
        from core.tasks import scrape_metals_prices_task
        result = {'success': True, 'scraped': 4, 'saved': 4, 'timestamp': 't',
                  'metals': ['XAU', 'XAG', 'XPT', 'XPD'], 'missing': []}
        with patch('mcp_servers.kitco_scraper.scrape_and_save_metals_prices', return_value=result), \
                self.assertLogs('core.tasks', level='INFO') as logs:
            self.assertEqual(scrape_metals_prices_task.run(), result)
        self.assertFalse([line for line in logs.output if line.startswith('WARNING')])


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

    def test_sane_change_keeps_a_genuine_zero(self):
        self.assertEqual(
            kitco_scraper._sane_change(Decimal('0'), Decimal('0'), Decimal('3874.40'), 'x'),
            (Decimal('0'), Decimal('0')))

    def test_sane_change_rejects_a_dollar_move_in_the_percent_column(self):
        with self.assertLogs('mcp_servers.kitco_scraper', level='WARNING') as logs:
            self.assertIsNone(
                kitco_scraper._sane_change(Decimal('0'), Decimal('-143.00'), Decimal('3877.50'), 'x',
                                           cells={'change': ['', '-143.00%']}))
        self.assertIn("'-143.00%'", logs.output[0])

    def test_parse_change_cell(self):
        self.assertEqual(kitco_scraper._parse_change_cell('-146.100'), Decimal('-146.100'))
        self.assertEqual(kitco_scraper._parse_change_cell('1,234.5'), Decimal('1234.5'))
        self.assertEqual(kitco_scraper._parse_change_cell('0.00'), Decimal('0'))
        self.assertIsNone(kitco_scraper._parse_change_cell('-14x6.100'))
        self.assertIsNone(kitco_scraper._parse_change_cell('-3.63%'))
        self.assertIsNone(kitco_scraper._parse_change_cell(''))
