"""
A company's newsletter in its news list is not a release (a newsletter path in
website_crawler.NON_RELEASE_PATH_PATTERNS, checked in _add_news_item through
is_non_release_path, 2026-12-04). Bold Ventures files a monthly "Investor's Brief"
under /newsletter/ and the 2026-12-04 crawl stored November's the day after an editor
rejected September's; NexGold and Generation Mining name the newsletter in the slug.
No database, no network.
"""

from datetime import datetime

from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

CUTOFF = datetime(2025, 1, 1)


def _add(title, url):
    news_by_url = {}
    return wc._add_news_item(news_by_url, {'title': title, 'url': url, 'date': '2026-11-28'}, CUTOFF, 'TEST')


class NewsletterPathTests(SimpleTestCase):
    def test_newsletters_are_refused(self):
        for title, url in (
            ("Investor's Brief - November 2026",
             'https://www.boldventuresinc.com/newsletter/investors-brief-november-2026/'),
            ('September 2026 Newsletter', 'https://nexgold.com/september-2026-newsletter/'),
            ('Generation Mining Yearend 2025 Newsletter',
             'https://genmining.com/news/2025/generation-mining-yearend-2025-newsletter/'),
            ("Gold Newsletter's Kai Hoffman interviews Peter Espig at Frankfurt's Deutsche Goldmesse",
             'https://nicolamining.com/gold-newsletters-kai-hoffman-interviews-peter-espig-at-frankfurts-deutsche-goldmesse/'),
            ('Acme Gold Newsletter', 'https://acme.test/newsletters/2026-q3.pdf'),
            ('Acme Gold Newsletter', 'https://acme.test/docs/acme_newsletter_2026.pdf'),
        ):
            self.assertTrue(wc.is_non_release_path(url), url)
            self.assertFalse(_add(title, url), url)

    def test_releases_stay(self):
        for url in ('https://acme.test/news/acme-gold-intersects-10-2-m-of-4-1-g-t-gold/',
                    # A word that merely contains the letters is not the word.
                    'https://acme.test/news/acme-appoints-newsletterman-as-director/',
                    'https://acme.test/news/2026/acme-closes-financing/'):
            self.assertFalse(wc.is_non_release_path(url), url)
        self.assertTrue(_add('Acme Gold Intersects 10.2 Metres of 4.1 g/t Gold at the Main Zone',
                             'https://acme.test/news/acme-gold-intersects-10-2-m-of-4-1-g-t-gold/'))
