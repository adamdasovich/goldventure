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


class BriefingEvidenceTests(TestCase):
    def test_each_company_and_the_newest_releases_are_listed(self):
        # Until 2026-11-29 a twelve-company briefing gave the Evidence panel its 'checked' row only.
        from claude_integration.socrates import extract_sources
        result = {"found": True, "companies": [
            {"company": "Hercules Metals Corp.", "ticker": "BIG.TSXV", "url": "/companies/431-hercules-metals",
             "news_releases": []},
            {"company": "Generation Mining Limited", "ticker": "GENM.TSX", "url": "/companies/110-generation-mining",
             "news_releases": [
                 {"title": "Generation Mining Completes $100 million Convertible Note Offering", "date": "2026-11-27",
                  "url": "https://genmining.com/news/1"},
                 {"title": "Generation Mining Secures Long-Lead Equipment", "date": "2026-11-24",
                  "url": "https://genmining.com/news/2"}]},
        ]}
        rows = extract_sources("insights_daily_briefing", {}, result)
        self.assertEqual([(r["kind"], r["title"][:18]) for r in rows if r["kind"] != "checked"],
                         [("company", "Hercules Metals Co"), ("company", "Generation Mining "),
                          ("release", "Generation Mining "), ("release", "Generation Mining ")])
        self.assertEqual([r["date"] for r in rows if r["kind"] == "release"], ["2026-11-27", "2026-11-24"])


class DossierTests(_Base):
    def test_the_reader_reaches_the_sub_servers(self):
        # SocratesToolsServer set its user and then called BaseMCPServer.__init__ bare, which reset both to
        # None: the insiders block of every dossier was gated as for a signed-out caller, beta or not.
        from core.models import User
        reader = User.objects.create_user(username="reader-dossier", email="r@example.com", password="x" * 12)
        srv = SocratesToolsServer(self.gt.id, reader)
        self.assertEqual((srv.user, srv.company_id), (reader, self.gt.id))
        self.assertIs(srv._server("insiders").user, reader)
        with mock.patch("core.entitlements.resolve_effective_tier", return_value="prospector"):
            ins = srv.execute_tool("company_dossier", {"company": "Gold Terra"})["insiders"]
        self.assertFalse(ins.get("is_locked"), ins)
        with mock.patch("core.entitlements.resolve_effective_tier", return_value="explorer"):
            ins = SocratesToolsServer(None, reader).execute_tool("company_dossier", {"company": "Gold Terra"})["insiders"]
        self.assertTrue(ins.get("is_locked"))

    def test_a_sub_server_carries_no_scope(self):
        # Under a chat's company, documents_search with no company must search every company's filings: the
        # reports server's _resolve_company falls back on its own company_id, which is the scope if passed on.
        from core.models import User
        reader = User.objects.create_user(username="reader-scope", email="s@example.com", password="x" * 12)
        srv = SocratesToolsServer(self.gt.id, reader)
        reports = srv._server("reports")
        self.assertEqual((reports.company_id, reports.user), (None, reader))
        self.assertEqual(reports._resolve_company(None), (None, []))
        with mock.patch.object(type(reports), "_financials_search", autospec=True,
                               side_effect=lambda server, params: {"found": False, "scope": server._resolve_company(
                                   params.get("company_name"))[0]}) as fin, \
                mock.patch.object(type(reports), "_vector_search", return_value={"found": False}):
            out = srv.execute_tool("documents_search", {"query": "going concern", "kind": "all"})
        self.assertEqual(fin.call_count, 1)
        self.assertIsNone(out["financial"]["scope"])
        self.assertIsNone(out["company"])

    def test_the_financial_tools_resolve_a_company_as_the_others_do(self):
        # 2026-12-07: their own iexact / unique-icontains match missed a
        # ticker and a ticker with its exchange suffix.
        reports = SocratesToolsServer(None, None)._server("reports")
        for typed in ("Gold Terra", "YGT", "ygt"):
            self.assertEqual(reports._resolve_company(typed)[0], self.gt, typed)
        out = reports._financials_list({"company_name": "Nothing Like It Mining"})
        self.assertFalse(out["found"])
        self.assertTrue(out["error"].startswith("No company matched 'Nothing Like It Mining'."))
        self.assertEqual(out["results"], [])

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

    def test_the_latest_study_and_its_npv_in_millions(self):
        # 2026-11-28: the dossier gave a project's oldest study, and its NPV
        # (stored in millions) divided by a million again: "NPV $0M".
        from core.models import EconomicStudy, Project
        proj = Project.objects.get(company=self.gt, name="Con Mine Property")
        EconomicStudy.objects.create(project=proj, study_type="pea", release_date=date(2023, 5, 1),
                                     npv_5_usd=Decimal("120.00"))
        EconomicStudy.objects.create(project=proj, study_type="pfs", release_date=date(2025, 9, 1),
                                     npv_5_usd=Decimal("3367.00"), irr_percent=Decimal("38"))
        study = self.tool("company_dossier", company="Gold Terra")["projects"][0]["latest_study"]
        self.assertEqual(study, "Pre-Feasibility Study, NPV 3,367M in the study's currency, IRR 38%")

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

    def test_a_project_filter_counts_every_matching_project(self):
        # 2026-12-02: "how many gold projects in Saskatchewan" was answered
        # from the row count, one row per company.
        Project.objects.create(company=self.dsv, name="Ammolite", project_stage="early_exploration",
                               primary_commodity="silver")
        Project.objects.create(company=self.dsv, name="Bravo", project_stage="advanced_exploration",
                               primary_commodity="silver")
        r = self.tool("screen_companies", commodity="silver")
        dsv = next(x for x in r["rows"] if x["ticker"] == "DSV")
        self.assertEqual(dsv["matching_projects"], 3)
        self.assertEqual(dsv["most_advanced_stage"], "Feasibility Study")
        # The most advanced matching project, though "Ammolite" sorts first.
        self.assertEqual(dsv["project"], "Cordero")
        self.assertEqual(r["total_matching_projects"], 4)
        # Exempt from the chat client's 400-character cut; the note is not.
        self.assertIn("total_matching_projects", r["hint"])
        self.assertLess(len(r["note"]), 400)

    def test_no_project_counts_without_a_project_filter(self):
        r = self.tool("screen_companies", exchange="tsx")
        self.assertNotIn("matching_projects", r["rows"][0])
        self.assertNotIn("total_matching_projects", r)
        self.assertNotIn("hint", r)


class MarketCapCurrencyTests(TestCase):
    """A market cap is handed under its own currency (2026-11-27). The stored
    figure is US dollars; the dossier and the question card gave it as the
    listing's Canadian dollars, and the screener compared Canadian-dollar
    bounds with it: "under C$50 million" cut at C$71.2M."""

    RATE = Decimal("0.70")

    @classmethod
    def setUpTestData(cls):
        cache.clear()
        cls.by_ticker = {}
        # (ticker, shares, close): caps of C$20M, C$45M, C$60M, C$70M, C$200M, C$639M.
        for ticker, shares, close in (("AAA", 100_000_000, "0.20"), ("BBB", 100_000_000, "0.45"),
                                      ("CCC", 100_000_000, "0.60"), ("DDD", 100_000_000, "0.70"),
                                      ("EEE", 100_000_000, "2.00"), ("BYN", 473_312_340, "1.35")):
            price = Decimal(close)
            c = Company.objects.create(
                name=f"{ticker} Mining Corp.", ticker_symbol=ticker, exchange="tsxv", is_active=True,
                status="public", shares_outstanding=shares, current_price=price,
                market_cap_usd=(price * shares * cls.RATE).quantize(Decimal("0.01")))
            Project.objects.create(company=c, name=f"{ticker} Project", project_stage="resource",
                                   primary_commodity="copper", country="Canada", is_flagship=True)
            cls.by_ticker[ticker] = c
        byn = cls.by_ticker["BYN"]
        MarketData.objects.create(company=byn, date=date.today(), open_price=byn.current_price,
                                  high_price=byn.current_price, low_price=byn.current_price,
                                  close_price=byn.current_price, volume=1000, change_percent=Decimal("1.5"),
                                  currency="CAD", market_cap_usd=byn.market_cap_usd)

    def tool(self, name, **params):
        return SocratesToolsServer().execute_tool(name, params)

    def test_the_dossier_names_the_us_symbol_when_one_is_on_file(self):
        byn = self.by_ticker["BYN"]
        self.assertNotIn("us_listing", self.tool("company_dossier", company="BYN")["identity"])
        Company.objects.filter(id=byn.id).update(us_symbol="BYAGF", us_market="otcqb")
        self.assertEqual(self.tool("company_dossier", company="BYN")["identity"]["us_listing"],
                         {"symbol": "BYAGF", "market": "OTCQB"})

    def test_the_rate_is_read_back_from_the_stamps(self):
        from core.money import usd_per_cad
        self.assertAlmostEqual(usd_per_cad(), 0.70, places=6)
        # A share count refreshed since one company's last stamp moves that
        # company's ratio, not the median.
        Company.objects.filter(id=self.by_ticker["AAA"].id).update(shares_outstanding=10_000_000)
        self.assertAlmostEqual(usd_per_cad(), 0.70, places=6)

    def test_no_rate_from_a_handful_of_listings_or_an_absurd_one(self):
        from core.money import usd_per_cad
        Company.objects.filter(ticker_symbol__in=["AAA", "BBB"]).update(market_cap_usd=None)
        self.assertIsNone(usd_per_cad())
        Company.objects.all().update(market_cap_usd=Decimal("5.00"))
        self.assertIsNone(usd_per_cad())

    def test_a_cad_bound_cuts_at_that_many_canadian_dollars(self):
        r = self.tool("screen_companies", max_market_cap=50_000_000)
        # CCC is C$60M and US$42M: under the bound as it used to be compared.
        self.assertEqual([x["ticker"] for x in r["rows"]], ["BBB", "AAA"])
        self.assertEqual(r["filters"], {"max_market_cap": 50_000_000, "market_cap_bounds_in": "CAD"})
        r = self.tool("screen_companies", min_market_cap=65_000_000, max_market_cap=250_000_000)
        self.assertEqual([x["ticker"] for x in r["rows"]], ["EEE", "DDD"])

    def test_rows_name_both_currencies(self):
        r = self.tool("screen_companies", commodity="copper", limit=1)
        row = r["rows"][0]
        self.assertEqual(row["ticker"], "BYN")
        self.assertNotIn("market_cap", row)
        self.assertEqual(row["market_cap_usd"], 447280161.3)
        self.assertEqual(row["market_cap_cad"], 638971659)       # price x shares
        self.assertIn("US$0.7000 = C$1", r["note"])
        self.assertNotIn("market_cap_bounds_in", r["filters"])
        # The chat client's result filter cuts a string at 400 characters.
        self.assertLess(len(r["note"]), 400)

    def test_without_a_rate_the_result_says_which_figures_were_compared(self):
        with mock.patch("core.money.usd_per_cad", return_value=None):
            r = self.tool("screen_companies", max_market_cap=50_000_000)
        # US$49.0M (DDD, C$70M), US$42.0M, US$31.5M and US$14.0M are under
        # 50M US dollars.
        self.assertEqual([x["ticker"] for x in r["rows"]], ["DDD", "CCC", "BBB", "AAA"])
        self.assertEqual(r["filters"]["market_cap_bounds_in"], "USD")
        self.assertIsNone(r["rows"][0]["market_cap_cad"])
        self.assertIn("compared with the US-dollar figures", r["note"])
        self.assertLess(len(r["note"]), 400)

    def test_the_dossier_gives_price_times_shares_in_the_listing_currency(self):
        market = self.tool("company_dossier", company="BYN")["market"]
        self.assertEqual(market["currency"], "CAD")
        self.assertEqual(market["market_cap"], 638971659.0)
        self.assertEqual(market["market_cap_currency"], "CAD")
        self.assertEqual(market["market_cap_usd"], 447280161.3)

    def test_the_dossier_without_a_share_count_gives_only_the_stored_figure(self):
        Company.objects.filter(id=self.by_ticker["BYN"].id).update(shares_outstanding=None)
        market = self.tool("company_dossier", company="BYN")["market"]
        self.assertIsNone(market["market_cap"])
        self.assertIsNone(market["market_cap_currency"])
        self.assertEqual(market["market_cap_usd"], 447280161.3)

    def test_the_question_card_names_both_currencies(self):
        from core.socrates_context import company_card
        card = company_card(self.by_ticker["BYN"])
        self.assertIn("market cap CAD 639.0M (USD 447.3M)", card)
        Company.objects.filter(id=self.by_ticker["BYN"].id).update(shares_outstanding=None)
        self.by_ticker["BYN"].refresh_from_db()
        card = company_card(self.by_ticker["BYN"])
        self.assertIn("market cap USD 447.3M", card)
        self.assertNotIn("market cap CAD", card)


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

    def test_an_empty_window_names_the_latest_release_before_it(self):
        # "What changed at X in the past 7 days" with nothing in it (2026-12-07).
        since = (date.today() - timedelta(days=7)).isoformat()
        r = self.tool("news_search", company="Gold Terra", start_date=since, fetch_missing=False)
        self.assertFalse(r["found"])
        self.assertEqual(r["latest_on_file"]["release_id"], self.r_gt.id)
        self.assertIn("latest_on_file", r["hint"])
        # Not with a keyword (a search, not "what changed"), nor when the window has rows.
        self.assertNotIn("latest_on_file", self.tool("news_search", company="Gold Terra", keyword="zinc",
                                                      start_date=since, fetch_missing=False))
        r = self.tool("news_search", company="DSV", start_date=since, fetch_missing=False)
        self.assertTrue(r["found"])
        self.assertNotIn("latest_on_file", r)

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
        # 41 since 2026-11-28: insights_liquidity and insiders_placement_takeup.
        # 39 from 2026-11-09: services_search and services_provider
        # (services_tools.py). 37 from 2026-11-07 (33 before): properties_search,
        # reports_weekly, events_upcoming and company_web_read (site_tools.py).
        self.assertLessEqual(len(reg.get_chat_tools()), 41)

    def test_retired_tool_is_refused_by_the_client(self):
        from claude_integration.client_optimized import OptimizedClaudeClient
        r = OptimizedClaudeClient()._execute_tool("get_latest_news_releases", {"company_name": "x"})
        self.assertIn("not available", r["error"])


class ContextTests(_Base):
    def test_companies_by_ticker_and_by_name_not_by_generic_word(self):
        self.assertEqual(find_companies("Compare YGT and Discovery Silver over 6 months"), [self.gt.id, self.dsv.id])
        self.assertEqual(find_companies("what is the gold price doing"), [])
        self.assertEqual(find_companies("tell me about gold terra"), [self.gt.id])

    def test_a_one_word_name_written_in_mixed_case(self):
        # "GoldMining Inc" was looked for as "Goldmining" and not found.
        gm = Company.objects.create(name="GoldMining Inc.", ticker_symbol="GOLD", exchange="tsx",
                                    is_active=True, status="public")
        cache.delete('socrates-ctx-names')
        self.assertEqual(find_companies("What did GoldMining Inc report at YAR-45?"), [gm.id])
        self.assertEqual(find_companies("is goldmining worth a look"), [])
        self.assertEqual(find_companies("Goldmining's resource"), [gm.id])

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
