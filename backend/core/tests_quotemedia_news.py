"""A news list QuoteMedia's widget draws (2026-11-29, Hercules Metals, First Canadian Graphite). No database,
no network: the widget blocks are the two sites' own, the answer a cut-down copy of getHeadlines.json."""

from django.test import SimpleTestCase

from core.api_utils import extract_url_slug
from mcp_servers import quotemedia_news as qm
from mcp_servers.website_crawler import is_valid_news_url

HERCULES = """
<script
    id="qmod"
    type="application/javascript"
    src="https://qmod.quotemedia.com/js/qmodLoader.js"
    data-qmod-wmid="104869"
></script>
<div
  data-qmod-tool="fullnews"
  data-qmod-params='{
    "lang":"en",
    "symbol":"BIG:CC",
    "storyURL":"https://herculesmetals.com/news-release?qmodStoryID=",
    "resultsPerPage":20,
    "src":"nfil,cnw,pzo"
  }'
  class="qtool"
></div>"""

FCG = """<script id="qmod" type="application/javascript" src="https://qmod.quotemedia.com/js/qmodLoader.js"
    data-qmod-wmid="132706"></script>
<div id="qmodNews" data-qmod-tool="fullnewssummary" data-qmod-params='{ "lang":"en", "newslang":"en,fr",
 "symbol":"FCI:CA", "noSrc":"qmciss,qmr,qmrc", "src":"bayaw", "storyURL":"details-news?qmodStoryID=" }' class="qtool">"""

ANSWER = {"results": {"pagenumber": 1, "pagecount": 7, "totalresults": 140, "news": [{"newsitem": [
    {"newsid": 8606185766338024, "datetime": "2026-11-16T09:40:00-05:00",
     "headline": "Hercules Metals Closes C$5.78M Private Placement with Barrick, Maintaining 10.34% Ownership"},
    {"newsid": 5405905531371962, "datetime": "2026-11-12T10:19:00-05:00",
     "headline": "Hercules Metals Closes $50 Million &quot;Bought Deal&quot; Private Placement"},
    {"newsid": 1, "datetime": "", "headline": "no date"},
]}]}}


class QuoteMediaWidgetTests(SimpleTestCase):
    def test_the_widgets_settings_are_read(self):
        spec = qm.page_spec(HERCULES, "https://herculesmetals.com/news/")
        self.assertEqual(spec, {"wmid": "104869", "tool": "FullNews", "symbol": "BIG:CC", "lang": "en",
                                "src": ["nfil", "cnw", "pzo"], "no_src": [],
                                "story_base": "https://herculesmetals.com/news-release?qmodStoryID="})
        fcg = qm.page_spec(FCG, "https://fcgraphite.com/investor-info/news/")
        self.assertEqual(fcg["tool"], "FullNewsSummary")
        self.assertEqual(fcg["lang"], "en")
        self.assertEqual(fcg["no_src"], ["qmciss", "qmr", "qmrc"])
        self.assertEqual(fcg["story_base"], "https://fcgraphite.com/investor-info/news/details-news?qmodStoryID=")
        # the crawl names the page without its slash; the site serves it with one
        bare = qm.page_spec(FCG, "https://fcgraphite.com/investor-info/news")
        self.assertEqual(bare["story_base"], "https://fcgraphite.com/investor-info/news/details-news?qmodStoryID=")
        self.assertEqual(qm.page_spec(FCG, "https://fcgraphite.com/news.php")["story_base"],
                         "https://fcgraphite.com/details-news?qmodStoryID=")

    def test_the_token_address_is_the_widgets_own(self):
        # the addresses the two pages' widgets posted to on 2026-11-29
        self.assertTrue(qm.auth_url(qm.page_spec(HERCULES, "https://herculesmetals.com/news/")).endswith(
            "/v0/104869/79c0eaf32c01382d1c21be0e01dc083d43a3431f28b1d692606300939fd6a71c"))
        self.assertTrue(qm.auth_url(qm.page_spec(FCG, "https://fcgraphite.com/investor-info/news/")).endswith(
            "/v0/132706/c7d3224c202ca2d856db01929e2d4cfae18dd96451ba2f9a1628dc6d29e629c5"))

    def test_the_headlines_request_asks_for_the_pages_language_and_wires(self):
        url = qm.headlines_url(qm.page_spec(FCG, "https://fcgraphite.com/investor-info/news/"), "tok", 2)
        self.assertIn("topic=FCI%3ACA", url)
        self.assertIn("newslang=en&", url)
        self.assertIn("src=bayaw", url)
        self.assertIn("noSrc=qmciss&noSrc=qmr&noSrc=qmrc", url)
        self.assertIn("page=2", url)
        self.assertTrue(url.endswith("token=tok"))

    def test_items_carry_the_story_page_on_the_companys_site(self):
        spec = qm.page_spec(HERCULES, "https://herculesmetals.com/news/")
        rows = qm.items(ANSWER, spec)
        self.assertEqual([r["date"] for r in rows], ["2026-11-16", "2026-11-12"])
        self.assertEqual(rows[0]["href"], "https://herculesmetals.com/news-release?qmodStoryID=8606185766338024")
        self.assertEqual(rows[1]["title"], 'Hercules Metals Closes $50 Million "Bought Deal" Private Placement')
        self.assertEqual(qm.total_pages(ANSWER), 7)

    def test_a_page_without_the_widget_or_its_story_address_is_not_read(self):
        self.assertIsNone(qm.page_spec("<html><body>news</body></html>", "https://x.example/news/"))
        self.assertIsNone(qm.page_spec(HERCULES.replace('"storyURL":"https://herculesmetals.com/news-release?qmodStoryID=",', ""),
                                       "https://herculesmetals.com/news/"))

    def test_a_story_page_names_its_story_and_webmaster(self):
        page = ('<script id="qmod" type="application/javascript" src="https://qmod.quotemedia.com/js/qmodLoader.js" '
                'data-qmod-wmid="104869" ></script><div data-qmod-tool="fullnewsstory" '
                'data-qmod-params=\'{"socialshare":false}\' class="qtool"></div>')
        spec = qm.story_spec(page, "https://herculesmetals.com/news-release/?qmodStoryID=8606185766338024")
        self.assertEqual(spec, {"wmid": "104869", "story_id": "8606185766338024"})
        # the address the story page's widget posted to on 2026-11-29
        self.assertTrue(qm.story_auth_url(spec).endswith(
            "/v0/104869/2c2863829c50c78505a5be30fd5e0df832c8dd6f7919d7fff81b5f3d9797b80c"))
        self.assertIn("storyId=8606185766338024", qm.story_url(spec, "tok"))
        self.assertIsNone(qm.story_spec(page, "https://herculesmetals.com/news/"))
        self.assertIsNone(qm.story_spec(HERCULES, "https://herculesmetals.com/news-release/?qmodStoryID=1234567"))
        answer = {"qmcistory": {"qmnews": {"qmstory": {"qmtext": "<p>Hercules Metals Closes ...</p>"}}}}
        self.assertEqual(qm.story_html(answer), "<p>Hercules Metals Closes ...</p>")
        self.assertEqual(qm.story_html({}), "")

    def test_a_story_page_is_a_release_address_with_its_own_slug(self):
        a = "https://herculesmetals.com/news-release?qmodStoryID=8606185766338024"
        b = "https://herculesmetals.com/news-release?qmodStoryID=5405905531371962"
        self.assertTrue(is_valid_news_url(a))
        self.assertNotEqual(extract_url_slug(a), extract_url_slug(b))
