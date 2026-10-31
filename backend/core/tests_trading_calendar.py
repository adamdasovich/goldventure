"""
core/trading_calendar.py: the rule-derived TSX holidays.

The hand-typed sets the rule replaced (2026 and 2027, trading_calendar.py
as of 2026-10-30) are pinned here verbatim as the regression check: a
change to the rule that moves any of those dates fails here and has to be
argued, not slipped in.
"""

from datetime import date, timedelta

from django.test import SimpleTestCase

from core import trading_calendar as tc

# Copied from the module before the rule replaced them. Do not regenerate
# these from the rule.
HAND_TYPED = {
    2026: {
        date(2026, 1, 1), date(2026, 2, 16), date(2026, 4, 3), date(2026, 5, 18),
        date(2026, 7, 1), date(2026, 8, 3), date(2026, 9, 7), date(2026, 10, 12),
        date(2026, 12, 25), date(2026, 12, 28),
    },
    2027: {
        date(2027, 1, 1), date(2027, 2, 15), date(2027, 3, 26), date(2027, 5, 24),
        date(2027, 7, 1), date(2027, 8, 2), date(2027, 9, 6), date(2027, 10, 11),
        date(2027, 12, 27), date(2027, 12, 28),
    },
}

# TMX's published closures for years whose observance rules differ from
# 2026 / 2027: a weekend New Year's Day and Canada Day (2022, 2023), a
# Saturday Christmas (2021) and a Sunday one (2022).
PUBLISHED = {
    2021: {
        date(2021, 1, 1), date(2021, 2, 15), date(2021, 4, 2), date(2021, 5, 24),
        date(2021, 7, 1), date(2021, 8, 2), date(2021, 9, 6), date(2021, 10, 11),
        date(2021, 12, 27), date(2021, 12, 28),
    },
    2022: {
        date(2022, 1, 3), date(2022, 2, 21), date(2022, 4, 15), date(2022, 5, 23),
        date(2022, 7, 1), date(2022, 8, 1), date(2022, 9, 5), date(2022, 10, 10),
        date(2022, 12, 26), date(2022, 12, 27),
    },
    2023: {
        date(2023, 1, 2), date(2023, 2, 20), date(2023, 4, 7), date(2023, 5, 22),
        date(2023, 7, 3), date(2023, 8, 7), date(2023, 9, 4), date(2023, 10, 9),
        date(2023, 12, 25), date(2023, 12, 26),
    },
}


class HolidayRuleTests(SimpleTestCase):
    def test_rule_reproduces_the_hand_typed_sets(self):
        for year, expected in HAND_TYPED.items():
            got = tc.tsx_holidays(year)
            self.assertEqual(
                sorted(got), sorted(expected),
                f"{year}: rule-only {sorted(got - expected)}, hand-typed-only {sorted(expected - got)}",
            )

    def test_rule_matches_published_years_with_weekend_observances(self):
        for year, expected in PUBLISHED.items():
            got = tc.tsx_holidays(year)
            self.assertEqual(
                sorted(got), sorted(expected),
                f"{year}: rule-only {sorted(got - expected)}, published-only {sorted(expected - got)}",
            )

    def test_ten_closures_every_year_all_on_weekdays(self):
        for year in range(2020, 2041):
            days = tc.tsx_holidays(year)
            self.assertEqual(len(days), 10, year)
            self.assertTrue(all(d.weekday() < 5 for d in days), year)
            self.assertTrue(all(d.year == year for d in days), year)

    def test_easter(self):
        self.assertEqual(tc.easter_sunday(2026), date(2026, 4, 5))
        self.assertEqual(tc.easter_sunday(2027), date(2027, 3, 28))
        self.assertEqual(tc.easter_sunday(2028), date(2028, 4, 16))
        self.assertEqual(tc.easter_sunday(2038), date(2038, 4, 25))  # latest possible
        self.assertEqual(tc.easter_sunday(2285), date(2285, 3, 22))  # earliest possible

    def test_2028_observances(self):
        # Saturday Jan 1 and Saturday Jul 1 move to the Monday; Christmas on
        # a Monday keeps the pair as dated.
        got = tc.tsx_holidays(2028)
        self.assertIn(date(2028, 1, 3), got)
        self.assertIn(date(2028, 7, 3), got)
        self.assertIn(date(2028, 12, 25), got)
        self.assertIn(date(2028, 12, 26), got)
        self.assertNotIn(date(2028, 1, 1), got)

    def test_christmas_pair_by_weekday(self):
        # Friday (2026), Saturday (2027), Sunday (2032), midweek (2029).
        self.assertEqual(sorted(d for d in tc.tsx_holidays(2026) if d.month == 12),
                         [date(2026, 12, 25), date(2026, 12, 28)])
        self.assertEqual(sorted(d for d in tc.tsx_holidays(2027) if d.month == 12),
                         [date(2027, 12, 27), date(2027, 12, 28)])
        self.assertEqual(date(2032, 12, 25).weekday(), 5)
        self.assertEqual(sorted(d for d in tc.tsx_holidays(2032) if d.month == 12),
                         [date(2032, 12, 27), date(2032, 12, 28)])
        self.assertEqual(date(2029, 12, 25).weekday(), 1)
        self.assertEqual(sorted(d for d in tc.tsx_holidays(2029) if d.month == 12),
                         [date(2029, 12, 25), date(2029, 12, 26)])

    def test_module_set_covers_the_feed_years_ahead(self):
        this_year = date.today().year
        for year in range(tc.FIRST_YEAR, this_year + tc.YEARS_AHEAD + 1):
            self.assertTrue(tc.tsx_holidays(year) <= tc.TSX_HOLIDAYS, year)

    def test_is_trading_day_reads_the_rule_outside_the_precomputed_set(self):
        # A year the module-level set never reached is still not a run of
        # trading days: Good Friday 2045 (Easter is April 9, 2045).
        self.assertEqual(tc.easter_sunday(2045), date(2045, 4, 9))
        self.assertFalse(tc.is_trading_day(date(2045, 4, 7)))
        self.assertTrue(tc.is_trading_day(date(2045, 4, 6)))
        self.assertEqual(tc.next_trading_day(date(2045, 4, 6)), date(2045, 4, 10))

    def test_victoria_day_is_the_monday_before_may_25(self):
        for year in range(2020, 2041):
            vic = [d for d in tc.tsx_holidays(year) if d.month == 5][0]
            self.assertEqual(vic.weekday(), 0, year)
            self.assertTrue(date(year, 5, 18) <= vic <= date(year, 5, 24), year)
            self.assertGreater(date(year, 5, 25) - vic, timedelta(0))
