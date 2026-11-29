"""A month, a day, a slash, then the year (2026-11-28, C3 Metals). No database.

C3's news links read "Nov. 09/ 2026 C3 Metals Geophysical Surveys ...": the
link-text parser knew a full month name with a comma, the date-only parser a
full month name with a slash (GoldMining: "January 22 / 2026"), and neither an
abbreviated month with a slash, so every C3 release after January was read
undated and none was stored.
"""

from django.test import SimpleTestCase

from mcp_servers.website_crawler import clean_news_title, parse_date_comprehensive, parse_date_standalone


class SlashYearDateTests(SimpleTestCase):
    def test_link_text_with_an_abbreviated_month_and_a_slash(self):
        self.assertEqual(
            parse_date_comprehensive('Nov. 09/ 2026 C3 Metals Geophysical Surveys Confirm Large Porphyry Targets'),
            ('2026-11-09', 'C3 Metals Geophysical Surveys Confirm Large Porphyry Targets'))
        self.assertEqual(parse_date_comprehensive('Sep. 17/ 2026 C3 Metals Identifies Multiple Anomalies')[0],
                         '2026-09-17')
        self.assertEqual(parse_date_comprehensive('Sept 17 / 2026 C3 Metals Identifies Multiple Anomalies')[0],
                         '2026-09-17')
        self.assertEqual(parse_date_comprehensive('January 22 / 2026 GoldMining Announces Results')[0],
                         '2026-01-22')

    def test_the_headline_loses_the_date(self):
        self.assertEqual(
            clean_news_title('Nov. 09/ 2026 C3 Metals Geophysical Surveys Confirm Large Porphyry Targets',
                             'https://www.c3metals.com/news/geophysical-surveys'),
            'C3 Metals Geophysical Surveys Confirm Large Porphyry Targets')

    def test_a_date_element(self):
        self.assertEqual(parse_date_standalone('Nov. 09/ 2026'), '2026-11-09')
        self.assertEqual(parse_date_standalone('Sept. 17/ 2026'), '2026-09-17')
        self.assertEqual(parse_date_standalone('Mar 3 / 2026'), '2026-03-03')

    def test_the_formats_read_before_are_unchanged(self):
        self.assertEqual(parse_date_standalone('January 22 / 2026'), '2026-01-22')
        self.assertEqual(parse_date_standalone('Dec. 17, 2025'), '2025-12-17')
        self.assertEqual(parse_date_standalone('Nov 17 2025'), '2025-11-17')
        self.assertEqual(parse_date_comprehensive('January 5, 2026Lavras Gold Announces')[0], '2026-01-05')
        self.assertEqual(parse_date_comprehensive('Dec. 17, 2025 Morien Resources Update')[0], '2025-12-17')
        self.assertIsNone(parse_date_comprehensive('C3 Metals Intersects 64.9 Metres at Bellas Gate')[0])
