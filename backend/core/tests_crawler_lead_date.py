"""An undated link whose text opens with a month and day, to a file named for
that day with its year (2026-11-24, Inventus Mining). No database.

Each release there is one button: "October 22 -Inventus to showcase ..." to
/s/IVS_PR_2026-10-22-Final.pdf. The page prints no year, so every item came
back undated and none was stored.
"""

from datetime import datetime, timedelta

from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

PDF = 'https://www.inventusmining.com/s/IVS_PR_2026-10-22-Final.pdf'
LINK = 'October 22 -Inventus to showcase Pardo and Golden Rose at the 2026 New Orleans Investment Conference'
HEADLINE = 'Inventus to showcase Pardo and Golden Rose at the 2026 New Orleans Investment Conference'


class LeadDateTests(SimpleTestCase):
    def test_month_and_day_in_the_text_and_the_year_in_the_file_name(self):
        self.assertEqual(wc.date_from_lead_and_url(LINK, PDF), ('2026-10-22', HEADLINE))

    def test_other_ways_of_writing_the_lead_and_the_file(self):
        for title, url, day in (
            ('Oct. 22 – ' + HEADLINE, PDF, '2026-10-22'),
            ('October 22nd: ' + HEADLINE, PDF, '2026-10-22'),
            ('Sept 9 - ' + HEADLINE, 'https://x.test/s/PR_20250909.pdf', '2025-09-09'),
            ('May 5 | ' + HEADLINE, 'https://x.test/files/NR-2026_05_05-final.pdf', '2026-05-05'),
            ('November 10 - ' + HEADLINE, 'https://x.test/docs/Release-Nov-10-2025.pdf', '2025-11-10'),
        ):
            self.assertEqual(wc.date_from_lead_and_url(title, url), (day, HEADLINE), title)

    def test_the_two_must_agree(self):
        self.assertIsNone(wc.date_from_lead_and_url('October 23 -' + HEADLINE, PDF))
        self.assertIsNone(wc.date_from_lead_and_url('November 22 -' + HEADLINE, PDF))

    def test_one_sign_alone_is_not_a_date(self):
        # A file name's date with no month and day on the page: a period end, a meeting.
        self.assertIsNone(wc.date_from_lead_and_url('Financial Statements for the Third Quarter of 2026',
                                                    'https://x.test/s/FS_2026-09-30.pdf'))
        # A month and day with no year anywhere.
        self.assertIsNone(wc.date_from_lead_and_url(LINK, 'https://x.test/s/IVS_PR_Final.pdf'))
        # The year and month of an uploads folder are not the file's date.
        self.assertIsNone(wc.date_from_lead_and_url('October 22 -' + HEADLINE,
                                                    'https://x.test/wp-content/uploads/2026/10/22-things.pdf'))

    def test_a_headline_that_only_opens_like_a_date_is_left(self):
        self.assertIsNone(wc.date_from_lead_and_url('May 2026 Corporate Update', PDF))
        self.assertIsNone(wc.date_from_lead_and_url('October 22 - Update', PDF))   # too short to be a headline
        for bad in (None, ''):
            self.assertIsNone(wc.date_from_lead_and_url(bad, PDF))
            self.assertIsNone(wc.date_from_lead_and_url(LINK, bad))

    def test_a_date_past_today_is_refused(self):
        ahead = datetime.now() + timedelta(days=40)
        title = f'{ahead:%B} {ahead.day} -' + HEADLINE
        self.assertIsNone(wc.date_from_lead_and_url(title, f'https://x.test/s/PR_{ahead:%Y-%m-%d}.pdf'))


class SharedGateTests(SimpleTestCase):
    def setUp(self):
        wc._seen_slugs.set({})
        wc._dated_seen.set([0, 0])
        wc._non_release_urls.set(set())

    def test_the_undated_item_is_dated_and_loses_its_lead(self):
        collected = {}
        item = {'title': LINK, 'url': PDF, 'date': None, 'document_type': 'news_release'}
        self.assertTrue(wc._add_news_item(collected, item, datetime(2022, 1, 1), 'LINK'))
        self.assertEqual((item['date'], item['year'], item['title']), ('2026-10-22', '2026', HEADLINE))

    def test_an_item_with_a_date_of_its_own_keeps_it(self):
        collected = {}
        item = {'title': LINK, 'url': PDF, 'date': '2026-10-21', 'document_type': 'news_release'}
        wc._add_news_item(collected, item, datetime(2022, 1, 1), 'LINK')
        self.assertEqual(item['date'], '2026-10-21')
