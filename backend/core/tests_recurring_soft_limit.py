"""The Saturday re-ask keeps its claim when the soft limit cuts an answer (2026-11-28). No database.

Until then the week was given back, so a manual --apply or a redelivery the same
week asked, and billed, the whole answer again.
"""
from datetime import datetime, timezone as dt_tz
from types import SimpleNamespace
from unittest import mock

import anthropic
from celery.exceptions import SoftTimeLimitExceeded
from django.test import SimpleTestCase

from core import tasks_socrates


class _Updates:
    """SocratesDialogue.objects stand-in that records every UPDATE."""

    def __init__(self):
        self.updates = []

    def filter(self, *a, **kw):
        return self

    def update(self, **kw):
        self.updates.append(kw)
        return 1


class RecurringSoftLimitTests(SimpleTestCase):
    def _ask(self, error):
        dialogue = SimpleNamespace(pk=7, recurring_last_run_at=None, user=SimpleNamespace(pk=3), company=None)
        usage = mock.Mock()
        usage.try_reserve_message.return_value = (True, None)
        manager = _Updates()
        with mock.patch.object(tasks_socrates, 'first_question', return_value='What did Aston Bay announce?'), \
                mock.patch('core.models.SocratesDialogue.objects', manager), \
                mock.patch('core.views.ai_chat.get_or_create_ai_usage', return_value=usage), \
                mock.patch('core.views.ai_chat.answer_question', side_effect=error), \
                mock.patch('mcp_servers.data_filter.check_prompt_injection', return_value=(True, '')):
            week = datetime(2026, 11, 28, 5, tzinfo=dt_tz.utc)
            try:
                outcome = tasks_socrates.ask_recurring(dialogue, week)
            except SoftTimeLimitExceeded:
                outcome = 'soft limit raised'
        return outcome, manager.updates

    def test_a_soft_limit_keeps_the_claim(self):
        outcome, updates = self._ask(SoftTimeLimitExceeded())
        self.assertEqual(outcome, 'soft limit raised')
        # the claim, and nothing that gives it back
        self.assertEqual(len(updates), 1)
        self.assertIn('recurring_last_run_at', updates[0])
        self.assertIsNotNone(updates[0]['recurring_last_run_at'])

    def test_a_connection_error_still_gives_it_back(self):
        outcome, updates = self._ask(anthropic.APIConnectionError(request=mock.Mock()))
        self.assertEqual(outcome, 'api_error')
        self.assertEqual(len(updates), 2)
        self.assertEqual(updates[1], {'recurring_last_run_at': None})
