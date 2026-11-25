"""A history crawl reads a page's list past its 50th row (2026-11-25, Troilus).
No database, no network.

Troilus keeps every year's releases in one document behind year tabs: 240
`<a class="news-item">` rows, 2018 to 2026. The reader for those rows stopped
at the 50th, so a 48-month scrape stored nothing before 2024.
"""

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from core.tests_changes_2026_11_17 import FakeCrawler, NoApiSession, failed
from mcp_servers import website_crawler as wc

SITE = 'https://junior.test'
LISTING = f'{SITE}/news-and-media/news-releases'
TODAY = datetime.now()


def tabbed_page(rows, days_apart):
    """`rows` releases, newest first, `days_apart` days between them, as
    Troilus writes them: a relative slug, a DD.MM.YYYY date, a headline."""
    items = ''.join(
        f'<a href="junior-mines-reports-drill-results-from-hole-{n}" title="Read more" class="news-item">'
        f'<div class="news-date">{TODAY - timedelta(days=1 + n * days_apart):%d.%m.%Y}</div>'
        f'<div class="news-title">Junior Mines Reports Drill Results from Hole {n} at its Flagship Project</div></a>'
        for n in range(rows))
    tabs = '<div class="tabs"><ul><li class="active">2026</li><li>2025</li><li>2024</li></ul></div>'
    return SimpleNamespace(success=True, status_code=200, html=f'<html><body>{tabs}{items}</body></html>')


class RowCapTests(SimpleTestCase):
    def crawl(self, page, months):
        crawler = FakeCrawler(lambda url, n: page if url.rstrip('/') == LISTING else failed(404))
        with mock.patch.object(wc, 'AsyncWebCrawler', lambda config=None: crawler), \
                mock.patch.object(wc.aiohttp, 'ClientSession', NoApiSession), \
                mock.patch.object(wc, 'is_safe_url', return_value=True), \
                mock.patch.object(wc, '_news_browser_config', return_value=None):
            items, _successful = asyncio.run(wc.crawl_html_news_pages(SITE, months=months, custom_news_url=LISTING))
        return [i for i in items if i.get('date')]

    def test_the_two_caps(self):
        self.assertEqual((wc.ROW_CAP_DAILY, wc.ROW_CAP_HISTORY), (50, 600))

    def test_a_history_crawl_reads_every_row_inside_its_window(self):
        # 120 rows, ten days apart: 1,191 days back, all inside 48 months.
        dated = self.crawl(tabbed_page(120, 10), months=48)
        self.assertEqual(len(dated), 120)
        self.assertEqual(len({i['url'] for i in dated}), 120)

    def test_the_daily_crawl_still_stops_at_fifty(self):
        # 80 rows a day apart, all inside the daily crawl's three months.
        dated = self.crawl(tabbed_page(80, 1), months=3)
        self.assertEqual(len(dated), wc.ROW_CAP_DAILY)

    def test_rows_before_the_window_are_dropped_whatever_the_cap(self):
        # 120 rows a month apart: only the first four years' worth are inside 48 months.
        dated = self.crawl(tabbed_page(120, 30), months=48)
        self.assertEqual(len(dated), 48)
