"""The loading, empty and error states of the Socrates Personality Layer
(2026-12-04, rollout 4; the doc's sections 5 and 8): the step labels by the
tool that is running, the "did not count" signal an error message may rely
on, the refused website read, the quiet news tab's dates, and the briefing's
closes-pending flag. The glossary's dry lines are in tests_site_content."""

import json
from datetime import date, datetime, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                      "LOCATION": "personality-states"}}


def _company(name="Northern Bluff Resources", exchange="tsxv", **kw):
    from core.models import Company
    values = dict(name=name, status="public", exchange=exchange, ticker_symbol="NBX", is_active=True,
                  website="https://nbx.test")
    values.update(kw)
    return Company.objects.create(**values)


class StatusLabelTests(SimpleTestCase):
    """Each label is tied to the tool that is running, so it is true of
    what is happening; the page adds the ellipsis."""

    def label(self, name, tool_input=None):
        from claude_integration.client_optimized import OptimizedClaudeClient
        return OptimizedClaudeClient._status_label(name, tool_input)

    def test_the_fixed_labels(self):
        self.assertEqual(self.label("company_dossier"), "Pulling the company file")
        # The financing list is of every kind of financing: the warrant line
        # is the reader's own question about warrants (2026-12-06).
        self.assertEqual(self.label("financial_list_financings"), "Listing the financings")
        from claude_integration.client_optimized import OptimizedClaudeClient
        self.assertEqual(OptimizedClaudeClient._status_label("financial_list_financings", None, "Which warrants expire soon?"),
                         "Counting the warrants")
        self.assertEqual(OptimizedClaudeClient._status_label("financial_list_financings", None, "Who raised money this week?"),
                         "Listing the financings")
        self.assertEqual(self.label("news_read_release"), "Reading the release, cautionary statement included")
        self.assertEqual(self.label("insights_liquidity"), "Measuring the way out")
        for tool in ("indexes_levels", "indexes_constituents", "indexes_company_benchmark"):
            self.assertEqual(self.label(tool), "Doing the index arithmetic")
        for tool in ("insiders_company_summary", "insiders_recent_buying", "insiders_placement_takeup"):
            self.assertEqual(self.label(tool), "Reading SEDI, each trade counted once")

    def test_a_persons_own_filings_are_not_counted_once(self):
        # A person's page lists every filing, so the "counted once" label
        # would not be true of it.
        self.assertEqual(self.label("insiders_search_insider"), "Looking the insider up on SEDI")

    def test_a_document_search_is_named_by_what_it_reads(self):
        self.assertEqual(self.label("documents_search", {"kind": "technical", "query": "resource estimate"}),
                         "Consulting the 43-101s")
        self.assertEqual(self.label("documents_search", {"kind": "technical", "query": "PEA NPV at base case"}),
                         "Finding the assumptions table")
        self.assertEqual(self.label("documents_search", {"kind": "all", "query": "capex assumptions"}),
                         "Finding the assumptions table")
        self.assertEqual(self.label("documents_search", {"kind": "financial", "query": "cash at quarter end"}),
                         "Turning to the MD&A, where the cash is")
        # A study word in a filing search is still a filing search.
        self.assertEqual(self.label("documents_search", {"kind": "financial", "query": "feasibility spend"}),
                         "Turning to the MD&A, where the cash is")
        for tool_input in ({"kind": "circular", "query": "pay"}, {"query": "drill program"}, {}, None):
            self.assertEqual(self.label("documents_search", tool_input), "Reading the reports and filings")

    def test_an_unknown_tool_reads_as_its_name(self):
        self.assertEqual(self.label("some_new_tool", {}), "Some new tool")

    def test_no_label_carries_its_own_ellipsis(self):
        from claude_integration.client_optimized import OptimizedClaudeClient as C
        labels = list(C._TOOL_STATUS_LABELS.values()) + list(C._DOCUMENT_SEARCH_LABELS.values())
        self.assertFalse([x for x in labels if x.endswith("…") or x.endswith("...")])


def _events(response):
    body = b"".join(response.streaming_content).decode()
    return [json.loads(line[len("data: "):]) for line in body.splitlines() if line.startswith("data: ")]


@override_settings(CACHES=LOCMEM)
@mock.patch("core.views.ai_chat.OptimizedClaudeClient")
class NotCountedSignalTests(TestCase):
    """An error message may say "this one did not count against your three"
    only on the server's word: `counted` on the done and error events."""

    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(username="reader", email="reader@x.test",
                                                         password="x" * 16)
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def _usage(self):
        from core.views import ai_chat
        usage = ai_chat.get_or_create_ai_usage(self.user)
        usage.refresh_from_db()
        return usage

    def _stream(self, client_cls, events):
        def gen(**_kwargs):
            for e in events:
                if isinstance(e, Exception):
                    raise e
                yield e
        client_cls.return_value.chat_stream.side_effect = gen
        response = self.api.post("/api/claude/chat/stream/", {"message": "Q?", "save": False}, format="json")
        self.assertEqual(response.status_code, 200)
        return _events(response)

    def test_a_written_answer_counts(self, client_cls):
        events = self._stream(client_cls, [{"type": "text", "text": "An answer."},
                                           {"type": "done", "usage": {"total_tokens": 10}}])
        self.assertIs(events[-1]["counted"], True)
        self.assertEqual(self._usage().messages_today, 1)

    def test_an_unwritten_answer_says_it_did_not_count(self, client_cls):
        from claude_integration.client_optimized import RAN_OUT_TEXT
        events = self._stream(client_cls, [{"type": "status", "tool": "company_dossier", "text": "x"},
                                           {"type": "text", "text": RAN_OUT_TEXT},
                                           {"type": "done", "partial": True, "usage": {"total_tokens": 10}}])
        self.assertIs(events[-1]["counted"], False)
        self.assertEqual(self._usage().messages_today, 0)

    def test_a_failure_after_the_tools_ran_is_not_counted_and_says_so(self, client_cls):
        events = self._stream(client_cls, [{"type": "status", "tool": "company_dossier", "text": "x"},
                                           RuntimeError("boom")])
        error = events[-1]
        self.assertEqual((error["type"], error["code"]), ("error", 500))
        self.assertIs(error["counted"], False)
        self.assertIs(error["after_tools"], True)
        self.assertEqual(self._usage().messages_today, 0)

    def test_a_failure_before_anything_is_not_counted_and_not_after_tools(self, client_cls):
        events = self._stream(client_cls, [RuntimeError("boom")])
        self.assertIs(events[-1]["counted"], False)
        self.assertIs(events[-1]["after_tools"], False)
        self.assertEqual(self._usage().messages_today, 0)

    def test_a_failure_after_answer_text_is_counted(self, client_cls):
        # The reader has text to read, so the question is charged: the page
        # must not say otherwise.
        events = self._stream(client_cls, [{"type": "text", "text": "Half an answer"}, RuntimeError("boom")])
        self.assertIs(events[-1]["counted"], True)
        self.assertEqual(self._usage().messages_today, 1)

    def test_the_blocking_path_says_the_same(self, client_cls):
        client_cls.return_value.chat.side_effect = RuntimeError("boom")
        response = self.api.post("/api/claude/chat/", {"message": "Q?", "save": False}, format="json")
        self.assertEqual(response.status_code, 500)
        self.assertIs(response.json()["counted"], False)
        self.assertEqual(self._usage().messages_today, 0)
        client_cls.return_value.chat.side_effect = None
        client_cls.return_value.chat.return_value = {"message": "An answer.", "tool_calls": [],
                                                     "usage": {"total_tokens": 10}}
        ok = self.api.post("/api/claude/chat/", {"message": "Q?", "save": False}, format="json")
        self.assertIs(ok.json()["counted"], True)


class CompanyNotFoundPromptTests(SimpleTestCase):
    def test_the_prompt_gives_the_words_and_the_advice_is_true(self):
        from claude_integration.socrates import socrates_system_prompt
        prompt = socrates_system_prompt()
        self.assertIn('"No company by that name on file. Try the ticker, or the name it had before its last '
                      'rename."', prompt)


@override_settings(CACHES=LOCMEM)
class RefusedWebsiteReadTests(TestCase):
    """A site that will not serve the page: the reader is told in fixed
    words, and a copy on file is named only when there is one."""

    def setUp(self):
        cache.clear()
        self.company = _company()

    def _read(self, page, side_effect):
        from mcp_servers.site_tools import SiteToolsServer
        with mock.patch("core.financing_extraction.fetch_page", side_effect=side_effect):
            return SiteToolsServer()._company_web_read(company=self.company.name, page=page)

    @staticmethod
    def _http_error(status_code):
        import requests
        response = requests.Response()
        response.status_code = status_code
        return requests.HTTPError(f"{status_code} Client Error", response=response)

    def test_a_403_is_a_refusal_with_no_copy_promised(self):
        from mcp_servers.site_tools import COMPANY_WEB_REFUSED_LINE
        out = self._read("/projects", self._http_error(403))
        self.assertEqual((out["found"], out["refused"]), (False, True))
        self.assertIn(COMPANY_WEB_REFUSED_LINE, out["hint"])
        self.assertIn("No copy of that page is on file.", out["hint"])
        self.assertNotIn("stored_copy", out)

    def test_a_refused_pdf_names_the_copy_on_file_and_its_day(self):
        from core.models import Document
        doc = Document.objects.create(company=self.company, title="Corporate Presentation",
                                      document_type="presentation", is_public=True,
                                      file_url="https://nbx.test/files/deck.pdf")
        Document.objects.filter(pk=doc.pk).update(created_at=timezone.make_aware(datetime(2026, 10, 7, 12)))
        out = self._read("/files/deck.pdf", self._http_error(403))
        self.assertTrue(out["refused"])
        self.assertEqual(out["stored_document_id"], doc.id)
        self.assertIn("The copy on file is from October 7, 2026, and the answer uses it.", out["hint"])
        # The second sentence is conditional on reading the copy.
        self.assertIn("only if you then read that copy", out["hint"])

    def test_a_missing_page_is_not_a_refusal(self):
        out = self._read("/gone", self._http_error(404))
        self.assertFalse(out["found"])
        self.assertNotIn("refused", out)
        self.assertNotIn("hint", out)


class NextMdaDueTests(TestCase):
    """The regulatory deadline, without the ten days of grace the hunt adds
    for the website posting."""

    def _state(self, company, month=12):
        from core.models import FinancialHuntState
        return FinancialHuntState.objects.create(company=company, fiscal_year_end_month=month,
                                                 fiscal_year_end_day=31)

    def test_a_venture_issuer_gets_60_and_120_days(self):
        from core.views.company_news import next_mda_due
        c = _company()
        self._state(c)
        # Q3 to September 30 was due November 29: on December 4 the next is
        # the annual, 120 days after December 31.
        self.assertEqual(next_mda_due(c, date(2026, 12, 4)), date(2027, 4, 30))
        # Before the Q3 deadline, the Q3 filing is the next.
        self.assertEqual(next_mda_due(c, date(2026, 11, 20)), date(2026, 11, 29))

    def test_a_tsx_issuer_gets_45_and_90_days(self):
        from core.views.company_news import next_mda_due
        c = _company(exchange="tsx")
        self._state(c)
        self.assertEqual(next_mda_due(c, date(2026, 11, 1)), date(2026, 11, 14))
        self.assertEqual(next_mda_due(c, date(2026, 12, 4)), date(2027, 3, 31))

    def test_a_period_already_filed_is_not_the_next(self):
        from core.models import FinancialDocument
        from core.views.company_news import next_mda_due
        c = _company()
        self._state(c)
        FinancialDocument.objects.create(company=c, doc_kind="mda", period_end=date(2026, 9, 30),
                                         source_url="https://nbx.test/q3.pdf",
                                         canonical_url="https://nbx.test/q3.pdf")
        self.assertEqual(next_mda_due(c, date(2026, 11, 20)), date(2027, 4, 30))

    def test_no_year_end_no_date(self):
        from core.views.company_news import next_mda_due
        self.assertIsNone(next_mda_due(_company(), date(2026, 12, 4)))


class QuietNewsTests(TestCase):
    def _release(self, company, day, n=1):
        from core.models import NewsRelease
        return NewsRelease.objects.create(company=company, title=f"NBX release {n}", url=f"https://nbx.test/n/{n}",
                                          release_date=day)

    def test_no_release_on_file_is_quiet_with_no_dates(self):
        from core.views.company_news import quiet_block
        out = quiet_block(_company(), today=date(2026, 12, 4))
        self.assertEqual(out, {"quiet_days": 90, "first_release_date": None, "last_release_date": None,
                               "next_mda_due": None})

    def test_quiet_after_90_days_with_the_due_date_when_the_year_end_is_known(self):
        from core.models import FinancialHuntState
        from core.views.company_news import quiet_block
        c = _company()
        self._release(c, date(2024, 3, 14), 1)
        self._release(c, date(2026, 8, 1), 2)
        out = quiet_block(c, today=date(2026, 12, 4))
        self.assertEqual((out["quiet_days"], out["first_release_date"], out["last_release_date"],
                          out["next_mda_due"]), (90, "2024-03-14", "2026-08-01", None))
        FinancialHuntState.objects.create(company=c, fiscal_year_end_month=12, fiscal_year_end_day=31)
        self.assertEqual(quiet_block(c, today=date(2026, 12, 4))["next_mda_due"], "2027-04-30")

    def test_a_recent_release_is_not_quiet_and_gets_no_due_date(self):
        from core.models import FinancialHuntState
        from core.views.company_news import quiet_block
        c = _company()
        FinancialHuntState.objects.create(company=c, fiscal_year_end_month=12, fiscal_year_end_day=31)
        self._release(c, date(2026, 12, 4) - timedelta(days=90))
        out = quiet_block(c, today=date(2026, 12, 4))
        self.assertEqual((out["quiet_days"], out["next_mda_due"]), (None, None))

    def test_the_news_endpoint_carries_the_block(self):
        c = _company()
        self._release(c, date(2024, 3, 14))
        data = APIClient().get(f"/api/companies/{c.id}/news-releases/").json()
        self.assertEqual((data["quiet_days"], data["first_release_date"]), (90, "2024-03-14"))


class ClosesPendingTests(SimpleTestCase):
    """After the bell and before the day's closes are stored, the briefing
    says which day its figures are from."""

    @staticmethod
    def at(hour, minute=0, day=date(2026, 12, 4)):
        return timezone.make_aware(datetime(day.year, day.month, day.day, hour, minute))

    def test_cases(self):
        from core.views.dashboard import closes_pending
        friday, thursday = date(2026, 12, 4), date(2026, 12, 3)
        self.assertTrue(closes_pending(thursday, friday, now=self.at(16, 5)))
        # The market is still open: nobody expects a close yet.
        self.assertFalse(closes_pending(thursday, friday, now=self.at(15, 59)))
        # The day's closes are in.
        self.assertFalse(closes_pending(friday, friday, now=self.at(17, 0)))
        # A Saturday has no close to wait for.
        saturday = date(2026, 12, 5)
        self.assertFalse(closes_pending(friday, saturday, now=self.at(17, 0, saturday)))
        # Christmas: a TSX holiday.
        christmas = date(2026, 12, 25)
        self.assertFalse(closes_pending(date(2026, 12, 24), christmas, now=self.at(17, 0, christmas)))
        self.assertFalse(closes_pending(None, friday, now=self.at(17, 0)))
