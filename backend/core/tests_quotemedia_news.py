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


def _item(newsid, day, headline, topic):
    return {"newsid": newsid, "datetime": f"{day}T09:00:00-05:00", "headline": headline, "topic": topic}


# Topics as Hercules' feed tagged them on 2026-11-30 (cut down).
OWN = "[ART00001,BADEF,BASICMAT,BIG:CA,C0X:FF,CANADA01]"
OLD_OWN = "[ART00001,BIG:CA,6W0:FF]"
FEED = {"results": {"pagecount": 1, "news": [{"newsitem": [
    _item(1, "2026-11-16", "Hercules Metals Closes C$5.78M Private Placement with Barrick", OWN),
    _item(2, "2026-11-12", "Hercules Metals Closes $50 Million Bought Deal", OWN),
    _item(3, "2026-10-22", "Hercules Metals Announces $30 Million Bought Deal", "[ART00001,BIG:CA]"),
    _item(4, "2026-05-29", "GoldHaven Scales Up Its Hunt for the Next Big BC Discovery",
          "[4QS:FF,ART00001,BIG:CA,FWZ:CA,GLDC:CA,GOH:CNX,TAU:CA]"),
    _item(5, "2026-05-26", "HER-25-25 Intersects Margins of a New Blind Copper Porphyry System", OWN),
    _item(6, "2026-02-06", "Supply Chain Safety: Western Powers Race for Domestic Mineral Sovereignty",
          "[AMQ:CNX,AMQFF,ART00001,BIG:CA,GOH:CNX,KDK:CA,MNO:CA]"),
    _item(7, "2025-07-30", "Global Mining Market Size Poised to Cross $350 Billion in Revenue By 2037",
          "[ART00001,BIG:CA,NGT:CA,USGD:CNX]"),
    _item(8, "2022-08-18", "Bald Eagle Announces Name Change to Hercules Silver Corp.", OLD_OWN),
    _item(9, "2022-06-13", "Bald Eagle Unveils New Porphyry-Style Copper Anomaly", OLD_OWN),
    _item(10, "2022-05-16", "Bald Eagle Appoints Luis da Silva as Chairman of the Board", OLD_OWN),
    _item(11, "2026-09-01", "Hercules Metals and Nova Copper Announce Joint Venture on the Hercules Project",
          "[ART00001,BIG:CA,NOVA:CA]"),
]}]}}


class OtherIssuersTests(SimpleTestCase):
    """An article that only tags the company is left out (2026-11-30)."""

    def setUp(self):
        self.spec = qm.page_spec(HERCULES, "https://herculesmetals.com/news/")
        self.rows = qm.items(FEED, self.spec)

    def test_other_listings_are_read_from_the_topic(self):
        by_id = {r["newsid"]: r["others"] for r in self.rows}
        self.assertEqual(by_id["1"], [])          # its own listing and its Frankfurt line
        self.assertEqual(by_id["8"], [])          # an older Frankfurt code is still not another issuer
        self.assertEqual(by_id["4"], ["FWZ:CA", "GLDC:CA", "GOH:CNX", "TAU:CA"])
        self.assertEqual(by_id["6"], ["AMQ:CNX", "GOH:CNX", "KDK:CA", "MNO:CA"])  # AMQFF has no exchange

    def test_the_three_articles_are_left_out_and_the_companys_own_kept(self):
        kept, left_out = qm.split_other_issuers(self.rows)
        self.assertEqual(sorted(r["newsid"] for r in left_out), ["4", "6", "7"])
        kept_ids = {r["newsid"] for r in kept}
        # Its drill result (no name in the headline), its former name, and a
        # joint release that carries the other company's listing too.
        self.assertTrue({"5", "8", "11"} <= kept_ids)
        self.assertEqual(len(kept), 8)

    def test_a_feed_tagged_mostly_with_other_listings_is_left_whole(self):
        rows = [dict(r, others=["X:CA"]) for r in self.rows]
        kept, left_out = qm.split_other_issuers(rows)
        self.assertEqual((len(kept), left_out), (len(rows), []))

    def test_a_conference_line_up_in_fcg_feed(self):
        spec = qm.page_spec(FCG, "https://fcgraphite.com/investor-info/news/")
        answer = {"results": {"news": [{"newsitem": [
            _item(1, "2026-11-24", "First Canadian Graphite Mobilizes Drill Rig", "[FCI:CA]"),
            _item(2, "2026-11-19", "First Canadian Graphite Reports 43.9% Graphitic Carbon", "[FCI:CA]"),
            _item(3, "2026-11-12", "First Canadian Graphite Closes Over-Subscribed Financing", "[FCI:CA]"),
            _item(4, "2026-03-31", "Hi-View Resources Inc. Has Acquired the Company's Stallion Project", "[FCI:CA]"),
            _item(5, "2021-04-19", "Keynotes, Educational Panels and 66 Companies to Present at the Planet MicroCap",
                  "[BAMM:CNX,BNXA:CA,CTS:CA,DN:CA,FCI:CA]"),
        ]}]}}
        kept, left_out = qm.split_other_issuers(qm.items(answer, spec))
        self.assertEqual([r["newsid"] for r in left_out], ["5"])
        self.assertEqual(len(kept), 4)
