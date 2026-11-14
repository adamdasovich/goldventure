"""PDF releases read as text, not bytes; byte bodies and chunks repaired.

2026-11-14: fetch_release_text sent PDF responses to the HTML parser, which
returned the raw bytes; 283 such bodies and 138,176 byte chunks were stored.
"""

from datetime import date
from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.test import TestCase

from core import financing_extraction as fx
from core.models import Company, CompanyNews, NewsChunk, NewsRelease

RELEASE_BODY = (
    "Harfang Exploration Inc. is pleased to announce that it has closed its "
    "non-brokered private placement of flow-through units for gross proceeds of "
    "$2,000,000. Each unit consists of one common share and one half warrant. "
    "The net proceeds will fund exploration at the Lake Ewart property in the "
    "James Bay region of Quebec. The closing is subject to final acceptance by "
    "the TSX Venture Exchange. All securities are subject to a four-month hold. "
) * 3
PDF_AS_TEXT = ("%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<< /Type /Catalog >>\nendobj\n"
               + "".join(chr(b) for b in range(128, 256)) * 30)
DRILL_TABLE = "64\n154.20\n155.00\n0.80\n0.33\n198.50\n199.20\n0.70\n0.59\nCM-22-008\nNSV\n" * 20


def _company(name="Harfang Exploration Inc."):
    return Company.objects.create(name=name, status="public", is_active=True)


def _release(company, title, full_text="", url="https://example.com/news/1.pdf"):
    return NewsRelease.objects.create(company=company, title=title, full_text=full_text,
                                      release_type="other", release_date=date(2026, 1, 20), url=url)


def _chunk(release, idx, text, content_type="news_release", company_news=None):
    parent_id = company_news.id if company_news else release.id
    return NewsChunk.objects.create(
        news_release=release if content_type == "news_release" else None,
        company_news=company_news, company=(release or company_news).company,
        content_type=content_type, chunk_index=idx, text=text, token_count=3,
        chroma_id=f"{content_type}_{parent_id}_chunk_{idx}", source_title="t")


class _WordTokenizer:
    def encode(self, text):
        return text.split(" ")

    def decode(self, tokens):
        return " ".join(tokens)


def _processor():
    """NewsContentProcessor without tiktoken or a live Chroma."""
    from mcp_servers.news_content_processor import NewsContentProcessor
    proc = NewsContentProcessor.__new__(NewsContentProcessor)
    proc.company_id = None
    proc.user = None
    proc._tools = {}
    proc._chroma_client = None
    proc._embedding_function = None
    proc._collection = MagicMock()
    proc.tokenizer = _WordTokenizer()
    return proc


class FetchReleaseTextTests(TestCase):
    def test_pdf_by_content_type_reads_the_text_layer(self):
        with patch.object(fx, "fetch_page", return_value=("https://x.com/a.pdf", "application/pdf", b"%PDF-1.7 ...")) as page, \
                patch("mcp_servers.news_content_processor.NewsContentProcessor._extract_pdf_text",
                      return_value=RELEASE_BODY) as reader:
            self.assertEqual(fx.fetch_release_text("https://x.com/a.pdf"), RELEASE_BODY)
        self.assertEqual(page.call_args.kwargs["pdf_max_bytes"], fx.PDF_MAX_BYTES)
        reader.assert_called_once()

    def test_pdf_by_signature_under_a_wrong_type(self):
        body = b"\n\n%PDF-1.4\n1 0 obj"
        with patch.object(fx, "fetch_page", return_value=("https://x.com/dl", "application/octet-stream", body)), \
                patch("mcp_servers.news_content_processor.NewsContentProcessor._extract_pdf_text",
                      return_value=None):
            self.assertEqual(fx.fetch_release_text("https://x.com/dl"), "")  # scanned: no text layer

    def test_other_binary_payloads_give_nothing(self):
        for ctype, body in (("image/png", b"\x89PNG...."), ("", b"PK\x03\x04 word file"),
                            ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", b"x")):
            with patch.object(fx, "fetch_page", return_value=("https://x.com/f", ctype, body)):
                self.assertEqual(fx.fetch_release_text("https://x.com/f"), "", ctype)

    def test_html_still_parsed(self):
        html = f"<html><body><article><p>{RELEASE_BODY}</p></article></body></html>".encode()
        with patch.object(fx, "fetch_page", return_value=("https://x.com/n", "text/html", html)):
            self.assertIn("private placement", fx.fetch_release_text("https://x.com/n"))

    def test_fetch_page_raises_the_cap_for_a_pdf_only_when_asked(self):
        big = [b"a" * 65536] * 60  # ~3.9 MB, over FETCH_MAX_BYTES

        def response(ctype):
            resp = MagicMock(is_redirect=False, headers={"Content-Type": ctype})
            resp.iter_content.return_value = iter(big)
            return resp
        with patch("core.security_utils.is_safe_url", return_value=(True, "")), \
                patch.object(fx.requests, "get", side_effect=lambda *a, **k: response("application/pdf")):
            self.assertLess(len(fx.fetch_page("https://x.com/a.pdf")[2]), 3_100_000)
            self.assertEqual(len(fx.fetch_page("https://x.com/a.pdf", pdf_max_bytes=fx.PDF_MAX_BYTES)[2]),
                             65536 * 60)
        with patch("core.security_utils.is_safe_url", return_value=(True, "")), \
                patch.object(fx.requests, "get", side_effect=lambda *a, **k: response("text/html")):
            self.assertLess(len(fx.fetch_page("https://x.com/n", pdf_max_bytes=fx.PDF_MAX_BYTES)[2]), 3_100_000)


class UnusableBytesTests(TestCase):
    def test_pdf_bytes_are_unusable(self):
        self.assertTrue(fx.unusable(PDF_AS_TEXT))
        self.assertFalse(fx.unusable(RELEASE_BODY))

    def test_stored_bytes_are_refetched_and_replaced(self):
        release = _release(_company(), "Harfang closes placement", full_text=PDF_AS_TEXT,
                           url="https://example.com/news/1")
        with patch.object(fx, "fetch_release_text", return_value=RELEASE_BODY):
            text, source = fx.release_text_for(release)
        self.assertEqual(source, "fetched")
        release.refresh_from_db()
        self.assertEqual(release.full_text, RELEASE_BODY[:fx.MAX_TEXT_CHARS])

    def test_bytes_are_never_stored(self):
        release = _release(_company(), "Harfang closes placement", url="https://example.com/news/1")
        fx._store_full_text(release, PDF_AS_TEXT)
        release.refresh_from_db()
        self.assertEqual(release.full_text, "")


class ReprocessDeletesEveryVectorTests(TestCase):
    def test_vectors_past_the_hundredth_chunk_are_deleted(self):
        release = _release(_company(), "Harfang closes placement")
        for i in range(150):
            _chunk(release, i, "old")
        proc = _processor()
        n = proc._process_news_item("news_release", release.id, release.company, release.title,
                                    release.url, release.release_date, existing_text=RELEASE_BODY)
        self.assertGreater(n, 0)
        deleted = [i for call in proc._collection.delete.call_args_list for i in call.kwargs["ids"]]
        self.assertIn(f"news_release_{release.id}_chunk_149", deleted)
        self.assertFalse(NewsChunk.objects.filter(news_release=release, text="old").exists())
        self.assertEqual(NewsChunk.objects.filter(news_release=release).count(), n)

    def test_chroma_refusal_keeps_the_rows(self):
        release = _release(_company(), "Harfang closes placement")
        _chunk(release, 0, "old")
        proc = _processor()
        proc._collection.delete.side_effect = RuntimeError("chroma down")
        with self.assertRaises(RuntimeError):
            proc._delete_chunks(NewsChunk.objects.filter(news_release=release))
        self.assertTrue(NewsChunk.objects.filter(news_release=release).exists())


class RepairCommandTests(TestCase):
    def setUp(self):
        self.company = _company()
        # body is bytes, the fetch now reads it
        self.pdf_ok = _release(self.company, "Harfang closes placement", full_text=PDF_AS_TEXT,
                               url="https://example.com/ok.pdf")
        for i in range(3):
            _chunk(self.pdf_ok, i, PDF_AS_TEXT[:400])
        # body is bytes, the site refuses
        self.pdf_gone = _release(self.company, "Harfang drills 12 m of 3 g/t", full_text=PDF_AS_TEXT,
                                 url="https://example.com/gone.pdf")
        _chunk(self.pdf_gone, 0, PDF_AS_TEXT[:400])
        # body is text, one chunk is bytes
        self.mixed = _release(self.company, "Harfang annual meeting", full_text=RELEASE_BODY.replace("closed", "held"),
                              url="https://example.com/news/3")
        _chunk(self.mixed, 0, "Title: Harfang annual meeting\n\n" + PDF_AS_TEXT[:400])
        # a drill table: flagged by looks_binary's letter test, not bytes
        self.table = _release(self.company, "Harfang assays", full_text=RELEASE_BODY.replace("closed", "assayed"),
                              url="https://example.com/news/4")
        _chunk(self.table, 0, DRILL_TABLE)
        # company_news with a Word file read as text
        self.cn = CompanyNews.objects.create(company=self.company, title="Corporate update",
                                             source_url="https://example.com/u.docx",
                                             content="PK!2[Content_Types].xml ���" * 50)
        _chunk(None, 0, "Title: Corporate update\n\nPK!2[Content_Types].xml ��",
               content_type="company_news", company_news=self.cn)
        self.proc = _processor()

    def _run(self, *args):
        def fetch(url, allow_browser):
            if url.endswith("ok.pdf"):
                return RELEASE_BODY, "plain"
            return None, "HTTPError: 403 Client Error: Forbidden"
        out = StringIO()
        with patch("core.management.commands.repair_binary_bodies.build_processor", return_value=self.proc), \
                patch("core.management.commands.repair_binary_bodies.fetch_release_body", side_effect=fetch), \
                patch("core.management.commands.repair_binary_bodies.time.sleep"):
            call_command("repair_binary_bodies", *args, stdout=out)
        return out.getvalue()

    def test_strict_test_spares_tables(self):
        from core.management.commands.repair_binary_bodies import looks_like_bytes
        from mcp_servers.news_content_processor import NewsContentProcessor
        self.assertTrue(NewsContentProcessor.looks_binary(DRILL_TABLE))  # why the strict test exists
        self.assertFalse(looks_like_bytes(DRILL_TABLE))
        self.assertFalse(looks_like_bytes(RELEASE_BODY))
        self.assertTrue(looks_like_bytes(PDF_AS_TEXT))
        self.assertTrue(looks_like_bytes("Title: x\n\n%PDF-1.7\n1 0 obj"))

    def test_dry_run_writes_nothing(self):
        before = NewsChunk.objects.count()
        report = self._run()
        self.assertIn("Dry run: nothing written", report)
        self.assertIn("Byte bodies: 2.", report)
        self.assertEqual(NewsChunk.objects.count(), before)
        self.pdf_ok.refresh_from_db()
        self.assertEqual(self.pdf_ok.full_text, PDF_AS_TEXT)
        self.proc._collection.delete.assert_not_called()

    def test_apply(self):
        report = self._run("--apply")
        self.pdf_ok.refresh_from_db()
        self.assertEqual(self.pdf_ok.full_text, self.proc._sanitize_text(RELEASE_BODY))
        self.assertEqual(self.pdf_ok.body_status, "stored")
        self.assertFalse(NewsChunk.objects.filter(news_release=self.pdf_ok, text__contains="%PDF").exists())
        self.assertTrue(NewsChunk.objects.filter(news_release=self.pdf_ok).exists())

        self.pdf_gone.refresh_from_db()
        self.assertEqual(self.pdf_gone.full_text, "")
        self.assertEqual(self.pdf_gone.body_status, "error")
        self.assertFalse(NewsChunk.objects.filter(news_release=self.pdf_gone).exists())

        self.assertFalse(NewsChunk.objects.filter(news_release=self.mixed, text__contains="%PDF").exists())
        self.assertTrue(NewsChunk.objects.filter(news_release=self.mixed).exists())  # rebuilt from its text

        self.assertEqual(NewsChunk.objects.get(news_release=self.table).text, DRILL_TABLE)  # untouched

        self.cn.refresh_from_db()
        self.assertEqual(self.cn.content, "")
        self.assertFalse(NewsChunk.objects.filter(company_news=self.cn).exists())

        deleted = {i for call in self.proc._collection.delete.call_args_list for i in call.kwargs["ids"]}
        self.assertIn(f"news_release_{self.pdf_ok.id}_chunk_2", deleted)
        self.assertIn(f"company_news_{self.cn.id}_chunk_0", deleted)
        self.assertIn("Bodies that could not be re-read (1)", report)
