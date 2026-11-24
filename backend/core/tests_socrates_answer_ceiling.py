"""
The output ceiling of a Socrates answer (claude_integration/client_optimized.py).

Found 2026-11-22: Sonnet 5 thinks by default and thinking counts toward
max_tokens, which was 2,000. Four answers of the first 207 were stored and
shown empty (the whole allowance went on reasoning) and one stopped part-way
through a table; none was marked as cut off. The ceiling is now
ANSWER_MAX_TOKENS, and an answer that still stops at it says so.
"""

from types import SimpleNamespace
from unittest import mock

from django.test import TestCase

from claude_integration import client_optimized as co
from core.tests_socrates_review import _Stream, _client
from core.tests_web_access import _resp, _text


def _events(c, question='Q'):
    events = list(c.chat_stream(question, system_prompt='S', turn_context=''))
    text = ''.join(e['text'] for e in events if e['type'] == 'text')
    done = [e for e in events if e['type'] == 'done'][0]
    return text, done


class CeilingTests(TestCase):
    def test_both_paths_leave_room_for_thinking(self):
        self.assertGreaterEqual(co.ANSWER_MAX_TOKENS, 16000)

        c = _client(web=False)
        c.client.messages.stream.return_value = _Stream(_resp('end_turn', _text('Fine.')), ['Fine.'])
        _events(c)
        self.assertEqual(c.client.messages.stream.call_args.kwargs['max_tokens'], co.ANSWER_MAX_TOKENS)

        c = _client(web=False)
        c.client.messages.create.return_value = _resp('end_turn', _text('Fine.'))
        c.chat('Q', system_prompt='S', turn_context='')
        self.assertEqual(c.client.messages.create.call_args.kwargs['max_tokens'], co.ANSWER_MAX_TOKENS)

    def test_an_ordinary_answer_is_untouched(self):
        c = _client(web=False)
        c.client.messages.stream.return_value = _Stream(
            _resp('end_turn', _text('Hole AG-1 returned 10 m at 2 g/t.')), ['Hole AG-1 returned 10 m at 2 g/t.'])
        text, done = _events(c)
        self.assertEqual(text, 'Hole AG-1 returned 10 m at 2 g/t.')
        self.assertFalse(done['partial'])


class StreamCutOffTests(TestCase):
    def test_all_of_it_spent_before_any_text(self):
        # Dialogues 43, 146, 147: about 2,000 output tokens, no text at all.
        c = _client(web=False)
        c.client.messages.stream.return_value = _Stream(_resp('max_tokens'), [])
        text, done = _events(c)
        self.assertEqual(text, co.RAN_OUT_TEXT)
        self.assertTrue(done['partial'])

    def test_stopped_part_way_through_a_table(self):
        # Dialogue 99 ended '| NiCan Ltd (NICN) | Oct'.
        cut = '| Kenorland (KLD) | Oct 22 |\n| NiCan Ltd (NICN) | Oct'
        c = _client(web=False)
        c.client.messages.stream.return_value = _Stream(_resp('max_tokens', _text(cut)), [cut])
        text, done = _events(c)
        self.assertTrue(text.startswith(cut))
        self.assertTrue(text.endswith(co.CUT_OFF_NOTE))
        self.assertTrue(done['partial'])

    def test_text_before_the_tools_then_nothing_after(self):
        c = _client(web=False)
        c.client.messages.stream.side_effect = [
            _Stream(_resp('tool_use', _text('Let me look. '),
                          SimpleNamespace(type='tool_use', id='t1', name='glossary_search', input={'term': 'PEA'})),
                    ['Let me look. ']),
            _Stream(_resp('max_tokens'), []),
        ]
        with mock.patch.object(c, '_route_tool_call', return_value={'results': []}):
            text, done = _events(c)
        self.assertTrue(text.startswith('Let me look.'))
        self.assertTrue(text.endswith(co.RAN_OUT_TEXT))
        self.assertTrue(done['partial'])

    def test_no_text_for_another_reason_is_not_a_blank_bubble(self):
        c = _client(web=False)
        c.client.messages.stream.return_value = _Stream(_resp('refusal'), [])
        text, done = _events(c)
        self.assertEqual(text, co.NO_ANSWER_TEXT)
        self.assertTrue(done['partial'])


class StreamReviewFixesTests(TestCase):
    """The code review of 2026-11-23: a preamble alone stored as an answer,
    a whole answer marked cut off for its follow-up line, and no event at
    all while the model thinks."""

    def test_a_preamble_then_an_empty_last_round_is_no_answer(self):
        c = _client(web=False)
        c.client.messages.stream.side_effect = [
            _Stream(_resp('tool_use', _text('Let me look that up.'),
                          SimpleNamespace(type='tool_use', id='t1', name='glossary_search', input={'term': 'PEA'})),
                    ['Let me look that up.']),
            _Stream(_resp('end_turn'), []),
        ]
        with mock.patch.object(c, '_route_tool_call', return_value={'results': []}):
            text, done = _events(c)
        self.assertEqual(text, f'Let me look that up.\n\n{co.NO_ANSWER_TEXT}')
        self.assertTrue(done['partial'])
        from core.socrates_publishing import answer_unwritten
        self.assertTrue(answer_unwritten(SimpleNamespace(content=text, partial=done['partial'])))

    def test_the_ceiling_in_the_follow_up_line_leaves_the_answer_whole(self):
        answer = 'Hole AG-1 returned 10 m at 2 g/t.\n\n[[follow-up]] Which hole came bef'
        c = _client(web=False)
        c.client.messages.stream.return_value = _Stream(_resp('max_tokens', _text(answer)), [answer])
        text, done = _events(c)
        self.assertEqual(text, 'Hole AG-1 returned 10 m at 2 g/t.')
        self.assertFalse(done['partial'])
        self.assertIsNone(done.get('follow_up'))

        c = _client(web=False)
        c.client.messages.create.return_value = _resp('max_tokens', _text(answer))
        out = c.chat('Q', system_prompt='S', turn_context='')
        self.assertEqual(out['message'], 'Hole AG-1 returned 10 m at 2 g/t.')
        self.assertFalse(out['partial'])
        self.assertIsNone(out['follow_up'])

        # Text after the follow-up line was cut: still cut off.
        late = 'Hole AG-1 returned 10 m.\n\n[[follow-up]] Which hole?\nAnd the grade was'
        c = _client(web=False)
        c.client.messages.create.return_value = _resp('max_tokens', _text(late))
        self.assertTrue(c.chat('Q', system_prompt='S', turn_context='')['partial'])

    def test_thinking_keeps_the_stream_alive_and_is_never_shown(self):
        c = _client(web=False)
        c.client.messages.stream.return_value = _Stream(
            _resp('end_turn', _text('Fine.')), ['Fine.'], thinking=3)
        with mock.patch.object(co, 'KEEPALIVE_SECONDS', 0):
            events = list(c.chat_stream('Q', system_prompt='S', turn_context=''))
        kinds = [e['type'] for e in events]
        self.assertEqual(kinds.count('keepalive'), 3)
        self.assertEqual(''.join(e['text'] for e in events if e['type'] == 'text'), 'Fine.')
        self.assertEqual(c.client.messages.stream.call_args.kwargs['thinking'], co.STREAM_THINKING)

    def test_the_sse_view_sends_a_tick_as_a_comment(self):
        from core.views import ai_chat
        client = mock.Mock()
        client.chat_stream.return_value = iter([
            {'type': 'keepalive'}, {'type': 'text', 'text': 'Fine.'},
            {'type': 'done', 'usage': {'total_tokens': 10}},
        ])
        usage = mock.Mock()
        with mock.patch.object(ai_chat, '_usage_remaining', return_value=2), \
                mock.patch.object(ai_chat, '_log_assistant_turn'):
            response = ai_chat._sse_chat_response(client, usage, 'Q', [], 'S', 1, 'T')
            body = b''.join(response.streaming_content).decode()
        self.assertTrue(body.startswith(': keep-alive\n\n'))
        self.assertNotIn('keepalive', body)
        self.assertIn('"text": "Fine."', body)


class BlockingCutOffTests(TestCase):
    def test_empty_and_cut_off_answers(self):
        c = _client(web=False)
        c.client.messages.create.return_value = _resp('max_tokens')
        out = c.chat('Q', system_prompt='S', turn_context='')
        self.assertEqual(out['message'], co.RAN_OUT_TEXT)
        self.assertTrue(out['partial'])

        c = _client(web=False)
        c.client.messages.create.return_value = _resp('max_tokens', _text('The resource grew to'))
        out = c.chat('Q', system_prompt='S', turn_context='')
        self.assertEqual(out['message'], f'The resource grew to\n\n{co.CUT_OFF_NOTE}')
        self.assertTrue(out['partial'])

        c = _client(web=False)
        c.client.messages.create.return_value = _resp('end_turn', _text('It grew by 12%.'))
        out = c.chat('Q', system_prompt='S', turn_context='')
        self.assertEqual(out['message'], 'It grew by 12%.')
        self.assertFalse(out['partial'])


class ReaskTimeoutTests(TestCase):
    def test_the_saturday_reask_waits_for_an_answer_at_the_ceiling(self):
        """The re-ask is a blocking request, which arrives whole: its timeout
        has to cover a round written to the ceiling at the ~70 tokens a
        second measured, or a long answer times out twice and is billed
        twice. It was 90 s, sized for the 2,000-token ceiling (review of
        2026-11-23)."""
        from core.tasks_socrates import RECURRING_CLIENT_OPTIONS
        self.assertGreaterEqual(RECURRING_CLIENT_OPTIONS['timeout'], co.ANSWER_MAX_TOKENS / 70)
        self.assertEqual(RECURRING_CLIENT_OPTIONS['max_retries'], 1)
