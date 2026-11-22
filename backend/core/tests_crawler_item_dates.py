"""
The news crawler's item reader (_extract_news_from_element): a date that
sits in a text node of its own with no "date" class around it. Q2 Metals'
cards, 2026-11-22: every release was read without a date and none was
stored from June on. No database.
"""
from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from mcp_servers.website_crawler import _extract_news_from_element

PAGE = "https://q2metals.com/news/"
SITE = "https://q2metals.com"


def _item(html):
    return _extract_news_from_element(BeautifulSoup(html, "html.parser").find(True), PAGE, SITE)


Q2_CARD = """
<article class="tj-post-item wow fadeInUp"><div class="tj-post-thumb"> </div><div class="tj-post-content">
<div class="tj-post-meta"><ul><li><i class="fa-regular fa-calendar"></i> <span>Published :</span></li>
<li><strong>10 November 2026</strong></li></ul></div>
<h4 class="tj-post-title"><a href="https://q2metals.com/q2-metals-announces-pea/">
Q2 Metals Announces PEA with C$13.5 Billion After-Tax NPV for 1.7 Mtpa Cisco Lithium Project in Quebec, Canada </a></h4>
<div class="tj-post-excerpt"><p>The PEA is the first conceptual assessment of the economics of the Project,
filed on 4 November 2026 with the technical report to follow.</p></div>
<a href="https://q2metals.com/q2-metals-announces-pea/"><span> Read More </span></a></div></article>
"""


class ItemDateTests(SimpleTestCase):
    def test_a_date_in_a_node_of_its_own_is_read(self):
        item = _item(Q2_CARD)
        self.assertEqual(item["date"], "2026-11-10")
        self.assertEqual(item["url"], "https://q2metals.com/q2-metals-announces-pea/")
        self.assertTrue(item["title"].startswith("Q2 Metals Announces PEA"))

    def test_a_date_inside_a_sentence_is_not_the_items_date(self):
        # Only the excerpt mentions a date: that is the story's, not the listing's.
        card = Q2_CARD.replace("<li><strong>10 November 2026</strong></li>", "")
        self.assertIsNone(_item(card)["date"])

    def test_a_dated_class_still_wins(self):
        card = ('<div class="news-item"><div class="date">December 17, 2025</div><strong>10 November 2026</strong>'
                '<a class="title" href="/news/a-release-about-drilling">Gold Corp Reports Drilling Results at Its Project</a></div>')
        self.assertEqual(_item(card)["date"], "2025-12-17")

    def test_figures_and_labels_are_not_dates(self):
        card = ('<article><span>NI 43-101</span><span>12 holes</span><span>Q3 2026</span><span>November 2026</span>'
                '<h3><a href="/news/gold-corp-drills">Gold Corp Drills 2,079 Metres at Its Camp Target</a></h3></article>')
        self.assertIsNone(_item(card)["date"])
