"""An older page of a Webflow list is read as the server sends it
(2026-11-24). No database.

Avino's news page holds three lists, each numbered by its own query key
(?72ef64b7_page=2). The server renders the page asked for; the site's own
script then draws the first page over it, so the browser's copy of every
older page held the newest four releases.
"""

from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc


class WebflowListPageTests(SimpleTestCase):
    def test_a_numbered_page_of_a_webflow_list(self):
        for url in ('https://www.avino.com/news-media?72ef64b7_page=2',
                    'https://x.test/news?utm_source=a&394D3F63_page=11',
                    'https://x.test/news?73047391_page=3&ref=1'):
            self.assertTrue(wc._is_webflow_list_page(url), url)

    def test_other_page_keys_and_addresses(self):
        for url in ('https://www.avino.com/news-media',
                    'https://x.test/news?page=2',
                    'https://x.test/news/page/2/',
                    'https://x.test/news?e-page-01d083e=2',
                    'https://x.test/news?rg_page=2',
                    'https://x.test/news?my_page=2',
                    'https://x.test/news?72ef64b7_page=two',
                    'https://x.test/news?page_id=72'):
            self.assertFalse(wc._is_webflow_list_page(url), url)

    def test_the_sent_page_stands_in_for_the_browser_result(self):
        page = wc._SentPage('<html><body>sent</body></html>')
        self.assertTrue(page.success)
        self.assertEqual(page.status_code, 200)
        self.assertIn('sent', page.html)
        self.assertFalse(wc._is_rate_limit_answer(page))
