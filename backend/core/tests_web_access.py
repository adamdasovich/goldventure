"""Socrates' web access (2026-11-07): company_web_read (Option 1, our own
fetch, the company's own site only) and Anthropic's web_search / web_fetch
(Option 2, behind SOCRATES_WEB_TOOLS), including the paused and mixed turns
the chat loop now carries."""

import os
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.test import TestCase

PROSE = ('Red Lake is the flagship project. The 2026 program drilled 12,000 metres across the '
         'north zone and extended mineralisation 400 metres down plunge. ') * 6

PAGE = f"""<html><head><title>Red Lake project | Gold Corp</title></head><body>
<nav><a href="/">Home</a></nav>
<main><h1>Red Lake</h1><p>{PROSE}</p>
<a href="/projects/red-lake#maps">Maps</a>
<a href="/investors/presentation">Presentation</a>
<a href="https://www.goldcorp.test/news">News</a>
<a href="https://elsewhere.test/promo">Promo</a>
<a href="/img/core.jpg">Core photo</a>
<a href="mailto:ir@goldcorp.test">Email</a>
</main></body></html>""".encode()


class CompanyWebReadTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from core.models import Company
        cls.c = Company.objects.create(name='Gold Corp', ticker_symbol='GLD', exchange='tsxv', is_active=True,
                                       status='public', website='https://goldcorp.test')
        cls.bare = Company.objects.create(name='No Site Corp', ticker_symbol='NSC', exchange='tsxv',
                                          is_active=True, status='public')

    def setUp(self):
        cache.clear()

    def read(self, **kw):
        from mcp_servers.site_tools import SiteToolsServer
        return SiteToolsServer()._company_web_read(**kw)

    def test_reads_a_page_on_the_site_with_its_same_site_links(self):
        with mock.patch('core.financing_extraction.fetch_page',
                        return_value=('https://goldcorp.test/projects/red-lake', 'text/html', PAGE)) as fetch:
            out = self.read(company='GLD', page='/projects/red-lake')
            again = self.read(company='GLD', page='/projects/red-lake')
        fetch.assert_called_once_with('https://goldcorp.test/projects/red-lake', pdf_max_bytes=25 * 1024 * 1024)
        self.assertTrue(out['found'])
        self.assertIn('<source', out['text'])
        self.assertIn('12,000 metres', out['text'])
        self.assertEqual(out['title'], 'Red Lake project | Gold Corp')
        paths = [link['path'] for link in out['links']]
        self.assertEqual(paths, ['/', '/investors/presentation', '/news'])  # www twin kept; off-site, asset, mail dropped
        self.assertTrue(again['cached'])

    def test_another_host_is_refused_before_any_fetch(self):
        with mock.patch('core.financing_extraction.fetch_page') as fetch:
            out = self.read(company='Gold Corp', page='https://elsewhere.test/promo')
            lookalike = self.read(company='Gold Corp', page='https://goldcorp.test.evil.test/')
        fetch.assert_not_called()
        self.assertFalse(out['found'])
        self.assertIn("only the company's own site", out['error'])
        self.assertFalse(lookalike['found'])

    def test_a_redirect_off_the_site_an_unreadable_pdf_and_a_bot_check_are_not_read(self):
        # A PDF with a text layer is read since 2026-11-30 (tests_company_decks.py).
        cases = [
            (('https://elsewhere.test/landing', 'text/html', PAGE), 'redirected off'),
            (('https://goldcorp.test/deck.pdf', 'application/pdf', b'%PDF-1.7'), 'no text layer'),
            (('https://goldcorp.test/', 'text/html', b'<html><body>Just a moment...</body></html>'), 'readable text'),
        ]
        for i, (fetched, words) in enumerate(cases):
            with mock.patch('core.financing_extraction.fetch_page', return_value=fetched):
                out = self.read(company='GLD', page=f'/p{i}')
            self.assertFalse(out['found'], words)
            self.assertIn(words, out['error'])

    def test_a_company_without_a_website_says_so(self):
        out = self.read(company='No Site Corp')
        self.assertFalse(out['found'])
        self.assertIn('No website', out['error'])

    def test_registered_on_the_site_server(self):
        from mcp_servers.tool_registry import ToolRegistry, get_registry
        self.assertTrue(get_registry().is_chat_tool('company_web_read'))
        self.assertEqual(ToolRegistry.server_for('company_web_read'), 'site')


def _usage():
    return SimpleNamespace(input_tokens=10, output_tokens=5, cache_creation_input_tokens=0,
                           cache_read_input_tokens=0)


def _resp(stop, *blocks):
    return SimpleNamespace(stop_reason=stop, content=list(blocks), usage=_usage())


def _server_use(id_, name, **inp):
    return SimpleNamespace(type='server_tool_use', id=id_, name=name, input=inp)


def _search_result(id_, *results):
    return SimpleNamespace(type='web_search_tool_result', tool_use_id=id_, content=[
        SimpleNamespace(type='web_search_result', url=u, title=t, page_age='Nov 6, 2026') for u, t in results])


def _text(s):
    return SimpleNamespace(type='text', text=s)


class WebToolSwitchTests(TestCase):
    # TestCase: below the .env switch the cost governor reads its controls
    # and the day's spend from the database (core/socrates_costs.py).
    def make_client(self, on, **kw):
        from claude_integration.client_optimized import OptimizedClaudeClient
        with mock.patch.dict(os.environ, {'SOCRATES_WEB_TOOLS': '1' if on else '0'}):
            return OptimizedClaudeClient(**kw)

    def test_off_by_default_and_on_with_the_switch(self):
        off = self.make_client(False)
        self.assertFalse(off.web_tools)
        self.assertNotIn('web_search', [t['name'] for t in off._get_chat_tools()])
        self.assertEqual(off._system_text('S'), 'S')
        on = self.make_client(True)
        tools = on._get_chat_tools()
        self.assertEqual([t['name'] for t in tools[:2]], ['web_search', 'web_fetch'])
        self.assertEqual(tools[0]['type'], 'web_search_20250305')
        self.assertEqual(tools[0]['max_uses'], 3)
        self.assertIn('newsfilecorp.com', tools[0]['allowed_domains'])
        self.assertIn('cache_control', tools[-1])  # the breakpoint stays on the last client tool
        self.assertIn('Web tools:', on._system_text('S'))

    def test_the_saturday_re_ask_never_gets_them(self):
        from core.tasks_socrates import RECURRING_CLIENT_OPTIONS
        self.assertFalse(self.make_client(True, **RECURRING_CLIENT_OPTIONS).web_tools)

    def test_result_rows_for_search_fetch_and_error(self):
        from claude_integration.socrates import web_result_sources
        trail, rows, found, error = web_result_sources(
            'web_search', {'query': 'Gold Corp placement'},
            _search_result('s1', ('https://www.newsfilecorp.com/release/1', 'Gold Corp closes placement')), 'Searching')
        self.assertEqual(trail['title'], 'Checked the web for "Gold Corp placement": 1 result')
        self.assertEqual((rows[0]['kind'], rows[0]['subtitle']), ('web', 'newsfilecorp.com · Nov 6, 2026'))
        self.assertTrue(found)
        fetch = SimpleNamespace(type='web_fetch_tool_result', tool_use_id='f1', content=SimpleNamespace(
            type='web_fetch_result', url='https://www.tmx.com/notice', content=SimpleNamespace(title='Halt notice')))
        _, rows, found, _ = web_result_sources('web_fetch', {'url': 'https://www.tmx.com/notice'}, fetch, 'Reading')
        self.assertEqual((rows[0]['title'], found), ('Halt notice', True))
        err = SimpleNamespace(type='web_search_tool_result', tool_use_id='s2', content=SimpleNamespace(
            type='web_search_tool_result_error', error_code='max_uses_exceeded'))
        trail, rows, found, error = web_result_sources('web_search', {'query': 'x'}, err, 'Searching')
        self.assertEqual((rows, found, error), ([], False, 'max_uses_exceeded'))


class CitedWebRowsTests(TestCase):
    """A web search result is evidence only if the answer cites it (2026-11-29): asked about a junior the site
    does not cover, one search's eight gold-market pieces were all listed under an answer that found nothing."""

    def test_only_cited_search_results_stay(self):
        from claude_integration.socrates import cited_urls, merge_sources, web_result_sources
        _, searched, _, _ = web_result_sources('web_search', {'query': 'Gold Corp'}, _search_result(
            's1', ('https://www.newsfilecorp.com/release/1', 'Gold Corp closes placement'),
            ('https://www.kitco.com/news/gold-jumps', 'Gold prices jump 3%')), 'Searching')
        fetch = SimpleNamespace(type='web_fetch_tool_result', tool_use_id='f1', content=SimpleNamespace(
            type='web_fetch_result', url='https://www.tmx.com/notice', content=SimpleNamespace(title='Halt notice')))
        _, fetched, _, _ = web_result_sources('web_fetch', {'url': 'https://www.tmx.com/notice'}, fetch, 'Reading')
        answer = SimpleNamespace(content=[
            SimpleNamespace(type='text', text='Gold Corp closed its placement.', citations=[SimpleNamespace(
                type='web_search_result_location', url='https://www.newsfilecorp.com/release/1/', title='x')]),
            SimpleNamespace(type='text', text=' Nothing else.', citations=None)])
        cited = cited_urls(answer)
        self.assertEqual(cited, {'https://www.newsfilecorp.com/release/1'})
        titles = [s['title'] for s in merge_sources([searched, fetched], cited=cited)]
        self.assertEqual(titles, ['Gold Corp closes placement', 'Halt notice'])   # the uncited Kitco row goes
        self.assertEqual(len(merge_sources([searched, fetched], cited=set())), 1)  # nothing cited: the fetch stays
        self.assertEqual(len(merge_sources([searched, fetched])), 3)               # no `cited`: everything, as before

    def test_a_result_the_answer_links_counts_as_cited(self):
        # a markdown link to a search result carries no citation of its own
        from claude_integration.socrates import cited_urls, merge_sources, web_result_sources
        _, searched, _, _ = web_result_sources('web_search', {'query': 'Gold Corp'}, _search_result(
            's1', ('https://www.newsfilecorp.com/release/1', 'Gold Corp closes placement'),
            ('https://www.kitco.com/news/gold-jumps', 'Gold prices jump 3%')), 'Searching')
        answer = SimpleNamespace(content=[SimpleNamespace(
            type='text', citations=None,
            text='Gold rose ([Kitco](https://www.kitco.com/news/gold-jumps/)), see https://example.com/x.')])
        cited = cited_urls(answer)
        self.assertEqual(cited, {'https://www.kitco.com/news/gold-jumps', 'https://example.com/x'})
        self.assertEqual([s['title'] for s in merge_sources([searched], cited=cited)], ['Gold prices jump 3%'])


class WebTurnLoopTests(TestCase):
    """The loop resumes a paused turn with the paused content, carries a web
    call made next to a client tool into the next request, and records every
    web result as a source and a tool_log entry."""

    def make_client(self):
        from claude_integration.client_optimized import OptimizedClaudeClient
        with mock.patch.dict(os.environ, {'SOCRATES_WEB_TOOLS': '1'}):
            c = OptimizedClaudeClient()
        c.client = mock.MagicMock()
        return c

    def test_paused_turn_is_resumed_with_its_content(self):
        c = self.make_client()
        paused = _resp('pause_turn', _server_use('s1', 'web_search', query='Gold Corp halt'),
                       _search_result('s1', ('https://www.tmx.com/halt', 'Trading halt')))
        # The answer cites the result it used: an uncited search result is not a source (2026-11-29).
        done = _resp('end_turn', SimpleNamespace(type='text', text='Trading was halted.', citations=[
            SimpleNamespace(type='web_search_result_location', url='https://www.tmx.com/halt')]))
        c.client.messages.create.side_effect = [paused, done]
        out = c.chat('Why was Gold Corp halted?', system_prompt='S', turn_context='')
        self.assertEqual(c.client.messages.create.call_count, 2)
        sent = c.client.messages.create.call_args_list[1].kwargs['messages']
        self.assertEqual(sent[-1], {'role': 'assistant', 'content': paused.content})
        self.assertEqual(out['message'], 'Trading was halted.')
        self.assertEqual([t['tool'] for t in out['tool_log']], ['web_search'])
        self.assertIn('https://www.tmx.com/halt', [s['url'] for s in out['sources']])
        self.assertIn('Web tools:', c.client.messages.create.call_args_list[0].kwargs['system'][0]['text'])

    def test_pauses_are_capped(self):
        from claude_integration.client_optimized import MAX_PAUSE_CONTINUATIONS
        c = self.make_client()
        c.client.messages.create.side_effect = [_resp('pause_turn', _text('...'))] * (MAX_PAUSE_CONTINUATIONS + 2)
        c.chat('q', system_prompt='S', turn_context='')
        self.assertEqual(c.client.messages.create.call_count, MAX_PAUSE_CONTINUATIONS + 1)

    def test_web_call_beside_a_client_tool_resolves_in_the_next_response(self):
        c = self.make_client()
        mixed = _resp('tool_use', _server_use('s1', 'web_search', query='Gold Corp news'),
                      SimpleNamespace(type='tool_use', id='t1', name='glossary_search', input={'term': 'PEA'}))
        after = _resp('end_turn', _search_result('s1', ('https://www.mining.com/gold-corp', 'Gold Corp story')),
                      _text('Answer.'))
        c.client.messages.create.side_effect = [mixed, after]
        with mock.patch.object(c, '_route_tool_call', return_value={'results': []}):
            out = c.chat('q', system_prompt='S', turn_context='')
        sent = c.client.messages.create.call_args_list[1].kwargs['messages']
        self.assertEqual(sent[-1]['role'], 'user')
        self.assertTrue(all(b['type'] == 'tool_result' for b in sent[-1]['content']))
        web = [t for t in out['tool_calls'] if t['tool'] == 'web_search']
        self.assertEqual(web[0]['input'], {'query': 'Gold Corp news'})
        self.assertTrue(web[0]['found'])

    def test_the_stream_resumes_a_pause_and_emits_web_sources(self):
        c = self.make_client()

        class _Stream:
            def __init__(self, response, words):
                self.response, self.words = response, words

            def __iter__(self):
                return iter([SimpleNamespace(type='text', text=w) for w in self.words])

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def get_final_message(self):
                return self.response

        paused = _resp('pause_turn', _server_use('s1', 'web_search', query='halt'),
                       _search_result('s1', ('https://www.tmx.com/halt', 'Trading halt')))
        done = _resp('end_turn', _text('Halted.'))
        c.client.messages.stream.side_effect = [_Stream(paused, ['Checking. ']), _Stream(done, ['Halted.'])]
        events = list(c.chat_stream('Why the halt?', system_prompt='S', turn_context=''))
        web = [e for e in events if e['type'] == 'sources' and e['tool'] == 'web_search']
        self.assertEqual(len(web), 1)
        self.assertEqual(web[0]['items'][1]['url'], 'https://www.tmx.com/halt')
        done_event = events[-1]
        self.assertEqual(done_event['tools_called'], ['web_search'])
        self.assertEqual(c.client.messages.stream.call_count, 2)
