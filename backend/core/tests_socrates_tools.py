"""The consolidated Socrates tools, the question context and the Evidence trail."""

from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.core.cache import cache
from django.test import TestCase

from claude_integration.socrates import checked_row, socrates_system_prompt, socrates_turn_context
from core.models import (
    Company, CompanyPerson, Financing, InsiderFiling, MarketData, NewsRelease, Project,
)
from core.socrates_context import build_context, find_companies, find_people
from mcp_servers.socrates_tools import SocratesToolsServer
from mcp_servers.tool_registry import ToolRegistry, get_registry

LONG = ("The Company is pleased to announce an asset purchase agreement with McEwen Inc. for C$12.5 million "
        "in cash and 3,000,000 shares, including the Hoyle property. " * 8)


class _Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cache.clear()
        cls.gt = Company.objects.create(name="Gold Terra Resource Corp.", ticker_symbol="YGT", exchange="tsxv",
                                        is_active=True, status="public", market_cap_usd=Decimal("40000000"),
                                        current_price=Decimal("0.23"), website="https://goldterracorp.com")
        cls.dsv = Company.objects.create(name="Discovery Silver Corp.", ticker_symbol="DSV", exchange="tsx",
                                         is_active=True, status="public", market_cap_usd=Decimal("900000000"))
        cls.avino = Company.objects.create(name="Avino Silver & Gold Mines Ltd.", ticker_symbol="ASM", exchange="tsx",
                                           is_active=True, status="public", market_cap_usd=Decimal("1200000000"))
        Project.objects.create(company=cls.gt, name="Con Mine Property", project_stage="resource",
                               primary_commodity="gold", country="Canada", province_state="Northwest Territories",
                               is_flagship=True)
        Project.objects.create(company=cls.dsv, name="Cordero", project_stage="fs", primary_commodity="silver",
                               country="Mexico", is_flagship=True)
        Project.objects.create(company=cls.avino, name="Avino Mine", project_stage="production",
                               primary_commodity="silver", country="Mexico", is_flagship=True)
        today = date.today()
        for i, close in enumerate((Decimal("0.23"), Decimal("0.20"))):
            MarketData.objects.create(company=cls.gt, date=today - timedelta(days=31 * i), open_price=close,
                                      high_price=close, low_price=close, close_price=close, volume=1000,
                                      change_percent=Decimal("1.5"), currency="CAD",
                                      market_cap_usd=Decimal("40000000"))
        cls.r_text = NewsRelease.objects.create(
            company=cls.dsv, title="Discovery Enters into Asset Purchase Agreement to Acquire Certain Timmins Mineral Properties from McEwen Inc.",
            release_type="acquisition", release_date=today - timedelta(days=5), url="https://discoverysilver.com/r1",
            full_text=LONG, summary="Discovery buys Timmins properties.")
        cls.r_bare = NewsRelease.objects.create(
            company=cls.dsv, title="Discovery Reports High-Grade Intersections at Pamour",
            release_type="drill_results", release_date=today - timedelta(days=7), url="https://discoverysilver.com/r2")
        cls.r_gt = NewsRelease.objects.create(
            company=cls.gt, title="Gold Terra Announces C$9.7 Million Life Offering, Including Participation From Strategic Shareholder David Harquail",
            release_type="financing", release_date=today - timedelta(days=100), url="https://goldterracorp.com/r3",
            full_text="Participation from strategic shareholder David Harquail. " * 20)
        Financing.objects.create(company=cls.gt, financing_type="private_placement", status="closed", is_closed=True,
                                 announced_date=today - timedelta(days=100), closing_date=today - timedelta(days=60),
                                 amount_raised_usd=Decimal("10081666.80"))
        CompanyPerson.objects.create(company=cls.gt, full_name="Gerald Panneton", role_type="executive",
                                     title="President and CEO", is_current=True,
                                     last_seen_at=__import__("django.utils.timezone", fromlist=["now"]).now())
        InsiderFiling.objects.create(company=cls.gt, tmx_transaction_id=1, insider_name="Harquail, David",
                                     transaction_date=today - timedelta(days=50), category="private",
                                     amount=Decimal("1000"))

    def tool(self, name, **params):
        return SocratesToolsServer().execute_tool(name, params)


class DossierTests(_Base):
    def test_one_call_carries_the_company(self):
        r = self.tool("company_dossier", company="Gold Terra")
        self.assertTrue(r["found"], r)
        self.assertEqual(r["ticker"], "YGT")
        self.assertEqual(r["market"]["price"], 0.23)
        self.assertEqual(r["market"]["change_30d_pct"], 15.0)
        self.assertEqual(r["projects"][0]["name"], "Con Mine Property")
        self.assertEqual([x["title"][:10] for x in r["latest_releases"]], ["Gold Terra"])
        self.assertEqual(r["financings"]["total_on_file"], 1)
        self.assertEqual(r["people"]["rows"][0]["name"], "Gerald Panneton")
        self.assertIn("insiders", r)
        self.assertIn("documents", r)

    def test_unknown_company_is_an_answer(self):
        r = self.tool("company_dossier", company="Franco-Nevada")
        self.assertFalse(r["found"])
        self.assertIn("No company matched", r["error"])


class ScreenerTests(_Base):
    def test_stage_filter_finds_the_producer(self):
        r = self.tool("screen_companies", stage="production")
        self.assertEqual([x["company"] for x in r["rows"]], ["Avino Silver & Gold Mines Ltd."])
        self.assertEqual(r["rows"][0]["stage"], "Production")

    def test_commodity_and_exchange_sorted_by_cap(self):
        r = self.tool("screen_companies", commodity="silver", exchange="tsx")
        self.assertEqual([x["ticker"] for x in r["rows"]], ["ASM", "DSV"])
        self.assertEqual(r["filters"], {"commodity": "silver", "exchange": "tsx"})

    def test_study_filter_includes_stage_beyond_the_study(self):
        r = self.tool("screen_companies", study="pfs")
        self.assertEqual({x["ticker"] for x in r["rows"]}, {"DSV", "ASM"})

    def test_cap_band(self):
        r = self.tool("screen_companies", max_market_cap=100_000_000)
        self.assertEqual([x["ticker"] for x in r["rows"]], ["YGT"])


class _SyncExecutor:
    """Runs submitted calls on the calling thread: a worker thread has its own
    DB connection and cannot see a TestCase's uncommitted rows."""

    def __init__(self, max_workers=None):
        pass

    def submit(self, fn, *args, **kwargs):
        from concurrent.futures import Future
        fut = Future()
        try:
            fut.set_result(fn(*args, **kwargs))
        except Exception as exc:  # noqa: BLE001
            fut.set_exception(exc)
        return fut

    def shutdown(self, wait=True):
        pass


class NewsSearchTests(_Base):
    def setUp(self):
        patcher = mock.patch("mcp_servers.socrates_tools.ThreadPoolExecutor", _SyncExecutor)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_keyword_hits_the_full_text_through_the_index(self):
        with mock.patch.object(SocratesToolsServer, "_fetch_on_demand", return_value=[]):
            r = self.tool("news_search", keyword="McEwen", fetch_missing=False)
        self.assertEqual([x["release_id"] for x in r["results"]], [self.r_text.id])
        self.assertIn("McEwen", r["results"][0]["snippet"])
        self.assertTrue(r["results"][0]["has_text"])

    def test_keyword_hits_a_title_without_text(self):
        r = self.tool("news_search", company="DSV", keyword="Pamour", fetch_missing=False)
        self.assertEqual([x["release_id"] for x in r["results"]], [self.r_bare.id])
        self.assertEqual(r["without_text"], [self.r_bare.id])

    def test_latest_for_a_company(self):
        r = self.tool("news_search", company="Discovery Silver", fetch_missing=False)
        self.assertEqual(r["mode"], "latest")
        self.assertEqual([x["release_id"] for x in r["results"]], [self.r_text.id, self.r_bare.id])

    def test_a_person_name_across_all_companies(self):
        r = self.tool("news_search", keyword="David Harquail", fetch_missing=False)
        self.assertEqual([x["company"] for x in r["results"]], ["Gold Terra Resource Corp."])

    def test_missing_bodies_are_fetched_on_the_spot_or_queued(self):
        def fake_fetch(nr):
            NewsRelease.objects.filter(id=nr.id).update(full_text=LONG, body_status="stored")
            return "stored"
        with mock.patch.object(SocratesToolsServer, "_fetch_one", side_effect=fake_fetch), \
             mock.patch.object(SocratesToolsServer, "_queue_browser_fetch") as queued:
            r = self.tool("news_search", company="DSV")
        self.assertEqual(r["fetched_now"], [{"release_id": self.r_bare.id, "status": "stored"}])
        self.assertFalse(queued.called)
        self.assertNotIn("without_text", r)
        NewsRelease.objects.filter(id=self.r_bare.id).update(full_text="", body_status="")
        with mock.patch.object(SocratesToolsServer, "_fetch_one", return_value="short"), \
             mock.patch.object(SocratesToolsServer, "_queue_browser_fetch") as queued:
            r = self.tool("news_search", company="DSV")
        self.assertEqual(r["without_text"], [self.r_bare.id])
        queued.assert_called_once_with(self.r_bare.id)

    def test_read_release_returns_the_text_or_says_why_not(self):
        r = self.tool("news_read_release", release_id=self.r_text.id, max_chars=1000)
        self.assertTrue(r["found"])
        self.assertTrue(r["truncated"])
        # Wrapped as a <source> block since 2026-10-24; max_chars caps the
        # quoted text, not the tags around it.
        self.assertTrue(r["text"].startswith("<source url="), r["text"][:60])
        self.assertEqual(len(r["text"].split("\n", 1)[1].rsplit("\n", 1)[0]), 1000)
        with mock.patch.object(SocratesToolsServer, "_fetch_one", return_value="short"), \
             mock.patch.object(SocratesToolsServer, "_queue_browser_fetch"):
            r = self.tool("news_read_release", url="https://discoverysilver.com/r2")
        self.assertTrue(r["found"])
        self.assertIsNone(r["text"])
        self.assertIn("browser fetch has been queued", r["message"])

    def test_semantic_mode_goes_to_the_retriever(self):
        with mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._search_news_content",
                        return_value={"found": True, "results": [{"text": "x", "source": {"url": "u"}}]}) as sem:
            r = self.tool("news_search", keyword="timmins deal terms", mode="semantic", company="DSV")
        self.assertEqual(r["mode"], "semantic")
        self.assertEqual(sem.call_args.kwargs["company_name"], "Discovery Silver Corp.")


class RegistryTests(_Base):
    def test_retired_tools_are_gone_and_new_ones_registered(self):
        reg = get_registry()
        for name in ("get_latest_news_releases", "search_news_content", "mining_list_projects",
                     "financial_list_investors", "reports_vector_search"):
            self.assertFalse(reg.is_chat_tool(name), name)
        for name in ("company_dossier", "screen_companies", "news_search", "news_read_release",
                     "documents_search", "documents_list", "industry_news", "people_search_person"):
            self.assertTrue(reg.is_chat_tool(name), name)
            self.assertEqual(ToolRegistry.server_for(name), "people" if name.startswith("people") else "socrates")
        # 39 since 2026-11-09: services_search and services_provider
        # (services_tools.py). 37 from 2026-11-07 (33 before): properties_search,
        # reports_weekly, events_upcoming and company_web_read (site_tools.py).
        self.assertLessEqual(len(reg.get_chat_tools()), 39)

    def test_retired_tool_is_refused_by_the_client(self):
        from claude_integration.client_optimized import OptimizedClaudeClient
        r = OptimizedClaudeClient()._execute_tool("get_latest_news_releases", {"company_name": "x"})
        self.assertIn("not available", r["error"])


class ContextTests(_Base):
    def test_companies_by_ticker_and_by_name_not_by_generic_word(self):
        self.assertEqual(find_companies("Compare YGT and Discovery Silver over 6 months"), [self.gt.id, self.dsv.id])
        self.assertEqual(find_companies("what is the gold price doing"), [])
        self.assertEqual(find_companies("tell me about gold terra"), [self.gt.id])

    def test_people_only_when_on_file(self):
        self.assertEqual(find_people("how many financings has David Harquail been involved with"), ["David Harquail"])
        self.assertEqual(find_people("what did Pierre Lassonde say"), [])

    def test_the_block_carries_the_verified_card(self):
        ctx = build_context("What did Discovery Silver just buy, and did David Harquail take part?")
        self.assertIn("Discovery Silver Corp. (DSV", ctx)
        self.assertIn("Timmins Mineral Properties", ctx)
        self.assertIn("text stored", ctx)
        self.assertIn("person on file: David Harquail", ctx)
        # Since 2026-10-24 the entity block rides on the user turn, not the
        # system block, so the system prompt stays byte-stable across turns
        # and the cached prefix is read rather than rewritten.
        turn = socrates_turn_context("How is YGT doing?")
        self.assertIn("Resolved from the question", turn)
        self.assertIn("Gold Terra Resource Corp. (YGT", turn)
        self.assertIn("price CAD 0.23", turn)
        self.assertNotIn("Resolved from the question", socrates_turn_context("what is a PEA"))
        self.assertNotIn("Resolved from the question", socrates_system_prompt(message="How is YGT doing?"))
        self.assertEqual(socrates_system_prompt(message="How is YGT doing?"),
                         socrates_system_prompt(message="what is a PEA"))


class CheckedRowTests(TestCase):
    def test_rows_say_what_was_consulted(self):
        self.assertEqual(checked_row("news_search", "Searching", {"found": True, "returned": 3})["title"],
                         "Checked news releases: 3 results")
        self.assertEqual(checked_row("insiders_search_insider", "x", {"found": False, "error": "no"})["title"],
                         "Checked SEDI filings: error")
        row = checked_row("people_search_person", "x", {"found": False})
        self.assertEqual(row["title"], "Checked people, filings and releases: nothing found")
        self.assertEqual(row["kind"], "checked")
        self.assertIsNone(row["url"])
