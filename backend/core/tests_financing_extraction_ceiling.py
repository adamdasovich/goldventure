"""
The financing auto-fill's output ceiling (core/financing_extraction.py,
2026-11-23).

Opus 5.5 always thinks, and thinking counts toward max_tokens. At 4,096 a
long release could stop the answer part-way through the tool call, and the
partial input was returned as if it were the whole of the terms. The ceiling
is now 16,000 and an answer cut off at it is an ExtractionError.
"""

from datetime import date
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from core import financing_extraction as fx


def _response(stop_reason, tool_input=None):
    content = []
    if tool_input is not None:
        content.append(SimpleNamespace(type='tool_use', name=fx.EXTRACTION_TOOL['name'], input=tool_input))
    return SimpleNamespace(stop_reason=stop_reason, content=content, model=fx.EXTRACTION_MODEL)


class ExtractionCeilingTests(SimpleTestCase):
    def _call(self, response):
        client = mock.Mock()
        client.messages.create.return_value = response
        with mock.patch('core.claude_validator.get_claude_client', return_value=client):
            out = fx._call_claude('Acme Gold closes a $5,000,000 private placement.', 'Acme closes',
                                  'Acme Gold Corp.', date(2026, 11, 20))
        return out, client.messages.create.call_args.kwargs

    def test_the_ceiling_leaves_room_for_thinking(self):
        (raw, _model), kwargs = self._call(_response('tool_use', {'stage': 'closed'}))
        self.assertEqual(kwargs['max_tokens'], fx.EXTRACTION_MAX_TOKENS)
        self.assertGreaterEqual(fx.EXTRACTION_MAX_TOKENS, 16000)
        self.assertEqual(raw['stage'], 'closed')

    def test_a_tool_call_cut_off_at_the_ceiling_is_not_used(self):
        with self.assertRaises(fx.ExtractionError) as caught:
            self._call(_response('max_tokens', {'stage': 'clo'}))
        self.assertIn('max_tokens', str(caught.exception))
