"""
Page numbers on document chunks (gpu_worker, 2026-12-05).

A receipt opens a PDF at the cited page (`#page=N`) when the chunk knows its
page; until this no chunk did. The GPU worker finds each Docling item in the
markdown export, gives each markdown line the page of the item that starts
in it, and each chunk the page of its first line; the document-search tools
put the page on the passage's row, where the receipt book reads it. No
droplet: Docling's document is stood in for by the attributes the worker
reads (`iterate_items`, `prov[0].page_no`, `text`, `data.grid`).
"""
from types import SimpleNamespace
from unittest.mock import MagicMock

from django.test import SimpleTestCase, TestCase

import gpu_worker as gw
from claude_integration import receipts
from core.tests_gpu_worker_duplicates import FakeCursor, job, worker
from mcp_servers.data_filter import page_of, source_block

# What Docling's export writes for the items below: a heading, a paragraph
# with an escaped underscore and an entity, a list, a table, text after it.
MARKDOWN = '\n'.join([
    '## 1 SUMMARY',                                                  # 0  p1
    '',                                                              # 1
    'The Storm Copper Project lies on Somerset Island, Nunavut.',    # 2  p1
    '',                                                              # 3
    '## 14 MINERAL RESOURCE ESTIMATE',                               # 4  p2
    '',                                                              # 5
    'The estimate uses a 0.35% Cu cut\\_off &amp; a pit shell.',     # 6  p2
    '',                                                              # 7
    '- Indicated: 3.1 Mt at 1.12% Cu',                               # 8  p2
    '- Inferred: 9.7 Mt at 0.94% Cu',                                # 9  p3
    '',                                                              # 10
    '| Category | Tonnes (Mt) | Cu (%) |',                           # 11 p3
    '|---|---|---|',                                                 # 12
    '| Indicated | 3.1 | 1.12 |',                                    # 13
    '| Inferred | 9.7 | 0.94 |',                                     # 14
    '',                                                              # 15
    'Metallurgical recoveries average 96% across the composites.',  # 16 p4
])

PAGES = [1, 1, 1, 1, 2, 2, 2, 2, 2, 3, 3, 3, 3, 3, 3, 3, 4]


def _text(text, page):
    return SimpleNamespace(text=text, prov=[SimpleNamespace(page_no=page)])


def _table(rows, page):
    grid = [[SimpleNamespace(text=c) for c in row] for row in rows]
    return SimpleNamespace(text=None, data=SimpleNamespace(grid=grid), prov=[SimpleNamespace(page_no=page)])


class FakeDocument:
    def __init__(self, items):
        self.items = items

    def iterate_items(self):
        return [(item, 1) for item in self.items]


DOCUMENT = FakeDocument([
    _text('1 SUMMARY', 1),
    _text('The Storm Copper Project lies on Somerset Island, Nunavut.', 1),
    _text('14 MINERAL RESOURCE ESTIMATE', 2),
    _text('The estimate uses a 0.35% Cu cut_off & a pit shell.', 2),
    _text('Indicated: 3.1 Mt at 1.12% Cu', 2),
    _text('Inferred: 9.7 Mt at 0.94% Cu', 3),
    SimpleNamespace(text=None, data=None, prov=[SimpleNamespace(page_no=3)]),   # a picture: nothing to find
    _table([['Category', 'Tonnes (Mt)', 'Cu (%)'], ['Indicated', '3.1', '1.12'], ['Inferred', '9.7', '0.94']], 3),
    _text('Metallurgical recoveries average 96% across the composites.', 4),
])


class LinePageTests(SimpleTestCase):
    def test_each_line_takes_the_page_of_the_item_that_starts_in_it(self):
        anchors = gw.docling_page_anchors(DOCUMENT)
        self.assertEqual(len(anchors), 8)                       # the picture has no text
        self.assertEqual(anchors[6][0], 'Category Tonnes (Mt) Cu (%)')
        self.assertEqual(gw.markdown_line_pages(MARKDOWN, anchors), PAGES)

    def test_an_item_without_a_page_is_left_out(self):
        doc = FakeDocument([SimpleNamespace(text='No provenance at all here', prov=[]),
                            _text('Page zero is not a page', 0), _text('A real paragraph here', 5)])
        self.assertEqual(gw.docling_page_anchors(doc), [('A real paragraph here', 5)])

    def test_a_map_that_finds_under_half_of_the_items_is_not_used(self):
        anchors = [('Words the export never wrote', 1), ('Nor these words either', 2),
                   ('The Storm Copper Project lies on Somerset Island', 1)]
        self.assertIsNone(gw.markdown_line_pages(MARKDOWN, anchors))
        self.assertIsNone(gw.markdown_line_pages('', [('a paragraph', 1)]))
        self.assertIsNone(gw.markdown_line_pages(MARKDOWN, []))

    def test_a_footer_on_every_slide_keeps_to_its_own_slide(self):
        # MMG Silver's deck, 2026-12-05: "TSX: PGE.V" on each slide. A forward
        # cursor took a later slide's copy and lost every slide after it.
        slides = [(f'Slide {n} headline about the La Plata project', n) for n in range(1, 31)]
        lines, anchors = [], []
        for text, n in slides:
            lines += [f'## {text}', '', 'TSX: PGE.V', '']
            anchors += [(text, n), ('TSX: PGE.V', n)]
        pages = gw.markdown_line_pages('\n'.join(lines), anchors)
        self.assertEqual(pages, [n for _t, n in slides for _ in range(4)])

    def test_an_item_out_of_order_costs_that_item_only(self):
        markdown = '\n'.join(['First paragraph on page one.', 'Second paragraph on page two.',
                              'Third paragraph on page three.', 'Fourth paragraph on page four.'])
        anchors = [('First paragraph on page one.', 1), ('Fourth paragraph on page four.', 4),
                   ('Second paragraph on page two.', 2), ('Third paragraph on page three.', 3)]
        self.assertEqual(gw.markdown_line_pages(markdown, anchors), [1, 2, 3, 3])


class ChunkPageTests(SimpleTestCase):
    def setUp(self):
        self.processor = gw.DocumentProcessor()
        self.pages = gw.markdown_line_pages(MARKDOWN, gw.docling_page_anchors(DOCUMENT))

    def test_a_word_chunk_takes_the_page_of_its_first_word(self):
        chunks = self.processor.chunk_text(MARKDOWN, chunk_size=12, overlap=2)
        self.assertEqual(gw.assign_chunk_pages(MARKDOWN, chunks, self.pages), len(chunks))
        for chunk in chunks:
            first = chunk['text'].split()[0]
            self.assertIn(chunk['page_number'], {PAGES[i] for i, line in enumerate(MARKDOWN.split('\n'))
                                                 if first in line.split()}, chunk['text'])
        self.assertEqual(chunks[0]['page_number'], 1)
        self.assertEqual(chunks[-1]['page_number'], 4)

    def test_a_structured_chunk_takes_the_page_of_its_first_real_line(self):
        chunks = self.processor.chunk_markdown_structured(MARKDOWN, max_words=20, overlap_words=4)
        gw.assign_chunk_pages(MARKDOWN, chunks, self.pages)
        lines = MARKDOWN.split('\n')
        for chunk in chunks:
            self.assertIn(lines[chunk['first_line']], chunk['text'])
            self.assertEqual(chunk['page_number'], PAGES[chunk['first_line']])
        # Below the 60-word floor each section is one chunk: its heading's page.
        self.assertEqual([c['page_number'] for c in chunks], [1, 2])

    def test_a_continued_chunk_is_not_paged_by_its_repeated_heading(self):
        text = '\n'.join(['## Liquidity'] + [f'Paragraph {i} ' + 'word ' * 30 for i in range(6)])
        pages = [1, 1, 1, 2, 2, 3, 3]
        chunks = self.processor.chunk_markdown_structured(text, max_words=70, overlap_words=5)
        self.assertGreater(len(chunks), 1)
        gw.assign_chunk_pages(text, chunks, pages)
        self.assertTrue(chunks[1]['text'].startswith('## Liquidity (continued)'))
        self.assertNotEqual(chunks[1]['first_line'], 0)
        self.assertEqual(chunks[1]['page_number'], pages[chunks[1]['first_line']])

    def test_a_split_table_part_takes_the_page_of_its_first_body_row(self):
        rows = ['| Item | Amount |', '|---|---|'] + [f'| Line item number {i} here | {i},000 |' for i in range(60)]
        text = '\n'.join(['## Balance sheet'] + rows)
        pages = [5] * 3 + [5] * 30 + [6] * 30
        chunks = self.processor.chunk_markdown_structured(text, max_words=150, max_table_words=150)
        self.assertGreater(len(chunks), 2)
        gw.assign_chunk_pages(text, chunks, pages)
        self.assertEqual(chunks[0]['page_number'], 5)
        for chunk in chunks[1:]:
            self.assertTrue(chunk['text'].split('\n')[0].startswith('## Balance sheet (continued)')
                            or chunk['text'].startswith('| Item'))
            self.assertGreater(chunk['first_line'], 2)          # a body row, not the repeated header
        self.assertEqual(chunks[-1]['page_number'], 6)

    def test_the_chunk_texts_are_plain_strings(self):
        chunks = self.processor.chunk_markdown_structured(MARKDOWN, max_words=20, overlap_words=4)
        self.assertTrue(all(type(c['text']) is str for c in chunks))
        self.assertTrue(all(type(c['section_title']) is str for c in chunks))

    def test_no_map_or_a_map_of_another_text_gives_no_page(self):
        chunks = self.processor.chunk_text(MARKDOWN, chunk_size=12, overlap=2)
        self.assertEqual(gw.assign_chunk_pages(MARKDOWN, chunks, None), 0)
        self.assertEqual(gw.assign_chunk_pages(MARKDOWN, chunks, [1, 2]), 0)
        self.assertEqual(gw.assign_chunk_pages(MARKDOWN, [], self.pages), 0)

    def test_it_never_raises(self):
        chunks = [{'text': 'x', 'start_word': 'not a number'}]
        self.assertEqual(gw.assign_chunk_pages(MARKDOWN, chunks, self.pages), 0)
        self.assertIsNone(chunks[0]['page_number'])


class StoreTests(SimpleTestCase):
    def test_the_page_is_written_and_rewritten_on_reprocessing(self):
        cur = FakeCursor()
        w = worker(cur)
        w.ensure_document_record = lambda _job: 6393
        w.store_chunks(job(), [{'text': 'a', 'word_count': 1, 'page_number': 41},
                               {'text': 'b', 'word_count': 1}])
        inserts = [(sql, params) for sql, params in cur.executed if sql.startswith('INSERT INTO document_chunks')]
        self.assertIn('page_number = EXCLUDED.page_number', inserts[0][0])
        self.assertEqual([p[2] for _sql, p in inserts], [41, None])

    def test_nul_characters_never_reach_the_insert(self):
        # MetalSource's deck, job 9726 of 2026-12-07: PostgreSQL refused the
        # chunk ("A string literal cannot contain NUL (0x00) characters").
        cur = FakeCursor()
        w = worker(cur)
        w.ensure_document_record = lambda _job: 8561
        w.store_chunks(job(), [{'text': 'Slide\x00 3\x00', 'section_title': 'Cap\x00 table', 'word_count': 2}])
        params = [p for sql, p in cur.executed if sql.startswith('INSERT INTO document_chunks')][0]
        self.assertEqual((params[3], params[4]), ('Cap table', 'Slide 3'))
        self.assertEqual(gw.strip_nul('a\x00b\nc'), 'ab\nc')
        self.assertIsNone(gw.strip_nul(None))


class RowPageTests(SimpleTestCase):
    def test_page_of(self):
        self.assertEqual(page_of({'page_number': 41}), {'page_number': 41})
        self.assertEqual(page_of({'page_number': '7'}), {'page_number': 7})
        for meta in ({}, None, {'page_number': None}, {'page_number': 0}, {'page_number': 'x'}, 'meta'):
            self.assertEqual(page_of(meta), {}, meta)

    def test_a_passage_row_with_a_page_opens_the_pdf_there(self):
        url = 'https://astonbayholdings.com/site/assets/files/storm-ni43-101.pdf'
        passage = ('The Mineral Resource is reported at a 0.35% Cu cut-off inside an optimised pit shell. '
                   'Indicated Resources total 3.1 Mt at 1.12% Cu and Inferred Resources 9.7 Mt at 0.94% Cu, '
                   'with metallurgical recoveries of 96% assumed for both categories in the estimate.')
        book = receipts.ReceiptBook()
        book.serialize('documents_search', {'results': [
            {'rank': 1, 'text': source_block(passage, url=url, title='Storm NI 43-101'), **page_of({'page_number': 41}),
             'source': {'document_title': 'Storm NI 43-101'}}]}, [])
        self.assertEqual(book.entries['P1']['page'], 41)
        claim = 'Indicated Resources total 3.1 Mt at 1.12% Cu'
        cite = SimpleNamespace(type='search_result_location', title='P1: Storm NI 43-101', source=url,
                               search_result_index=1, start_block_index=0, end_block_index=1, cited_text='')
        ref = receipts.build(f'The report: {claim}.', [(claim, [cite])], book)[0]['refs'][0]
        self.assertEqual((ref['page'], ref['open_url'], ref['open_label']),
                         (41, url + '#page=41', 'Open at this page'))


class ReportSearchRowTests(TestCase):
    def test_a_report_passage_carries_its_page_and_one_without_carries_no_key(self):
        from core.models import Document
        from core.tests_fix_c import _company
        from mcp_servers.ni43101_reports import NI43101ReportsServer
        doc = Document.objects.create(company=_company('Aston Bay Holdings Ltd.'), title='Storm PEA',
                                      document_type='ni43101', file_url='https://x/storm.pdf')
        server = NI43101ReportsServer()
        server._rag_manager = MagicMock()
        server._rag_manager.search_documents.return_value = [
            {'text': 'pit shell passage', 'rerank_score': 2.0, 'distance': 0.2,
             'metadata': {'document_id': doc.id, 'chunk_index': 4, 'page_number': 41}},
            {'text': 'older passage', 'rerank_score': 1.5, 'distance': 0.3,
             'metadata': {'document_id': doc.id, 'chunk_index': 9}},
        ]
        rows = server._vector_search({'query': 'pit shell', 'max_results': 5})['results']
        self.assertEqual(rows[0]['page_number'], 41)
        self.assertNotIn('page_number', rows[1])
