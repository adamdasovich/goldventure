"""
people_search_person and the insider name match.

The 2026-10-14 case: "how many financings has David Harquail been involved
with" went to the insider name search only, whose substring match could not
see SEDI's "Harquail, David", and the assistant declared no record while
three Gold Terra financing releases carried his name in the title.
"""

from datetime import date
from decimal import Decimal
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from core.models import (
    Company, CompanyPerson, Financing, FinancingAmendment, InsiderFiling,
    NewsRelease, NewsReleaseFlag,
)
from mcp_servers.insiders_tools import InsidersToolsServer
from mcp_servers.people_tools import PeopleToolsServer, name_q, name_tokens
from mcp_servers.tool_registry import ToolRegistry, get_registry


class NameMatchTests(TestCase):
    def test_tokens_drop_titles_and_punctuation(self):
        self.assertEqual(name_tokens("Mr. David Harquail, P.Geo."), ["david", "harquail"])
        self.assertEqual(name_tokens("Harquail, David"), ["harquail", "david"])
        self.assertEqual(name_tokens("  "), [])

    def test_whole_words_in_any_order(self):
        c = Company.objects.create(name="Gold Terra Resource Corp.", is_active=True, status="public")
        for name in ("Harquail, David", "DAVID HARQUAIL", "Davidson, Harquailson"):
            InsiderFiling.objects.create(company=c, tmx_transaction_id=hash(name) % 10**9,
                                         insider_name=name, transaction_date=date(2026, 7, 24),
                                         category="private", amount=Decimal("1000"))
        hits = set(InsiderFiling.objects.filter(name_q("insider_name", name_tokens("David Harquail")))
                   .values_list("insider_name", flat=True))
        self.assertEqual(hits, {"Harquail, David", "DAVID HARQUAIL"})


class PeopleSearchTests(TestCase):
    def setUp(self):
        self.gt = Company.objects.create(name="Gold Terra Resource Corp.", ticker_symbol="YGT",
                                         exchange="tsxv", is_active=True, status="public")
        self.ab = Company.objects.create(name="Aston Bay Holdings Inc.", ticker_symbol="BAY",
                                         exchange="tsxv", is_active=True, status="public")
        # Management table: a displayed row and one the extractor never verified.
        CompanyPerson.objects.create(company=self.ab, full_name="David Harquail", role_type="board_director",
                                     title="Director", is_director=True, is_current=True,
                                     last_seen_at=timezone.now())
        CompanyPerson.objects.create(company=self.gt, full_name="David Harquail", role_type="advisor",
                                     title="Strategic Advisor", is_current=True, last_seen_at=None)
        # SEDI, surname first.
        InsiderFiling.objects.create(company=self.gt, tmx_transaction_id=1, insider_name="Harquail, David",
                                     relationship="10% Security Holder", transaction_date=date(2026, 7, 24),
                                     category="private", transaction_type="Acquisition under a prospectus exemption",
                                     amount=Decimal("5000000"), unit_price=Decimal("0.18"))
        # One round, three releases: announce, upsize, close. A fourth release
        # names him in the body only. A fifth is someone else's.
        self.fin = Financing.objects.create(
            company=self.gt, financing_type="private_placement", status="closed", is_life=True,
            announced_date=date(2026, 7, 6), closing_date=date(2026, 7, 24),
            amount_raised_usd=Decimal("10800000"), original_amount=Decimal("9700000"),
            price_per_share=Decimal("0.18"))
        self.announce = self._release(self.gt, date(2026, 7, 6),
                                      "Gold Terra Announces C$9.7 Million Life Offering, Including Participation "
                                      "From Strategic Shareholder David Harquail", "financing")
        flag = NewsReleaseFlag.objects.create(news_release=self.announce, status="reviewed_financing",
                                              detected_keywords=["offering"], created_financing=self.fin)
        self.fin.source_news_flag = flag
        self.fin.save(update_fields=["source_news_flag"])
        upsize = self._release(self.gt, date(2026, 7, 7),
                               "Gold Terra Announces Upsize of Previously Announced Life Offering to C$10.8 "
                               "Million, Including Participation from Strategic Shareholder David Harquail",
                               "financing")
        uflag = NewsReleaseFlag.objects.create(news_release=upsize, status="reviewed_financing",
                                               detected_keywords=["offering"])
        FinancingAmendment.objects.create(financing=self.fin, kind="upsize", previous_amount=Decimal("9700000"),
                                          new_amount=Decimal("10800000"), effective_date=date(2026, 7, 7),
                                          source_news_flag=uflag)
        close = self._release(self.gt, date(2026, 7, 24),
                              "Gold Terra Announces Closing of First Tranche of C$10.8M LIFE Offering With "
                              "Strong Participation From Strategic Shareholder David Harquail", "financing")
        cflag = NewsReleaseFlag.objects.create(news_release=close, status="reviewed_financing",
                                               detected_keywords=["closing"])
        FinancingAmendment.objects.create(financing=self.fin, kind="close", previous_amount=Decimal("10800000"),
                                          new_amount=Decimal("10800000"), effective_date=date(2026, 7, 24),
                                          source_news_flag=cflag)
        self._release(self.ab, date(2026, 7, 22), "Aston Bay Announces Board Changes", "management",
                      full_text="Aston Bay is pleased to welcome David Harquail to the board of directors.")
        self._release(self.ab, date(2026, 8, 1), "Aston Bay Appoints Sofia Harquail", "management",
                      full_text="Sofia Harquail joins as IR and Corporate Development.")

    @staticmethod
    def _release(company, day, title, kind, full_text=""):
        return NewsRelease.objects.create(company=company, title=title, release_type=kind, release_date=day,
                                          full_text=full_text, url=f"https://x.com/{day.isoformat()}-{company.id}")

    def _run(self, name, **kw):
        with mock.patch("mcp_servers.rag_utils.get_rag_manager") as rag:
            rag.return_value.search_news.return_value = [
                {"text": "participation from strategic shareholder David Harquail", "title": "Gold Terra LIFE",
                 "company": "Gold Terra Resource Corp.", "date": "2026-07-06",
                 "metadata": {"url": "https://x.com/2026-07-06"}},
                {"text": "unrelated", "below_threshold": True},
            ]
            return PeopleToolsServer().execute_tool("people_search_person", {"name": name, **kw})

    def test_first_last_finds_everything(self):
        r = self._run("David Harquail")
        self.assertTrue(r["found"], r)
        # Management: only the displayed row.
        self.assertEqual([(x["company"], x["title"]) for x in r["roles"]],
                         [("Aston Bay Holdings Inc.", "Director")])
        self.assertTrue(r["roles"][0]["url"].endswith("?tab=management"))
        # SEDI, surname first, found.
        self.assertEqual(r["insider"]["filings"], 1)
        self.assertEqual(r["insider"]["companies"][0]["placement_filings"], 1)
        self.assertEqual(r["insider"]["latest"][0]["insider"], "Harquail, David")
        # Four releases name him; Sofia's does not.
        self.assertEqual(r["releases_total"], 4)
        titles = [x["title"] for x in r["releases"]]
        self.assertNotIn("Aston Bay Appoints Sofia Harquail", titles)
        by_title = {x["title"]: x for x in r["releases"]}
        self.assertEqual(by_title["Aston Bay Announces Board Changes"]["named_in"], "text")
        self.assertEqual(by_title["Aston Bay Announces Board Changes"]["mentions"],
                         ["Aston Bay is pleased to welcome David Harquail to the board of directors."])
        self.assertEqual(by_title[self.announce.title]["named_in"], "title")
        # Three releases, one round: the financings list has one row with
        # all three releases under it, announce / upsize / close.
        self.assertEqual(len(r["financings"]), 1)
        fin = r["financings"][0]
        self.assertEqual(fin["financing_id"], self.fin.id)
        self.assertEqual(fin["amount"], 10800000.0)
        self.assertEqual(fin["original_amount"], 9700000.0)
        self.assertTrue(fin["is_life"])
        self.assertEqual(sorted(x["this_release"] for x in fin["releases"]), ["announced", "close", "upsize"])
        # The RAG passage, the below-threshold one dropped.
        self.assertEqual(len(r["news_passages"]), 1)
        self.assertEqual(r["news_passages"][0]["url"], "https://x.com/2026-07-06")

    def test_surname_first_and_titles_match_too(self):
        for q in ("Harquail, David", "Mr. David Harquail", "harquail"):
            r = self._run(q)
            self.assertTrue(r["found"], q)
            self.assertEqual(r["insider"]["filings"], 1, q)
        # The bare surname also reaches Sofia's release.
        self.assertEqual(self._run("harquail")["releases_total"], 5)

    def test_a_linked_flag_with_an_amendment_reports_the_step(self):
        # A reviewer links every release of a round to it (created_financing
        # set on the upsize flag too); the amendment still says which step.
        NewsReleaseFlag.objects.filter(news_release__title__startswith="Gold Terra Announces Upsize").update(
            created_financing=self.fin)
        r = self._run("David Harquail")
        upsize = next(x for x in r["releases"] if x["title"].startswith("Gold Terra Announces Upsize"))
        self.assertEqual(upsize["financing"]["this_release"], "upsize")

    def test_unlinked_flag_is_matched_to_the_round_by_date(self):
        # The reviewer marked the upsize a false positive (an update on a known
        # round) and never linked it: the round on file still comes back,
        # labelled as a date-window match.
        FinancingAmendment.objects.filter(kind="upsize").delete()
        r = self._run("David Harquail")
        upsize = next(x for x in r["releases"] if x["title"].startswith("Gold Terra Announces Upsize"))
        self.assertEqual(upsize["financing"]["financing_id"], self.fin.id)
        self.assertEqual(upsize["financing"]["this_release"], "related")
        self.assertIn("date window", upsize["financing"]["matched_by"])
        self.assertEqual(len(r["financings"]), 1)
        # No round in the window: the flag's status is all that is reported.
        self.fin.announced_date = date(2024, 1, 1)
        self.fin.closing_date = date(2024, 2, 1)
        self.fin.save()
        r = self._run("David Harquail")
        upsize = next(x for x in r["releases"] if x["title"].startswith("Gold Terra Announces Upsize"))
        self.assertIsNone(upsize["financing"]["financing_id"])

    def test_passages_are_asked_per_company_then_platform_wide(self):
        with mock.patch("mcp_servers.rag_utils.get_rag_manager") as rag:
            rag.return_value.search_news.return_value = []
            PeopleToolsServer().execute_tool("people_search_person", {"name": "David Harquail"})
        calls = [c.kwargs.get("filter_company") for c in rag.return_value.search_news.call_args_list]
        self.assertEqual(calls, ["Gold Terra Resource Corp.", "Aston Bay Holdings Inc.", None])

    def test_rag_outage_costs_only_the_passages(self):
        with mock.patch("mcp_servers.rag_utils.get_rag_manager", side_effect=RuntimeError("chroma down")):
            r = PeopleToolsServer().execute_tool("people_search_person", {"name": "David Harquail"})
        self.assertTrue(r["found"])
        self.assertEqual(r["news_passages"], [])
        self.assertEqual(r["releases_total"], 4)

    def test_nobody_says_so_without_inventing(self):
        with mock.patch("mcp_servers.rag_utils.get_rag_manager") as rag:
            rag.return_value.search_news.return_value = []
            r = PeopleToolsServer().execute_tool("people_search_person", {"name": "Pierre Lassonde"})
        self.assertFalse(r["found"])
        self.assertIn("Nothing on the platform names", r["message"])
        self.assertEqual(r["releases"], [])

    def test_insider_search_matches_surname_first_and_points_onward(self):
        srv = InsidersToolsServer()
        r = srv.execute_tool("insiders_search_insider", {"name": "David Harquail"})
        self.assertTrue(r["found"], r)
        self.assertEqual(r["matches"][0]["name"], "Harquail, David")
        miss = srv.execute_tool("insiders_search_insider", {"name": "Pierre Lassonde"})
        self.assertFalse(miss["found"])
        self.assertIn("people_search_person", miss["error"])


class RegistryTests(TestCase):
    def test_people_tool_is_registered_and_routed(self):
        self.assertEqual(ToolRegistry.server_for("people_search_person"), "people")
        reg = get_registry()
        self.assertTrue(reg.is_chat_tool("people_search_person"))
        schema = reg.get_tool_schema("people_search_person")
        self.assertEqual(schema["input_schema"]["required"], ["name"])
        self.assertIn("people_search_person", [t["name"] for t in reg.get_chat_tools()])
        hits = reg.search_tools("who is this person a director of")
        self.assertIn("people_search_person", str(hits))

    def test_every_registered_tool_has_a_server_in_both_clients(self):
        """The registry knew people_search_person before the chat client did:
        the first live question got 'server unavailable' (2026-10-14).
        Every registered tool must resolve to a server that answers to it."""
        from claude_integration.client_optimized import OptimizedClaudeClient
        from claude_integration.client import ClaudeClient
        reg = get_registry()
        opt = OptimizedClaudeClient()
        for name in reg._tool_metadata:
            server = opt._get_server(ToolRegistry.server_for(name))
            self.assertIsNotNone(server, name)
            self.assertIn(name, [t["name"] for t in server.get_tool_definitions()], name)
        legacy = ClaudeClient()
        self.assertIn("people_search_person", [t["name"] for t in legacy._get_all_tools()])
