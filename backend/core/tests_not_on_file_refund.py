"""An answer whose only finding is a company not on file gives the reader's
question back (the owner's decision of 2026-12-08), on both chat paths, as an
unwritten answer has since 2026-12-02. The rule is
company_requests.only_not_on_file; the views say why on `given_back`."""

import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from core.company_requests import only_not_on_file

MISS = {"tool": "company_dossier", "found": False,
        "error": "No company matched 'Thesis Gold'. Try the ticker."}
MISS_DID_YOU_MEAN = {"tool": "company_dossier", "found": False,
                     "error": "No company matched 'Silver'. Did you mean: A; B?"}
ASIDE = {"tool": "mining_find_companies_by_description", "found": True, "error": None}
WEB = {"tool": "web_search", "found": True, "error": None}
NEWS_NOTHING = {"tool": "news_search", "found": False, "error": None}
DOSSIER = {"tool": "company_dossier", "found": True, "error": None}


class OnlyNotOnFileTests(SimpleTestCase):
    def test_a_miss_and_nothing_else(self):
        self.assertTrue(only_not_on_file([MISS]))
        self.assertTrue(only_not_on_file([MISS, MISS, NEWS_NOTHING]))

    def test_an_ambiguous_name_is_not_not_on_file(self):
        # The company is on file under a fuller name; the candidates offered
        # are a finding (2026-12-08).
        self.assertFalse(only_not_on_file([MISS_DID_YOU_MEAN]))
        self.assertFalse(only_not_on_file([MISS, MISS_DID_YOU_MEAN]))
        self.assertFalse(only_not_on_file([{"tool": "company_dossier", "found": False,
                                            "error": "No company matched 'Gold'.", "candidates": ["A", "B"]}]))

    def test_candidates_set_aside_are_not_a_finding(self):
        self.assertTrue(only_not_on_file([MISS, ASIDE]))

    def test_anything_found_counts(self):
        self.assertFalse(only_not_on_file([MISS, WEB]))
        # Found on a second try ("lucas mining", then the right name).
        self.assertFalse(only_not_on_file([MISS, ASIDE, DOSSIER]))

    def test_no_miss_is_not_this_rule(self):
        self.assertFalse(only_not_on_file([]))
        self.assertFalse(only_not_on_file(None))
        self.assertFalse(only_not_on_file([NEWS_NOTHING]))
        self.assertFalse(only_not_on_file([{"tool": "x", "found": False, "error": "x failed: Timeout"}]))
        self.assertFalse(only_not_on_file(["junk", 3]))


def _answer(log):
    def run(**_kwargs):
        return {"message": "No company by that name on file.", "tool_calls": [], "tool_log": log,
                "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}}
    return run


def _stream(log):
    def run(**_kwargs):
        return iter([
            {"type": "text", "text": "No company by that name on file."},
            {"type": "done", "tool_log": log,
             "usage": {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10}},
        ])
    return run


def _done_event(response):
    body = b"".join(response.streaming_content).decode()
    events = [json.loads(line[len("data: "):]) for line in body.splitlines() if line.startswith("data: ")]
    return next(e for e in events if e.get("type") == "done")


@patch("core.views.ai_chat.OptimizedClaudeClient")
class NotOnFileRefundTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="notonfile", email="notonfile@example.com", password="x" * 12)
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def _usage(self):
        from core.views import ai_chat
        usage = ai_chat.get_or_create_ai_usage(self.user)
        usage.refresh_from_db()
        return usage

    def test_blocking_answer_gives_the_question_back(self, client_cls):
        client_cls.return_value.chat.side_effect = _answer([MISS, ASIDE])
        body = self.api.post("/api/claude/chat/", {"message": "Thesis Gold"}, format="json").json()
        self.assertIs(body["counted"], False)
        self.assertEqual(body["given_back"], "not_on_file")
        self.assertIs(body["first_question"], False)
        self.assertEqual(body["not_on_file"], ["Thesis Gold"])
        usage = self._usage()
        self.assertEqual((usage.messages_today, usage.total_messages), (0, 0))

    def test_streamed_answer_gives_the_question_back(self, client_cls):
        client_cls.return_value.chat_stream.side_effect = _stream([MISS])
        response = self.api.post("/api/claude/chat/stream/", {"message": "Thesis Gold"}, format="json")
        done = _done_event(response)
        self.assertIs(done["counted"], False)
        self.assertEqual(done["given_back"], "not_on_file")
        self.assertEqual(done["usage_remaining"]["messages_today"], 0)
        self.assertEqual(self._usage().messages_today, 0)

    def test_an_answer_with_web_results_counts(self, client_cls):
        client_cls.return_value.chat.side_effect = _answer([MISS, WEB])
        body = self.api.post("/api/claude/chat/", {"message": "Heritage Mining"}, format="json").json()
        self.assertIs(body["counted"], True)
        self.assertEqual(body["given_back"], "")
        self.assertEqual(self._usage().messages_today, 1)

    def test_streamed_answer_with_a_finding_counts(self, client_cls):
        client_cls.return_value.chat_stream.side_effect = _stream([MISS, ASIDE, DOSSIER])
        response = self.api.post("/api/claude/chat/stream/", {"message": "lucas mining"}, format="json")
        done = _done_event(response)
        self.assertIs(done["counted"], True)
        self.assertEqual(done["given_back"], "")
        self.assertEqual(self._usage().messages_today, 1)


class AmbiguousNamesTests(SimpleTestCase):
    """A look-up that matched several companies is not a request for one
    that is not on file (2026-12-08)."""

    def test_missed_names_leave_it_out(self):
        from core.company_requests import missed_companies, missed_names
        news_style = {"tool": "news_search", "found": False,
                      "error": "No company matched 'Aston'. Did you mean one of: Aston Bay Holdings; Aston Minerals?"}
        self.assertEqual(missed_names([MISS, MISS_DID_YOU_MEAN, news_style]), ["Thesis Gold"])
        self.assertEqual(missed_companies([MISS_DID_YOU_MEAN]), [])


class QualityToolTableTests(TestCase):
    def test_an_ambiguous_miss_has_its_own_column(self):
        from core.models import SocratesDialogue, SocratesTurn
        from core.socrates_quality import quality_stats, render_report
        user = get_user_model().objects.create_user(username="q", email="q@x.test", password="x" * 12)
        dialogue = SocratesDialogue.objects.create(user=user)
        SocratesTurn.objects.create(dialogue=dialogue, role="assistant", content="...",
                                    tool_log=[MISS, MISS_DID_YOU_MEAN])
        stats = quality_stats(days=7)
        row = next(r for r in stats["tools"] if r["tool"] == "company_dossier")
        self.assertEqual((row["not_on_file"], row["ambiguous"], row["errors"]), (1, 1, 0))
        text = render_report(stats)
        self.assertIn("company not on file / name matched several / errors", text)
