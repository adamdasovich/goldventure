"""A Q4 site's press-release feed (2026-11-30, Discovery Mining). No database, no network: the answer is a
cut-down copy of dsvmining.com's GetPressReleaseList."""

from urllib.parse import parse_qs, urlparse

from django.test import SimpleTestCase

from mcp_servers import q4_press_releases as q4

PAGE = "https://dsvmining.com/English/news-media/press-releases/default.aspx"

ANSWER = {"GetPressReleaseListResult": [
    {"PressReleaseDate": "11/23/2026 00:00:00", "Category": "",
     "Headline": "Bringing Holiday Magic to the Timmins Santa Claus Parade",
     "LinkToDetailPage": "/English/dsv-tv-blog/dsv-tv-blog-details/2026/Bringing-Holiday-Magic/default.aspx",
     "DocumentPath": ""},
    {"PressReleaseDate": "11/10/2026 06:00:00", "Category": "",
     "Headline": "Discovery Reports Record Gold Production &amp; Sales, Solid Earnings",
     "LinkToDetailPage": "/English/news-media/press-releases/press-releases-details/2026/Discovery-Reports-Record-Gold"
                         "-Production--Sales/default.aspx",
     "DocumentPath": "https://s21.q4cdn.com/713783313/files/doc_financials/2026/q3/PRQ3-2026.pdf"},
    {"PressReleaseDate": "10/09/2026 09:00:00", "Category": "",
     "Headline": "Discovery Enters into Asset Purchase Agreement",
     "LinkToDetailPage": "/English/news-media/press-releases/press-releases-details/2026/Discovery-Enters/default.aspx",
     "DocumentPath": "https://s21.q4cdn.com/713783313/files/doc_news/2026/10/pr-MUX-APA-October-9-2026-Clean.pdf"},
    {"PressReleaseDate": "", "Headline": "No date", "LinkToDetailPage": "/English/x/default.aspx"},
    {"PressReleaseDate": "10/01/2026 09:00:00", "Headline": "No page", "LinkToDetailPage": ""},
]}


class Q4FeedTests(SimpleTestCase):
    def test_a_q4_page_is_known_by_its_files(self):
        self.assertTrue(q4.is_q4_page('<link href="https://s21.q4cdn.com/713783313/files/css/global.css">'))
        self.assertFalse(q4.is_q4_page("<html><body>news</body></html>"))

    def test_the_feed_address_is_on_the_sites_own_host(self):
        address = q4.feed_url(PAGE, 2)
        parts = urlparse(address)
        self.assertEqual((parts.scheme, parts.netloc, parts.path),
                         ("https", "dsvmining.com", "/feed/PressRelease.svc/GetPressReleaseList"))
        query = parse_qs(parts.query)
        self.assertEqual(query["pageNumber"], ["2"])
        self.assertEqual(query["pageSize"], [str(q4.PAGE_SIZE)])
        self.assertEqual(query["categoryId"], [q4.ALL_CATEGORIES])
        self.assertIsNone(q4.feed_url("not a url"))

    def test_releases_at_their_own_page_blog_posts_left_out(self):
        rows = q4.items(ANSWER, PAGE)
        self.assertEqual([r["date"] for r in rows], ["2026-11-10", "2026-10-09"])
        self.assertEqual(rows[0]["title"], "Discovery Reports Record Gold Production & Sales, Solid Earnings")
        self.assertEqual(rows[0]["href"], "https://dsvmining.com/English/news-media/press-releases/press-releases-details"
                                          "/2026/Discovery-Reports-Record-Gold-Production--Sales/default.aspx")
        self.assertTrue(rows[1]["pdf"].endswith("pr-MUX-APA-October-9-2026-Clean.pdf"))
        self.assertEqual(q4.page_count(ANSWER), 5)

    def test_an_answer_that_is_not_the_feed(self):
        self.assertEqual(q4.items({"d": []}, PAGE), [])
        self.assertEqual(q4.items(None, PAGE), [])
        self.assertEqual(q4.page_count("nonsense"), 0)
