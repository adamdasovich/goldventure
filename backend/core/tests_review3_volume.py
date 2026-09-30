"""
Stockwatch volume: a venue row is judged against a reference the bad rows
cannot inflate (review 3, finding B4).

Review 2 judged each non-listing venue row against every other row put
together, so two phantoms on different venues covered for each other (each
about 1x "the rest"), and its 1M share floor let a 900K phantom stand on a
stock trading 20K. The reference is now the listing exchange's own row, or
with no listing row on the page the median of the other venue rows, and the
floor is 100K. The stored figure stays the consolidated total less the rows
left out: the listing row plus every plausible venue.

    rows                                                   review 2     this rule
    TSX 3,380K + Alpha 300,000K + Omega 300,000K        603,380,000     3,380,000
    TSX-V 20K + Alpha 900K                                  920,000        20,000
    TSX-V 500K + Alpha 2,000K (a genuine 4x day)          2,500,000     2,500,000

The captured pages come from core/tests_review2_vol.py, whose rule this
replaces; that module's page-level expectations must not move.
"""
from django.test import SimpleTestCase

from core.tests_review2_vol import ABX_0928_CLOSE, RPX_0928_1530, _table


def _vol(*args, **kwargs):
    from mcp_servers.stock_price_scraper import StockPriceScraper
    return StockPriceScraper._all_venue_volume(*args, **kwargs)


LOGGER = 'mcp_servers.stock_price_scraper'


class ListingRowReferenceTests(SimpleTestCase):
    """With the listing row on the page, every other row is judged against it."""

    def test_two_phantoms_on_different_venues_are_both_left_out(self):
        # Review 2: each phantom was about 1x the rest, so both stayed (603,380,000).
        with self.assertLogs(LOGGER, 'WARNING') as logs:
            volume = _vol(603_380_000, [('Alpha - A', 300_000_000), ('Omega - O', 300_000_000)],
                          3_380_000, 'ABX')
        self.assertEqual(volume, 3_380_000)
        self.assertEqual(len(logs.output), 2)
        self.assertIn("Alpha - A's 300,000,000 shares, 88.8x the listing row", logs.output[0])
        self.assertIn("Omega - O's 300,000,000 shares", logs.output[1])

    def test_sub_million_phantom_on_a_thin_stock_is_left_out(self):
        # Review 2's 1M floor kept this (920,000 stored, 46x the day's real volume).
        with self.assertLogs(LOGGER, 'WARNING') as logs:
            volume = _vol(920_000, [('Alpha - A', 900_000)], 20_000, 'XYZ')
        self.assertEqual(volume, 20_000)
        self.assertIn("45.0x the listing row", logs.output[0])

    def test_a_genuine_day_at_four_times_the_listing_row_is_kept(self):
        with self.assertNoLogs(LOGGER, 'WARNING'):
            volume = _vol(2_500_000, [('Alpha - A', 2_000_000)], 500_000, 'XYZ')
        self.assertEqual(volume, 2_500_000)
        # The same day on a Stockwatch page: RPX at 15:30 with Alpha at 4x its TSX-V row.
        from mcp_servers.stock_price_scraper import StockPriceScraper
        soup = _table(RPX_0928_1530)
        soup.find('tr', class_='UpdCRPX-').find('td', class_='UpdV').string = '1,874.5'
        soup.find('tr', class_='atsrowCRPX-A').find('td', class_='UpdV').string = '1,162.0'
        with self.assertNoLogs(LOGGER, 'WARNING'):
            q = StockPriceScraper()._parse_quote_table(soup, 'RPX', 'V')
        self.assertEqual(q['volume'], 1_874_500)

    def test_stored_total_is_the_listing_row_plus_the_plausible_venues(self):
        venues = [('Alpha - A', 300_000_000), ('CXC - X', 961_600),
                  ('Omega - O', 300_000_000), ('NEO ATS - U', 186_300)]
        with self.assertLogs(LOGGER, 'WARNING'):
            volume = _vol(604_527_900, venues, 3_380_000, 'ABX')
        self.assertEqual(volume, 3_380_000 + 961_600 + 186_300)

    def test_thresholds_against_the_listing_row(self):
        # Exactly 10x the listing row is kept; just over is left out.
        self.assertEqual(_vol(220_000, [('Alpha - A', 200_000)], 20_000), 220_000)
        with self.assertLogs(LOGGER, 'WARNING'):
            self.assertEqual(_vol(220_100, [('Alpha - A', 200_100)], 20_000), 20_000)
        # Review 2's boundary case still holds: 10M against 1M.
        self.assertEqual(_vol(11_000_000, [('Alpha - A', 10_000_000)], 1_000_000), 11_000_000)
        with self.assertLogs(LOGGER, 'WARNING'):
            self.assertEqual(_vol(11_000_100, [('Alpha - A', 10_000_100)], 1_000_000), 1_000_000)

    def test_a_row_under_the_floor_is_never_left_out(self):
        from mcp_servers.stock_price_scraper import StockPriceScraper as S
        self.assertEqual(S.BAD_PRINT_MIN_SHARES, 100_000)
        # 20x the listing row and under the floor: kept. At the floor: kept. Over it: out.
        with self.assertNoLogs(LOGGER, 'WARNING'):
            self.assertEqual(_vol(104_999, [('Alpha - A', 99_999)], 5_000), 104_999)
            self.assertEqual(_vol(105_000, [('Alpha - A', 100_000)], 5_000), 105_000)
        with self.assertLogs(LOGGER, 'WARNING'):
            self.assertEqual(_vol(105_100, [('Alpha - A', 100_100)], 5_000), 5_000)

    def test_an_empty_listing_row_makes_the_floor_the_reference(self):
        # The listing exchange has not traded yet (QZM at 09:30): a reference
        # of zero would take out every row over the floor, so the floor
        # stands in and rows up to ten times it (1M, review 2's floor) stay.
        with self.assertNoLogs(LOGGER, 'WARNING'):
            self.assertEqual(_vol(2_000, [('Omega - O', 2_000)], 0), 2_000)
            self.assertEqual(_vol(150_000, [('Omega - O', 150_000)], 0), 150_000)
            self.assertEqual(_vol(1_000_000, [('Omega - O', 1_000_000)], 0), 1_000_000)
        with self.assertLogs(LOGGER, 'WARNING') as logs:
            self.assertEqual(_vol(1_000_100, [('Omega - O', 1_000_100)], 0), 0)
        self.assertIn("10.0x the share floor (the listing row is empty)", logs.output[0])
        # Two phantoms and a genuine row before the listing exchange opens.
        with self.assertLogs(LOGGER, 'WARNING') as logs:
            self.assertEqual(_vol(600_150_000, [('Alpha - A', 300_000_000), ('Omega - O', 150_000),
                                                ('CXC - X', 300_000_000)], 0), 150_000)
        self.assertEqual(len(logs.output), 2)


class MedianReferenceTests(SimpleTestCase):
    """Without a listing row, a row is judged against the median of the others."""

    def test_no_listing_row_uses_the_median_of_the_other_rows(self):
        venues = [('Alpha - A', 300_000_000), ('CXC - X', 900_000), ('NEO ATS - U', 600_000),
                  ('Lynx - Y', 300_000), ('Omega - O', 200_000)]
        with self.assertLogs(LOGGER, 'WARNING') as logs:
            volume = _vol(302_000_000, venues, None, 'ABX')
        # Alpha against the median of the other four (450,000); CXC at 900K is
        # 2x the median of its others (also 450,000) and stays, where against
        # the sum it would have been hidden by Alpha.
        self.assertEqual(volume, 2_000_000)
        self.assertEqual(len(logs.output), 1)
        self.assertIn("Alpha - A's 300,000,000 shares, 666.7x the median venue row (450,000)",
                      logs.output[0])

    def test_two_phantoms_do_not_inflate_the_median(self):
        venues = [('Alpha - A', 300_000_000), ('Omega - O', 300_000_000), ('CXC - X', 900_000),
                  ('NEO ATS - U', 600_000), ('Lynx - Y', 300_000), ('CX2 - H', 200_000)]
        with self.assertLogs(LOGGER, 'WARNING') as logs:
            volume = _vol(602_000_000, venues, None, 'ABX')
        self.assertEqual(volume, 2_000_000)
        self.assertEqual(len(logs.output), 2)

    def test_sub_million_phantom_without_a_listing_row(self):
        venues = [('Alpha - A', 900_000), ('Omega - O', 50_000), ('CXC - X', 40_000),
                  ('Lynx - Y', 40_000)]
        with self.assertLogs(LOGGER, 'WARNING'):
            self.assertEqual(_vol(1_030_000, venues, None), 130_000)

    def test_captured_page_without_its_listing_row(self):
        # ABX on 2026-09-28 with the TSX row cut: the consolidated figure still
        # exceeds the venue rows by the TSX's 3,379,600, so Alpha is judged
        # against that and CXC's 961.6K stays.
        from mcp_servers.stock_price_scraper import StockPriceScraper
        soup = _table(ABX_0928_CLOSE)
        soup.find('tr', class_='atsrowCABX-T').decompose()
        with self.assertLogs(LOGGER, 'WARNING') as logs:
            q = StockPriceScraper()._parse_quote_table(soup, 'ABX', 'T')
        self.assertEqual(q['volume'], 5_216_500)
        self.assertEqual(len(logs.output), 1)
        self.assertIn("the volume off the venue rows (3,379,600)", logs.output[0])

    def test_a_single_venue_row_is_returned_unchanged(self):
        # Nothing to judge it against.
        with self.assertNoLogs(LOGGER, 'WARNING'):
            self.assertEqual(_vol(300_000_000, [('Alpha - A', 300_000_000)], None), 300_000_000)
            self.assertEqual(_vol(5_000_000, [('Omega - O', 5_000_000)], None), 5_000_000)
        # Two rows and no listing row: each is the other's reference.
        with self.assertNoLogs(LOGGER, 'WARNING'):
            self.assertEqual(_vol(600_000, [('Alpha - A', 400_000), ('Omega - O', 200_000)], None),
                             600_000)
        with self.assertLogs(LOGGER, 'WARNING'):
            self.assertEqual(_vol(5_200_000, [('Alpha - A', 5_000_000), ('Omega - O', 200_000)], None),
                             200_000)

    def test_fallbacks_are_unchanged(self):
        # No consolidated volume, or parts above it: the listing row, else the total.
        self.assertEqual(_vol(0, [('Alpha - A', 900_000)], 20_000), 20_000)
        self.assertEqual(_vol(5_000, [('Alpha - A', 9_000)], None), 5_000)
        self.assertEqual(_vol(5_000, [('Alpha - A', 9_000)], 4_000), 4_000)
        self.assertEqual(_vol(0, [], None), 0)
