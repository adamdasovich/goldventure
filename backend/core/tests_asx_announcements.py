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
        self.assertEqual([r["is_form"] for r in rows], [False, False])


class AsxFormTests(SimpleTestCase):
    """ASX's own forms are announcements, not news releases (2026-11-29: Southern Cross Gold's five newest were all
    'Change in substantial holding')."""

    def test_the_forms(self):
        for title in ("Change in substantial holding", "Becoming a substantial holder", "Ceasing to be a substantial holder",
                      "Change of Director's Interest Notice", "Change of Director’s Interest Notices x5",
                      "Initial Director's Interest Notice", "Final Director's Interest Notice",
                      "Notification regarding unquoted securities - SX2", "Notification of cessation of securities - ZEU",
                      "Application for quotation of securities - NME", "Proposed issue of securities - JLL",
                      "Cleansing Notice", "Appendix 3Y - J Smith", "Appendix 4G", "Statement of CDIs on issue - SX2"):
            self.assertTrue(asx.is_form(title), title)

    def test_the_register_and_the_constitution(self):
        # The owner's word, 2026-12-02: Southern Cross Gold's IRM list (SX2 before the headline), Mithril, Waratah.
        for title in ("SX2 - Updated Distribution Schedule", "SX2 - Updated Statement of Top 20 Holders of CDI",
                      "Top 20 Listed Option Holders and Distribution Summary", "Distribution Schedule",
                      "Updated Articles of Incorporation - SX2", "Replacement Constitution",
                      "Constitution approved at Annual General Meeting", "SX2 - Change in substantial holding"):
            self.assertTrue(asx.is_form(title), title)
        for title in ("Silvercorp Announces Ecuador Constitutional Court Decision Upholding Environmental License",
                      "Distribution of Spin-out Shares to Shareholders", "SX2 - Sunday Creek Drilling Update",
                      "Top 20 Intercepts at Sunday Creek", "Notice of Articles Amendment Approved by Shareholders"):
            self.assertFalse(asx.is_form(title), title)

    def test_meeting_papers(self):
        # The owner's word, 2026-12-06: notices of meeting and their proxy forms, the pro forma balance
        # sheet, Form 604 and an initial substantial holder's notice are forms (core/tests_run4_2026_12_06.py
        # carries the full list); the periodic reports and a meeting's results are not.
        for title in ("Notice of Annual General Meeting", "Notice of General Meeting/Proxy Form",
                      "Reviewed Proforma Balance Sheet", "Notice of initial substantial holder - Farjoy", "Form 604"):
            self.assertTrue(asx.is_form(title), title)

    def test_trading_notices(self):
        # The owner's word, 2026-12-09: ASX's trading halts, suspensions and reinstatements.
        for title in ("Request for Trading Halt", "Trading Halt", "Voluntary Suspension Request",
                      "Voluntary Suspension from Quotation", "Suspension from Quotation by ASX",
                      "Reinstatement to Quotation", "Reinstatement to Official Quotation",
                      "SXG - Suspension from Quotation"):
            self.assertTrue(asx.is_form(title), title)
        for title in ("Mithril Closes Placement Following Trading Halt", "Halt of Drilling at Diaguili"):
            self.assertFalse(asx.is_form(title), title)

    def test_consolidation_notices(self):
        # The owner's word, 2026-12-11: the Appendix 3A.3 notification.
        for title in ("Consolidation/Split - MTH", "Update - Consolidation/Split - BAT",
                      "Notification of Consolidation/Split", "WTM - Consolidation / Split"):
            self.assertTrue(asx.is_form(title), title)
        for title in ("Share Consolidation Approved at General Meeting", "Mithril Completes 10:1 Consolidation"):
            self.assertFalse(asx.is_form(title), title)

    def test_an_update_of_a_listed_form_is_that_form(self):
        # The owner's word, 2026-12-11 (AuMEGA R16226, Mithril R6625).
        for title in ("Update - Proposed issue of securities - AAM", "Update - Proposed issue of securities - MTH",
                      "Update: Notification regarding unquoted securities", "MTH - Update - Trading Halt"):
            self.assertTrue(asx.is_form(title), title)
        for title in ("Update - Drilling at Diaguili", "Exploration Update - Proposed Drill Program",
                      "Update on Placement"):
            self.assertFalse(asx.is_form(title), title)

    def test_not_forms(self):
        for title in ("Results of Meeting", "Maiden Drilling at Diaguili High Grade Copper Gold Project",
                      "Successful $5m Placement to Fund Drilling", "Completion of Placement",
                      "Quarterly Activities Report - September 2026", "Appendix 4C - Quarterly Cashflow Report",
                      "Annual Report to Shareholders", "Half Yearly Report and Accounts",
                      "Results of Annual General Meeting",
                      "Southern Cross Gold Welcomes the Launch of 'From Mine to Prime', Case Study"):
            self.assertFalse(asx.is_form(title), title)

    def test_the_feeds_holder_and_director_type_is_a_form_whatever_its_headline(self):
        self.assertTrue(asx.is_form("Notice to holders", "SECURITY HOLDER DETAILS"))
        self.assertFalse(asx.is_form("Completion of Placement", "ISSUED CAPITAL"))

    def test_items_mark_the_forms(self):
        answer = {"data": {"items": [
            {"date": "2026-11-27T03:05:32.000Z", "headline": "Change of Director's Interest Notice",
             "documentKey": "2924-03168089-6A1357696", "announcementType": "SECURITY HOLDER DETAILS"},
            {"date": "2026-11-17T03:05:32.000Z", "headline": "Maiden Drilling at Diaguili High Grade Copper Gold Project",
             "documentKey": "2924-03162871-6A1355493", "announcementType": "PROGRESS REPORT"}]}}
        self.assertEqual([r["is_form"] for r in asx.items(answer)], [True, False])


class AnnouncementAddressTests(SimpleTestCase):
    """A form at an ASX announcement's address is refused whichever strategy
    read the link (2026-12-09: the link pass stored Mithril's "Proposed issue
    of securities - MTH" and Waratah's "Change in substantial holding" from
    the Investi widget's PDFs)."""

    def test_announcement_addresses(self):
        for url in ("https://api.investi.com.au/api/announcements/mth/9b06681d-5cb.pdf",
                    "https://cdn-api.markitdigital.com/apiman-gateway/ASX/asx-research/1.0/file/2924-03168089?x=1",
                    "https://SXG.irmau.com/pdf/abc/Platform/ListPage/Change-in-substantial-holding.pdf",
                    "https://SXG.live.irmau.com/pdf/abc/x.pdf",
                    "https://www.asx.com.au/asxpdf/20261208/pdf/06abc.pdf"):
            self.assertTrue(asx.is_announcement_url(url), url)
        for url in ("https://mithrilsilvergold.com/news/proposed-issue.pdf", "https://investi.com.au/about",
                    "https://www.asx.com.au/markets/company/mth", ""):
            self.assertFalse(asx.is_announcement_url(url), url)

    def test_the_crawlers_gate(self):
        from datetime import datetime

        from mcp_servers import website_crawler as wc
        items = {}
        cutoff = datetime(2026, 1, 1)
        base = "https://api.investi.com.au/api/announcements/wtm/"
        self.assertFalse(wc._add_news_item(
            items, {"title": "Change in substantial holding", "url": base + "da818cc1-f64.pdf",
                    "date": "2026-12-08"}, cutoff, "LINK"))
        self.assertFalse(wc._add_news_item(
            items, {"title": "Proposed issue of securities - MTH", "url": base + "9b06681d-5cb.pdf",
                    "date": "2026-12-09"}, cutoff, "LINK"))
        self.assertTrue(wc._add_news_item(
            items, {"title": "Mithril Closes Fully Subscribed Placement to Raise A$8.05M",
                    "url": base + "b55a9681-e36.pdf", "date": "2026-12-09"}, cutoff, "LINK"))
        # The same headline on the company's own page is not judged by the ASX rule.
        self.assertTrue(wc._add_news_item(
            items, {"title": "Proposed issue of securities to directors approved by shareholders",
                    "url": "https://mithrilsilvergold.com/news/2026/directors-securities/",
                    "date": "2026-12-09"}, cutoff, "LINK"))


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
