"""
A text layer of glyph codes (gpu_worker, 2026-12-08): a PDF set in a font
with no Unicode map gives Docling runs of digits, and the page is read again
with full-page OCR. Docling itself is stood in for: the main server's venv
does not carry it.
"""

import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

import gpu_worker as gw

GLYPHS = ('233425 6737825 977101136 1213 141528715125167814 1012 177 157516 123 18437 '
          '192021 19221923 3121011247 ') * 40
WORDS = ('The following Management Discussion and Analysis of the Company for the three '
         'and nine months ended March 31, 2026 should be read with the statements. ') * 40
# A statement page: more figures than words, still far above the line.
TABLE = ('Cash and cash equivalents 1,234,567 2,345,678 Exploration and evaluation assets '
         '12,345,678 11,234,567 Accounts payable 345,678 456,789 ') * 30


def docling(plain_text, ocr_text, calls):
    """Stand-in Docling modules: the conversion gives `plain_text`, or
    `ocr_text` when full-page OCR is forced; `calls` records each."""

    class PipelineOptions:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.ocr_options = SimpleNamespace(force_full_page_ocr=False)

    class Document:
        def __init__(self, text):
            self.text = text
            self.pages = {1: None, 2: None}

        def export_to_markdown(self):
            return self.text

        def iterate_items(self):
            return iter(())

    class Converter:
        def __init__(self, format_options):
            self.options = format_options['pdf'].pipeline_options

        def convert(self, _path):
            forced = self.options.ocr_options.force_full_page_ocr
            calls.append(forced)
            if forced and isinstance(ocr_text, Exception):
                raise ocr_text
            return SimpleNamespace(document=Document(ocr_text if forced else plain_text))

    def module(name, **attrs):
        m = ModuleType(name)
        for k, v in attrs.items():
            setattr(m, k, v)
        return m

    return {
        'docling': module('docling'),
        'docling.document_converter': module(
            'docling.document_converter', DocumentConverter=Converter,
            PdfFormatOption=lambda pipeline_options: SimpleNamespace(pipeline_options=pipeline_options)),
        'docling.datamodel': module('docling.datamodel'),
        'docling.datamodel.base_models': module('docling.datamodel.base_models',
                                                InputFormat=SimpleNamespace(PDF='pdf')),
        'docling.datamodel.pipeline_options': module('docling.datamodel.pipeline_options',
                                                     PdfPipelineOptions=PipelineOptions),
    }


class GlyphTextTests(SimpleTestCase):
    def test_glyph_codes_are_told_from_text_and_tables(self):
        self.assertTrue(gw.reads_as_glyph_codes(GLYPHS))
        self.assertFalse(gw.reads_as_glyph_codes(WORDS))
        self.assertFalse(gw.reads_as_glyph_codes(TABLE))
        # Too short to judge: a one-page table of figures is not glyph codes.
        self.assertIsNone(gw.letter_share('12 34 56 78'))
        self.assertFalse(gw.reads_as_glyph_codes('12 34 56 78'))

    def extract(self, plain, ocr):
        calls = []
        with mock.patch.dict(sys.modules, docling(plain, ocr, calls)):
            text, pages, error = gw.DocumentProcessor().extract_text(Path('report.pdf'))
        return text, error, calls

    def test_a_glyph_layer_is_read_again_with_full_page_ocr(self):
        text, error, calls = self.extract(GLYPHS, WORDS)
        self.assertIsNone(error)
        self.assertEqual(calls, [False, True])
        self.assertEqual(text, WORDS)

    def test_the_layer_is_kept_when_ocr_reads_no_better_or_fails(self):
        text, error, calls = self.extract(GLYPHS, GLYPHS)
        self.assertEqual((text, error, calls), (GLYPHS, None, [False, True]))
        text, error, calls = self.extract(GLYPHS, RuntimeError('no OCR engine'))
        self.assertEqual((text, error, calls), (GLYPHS, None, [False, True]))

    def test_a_text_that_reads_is_converted_once(self):
        for plain in (WORDS, TABLE):
            text, error, calls = self.extract(plain, GLYPHS)
            self.assertEqual((text, error, calls), (plain, None, [False]))
