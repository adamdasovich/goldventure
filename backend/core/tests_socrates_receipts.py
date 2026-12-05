"""Show me the receipts (claude_integration/receipts.py, 2026-12-04): a tool
result served as citable search results, the model's citations read back
into receipts, the number check, and the two chat paths that carry them.
"""
import json
import os
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from claude_integration import receipts
from core.tests_socrates_review import _Stream, _client
from core.tests_web_access import _resp, _text
from mcp_servers.data_filter import source_block

RELEASE = (
    "TORONTO, November 25, 2026. Aston Bay Holdings Ltd. is pleased to announce exploration targets "
    "for seven areas outside the current Mineral Resources at its Storm Copper Project.\n\n"
    "The Exploration Target comprises a potential quantity of approximately 110 to 214 million tonnes "
    "grading approximately 0.59% to 1.02% Cu, across seven target areas.\n\n"
    "Work to test the Exploration Target is planned to begin in 2027, subject to joint venture approval."
)
URL = "https://astonbayholdings.com/news/exploration-targets/"


def _release_result():
    return {'found': True, 'title': 'Aston Bay Announces Exploration Targets', 'date': '2026-11-25', 'url': URL,
            'text': source_block(RELEASE, url=URL, title='Aston Bay Announces Exploration Targets')}


def _cite(title, start, end, text=''):
    return SimpleNamespace(type='search_result_location', title=title, source='x', search_result_index=0,
                           start_block_index=start, end_block_index=end, cited_text=text)


def _cited(text, *citations):
    return SimpleNamespace(type='text', text=text, citations=list(citations))


class BlockTests(SimpleTestCase):
    def test_a_passage_joins_back_to_itself(self):
        long = " ".join(f"Sentence number {i} reports a figure of {i * 3}.5 g/t over {i} m." for i in range(60))
        for text in (RELEASE, long, "One line.", "A\n\n\n\nB", "\n\nLeading blank lines. " + long):
            blocks = receipts.passage_blocks(text)
            self.assertEqual("".join(blocks), text)
            self.assertTrue(all(b.strip() for b in blocks))
        self.assertEqual(len(receipts.passage_blocks(RELEASE)), 3)          # its three paragraphs
        self.assertGreater(len(receipts.passage_blocks(long)), 8)           # a long paragraph, by sentences
        capped = receipts.passage_blocks(long, limit=5)
        self.assertEqual((len(capped), "".join(capped)), (5, long))

    def test_the_structured_part_scalars_first_then_a_block_a_row(self):
        texts, rows = receipts.structured_blocks({
            'total_count': 2, 'hint': 'Amounts are in C$.',
            'financings': [{'amount': 10_000_000, 'press_release_url': 'https://a/1'}, {'amount': 6_000_000}],
            'company': {'name': 'Legacy Gold', 'rounds': [{'n': 1}]},
        })
        self.assertEqual(json.loads(texts[0]), {'total_count': 2, 'hint': 'Amounts are in C$.',
                                                'company': {'name': 'Legacy Gold'}})
        self.assertTrue(texts[1].startswith('financings[0]: {'))
        self.assertTrue(texts[3].startswith('company.rounds[0]: {'))
        self.assertEqual(rows[1]['press_release_url'], 'https://a/1')
        self.assertEqual(sorted(rows), [1, 2, 3])

    def test_rows_past_the_cap_share_one_block(self):
        texts, rows = receipts.structured_blocks({'rows': [{'i': i} for i in range(receipts.MAX_ROW_BLOCKS + 7)]})
        self.assertEqual(len(texts), receipts.MAX_ROW_BLOCKS + 1)
        self.assertIn(f'rows[{receipts.MAX_ROW_BLOCKS + 6}]', texts[-1])
        self.assertEqual(len(rows), receipts.MAX_ROW_BLOCKS)


class BookTests(SimpleTestCase):
    def test_a_passage_becomes_its_own_search_result(self):
        book = receipts.ReceiptBook()
        out = book.serialize('news_read_release', _release_result(), [])
        self.assertEqual([b['type'] for b in out], ['search_result', 'search_result'])
        self.assertTrue(all(b['citations'] == {'enabled': True} for b in out))
        record, passage = out
        self.assertEqual(record['title'], "T1: the platform's own records (news_read_release)")
        self.assertIn('[passage P1: its text follows as its own search result]', record['content'][0]['text'])
        self.assertNotIn('<source', record['content'][0]['text'])
        self.assertEqual((passage['source'], passage['title']), (URL, 'P1: Aston Bay Announces Exploration Targets'))
        self.assertEqual("".join(b['text'] for b in passage['content']), RELEASE)
        entry = book.entries['P1']
        self.assertEqual((entry['url'], entry['date'], entry['tool']), (URL, '2026-11-25', 'news_read_release'))

    def test_what_is_not_laid_out_goes_as_the_json_it_was(self):
        book = receipts.ReceiptBook()
        self.assertEqual(book.serialize('t', {'error': 'no such company'}), '{"error": "no such company"}')
        self.assertEqual(book.serialize('t', ['a', 'b']), '["a", "b"]')
        self.assertEqual(book.serialize('t', 'plain'), '"plain"')
        # A short quoted string stays where it is.
        short = {'text': source_block('Too short to be a passage.', url=URL)}
        self.assertEqual(len(book.serialize('t', short)), 1)
        with mock.patch.object(receipts.ReceiptBook, '_blocks', side_effect=RuntimeError('boom')):
            with self.assertLogs('claude_integration.receipts', level='ERROR'):
                self.assertEqual(book.serialize('t', {'a': 1}), '{"a": 1}')

    def test_each_call_and_each_passage_has_its_own_key(self):
        book = receipts.ReceiptBook()
        book.serialize('news_read_release', _release_result(), [])
        second = book.serialize('documents_search', {'results': [
            {'document_title': 'Storm 43-101', 'document_date': '2025-04-17', 'section_title': 'Mineral Resources',
             'text': source_block(RELEASE, url='https://a/report.pdf', title='Storm 43-101')}]}, [])
        self.assertEqual([b['title'].split(':')[0] for b in second], ['T2', 'P2'])
        entry = book.entries['P2']
        self.assertEqual((entry['date'], entry['section'], entry['call']), ('2025-04-17', 'Mineral Resources', 2))
        self.assertIs(book.entry(_cite('P2: Storm 43-101', 0, 1)), entry)
        self.assertIsNone(book.entry(_cite('Somebody else', 0, 1)))


class FigureTests(SimpleTestCase):
    def test_one_figure_one_spelling(self):
        self.assertEqual(receipts.figures("C$10.0M at $0.30; 33,333,333 shares, 5.00 g/t over 12 m in 2026"),
                         {'10', '0.3', '33333333', '5', '12', '2026'})
        self.assertEqual(receipts._distinctive({'10', '0.3', '5', '2026', '2', '1.8'}), {'10', '0.3', '1.8'})

    def test_a_span_with_a_figure_and_no_citation_is_counted(self):
        content = [
            _cited("The target is 110 to 214 million tonnes.", _cite('P1: x', 1, 2)),
            _text("| Feb 23 | C$10.0M | 33,333,333 |"),
            SimpleNamespace(type='text', text="No figure here, in 2026.", citations=None),
            _text("It trades C$1,664,879 a day.\n\n[[follow-up]] What did the 2025 report assume for 0.35% Cu?"),
            SimpleNamespace(type='tool_use', name='x'),
        ]
        self.assertEqual(receipts.figure_spans(content), 2)
        self.assertEqual(len(receipts.cited_spans(content)), 1)

    def test_a_web_citation_is_not_a_receipt(self):
        web = SimpleNamespace(type='web_search_result_location', url='https://www.mining.com/x', title='x')
        self.assertEqual(receipts.cited_spans([_cited("Gold closed at US$4,100.", web)]), [])


class BuildTests(SimpleTestCase):
    def setUp(self):
        self.book = receipts.ReceiptBook()
        self.book.serialize('news_read_release', _release_result(), [])

    def test_a_passage_receipt(self):
        claim = "an Exploration Target of approximately 110 to 214 million tonnes grading 0.59% to 1.02% Cu"
        answer = f"Aston Bay's latest release is a target study: {claim}. Testing starts in 2027."
        out = receipts.build(answer, [(claim, [_cite('P1: Aston Bay', 1, 2)])], self.book)
        self.assertEqual(len(out), 1)
        receipt = out[0]
        self.assertEqual((receipt['n'], answer[receipt['start']:receipt['at']]), (1, claim))
        ref = receipt['refs'][0]
        self.assertEqual((ref['kind'], ref['label']), ('passage', ''))
        self.assertEqual(ref['matched'], ['0.59', '1.02', '110', '214'])
        self.assertTrue(ref['quote'].startswith("The Exploration Target comprises"))
        self.assertTrue(ref['before'].endswith("Storm Copper Project."))
        self.assertTrue(ref['after'].startswith("Work to test"))
        self.assertEqual((ref['title'], ref['date'], ref['url']),
                         ('Aston Bay Announces Exploration Targets', '2026-11-25', URL))
        self.assertEqual(ref['open_label'], 'Open at this passage')
        self.assertTrue(ref['open_url'].startswith(URL + '#:~:text=The%20Exploration%20Target%20comprises'))

    def test_a_figure_that_is_not_in_the_cited_paragraph_drops_to_the_document(self):
        # The doc: "a marker is shown only if the passage contains the figure".
        claim = "the target grades 3.75% Cu"
        out = receipts.build(f"It says {claim}.", [(claim, [_cite('P1: Aston Bay', 2, 3)])], self.book)
        ref = out[0]['refs'][0]
        self.assertEqual((ref['kind'], ref['label']), ('document', 'From this document'))
        self.assertNotIn('quote', ref)
        self.assertEqual((ref['open_url'], ref['open_label']), (URL, 'Open the page'))

    def test_a_statement_with_no_figure_of_its_own_keeps_its_passage(self):
        claim = "testing is planned to begin, subject to joint venture approval"
        out = receipts.build(claim, [(claim, [_cite('P1: Aston Bay', 2, 3)])], self.book)
        self.assertEqual((out[0]['refs'][0]['kind'], out[0]['refs'][0]['matched']), ('passage', []))
        # A year or a count under ten is no figure to match on.
        claim = "testing is planned to begin in 2027 across 7 areas"
        out = receipts.build(claim, [(claim, [_cite('P1: Aston Bay', 1, 2)])], self.book)
        self.assertEqual(out[0]['refs'][0]['kind'], 'passage')

    def test_markers_are_numbered_in_order_and_found_once_each(self):
        answer = "First 110 to 214 million tonnes. Then 110 to 214 million tonnes again.\n\nNot cited."
        spans = [("110 to 214 million tonnes", [_cite('P1: a', 1, 2)]),
                 ("110 to 214 million tonnes", [_cite('P1: a', 1, 2)]),
                 ("a span the reader never saw", [_cite('P1: a', 1, 2)])]
        out = receipts.build(answer, spans, self.book)
        self.assertEqual([(r['n'], r['start']) for r in out], [(1, 6), (2, 38)])

    def test_the_follow_up_line_is_not_part_of_the_span(self):
        answer = "It begins in 2027 with 79 holes."
        span = "It begins in 2027 with 79 holes.\n\n[[follow-up]] What did the PFS assume?"
        out = receipts.build(answer, [(span, [_cite('P1: a', 0, 3)])], self.book)
        self.assertEqual((out[0]['start'], out[0]['at']), (0, len(answer)))

    def test_two_sources_on_one_span_the_passage_with_the_figure_first(self):
        claim = "110 to 214 million tonnes"
        out = receipts.build(claim, [(claim, [_cite('P1: a', 2, 3), _cite('P1: a', 1, 2), _cite('P1: a', 1, 2)])],
                             self.book)
        self.assertEqual([r['kind'] for r in out[0]['refs']], ['passage', 'document'])

    def test_nothing_without_a_book_or_an_answer(self):
        self.assertEqual(receipts.build("x", [("x", [_cite('P1: a', 0, 1)])], None), [])
        self.assertEqual(receipts.build("", [("x", [_cite('P1: a', 0, 1)])], self.book), [])
        self.assertEqual(receipts.build("x", [("x", [_cite('Unknown', 0, 1)])], self.book), [])


class RecordTests(SimpleTestCase):
    def setUp(self):
        self.book = receipts.ReceiptBook()
        self.release = {'kind': 'release', 'title': 'Legacy Gold Mines: private placement', 'date': '2026-02-23',
                        'url': 'https://legacy/closes'}
        tool = {'kind': 'tool', 'title': 'Dilution Tracker: Legacy Gold Mines',
                'subtitle': 'Shares issued and capital raised, financing by financing',
                'url': '/investor-tools/dilution-tracker?company_id=353&via=socrates'}
        checked = {'kind': 'checked', 'title': 'Checked financings: 2 results', 'url': None}
        self.book.serialize('financial_list_financings', {
            'total_count': 2, 'summary': {'total': 16_000_000},
            'financings': [{'company': 'Legacy Gold Mines', 'amount': 10_000_000,
                            'press_release_url': 'https://legacy/closes'},
                           {'company': 'Legacy Gold Mines', 'amount': 6_000_000,
                            'press_release_url': 'https://legacy/legacy-gold-announces-non-brokered-private-placement/'}],
        }, [checked, self.release])
        self.book.serialize('insights_dilution_history', {'shares_from_financings': 41_904_761, 'pct': 68.3},
                            [dict(checked, title='Checked the share count'), tool])

    def ref(self, claim, citation):
        return receipts.build(claim, [(claim, [citation])], self.book)[0]['refs'][0]

    def test_a_row_points_at_its_own_release(self):
        ref = self.ref("a C$10 million placement closed in April", _cite('T1: records', 1, 2))
        self.assertEqual((ref['kind'], ref['label'], ref['url'], ref['title'], ref['date']),
                         ('record', 'From the record', 'https://legacy/closes',
                          'Legacy Gold Mines: private placement', '2026-02-23'))
        self.assertEqual((ref['open_url'], ref['open_label']), ('https://legacy/closes', 'Open the source'))
        # A row whose release the tool call did not list: named by the row, else by its address.
        ref = self.ref("a C$6 million round is open", _cite('T1: records', 2, 3))
        self.assertEqual((ref['kind'], ref['title']), ('record', 'Legacy Gold Mines'))

    def test_the_scalar_fields_of_a_tool_with_a_page_are_computed(self):
        ref = self.ref("41,904,761 shares, 68.3% of the count", _cite('T2: records', 0, 1))
        self.assertEqual((ref['kind'], ref['label'], ref['title']),
                         ('computed', 'Computed', 'Dilution Tracker: Legacy Gold Mines'))
        self.assertEqual(ref['section'], 'Shares issued and capital raised, financing by financing')
        self.assertEqual((ref['open_url'], ref['open_label']),
                         ('/investor-tools/dilution-tracker?company_id=353&via=socrates', 'Open the tool'))

    def test_scalar_fields_with_no_tool_page_are_the_record(self):
        ref = self.ref("C$16 million across both rounds", _cite('T1: records', 0, 1))
        self.assertEqual((ref['kind'], ref['title'], ref['url']),
                         ('record', 'Legacy Gold Mines: private placement', 'https://legacy/closes'))

    def test_a_source_with_only_an_address_is_named_from_it(self):
        self.assertEqual(
            receipts._title_from_url('https://kenorlandminerals.com/kenorland-minerals-closes-oversubscribed-16-million-financing'),
            'Kenorland minerals closes oversubscribed 16 million financing')
        self.assertEqual(receipts._title_from_url('https://herculesmetals.com/news-release?qmodStoryID=86'),
                         'herculesmetals.com')


class OpenLinkTests(SimpleTestCase):
    def test_where_open_goes(self):
        quote = "The Exploration Target comprises a potential quantity of approximately 110 to 214 million tonnes."
        self.assertEqual(receipts.open_link('https://a/report.pdf', quote), ('https://a/report.pdf', 'Open the document'))
        self.assertEqual(receipts.open_link('https://a/report.pdf?v=2', quote, page=41),
                         ('https://a/report.pdf?v=2#page=41', 'Open at this page'))
        url, label = receipts.open_link('https://a/news/x/', quote)
        self.assertEqual(label, 'Open at this passage')
        self.assertEqual(url, 'https://a/news/x/#:~:text=The%20Exploration%20Target%20comprises%20a%20potential%20quantity%20of')
        self.assertEqual(receipts.open_link('https://a/news/x/#top', quote), ('https://a/news/x/#top', 'Open the page'))
        self.assertEqual(receipts.open_link('/companies/1', quote), ('/companies/1', 'Open the page'))
        self.assertEqual(receipts.open_link('https://a/news/x/', 'Short.'), ('https://a/news/x/', 'Open the page'))
        self.assertEqual(receipts.open_link('', quote), ('', ''))


def _tool_use():
    return SimpleNamespace(type='tool_use', id='tu_1', name='news_read_release', input={'release_id': 7})


class ClientTests(TestCase):
    """Both chat paths: the tool result goes out as search results, and the
    answer comes back with its receipts."""

    CLAIM = "an Exploration Target of approximately 110 to 214 million tonnes"

    def final(self):
        return _resp('end_turn',
                     _text("Aston Bay's latest release is a target study: "),
                     _cited(self.CLAIM, _cite('P1: Aston Bay Announces Exploration Targets', 1, 2)),
                     _text(". Testing starts in 2027.\n\n[[follow-up]] What did the PFS assume?"))

    def test_the_blocking_path(self):
        c = _client(web=False)
        c.client.messages.create.side_effect = [_resp('tool_use', _tool_use()), self.final()]
        with mock.patch.object(c, '_route_tool_call', return_value=_release_result()):
            result = c.chat('What did the drill results show?', system_prompt='S', turn_context='')
        sent = c.client.messages.create.call_args_list[1].kwargs['messages'][-1]['content'][0]
        self.assertEqual([b['type'] for b in sent['content']], ['search_result', 'search_result'])
        answer = result['message']
        self.assertEqual(answer, f"Aston Bay's latest release is a target study: {self.CLAIM}. Testing starts in 2027.")
        (receipt,) = result['receipts']
        self.assertEqual(answer[receipt['start']:receipt['at']], self.CLAIM)
        self.assertEqual(receipt['refs'][0]['kind'], 'passage')
        self.assertEqual(result['receipt_stats'], {'receipts': 1, 'uncited': 0, 'passage': 1})
        self.assertEqual(result['follow_up'], 'What did the PFS assume?')

    def test_the_streaming_path(self):
        c = _client(web=False)
        words = ["Aston Bay's latest release is a target study: ", self.CLAIM,
                 ". Testing starts in 2027.\n\n[[follow-up]] What did the PFS assume?"]
        c.client.messages.stream.side_effect = [_Stream(_resp('tool_use', _tool_use()), []),
                                                _Stream(self.final(), words)]
        with mock.patch.object(c, '_route_tool_call', return_value=_release_result()):
            events = list(c.chat_stream('What did the drill results show?', system_prompt='S', turn_context=''))
        text = ''.join(e['text'] for e in events if e['type'] == 'text')
        done = [e for e in events if e['type'] == 'done'][0]
        (receipt,) = done['receipts']
        self.assertEqual(text[receipt['start']:receipt['at']], self.CLAIM)
        self.assertEqual(done['receipt_stats']['receipts'], 1)

    def test_switched_off_the_result_is_the_json_string_and_no_receipts_ride(self):
        c = _client(web=False)
        c.client.messages.create.side_effect = [_resp('tool_use', _tool_use()), self.final()]
        with mock.patch.dict(os.environ, {'SOCRATES_RECEIPTS': '0'}), \
                mock.patch.object(c, '_route_tool_call', return_value=_release_result()):
            result = c.chat('Q', system_prompt='S', turn_context='')
        sent = c.client.messages.create.call_args_list[1].kwargs['messages'][-1]['content'][0]
        self.assertIsInstance(sent['content'], str)
        self.assertIn('<source', sent['content'])
        self.assertNotIn('receipts', result)


class StorageTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='reader', email='r@example.com',
                                                         password='a-long-enough-password')
        self.items = [{'n': 1, 'start': 4, 'at': 20, 'refs': [{'kind': 'passage', 'title': 'A release'}]},
                      {'n': 2, 'start': 30, 'at': 40, 'refs': [{'kind': 'record'}, {'kind': 'computed'}]}]

    def test_a_turn_keeps_its_receipts_and_serves_the_items(self):
        from core.models.socrates import SocratesTurn
        from core.views.ai_chat import _turn_stats
        from core.views.socrates import _turn_row, persist_turns
        import time
        stats = _turn_stats(time.monotonic(), {'receipts': self.items, 'receipt_stats': {'uncited': 3}})
        self.assertEqual(stats['receipts'], {'items': self.items, 'uncited': 3})
        persist_turns(self.user, {'save': True}, None, 'Q?', 'The answer, forty characters at the least....', stats=stats)
        turn = SocratesTurn.objects.get(role='assistant')
        self.assertEqual(turn.receipts['uncited'], 3)
        self.assertEqual(_turn_row(turn)['receipts'], self.items)
        # Switched off: the client sends no key, and nothing is stored.
        self.assertIsNone(_turn_stats(time.monotonic(), {})['receipts'])
        persist_turns(self.user, {'save': True}, None, 'Q2?', 'Another answer.', stats=_turn_stats(time.monotonic(), {}))
        latest = SocratesTurn.objects.filter(role='assistant').order_by('-id').first()
        self.assertIsNone(latest.receipts)
        self.assertEqual(_turn_row(latest)['receipts'], [])

    def test_the_monday_mail_counts_them(self):
        from core.models.socrates import SocratesTurn
        from core.socrates_quality import _receipt_stats, render_receipt_lines
        from core.views.socrates import persist_turns
        persist_turns(self.user, {'save': True}, None, 'Q1?', 'A1', stats={'receipts': {'items': self.items, 'uncited': 3}})
        persist_turns(self.user, {'save': True}, None, 'Q2?', 'A2', stats={'receipts': {'items': [], 'uncited': 1}})
        persist_turns(self.user, {'save': True}, None, 'Q3?', 'A3', stats={})
        data = _receipt_stats(SocratesTurn.objects.filter(role='assistant'))
        self.assertEqual(data, {'answers': 2, 'with_a_marker': 1, 'markers': 2,
                                'kinds': {'passage': 1, 'record': 1, 'computed': 1}, 'uncited_spans': 4})
        (line,) = render_receipt_lines(data)
        self.assertIn("1 of 2 answers carry a marker; 2 markers", line)
        self.assertIn("spans with a figure and no receipt: 4 (2.0 an answer)", line)
        self.assertEqual(render_receipt_lines({'answers': 0}), [])
