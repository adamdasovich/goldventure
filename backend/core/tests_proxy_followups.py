"""2026-11-14, after the egress proxy went live:

- a news table of bare dates and headlines (Solitario's WP Table Builder
  "News Library") is read with its dates;
- each proxied company gets its own proxy port per Toronto day, so one
  site's ban stays with that company;
- the release-body fetch goes through the company's proxy;
- body fetches for one host are spaced out.
"""

from datetime import date, datetime
from unittest import mock

from bs4 import BeautifulSoup
from django.test import SimpleTestCase, TestCase, override_settings

from core.models import Company, NewsRelease

PROXY = 'http://user:s3cret@gw.example:10000'
LONG = ("Solitario Resources is pleased to report drilling results from Cat Creek in Montana. " * 12).strip()

ROWS = [
    ("October 5, 2026", "10052026.pdf", "Solitario CEO to Present at John Tumazos Very Independent Research, LLC"),
    ("September 28, 2026", "09282026.pdf",
     "Drilling at Cat Creek Intersects a Copper-Molybdenum Porphyry System Visible Molybdenite"),
    ("September 3, 2026", "09022026.pdf",
     "Solitario Resources Announces Share Issuance to Newmont Under Amended Investor Rights Agreement"),
    ("February 26, 2026", "02262026.pdf",
     "Solitario Receives Positive USFS Decision Memo Approving its Ponderosa Drilling Plan"),
]


def _wptb(rows):
    """Solitario's markup: the date cell links the PDF, the title cell has no link."""
    body = "".join(
        f'<tr class="wptb-row"><td class="wptb-cell"><div><p><strong>'
        f'<a href="https://solitarioxr.com/news/{pdf}">{d}</a></strong></p></div></td>'
        f'<td class="wptb-cell"><div><p>{title}</p></div></td></tr>'
        for d, pdf, title in rows)
    return BeautifulSoup(f'<html><body><table><tbody>{body}</tbody></table></body></html>', 'html.parser')


class TableDateRowsTests(SimpleTestCase):
    def test_solitarios_news_library(self):
        from mcp_servers.website_crawler import _table_date_rows
        items = _table_date_rows(_wptb(ROWS), 'https://solitarioxr.com/news-library/')
        self.assertEqual([i['date'] for i in items], ['2026-10-05', '2026-09-28', '2026-09-03', '2026-02-26'])
        self.assertEqual(items[1]['url'], 'https://solitarioxr.com/news/09282026.pdf')
        self.assertTrue(items[1]['title'].startswith('Drilling at Cat Creek Intersects'))
        self.assertNotIn('2026', items[0]['title'][:15])  # the headline, not the date

    def test_they_pass_the_shared_gates(self):
        import mcp_servers.website_crawler as wc
        wc._seen_slugs.set({})
        news_by_url = {}
        for news in wc._table_date_rows(_wptb(ROWS), 'https://solitarioxr.com/news-library/'):
            wc._add_news_item(news_by_url, news, datetime(2026, 1, 1), "TABLE-DATE-ROW")
        self.assertEqual(len(news_by_url), 4)

    def test_two_rows_are_not_a_news_list(self):
        from mcp_servers.website_crawler import _table_date_rows
        self.assertEqual(_table_date_rows(_wptb(ROWS[:2]), 'https://solitarioxr.com/'), [])

    def test_a_table_without_links_or_with_long_date_cells_gives_nothing(self):
        from mcp_servers.website_crawler import _table_date_rows
        no_links = BeautifulSoup('<table>' + ''.join(
            f'<tr><td>{d}</td><td>{t}</td></tr>' for d, _, t in ROWS) + '</table>', 'html.parser')
        self.assertEqual(_table_date_rows(no_links, 'https://x.com/'), [])
        wordy = BeautifulSoup('<table>' + ''.join(
            f'<tr><td>Quarter ended {d} (unaudited)</td><td><a href="/q.pdf">{t}</a></td></tr>'
            for d, _, t in ROWS) + '</table>', 'html.parser')
        self.assertEqual(_table_date_rows(wordy, 'https://x.com/'), [])


class SpreadPortTests(SimpleTestCase):
    def test_off_by_default(self):
        from mcp_servers.egress_proxy import spread_port
        self.assertEqual(spread_port(PROXY, 401, 0), PROXY)
        self.assertEqual(spread_port('http://u:p@gw.example', 401, 1000), 'http://u:p@gw.example')

    def test_one_port_per_company_per_day_in_range(self):
        from urllib.parse import urlsplit

        from mcp_servers.egress_proxy import spread_port
        day = date(2026, 11, 14)
        a = spread_port(PROXY, 401, 1000, day)
        self.assertEqual(a, spread_port(PROXY, 401, 1000, day))
        parts = urlsplit(a)
        self.assertTrue(10000 <= parts.port < 11000)
        self.assertEqual((parts.username, parts.password, parts.hostname), ('user', 's3cret', 'gw.example'))
        self.assertNotEqual(a, spread_port(PROXY, 247, 1000, day))
        self.assertNotEqual(a, spread_port(PROXY, 401, 1000, date(2026, 11, 15)))

    @override_settings(SCRAPER_EGRESS_PROXY_URL=PROXY, SCRAPER_EGRESS_PROXY_PORT_SPREAD=1000)
    def test_proxy_url_for_spreads_when_set(self):
        from types import SimpleNamespace
        from urllib.parse import urlsplit

        from mcp_servers.egress_proxy import proxy_url_for
        company = SimpleNamespace(id=401, name='Solitario', use_egress_proxy=True)
        self.assertTrue(10000 <= urlsplit(proxy_url_for(company)).port < 11000)


class BodyFetchThroughTheProxyTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Solitario Resources Corp.", is_active=True, status="public",
                                              use_egress_proxy=True)
        self.release = NewsRelease.objects.create(
            company=self.company, title="Drilling at Cat Creek Intersects a Porphyry", release_type="other",
            release_date=date(2026, 9, 28), url="https://solitarioxr.com/news/09282026.pdf")

    def _fetch(self):
        from core.news_bodies import fetch_and_store_body
        def answer(url, proxy_url=""):
            return {"text": LONG, "html": None, "final_url": url, "kind": "pdf", "status": 200, "error": ""}

        with mock.patch("core.news_bodies._plain", side_effect=answer) as plain, \
                mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._process_news_item",
                           return_value=1):
            self.assertEqual(fetch_and_store_body(self.release, allow_browser=False), "stored")
        return plain

    @override_settings(SCRAPER_EGRESS_PROXY_URL=PROXY, SCRAPER_EGRESS_PROXY_PORT_SPREAD=0)
    def test_a_flagged_company_fetches_through_its_proxy(self):
        plain = self._fetch()
        self.assertEqual(plain.call_args.args, (self.release.url, PROXY))

    @override_settings(SCRAPER_EGRESS_PROXY_URL=PROXY)
    def test_an_unflagged_company_goes_direct(self):
        Company.objects.filter(id=self.company.id).update(use_egress_proxy=False)
        self.release.company.use_egress_proxy = False
        plain = self._fetch()
        self.assertEqual(plain.call_args.args, (self.release.url, ""))

    def test_fetch_page_hands_requests_the_proxy(self):
        from core import financing_extraction as fx
        resp = mock.MagicMock(is_redirect=False, headers={"Content-Type": "text/html"})
        resp.iter_content.return_value = iter([b"<html></html>"])
        with mock.patch("core.security_utils.is_safe_url", return_value=(True, "")), \
                mock.patch.object(fx.requests, "get", return_value=resp) as get:
            fx.fetch_page("https://solitarioxr.com/news-library/", proxy_url=PROXY)
            self.assertEqual(get.call_args.kwargs["proxies"], {"http": PROXY, "https": PROXY})
            resp.iter_content.return_value = iter([b"<html></html>"])
            fx.fetch_page("https://solitarioxr.com/news-library/")
            self.assertIsNone(get.call_args.kwargs["proxies"])

    def test_the_browser_fetch_takes_the_proxy(self):
        from core import financing_extraction as fx
        seen = []

        async def fake(url, proxy_url=''):
            seen.append(proxy_url)
            return {'html': '<html><body><p>' + LONG + '</p></body></html>', 'final_url': url,
                    'status_code': 200, 'success': True, 'error': ''}
        with mock.patch("core.security_utils.is_safe_url", return_value=(True, "")), \
                mock.patch.object(fx, "_browser_crawl", fake):
            fx.fetch_release_text_browser("https://tartisannickel.com/news/1/", proxy_url=PROXY)
        self.assertEqual(seen, [PROXY])


@override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                                       'LOCATION': 'proxy-followups'}})
class HostSpacingTests(TestCase):
    def test_fetches_for_one_host_are_spaced(self):
        from core import tasks_news_bodies as t
        company = Company.objects.create(name="Solitario Resources Corp.", is_active=True, status="public")
        ids = [NewsRelease.objects.create(company=company, title=f"Release number {i} of the year",
                                          release_type="other", release_date=date(2026, 9, i + 1),
                                          url=u).id
               for i, u in enumerate(["https://solitarioxr.com/news/a.pdf", "https://solitarioxr.com/news/b.pdf",
                                      "https://other-host.com/news/c"])]
        with mock.patch.object(t.fetch_release_body_task, "apply_async") as enqueue:
            for rid in ids:
                t.enqueue_body_fetch(rid)
        self.assertEqual([c.kwargs["countdown"] for c in enqueue.call_args_list], [10, 10 + t.HOST_GAP_S, 10])
