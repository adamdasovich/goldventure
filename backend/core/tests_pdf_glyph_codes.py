"""A PDF's unmapped glyph codes ('(cid:12)') are not text (2026-11-30): taken out where a PDF is read and
wherever a text is stored or judged. No database."""

from unittest import mock

from django.test import SimpleTestCase

from mcp_servers.news_content_processor import MIN_BODY_CHARS, NewsContentProcessor

RELEASE = ("CANTEX CLOSES FIRST TRANCHE OF A NON-BROKERED PRIVATE PLACEMENT (cid:127) Kelowna, British Columbia "
           "(cid:127) August 12, 2026 - Cantex Mine Development Corp. announces that it has closed the first tranche. ")


class GlyphCodeTests(SimpleTestCase):
    def setUp(self):
        self.p = NewsContentProcessor()

    def test_sanitize_takes_the_codes_out(self):
        self.assertEqual(self.p._sanitize_text("A(cid:12)(cid:6) bullet (cid:127)point"), "A bullet point")
        self.assertNotIn("(cid:", self.p._sanitize_text(RELEASE * 5))

    def test_the_pdf_reader_takes_them_out(self):
        page = mock.Mock()
        page.extract_text.return_value = (RELEASE * 3).replace(". ", ".\n")
        pdf = mock.MagicMock()
        pdf.__enter__.return_value.pages = [page]
        with mock.patch("pdfplumber.open", return_value=pdf):
            text = NewsContentProcessor._extract_pdf_text(b"%PDF-1.4 x", "https://cantex.ca/nr.pdf")
        self.assertIn("Cantex Mine Development Corp.", text)
        self.assertNotIn("(cid:", text)

    def test_a_text_that_is_mostly_codes_is_short(self):
        codes = "(cid:3)(cid:14)(cid:22)" * 300   # 4,500 characters of codes
        text = codes + " Auditor Review of Historical and Pro Forma Financial Information."
        self.assertGreater(len(text), MIN_BODY_CHARS)
        self.assertEqual(self.p._body_rejection("news_release", 1, None, "Reviewed Proforma Balance Sheet", text),
                         "short")

    def test_a_release_with_a_few_codes_is_kept(self):
        self.assertIsNone(self.p._body_rejection("news_release", 1, None, "Cantex Closes First Tranche", RELEASE * 5))
