"""
Where the news crawler finds an item's date. No database.

_extract_news_from_element: a date that sits in a text node of its own with
no "date" class around it. Q2 Metals' cards, 2026-11-22: every release was
read without a date and none was stored from June on.

_row_date / _script_slug_dates: a date that is not beside the link at all.
Seven sites the same day (Talisker, Silver Hammer, Arya, Eloro, Epic Gold,
Juggernaut, Westward), every release read without one. The markup below is
theirs, cut to two rows.
"""
from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from mcp_servers.website_crawler import (
    _extract_news_from_element,
    _row_date,
    _script_slug_dates,
    _url_slug,
    parse_date_standalone,
)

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

    def test_a_bold_date_in_the_excerpts_sentence_is_not_the_items_date(self):
        # The node is a whole date, but its sentence is the story's: the
        # meeting's day, not the listing's (2026-11-23 review).
        card = ('<div class="post"><h3><a href="/news/results-of-agm">Results of the Annual General and Special '
                'Meeting of Shareholders</a></h3><p>Shareholders approved all matters at the meeting held '
                '<strong>May 5, 2026</strong> in Vancouver.</p></div>')
        self.assertIsNone(_item(card)["date"])

    # Headlines over 100 characters: the step before reads the card's first
    # 100 characters as one string, and these dates must fall past it.
    LONG_HEADLINE = ("Gold Corp Drills 2,079 Metres at Its Camp Target and Extends the Main Zone "
                     "Four Hundred Metres to the North")

    def test_a_date_in_a_link_to_another_address_is_not_the_items(self):
        card = (f'<div class="post"><h3><a href="/news/gold-corp-drills">{self.LONG_HEADLINE}</a></h3>'
                '<div class="related"><a href="/news/an-older-release"><span>12 March 2024</span></a></div></div>')
        self.assertIsNone(_item(card)["date"])

    def test_a_dated_class_still_wins(self):
        card = ('<div class="news-item"><div class="date">December 17, 2025</div><strong>10 November 2026</strong>'
                '<a class="title" href="/news/a-release-about-drilling">Gold Corp Reports Drilling Results at Its Project</a></div>')
        self.assertEqual(_item(card)["date"], "2025-12-17")

    def test_figures_and_labels_are_not_dates(self):
        card = ('<article><span>NI 43-101</span><span>12 holes</span><span>Q3 2026</span><span>November 2026</span>'
                '<h3><a href="/news/gold-corp-drills">Gold Corp Drills 2,079 Metres at Its Camp Target</a></h3></article>')
        self.assertIsNone(_item(card)["date"])


def _headlines(html):
    """The page's headline anchors, in order (icon and "Read More" links left out)."""
    soup = BeautifulSoup(html, "html.parser")
    return [a for a in soup.find_all("a", href=True) if len(a.get_text(" ", strip=True)) >= 25]


def _dates(html):
    cache = {}
    return [_row_date(a, cache) for a in _headlines(html)]


# Adnet: the date is a column of its own three levels above the headline.
TALISKER = """
<div class="news-list">
<div class="flex flex-col"><div class="w-full"><div class="flex items-center mb-2 text-xl text-brand-blue-regular">
 Nov 18, 2026 </div></div> <div class="flex flex-row flex-wrap items-center"><div class="w-full mb-6 lg:w-3/4 lg:mb-0">
<a class="tooltip-bottom-right news-list-title" data-tooltip="View NR" href="/news/news-releases/talisker-provides-ore-sorter-19640/">
 Talisker Provides Ore Sorter Facility Construction Update for the Bralorne Gold Project </a></div>
<div class="w-full lg:w-1/4"><div class="flex flex-wrap justify-end pl-2 -mx-1">
<a class="inline-flex items-center" href="/news/news-releases/talisker-provides-ore-sorter-19640/">Read More <i class="fa-solid"></i></a>
</div></div></div></div>
<div class="flex flex-col"><div class="w-full"><div class="flex items-center mb-2 text-xl text-brand-blue-regular">
 Nov 5, 2026 </div></div> <div class="flex flex-row flex-wrap items-center"><div class="w-full mb-6 lg:w-3/4 lg:mb-0">
<a class="tooltip-bottom-right news-list-title" data-tooltip="View NR" href="/news/news-releases/talisker-announces-filing-17803/">
 Talisker Announces Filing of NI 43-101 Preliminary Economic Assessment for the Bralorne Gold Project </a></div>
<div class="w-full lg:w-1/4"><div class="flex flex-wrap justify-end pl-2 -mx-1">
<a class="inline-flex items-center" href="/news/news-releases/talisker-announces-filing-17803/">Read More <i class="fa-solid"></i></a>
</div></div></div></div>
</div>
"""

# Adnet again: date column, headline to the PDF, and a PDF icon to the same file.
SILVER_HAMMER = """
<div class="releases">
<div class="flex flex-wrap py-3 bg-secondary relative"><div class="w-full md:w-1/5 px-2"> Oct 26, 2026 </div>
<div class="flex-1 pr-2 pl-2 md:pl-0"><a href="/site/assets/files/6189/hamr_nr_oct_2026.pdf" target="_blank">Silver Hammer Provides Exploration and Corporate Update</a></div>
<div class="flex-none flex absolute right-0 top-0"><div class="flex-none pr-2">
<a aria-expanded="false" href="/site/assets/files/6189/hamr_nr_oct_2026.pdf" target="_blank"><span class="fa fa-file-pdf-o fa-lg"></span></a></div></div></div>
<div class="flex flex-wrap py-3 bg-secondary relative"><div class="w-full md:w-1/5 px-2"> Sep 28, 2026 </div>
<div class="flex-1 pr-2 pl-2 md:pl-0"><a href="/site/assets/files/6179/2026-09-28-hamr-nr.pdf" target="_blank">Silver Hammer and Stroud Shareholders Overwhelmingly Approve the Amalgamation</a></div>
<div class="flex-none flex absolute right-0 top-0"><div class="flex-none pr-2">
<a aria-expanded="false" href="/site/assets/files/6179/2026-09-28-hamr-nr.pdf" target="_blank"><span class="fa fa-file-pdf-o fa-lg"></span></a></div></div></div>
</div>
"""

# A Wix repeater: two rich-text blocks in one container, comments between them.
ARYA = """
<div role="list">
<div role="listitem"><div class="comp-mmj3qkej10-container" role="group"><!--$-->
<div class="N8MGzv wixui-rich-text" data-testid="richTextElement"><p class="font_7 wixui-rich-text__text">November 09, 2026</p></div><!--/$--><!--$-->
<div class="N8MGzv wixui-rich-text" data-testid="richTextElement"><p class="font_8 wixui-rich-text__text">
<a class="wixui-rich-text__text" href="https://www.newsfilecorp.com/release/323089/Arya-Resources-Identifies-Priority-Targets" target="_blank">Arya Resources Identifies Priority Geophysical Targets and Expands Ramp East Property</a></p></div><!--/$--></div></div>
<div role="listitem"><div class="comp-mmj3qkej10-container" role="group"><!--$-->
<div class="N8MGzv wixui-rich-text" data-testid="richTextElement"><p class="font_7 wixui-rich-text__text">November 02, 2026</p></div><!--/$--><!--$-->
<div class="N8MGzv wixui-rich-text" data-testid="richTextElement"><p class="font_8 wixui-rich-text__text">
<a class="wixui-rich-text__text" href="https://www.newsfilecorp.com/release/322003/Arya-Resources-Revisits-Historic-Showing" target="_blank">Arya Resources Revisits Historic Copper–Gold Showing which Returned 2.79% Copper Over 7.4 Metres</a></p></div><!--/$--></div></div>
</div>
"""

# The date element has the class, split into day, month and year.
ELORO = """
<div class="news-entries">
<div class="year entry" data-year="2026"> <div class="date"> <div class="col"> 07 </div> <div class="col">
<div>October</div> <div>2026</div> </div> </div> <div class="title">
<a href="/news-and-media/news/eloro-resources-intersects-87.10-metres-317818/" target="_blank"> Eloro Resources Intersects
87.10 Metres Grading 73.26 g/t Silver and 0.18% Tin in Expansion Drilling at Its Iska Iska Project </a> </div>
<div class="icon"> <a href="/news-and-media/news/eloro-resources-intersects-87.10-metres-317818/" target="_blank"> </a> </div> </div>
<div class="year entry" data-year="2026"> <div class="date"> <div class="col"> 30 </div> <div class="col">
<div>September</div> <div>2026</div> </div> </div> <div class="title">
<a href="/news-and-media/news/eloro-resources-announces-annual-meeting-316829/" target="_blank"> Eloro Resources Announces
Annual and General Meeting Voting Results </a> </div>
<div class="icon"> <a href="/news-and-media/news/eloro-resources-announces-annual-meeting-316829/" target="_blank"> </a> </div> </div>
</div>
"""

# An Elementor grid: the date is a heading widget beside the headline's.
EPIC = """
<div class="elementor-loop-container">
<div class="elementor-element e-grid e-con-full e-con e-child" data-element_type="container">
<div class="elementor-element elementor-widget elementor-widget-heading"><div class="elementor-widget-container">
<p class="elementor-heading-title elementor-size-default">Nov 19, 2026</p> </div> </div>
<div class="elementor-element elementor-widget elementor-widget-heading"><div class="elementor-widget-container">
<h3 class="elementor-heading-title elementor-size-default"><a href="https://epicgoldcorp.com/epic-gold-announces-initial-inferred-resource/">EPIC
Gold Announces Initial Inferred Mineral Resource of 3.047 Million Tonnes at 2.85 g/t Au</a></h3> </div> </div> </div>
<div class="elementor-element e-grid e-con-full e-con e-child" data-element_type="container">
<div class="elementor-element elementor-widget elementor-widget-heading"><div class="elementor-widget-container">
<p class="elementor-heading-title elementor-size-default">Nov 18, 2026</p> </div> </div>
<div class="elementor-element elementor-widget elementor-widget-heading"><div class="elementor-widget-container">
<h3 class="elementor-heading-title elementor-size-default"><a href="https://epicgoldcorp.com/epic-gold-announces-updated-benoist-estimate/">Epic
Gold Announces Updated Benoist Gold Project Mineral Resource Estimate with 150,700 Indicated Ounces</a></h3> </div> </div> </div>
</div>
"""

# Avada: a heading with the date before each paragraph, all in one container.
JUGGERNAUT = """
<div class="post-content"> <h3 class="fusion-responsive-typography-calculated" data-fontsize="36">Oct 27,2026</h3>
<p><strong><a href="https://juggernautexploration.com/wp-content/uploads/2026/10/Oct-27-2026_NEWS-RELEASE.pdf" target="_blank">Juggernaut
Confirms Area Of 550 M By 500 M Of Extensive High Grade Gold Mineralization On Goldswarm (PDF Link)</a></strong></p>
<h3 class="fusion-responsive-typography-calculated" data-fontsize="36">Sept 10,2026</h3>
<p><strong><a href="https://juggernautexploration.com/wp-content/uploads/2026/10/September-10-2026_NEWS-RELEASE.pdf" target="_blank">Juggernaut
Drills 3.08 G/T Au Over 5.03 Meters From Whopper Zone On New District Scale Discovery (PDF Link)</a></strong></p>
</div>
"""


class RowDateTests(SimpleTestCase):
    def test_a_date_column_levels_above_the_headline(self):
        self.assertEqual(_dates(TALISKER), ["2026-11-18", "2026-11-05"])

    def test_a_date_column_beside_a_pdf_headline_and_its_icon(self):
        self.assertEqual(_dates(SILVER_HAMMER), ["2026-10-26", "2026-09-28"])

    def test_a_wix_repeater_item(self):
        self.assertEqual(_dates(ARYA), ["2026-11-09", "2026-11-02"])

    def test_a_date_split_into_day_month_and_year(self):
        self.assertEqual(_dates(ELORO), ["2026-10-07", "2026-09-30"])

    def test_an_elementor_grid_row(self):
        self.assertEqual(_dates(EPIC), ["2026-11-19", "2026-11-18"])

    def test_a_date_heading_before_each_release(self):
        self.assertEqual(_dates(JUGGERNAUT), ["2026-10-27", "2026-09-10"])

    def test_a_date_heading_after_each_release_is_not_the_next_rows(self):
        # Release, date, release, date: the element before the second
        # release is the first one's date.
        page = ('<div class="post-content">'
                '<p><a href="/news/gold-corp-drills-its-first-hole">Gold Corp Drills Its First Hole at the Camp Target</a></p>'
                '<h3>Oct 27, 2026</h3>'
                '<p><a href="/news/gold-corp-closes-its-financing">Gold Corp Closes Its Private Placement Financing</a></p>'
                '<h3>Sep 10, 2026</h3></div>')
        self.assertEqual(_dates(page), [None, None])

    def test_one_date_above_the_rows_is_not_the_first_rows(self):
        page = ('<div class="post-content"><p>November 19, 2026</p>'
                '<p><a href="/news/gold-corp-drills-its-first-hole">Gold Corp Drills Its First Hole at the Camp Target</a></p>'
                '<p><a href="/news/gold-corp-closes-its-financing">Gold Corp Closes Its Private Placement Financing</a></p></div>')
        self.assertEqual(_dates(page), [None, None])

    def test_another_rows_date_is_not_borrowed(self):
        page = ('<div class="list">'
                '<div class="row"><div class="when">Nov 18, 2026</div>'
                '<a href="/news/gold-corp-drills-its-first-hole">Gold Corp Drills Its First Hole at the Camp Target</a></div>'
                '<div class="row"><a href="/news/gold-corp-closes-its-financing">Gold Corp Closes Its Private Placement Financing</a></div>'
                '</div>')
        self.assertEqual(_dates(page), ["2026-11-18", None])

    def test_a_date_in_running_text_is_not_the_rows(self):
        page = ('<div class="list">'
                '<div class="row"><p>Results of the Annual Meeting Held <strong>May 5, 2026</strong></p>'
                '<a href="/news/gold-corp-reports-voting-results">Gold Corp Reports Voting Results of Its Annual Meeting</a></div>'
                '<div class="row"><p>Closing expected on or about <span>June 12, 2026</span>, subject to approval.</p>'
                '<a href="/news/gold-corp-announces-a-financing">Gold Corp Announces a Private Placement Financing</a></div>'
                '</div>')
        self.assertEqual(_dates(page), [None, None])

    def test_a_label_beside_the_date_is_not_running_text(self):
        page = ('<div class="list">'
                '<div class="row"><div><span>Published :</span> <strong>10 November 2026</strong></div>'
                '<h4><a href="/news/gold-corp-drills-its-first-hole">Gold Corp Drills Its First Hole at the Camp Target</a></h4></div>'
                '<div class="row"><div>Posted: <em>3 November 2026</em></div>'
                '<h4><a href="/news/gold-corp-closes-its-financing">Gold Corp Closes Its Private Placement Financing</a></h4></div>'
                '</div>')
        self.assertEqual(_dates(page), ["2026-11-10", "2026-11-03"])

    def test_a_date_inside_the_headline_is_the_storys(self):
        page = ('<div class="list">'
                '<div class="row"><a href="/news/gold-corp-sets-its-meeting"><span>Gold Corp Sets Its Annual Meeting for</span> '
                '<span>May 5, 2026</span></a></div>'
                '<div class="row"><a href="/news/gold-corp-closes-its-financing">Gold Corp Closes Its Private Placement Financing</a></div>'
                '</div>')
        self.assertEqual(_dates(page), [None, None])

    def test_the_list_is_never_one_row(self):
        # One date above a list of releases belongs to none of them.
        page = ('<section><p>November 19, 2026</p><ul>'
                '<li><a href="/news/gold-corp-drills-its-first-hole">Gold Corp Drills Its First Hole at the Camp Target</a></li>'
                '<li><a href="/news/gold-corp-closes-its-financing">Gold Corp Closes Its Private Placement Financing</a></li>'
                '</ul></section>')
        self.assertEqual(_dates(page), [None, None])


WESTWARD = """
<ul><li><a href="/news/westward-gold-provides-update-on-exploration"><span>Westward Gold Provides Update on Exploration
Activities and Ongoing Drill Campaign at Toiyabe Hills</span></a></li></ul>
<script>$R[16]=[$R[17]={slug:"westward-gold-provides-update-on-exploration",title:"Westward Gold Provides Update {Toiyabe}",
headline:"Westward Gold Provides \\"Update\\" on Exploration",previewText:"",featuredImageUrl:null,
publishedAt:"2026-11-13T12:30:00.000Z",publicationDate:null,publicationPrecision:"instant"},
$R[18]={slug:"westward-gold-closes-after-the-market",title:"Westward Gold Closes",publishedAt:"2026-10-08T00:30:00.000Z"},
$R[19]={slug:"westward-gold-has-no-date-of-its-own",title:"Westward Gold Presents"},
$R[20]={slug:"westward-gold-dated-by-the-day",title:"Westward Gold Files",publishedAt:"2026-09-10"}]</script>
<script type="application/json">{"items":[{"publishedAt":"2026-08-01T15:00:00Z","slug":"date-comes-before-the-slug"},
{"publishedAt":"2026-08-02T15:00:00Z","slug":"second-record-of-the-same-shape"}]}</script>
"""


class ScriptDateTests(SimpleTestCase):
    def setUp(self):
        self.dates = _script_slug_dates(BeautifulSoup(WESTWARD, "html.parser"))

    def test_a_record_with_a_slug_and_then_its_published_instant(self):
        self.assertEqual(self.dates["westward-gold-provides-update-on-exploration"], "2026-11-13")
        self.assertEqual(self.dates["westward-gold-dated-by-the-day"], "2026-09-10")

    def test_an_evening_release_keeps_the_issuers_day(self):
        # 00:30 UTC on the 8th is 8:30 PM in Toronto on the 7th.
        self.assertEqual(self.dates["westward-gold-closes-after-the-market"], "2026-10-07")

    def test_a_record_without_a_date_does_not_take_the_next_ones(self):
        self.assertNotIn("westward-gold-has-no-date-of-its-own", self.dates)

    def test_a_date_before_its_slug_is_not_paired_with_anything(self):
        # Read forward, the first slug's record ends before any date, and
        # pairing it with what follows would give it the next record's.
        self.assertNotIn("date-comes-before-the-slug", self.dates)
        self.assertNotIn("second-record-of-the-same-shape", self.dates)

    def test_a_nested_records_date_is_not_the_releases(self):
        # A category (or author, or related post) inside the record carries
        # its own publishedAt ahead of the release's (2026-11-23 review).
        html = ('<script>window.__DATA__={items:[{slug:"westward-gold-drills-high-grade",'
                'category:{slug:"news-releases",publishedAt:"2021-03-01T12:00:00.000Z"},'
                'related:[{slug:"westward-gold-older-release",publishedAt:"2024-03-01T12:00:00.000Z"}],'
                'publishedAt:"2026-11-13T12:30:00.000Z"}]}</script>')
        dates = _script_slug_dates(BeautifulSoup(html, "html.parser"))
        self.assertEqual(dates["westward-gold-drills-high-grade"], "2026-11-13")
        self.assertEqual(dates["westward-gold-older-release"], "2024-03-01")   # its own record, its own date

    def test_the_slug_of_an_address(self):
        self.assertEqual(_url_slug("https://westwardgold.com/news/westward-gold-provides-update-on-exploration/"),
                         "westward-gold-provides-update-on-exploration")
        self.assertEqual(_url_slug("https://westwardgold.com/news/a%2Db?x=1"), "a-b")


class SeptTests(SimpleTestCase):
    def test_sept_is_september(self):
        self.assertEqual(parse_date_standalone("Sept 10,2026"), "2026-09-10")
        self.assertEqual(parse_date_standalone("Sept. 3, 2026"), "2026-09-03")
        self.assertEqual(parse_date_standalone("September 10, 2026"), "2026-09-10")
