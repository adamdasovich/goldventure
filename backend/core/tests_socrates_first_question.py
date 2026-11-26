"""The chat views mark the answer that is an account's first ever (2026-11-26).

The browser turns the flag into the GA4 event ``socrates_first_question``,
sent once per account: the trial itself, and the conversion Google Ads can
import. Both chat paths must carry it, and only the first answer may, by
whichever path the question came.
"""

import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from core.views import ai_chat


def _done_event(response):
    """The final event of a streamed chat response."""
    body = b"".join(response.streaming_content).decode()
    events = [
        json.loads(line[len("data: ") :])
        for line in body.splitlines()
        if line.startswith("data: ")
    ]
    return next(e for e in events if e.get("type") == "done")


def _answer(**_kwargs):
    return {
        "message": "answer",
        "tool_calls": [],
        "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
    }


def _stream(**_kwargs):
    return iter(
        [
            {"type": "text", "text": "answer"},
            {
                "type": "done",
                "usage": {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10},
            },
        ]
    )


@patch("core.views.ai_chat.OptimizedClaudeClient")
class FirstQuestionFlagTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="firstq", email="firstq@example.com", password="x" * 12
        )
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def _blocking(self, message):
        response = self.api.post(
            "/api/claude/chat/", {"message": message}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        return response.json()

    def _streamed(self, message):
        response = self.api.post(
            "/api/claude/chat/stream/", {"message": message}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        return _done_event(response)

    def test_blocking_chat_marks_only_the_first_answer(self, client_cls):
        client_cls.return_value.chat.side_effect = _answer
        self.assertIs(self._blocking("one?")["first_question"], True)
        self.assertIs(self._blocking("two?")["first_question"], False)

    def test_streamed_chat_marks_only_the_first_answer(self, client_cls):
        client_cls.return_value.chat_stream.side_effect = _stream
        self.assertIs(self._streamed("one?")["first_question"], True)
        self.assertIs(self._streamed("two?")["first_question"], False)

    def test_the_flag_follows_the_account_not_the_path(self, client_cls):
        client_cls.return_value.chat.side_effect = _answer
        client_cls.return_value.chat_stream.side_effect = _stream
        self.assertIs(self._blocking("one?")["first_question"], True)
        self.assertIs(self._streamed("two?")["first_question"], False)

    def test_helper_reads_the_lifetime_counter(self, _client_cls):
        usage = ai_chat.get_or_create_ai_usage(self.user)
        self.assertFalse(ai_chat._is_first_question(usage))
        usage.record_usage(10)
        self.assertTrue(ai_chat._is_first_question(usage))
        usage.record_usage(10)
        self.assertFalse(ai_chat._is_first_question(usage))
