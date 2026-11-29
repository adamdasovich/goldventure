"""ASX's announcements feed as a company's news source (2026-11-29, Jindalee Lithium). No database, no network."""

from django.test import SimpleTestCase

from mcp_servers import asx_announcements as asx
from mcp_servers import quotemedia_news as qm
from mcp_servers.website_crawler import is_non_release_path, is_valid_news_url

FEED = "https://asx.api.markitdigital.com/asx-research/1.0/companies/jll/announcements"
ANSWER = {"data": {"displayName": "JINDALEE LITHIUM LIMITED", "items": [
    {"date": "2026-11-18T03:05:32.000Z", "headline": "Results of Meeting", "documentKey": "2924-03163231-6A1355609",
     "announcementType": "NOTICE OF MEETING", "isPriceSensitive": False},
    {"date": "2026-11-04T22:21:10.000Z", "headline": "SEC Declares US Elemental Form S-4 Effective",
     "documentKey": "2924-03158257-6A1353699", "announcementType": "PROGRESS REPORT", "isPriceSensitive": True},
    {"date": "", "headline": "no date", "documentKey": "2924-1-1"},
]}}


class AsxFeedTests(SimpleTestCase):
    def test_only_the_feeds_own_address_is_a_feed(self):
        self.assertEqual(asx.feed_code(FEED), "jll")
        self.assertEqual(asx.feed_code(FEED + "/"), "jll")
        self.assertIsNone(asx.feed_code("https://www.jindaleelithium.com/news/all"))
        self.assertIsNone(asx.feed_code(None))

    def test_items_are_dated_on_sydneys_calendar_at_asxs_pdf_address(self):
        rows = asx.items(ANSWER)
        self.assertEqual([r["title"] for r in rows], ["Results of Meeting", "SEC Declares US Elemental Form S-4 Effective"])
        # 22:21 UTC on Nov 4 is 09:21 on Nov 5 in Sydney
        self.assertEqual([r["date"] for r in rows], ["2026-11-18", "2026-11-05"])
        self.assertTrue(rows[0]["href"].startswith(
            "https://cdn-api.markitdigital.com/apiman-gateway/ASX/asx-research/1.0/file/2924-03163231-6A1355609?"))
        self.assertTrue(is_valid_news_url(rows[0]["href"]))


class QuoteMediaHaltNoticeTests(SimpleTestCase):
    def test_the_regulators_halt_notices_are_not_the_companys(self):
        for title in ("IIROC Trading Halt - BIG", "Canadian Investment Regulatory Organization Trading Halt - BIG",
                      "CIRO Trading Resumption - BIG", "Canadian Investment Regulatory Organization Trade Resumption"):
            self.assertTrue(qm.HALT_RE.search(title), title)
        self.assertFalse(qm.HALT_RE.search("Hercules Metals Announces Trading Halt Pending News"))


class InTheNewsPathTests(SimpleTestCase):
    def test_media_coverage_kept_on_a_companys_site(self):
        self.assertTrue(is_non_release_path(
            "https://fcgraphite.com/fc-graphite-in-the-news/inside-first-canadian-graphite-a-conversation/"))
        self.assertTrue(is_non_release_path("https://nuvauminerals.com/in-the-news/ceo-christina-mccarthy/"))
        self.assertTrue(is_non_release_path("https://www.example.com/brw-in-the-news/article/"))
        self.assertFalse(is_non_release_path("https://fcgraphite.com/news/first-canadian-graphite-closes-financing/"))
