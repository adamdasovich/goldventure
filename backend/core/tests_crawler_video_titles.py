"""
A company's own video post in its news list is not a release (website_crawler.is_video_title,
checked in _add_news_item, 2026-12-02). Trinity Silver's /news-media lists "Video: ..." posts
beside its releases, and one was stored by a scrape; four more were on file (Sitka, Metalero,
Copper Fox, Peloton). No database, no network.
"""

from datetime import datetime

from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

CUTOFF = datetime(2025, 1, 1)


def _add(title, url='https://acme.test/news-media/some-post'):
    news_by_url = {}
    return wc._add_news_item(news_by_url, {'title': title, 'url': url, 'date': '2026-11-02'}, CUTOFF, 'TEST')


class VideoTitleTests(SimpleTestCase):
    def test_video_posts_are_refused(self):
        for title in ('Video: Trinity Silver: High Potential Precious Metals Projects in Chile',
                      'Video - CEO Clips: Copper Fox Metals Advances Multi-Asset Copper Portfolio',
                      'VIDEO – Sitka Gold: Unveiling the Potential of the RC Gold Project in Yukon',
                      'video | Acme Gold CEO at PDAC 2026 on the Main Zone discovery'):
            self.assertTrue(wc.is_video_title(title), title)
            self.assertFalse(_add(title), title)

    def test_releases_stay(self):
        for title in ('Acme Gold Releases Video of the Main Zone Drill Program',
                      'Videographer Appointed? No: Acme Gold Intersects 10.2 m of 4.1 g/t Gold'):
            self.assertFalse(wc.is_video_title(title), title)
        self.assertTrue(_add('Acme Gold Intersects 10.2 Metres of 4.1 g/t Gold at the Main Zone'))
