"""Regression tests for the code review of the 2026-11-07 Socrates changes
(553b7322..d4f13817): one test per bug that review found and fixed."""

import os
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

from core.tests_web_access import _resp, _server_use, _text


def _usage(fresh=0, out=0):
    return SimpleNamespace(input_tokens=fresh, output_tokens=out, cache_creation_input_tokens=0,
                           cache_read_input_tokens=0)


class _Stream:
    """A stand-in for client.messages.stream(): yields `words`, then either
    hands back `response` or raises `fail` part-way."""

    def __init__(self, response=None, words=(), fail=None, snapshot=None, thinking=0):
        self.response, self.words, self.fail = response, list(words), fail
        self.thinking = thinking
        self.current_message_snapshot = SimpleNamespace(usage=snapshot) if snapshot else None

    def __iter__(self):
        """The SDK stream's events: `thinking` summary deltas first, then a
        text event per word (the loop reads the stream's events since
        2026-11-23, for the keep-alive)."""
        for _ in range(self.thinking):
            yield SimpleNamespace(type='thinking', thinking='Weighing the holes.')
        for w in self.words:
            yield SimpleNamespace(type='text', text=w)
        if self.fail:
            raise self.fail

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.response


def _client(web=True):
    from claude_integration.client_optimized import OptimizedClaudeClient
    with mock.patch.dict(os.environ, {'SOCRATES_WEB_TOOLS': '1' if web else '0'}):
        c = OptimizedClaudeClient()
    c.client = mock.MagicMock()
    return c


class GlossaryRankingTests(TestCase):
    def test_the_exact_term_survives_many_earlier_matches(self):
        from core.models import GlossaryTerm
        from mcp_servers.glossary_server import GlossaryServer
        GlossaryTerm.objects.bulk_create(
            [GlossaryTerm(term=f'Aa term {i:02d}', definition='Reported at a cut-off grade.') for i in range(45)]
            + [GlossaryTerm(term='Grade', definition='The concentration of metal in rock.'),
               GlossaryTerm(term='Cut-off grade', definition='The lowest grade mined.')])
        out = GlossaryServer()._search_glossary({'term': 'grade'})
        terms = [r['term'] for r in out['results']]
        self.assertEqual(terms[:2], ['Grade', 'Cut-off grade'])


class PausedTurnTextTests(TestCase):
    def test_blocking_answer_keeps_the_text_written_before_a_pause(self):
        c = _client()
        c.client.messages.create.side_effect = [
            _resp('pause_turn', _text('Gold Corp was halted on Monday because '),
                  _server_use('s1', 'web_search', query='Gold Corp halt')),
            _resp('end_turn', _text('it missed a filing.')),
        ]
        out = c.chat('Why the halt?', system_prompt='S', turn_context='')
        self.assertEqual(out['message'], 'Gold Corp was halted on Monday because it missed a filing.')

    def test_a_block_with_no_text_does_not_break_the_blocking_answer(self):
        # A block can come back with `text` None (seen twice on 2026-12-04,
        # the block not traced): a finished answer raised TypeError over it.
        c = _client()
        c.client.messages.create.side_effect = [
            _resp('end_turn', SimpleNamespace(type='unknown_block', text=None), _text('The answer.'),
                  SimpleNamespace(type='text', text=None)),
        ]
        out = c.chat('What is a PEA?', system_prompt='S', turn_context='')
        self.assertEqual(out['message'], 'The answer.')

    def test_a_tool_round_still_drops_the_intermediate_text(self):
        c = _client()
        c.client.messages.create.side_effect = [
            _resp('pause_turn', _text('Let me check. ')),
            _resp('tool_use', SimpleNamespace(type='tool_use', id='t1', name='glossary_search', input={'term': 'PEA'})),
            _resp('end_turn', _text('A PEA is a study.')),
        ]
        with mock.patch.object(c, '_route_tool_call', return_value={'results': []}):
            out = c.chat('What is a PEA?', system_prompt='S', turn_context='')
        self.assertEqual(out['message'], 'A PEA is a study.')

    def test_the_stream_does_not_break_a_sentence_at_a_pause(self):
        c = _client()
        c.client.messages.stream.side_effect = [
            _Stream(_resp('pause_turn', _text('Gold Corp was halted '),
                          _server_use('s1', 'web_search', query='halt')), ['Gold Corp was halted ']),
            _Stream(_resp('end_turn', _text('because it missed a filing.')), ['because it missed a filing.']),
        ]
        text = ''.join(e['text'] for e in c.chat_stream('Why?', system_prompt='S', turn_context='')
                       if e['type'] == 'text')
        self.assertEqual(text, 'Gold Corp was halted because it missed a filing.')


class StreamFailureMeteringTests(TestCase):
    def test_a_stream_that_fails_part_way_is_still_recorded(self):
        from core.models import SocratesSpend
        c = _client(web=False)
        c.client.messages.stream.return_value = _Stream(words=['Gold '], fail=RuntimeError('overloaded'),
                                                        snapshot=_usage(fresh=7000, out=12))
        with self.assertRaises(RuntimeError):
            list(c.chat_stream('q', system_prompt='S', turn_context=''))
        row = SocratesSpend.objects.get()
        self.assertEqual((row.outcome, row.uncached_input_tokens, row.output_tokens), ('error', 7000, 12))


class PeerValuationGateTests(SimpleTestCase):
    def rows(self, n):
        return [{'company': f'Co {i}', 'ticker': f'C{i}', 'market_cap_usd': 1e6 * (i + 1),
                 'market_cap_per_oz': 10.0 * (i + 1)} for i in range(n)]

    def test_most_expensive_beyond_a_small_limit_is_locked(self):
        from mcp_servers.tool_gates import gate_tool_result
        ranked = self.rows(20)
        result = {'found': True, 'companies_ranked': 20, 'cheapest': ranked[0], 'most_expensive': ranked[-1],
                  'results': ranked[:3]}
        out = gate_tool_result('insights_peer_valuation', result, 'explorer')
        self.assertTrue(out['most_expensive']['is_locked'])
        self.assertIsNone(out['most_expensive']['market_cap_per_oz'])
        self.assertEqual(out['most_expensive']['ticker'], 'C19')
        self.assertEqual(out['results'], ranked[:3])
        self.assertEqual(out['cheapest'], ranked[0])

    def test_a_summary_among_the_preview_rows_stays_open(self):
        from mcp_servers.tool_gates import gate_tool_result
        ranked = self.rows(3)
        result = {'found': True, 'companies_ranked': 3, 'cheapest': ranked[0], 'most_expensive': ranked[-1],
                  'results': ranked}
        self.assertEqual(gate_tool_result('insights_peer_valuation', result, 'explorer'), result)


@override_settings(BETA_FREE_ACCESS=False)
class PaysTests(TestCase):
    def test_a_comp_grant_is_not_paying_and_a_stripe_plan_is(self):
        from core.models import PlatformSubscription
        from core.socrates_costs import pays
        User = get_user_model()
        comp = User.objects.create_user(username='comp', email='comp@x.test', password='x' * 16)
        PlatformSubscription.grant_free_month(comp)
        self.assertFalse(pays(comp))
        payer = User.objects.create_user(username='payer', email='payer@x.test', password='x' * 16)
        PlatformSubscription.objects.update_or_create(user=payer, defaults={
            'tier': 'prospector', 'status': 'active', 'stripe_subscription_id': 'sub_test'})
        self.assertTrue(pays(payer))
