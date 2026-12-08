"""The Bing Webmaster Tools reader (core/bing_webmaster.py).

What these hold in place (2026-12-08): dates read from Bing's
"/Date(ms-0700)/" form; answers unwrapped from "d"; weekly query rows summed
over the window with positions weighted by impressions; link pages walked
from 0 to TotalPages; and no error message carrying the request's URL, whose
query string holds the API key. Shapes are the documented samples
(learn.microsoft.com/en-us/dotnet/api/microsoft.bing.webmaster.api.interfaces.*).
No network.
"""
from datetime import datetime, timedelta, timezone
from unittest import mock

import requests
from django.test import SimpleTestCase, override_settings

from core import bing_webmaster as bing

KEY = "secret-key-123"


def bing_date(days_ago: int) -> str:
    d = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return f"/Date({int(d.timestamp() * 1000)}-0700)/"


def answer(d, status=200):
    r = mock.Mock(status_code=status, text="{}")
    r.json.return_value = {"d": d}
    return r


@override_settings(BING_WEBMASTER_API_KEY=KEY, BING_WEBMASTER_SITE_URL="https://example.com/")
class BingWebmasterTests(SimpleTestCase):
    def test_parse_date(self):
        self.assertEqual(str(bing.parse_date("/Date(1316156400000-0700)/")), "2011-09-16")
        self.assertIsNone(bing.parse_date(None))
        self.assertIsNone(bing.parse_date("2011-09-16"))

    @mock.patch("core.bing_webmaster.requests.get")
    def test_call_sends_site_and_key_and_unwraps(self, get):
        get.return_value = answer([{"Clicks": 1}])
        self.assertEqual(bing.call("GetRankAndTrafficStats"), [{"Clicks": 1}])
        url = get.call_args.args[0]
        params = get.call_args.kwargs["params"]
        self.assertTrue(url.endswith("/json/GetRankAndTrafficStats"))
        self.assertEqual(params["siteUrl"], "https://example.com/")
        self.assertEqual(params["apikey"], KEY)

    @mock.patch("core.bing_webmaster.requests.get",
                side_effect=requests.ConnectionError(f"https://ssl.bing.com/...?apikey={KEY}"))
    def test_a_transport_error_never_carries_the_key(self, get):
        with self.assertRaises(bing.BingApiError) as cm:
            bing.call("GetQueryStats")
        self.assertNotIn(KEY, str(cm.exception))
        self.assertIn("ConnectionError", str(cm.exception))

    @mock.patch("core.bing_webmaster.requests.get")
    def test_a_refusal_names_status_and_body(self, get):
        r = mock.Mock(status_code=400, text='{"ErrorCode":3,"Message":"InvalidApiKey"}')
        get.return_value = r
        with self.assertRaises(bing.BingApiError) as cm:
            bing.call("GetQueryStats")
        self.assertIn("HTTP 400", str(cm.exception))
        self.assertIn("InvalidApiKey", str(cm.exception))

    @override_settings(BING_WEBMASTER_API_KEY="")
    def test_no_key_no_request(self):
        with mock.patch("core.bing_webmaster.requests.get") as get, self.assertRaises(bing.BingApiError):
            bing.call("GetQueryStats")
        get.assert_not_called()

    @mock.patch("core.bing_webmaster.requests.get")
    def test_queries_summed_over_the_window(self, get):
        get.return_value = answer([
            {"Query": "junior mining", "Clicks": 3, "Impressions": 100, "AvgImpressionPosition": 10,
             "AvgClickPosition": 8, "Date": bing_date(3)},
            {"Query": "junior mining", "Clicks": 1, "Impressions": 300, "AvgImpressionPosition": 20,
             "AvgClickPosition": 12, "Date": bing_date(10)},
            {"Query": "junior mining", "Clicks": 50, "Impressions": 900, "AvgImpressionPosition": 1,
             "AvgClickPosition": 1, "Date": bing_date(60)},
            {"Query": "tsxv gold", "Clicks": 0, "Impressions": 40, "AvgImpressionPosition": -1,
             "AvgClickPosition": -1, "Date": bing_date(5)},
        ])
        rows = bing.queries(28)
        self.assertEqual([r["key"] for r in rows], ["junior mining", "tsxv gold"])
        jm = rows[0]
        self.assertEqual((jm["clicks"], jm["impressions"]), (4, 400))
        self.assertAlmostEqual(jm["position"], (10 * 100 + 20 * 300) / 400)
        self.assertIsNone(rows[1]["position"])

    @mock.patch("core.bing_webmaster.requests.get")
    def test_link_pages_walked_from_zero(self, get):
        get.side_effect = [
            answer({"Links": [{"Url": "https://example.com/a", "Count": 2}], "TotalPages": 2}),
            answer({"Links": [{"Url": "https://example.com/b", "Count": 9}], "TotalPages": 2}),
        ]
        rows = bing.link_counts()
        self.assertEqual([r["url"] for r in rows], ["https://example.com/b", "https://example.com/a"])
        self.assertEqual([c.kwargs["params"]["page"] for c in get.call_args_list], [0, 1])

    @mock.patch("core.bing_webmaster.requests.get")
    def test_feeds(self, get):
        get.return_value = answer([{"Url": "https://example.com/sitemap.xml", "Type": "Sitemap",
                                    "Status": "Success", "UrlCount": 1023,
                                    "Submitted": "/Date(1316213995040-0700)/",
                                    "LastCrawled": "/Date(1315781995040-0700)/"}])
        f = bing.feeds()[0]
        self.assertEqual((f["status"], f["urls"], str(f["last_crawled"])), ("Success", 1023, "2011-09-11"))


@override_settings(BING_WEBMASTER_API_KEY=KEY)
class WeeklyBlockTests(SimpleTestCase):
    """The Monday mail's block (2026-12-08): this week against the one before,
    pages in the index now and a week earlier, the top pages; a refusal is
    printed, and no key leaves the block out."""

    def fake_call(self, method, **params):
        if method == "GetRankAndTrafficStats":
            return [{"Clicks": 10 if n < 7 else 5, "Impressions": 100, "Date": bing_date(n + 1)}
                    for n in range(14)]
        if method == "GetCrawlStats":
            return [{"Date": bing_date(n + 1), "InIndex": 2400 - n * 10, "CrawledPages": 900}
                    for n in range(14)]
        if method == "GetPageStats":
            return [{"Query": "https://juniorminingintelligence.com/guides/gold-grade-explained",
                     "Clicks": 9, "Impressions": 300, "AvgImpressionPosition": 4, "Date": bing_date(3)}]
        raise AssertionError(method)

    def test_week_against_week_before(self):
        with mock.patch("core.bing_webmaster.call", side_effect=self.fake_call):
            data = bing.weekly_summary(days=7)
        self.assertEqual((data["clicks"], data["prev_clicks"]), (70, 35))
        self.assertEqual((data["impressions"], data["prev_impressions"]), (700, 700))
        self.assertEqual((data["in_index"], data["in_index_before"]), (2400, 2330))
        text = "\n".join(bing.render_lines(data))
        self.assertIn("70 clicks, 700 impressions, CTR 10.00%", text)
        self.assertIn("pages in Bing's index: 2,400 (2,330 7 days earlier)", text)
        self.assertIn("/guides/gold-grade-explained", text)

    @override_settings(BING_WEBMASTER_API_KEY="")
    def test_no_key_no_block(self):
        self.assertIsNone(bing.weekly_summary())
        self.assertEqual(bing.render_lines(None), [])

    def test_a_refusal_is_printed(self):
        lines = bing.render_lines({"error": "GetRankAndTrafficStats: HTTP 400: InvalidApiKey"})
        self.assertIn("could not read", lines[-1])
