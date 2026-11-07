"""
Group C fixes: news bodies, summaries and retrieval quality.

Every network, ChromaDB, cross-encoder and Anthropic call is mocked; the
database is the only real dependency.
"""
import json
import tempfile
from datetime import date
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from core.models import Company, NewsChunk, NewsRelease

RELEASE_BODY = (
    "Harfang Exploration Inc. is pleased to announce that it has closed its "
    "non-brokered private placement of flow-through units for gross proceeds of "
    "$2,000,000. Each unit consists of one common share and one half warrant. "
    "The net proceeds of the private placement will fund exploration at the "
    "Lake Ewart property in the James Bay region of Quebec. The closing is "
    "subject to final acceptance by the TSX Venture Exchange. All securities "
    "issued are subject to a hold period of four months and one day. "
) * 2
OTHER_BODY = (
    "Eramet and the Company signed a letter of intent covering a strategic "
    "alliance on lithium brine in Argentina. Under the letter Eramet may earn "
    "an interest by funding studies over three years, with a joint technical "
    "committee overseeing work and a definitive agreement expected by year end. "
    "The letter is non-binding and remains subject to due diligence by both "
    "parties and to the approval of their respective boards of directors. "
) * 2


def _company(name="Harfang Exploration Inc.", **kw):
    defaults = dict(status="public", is_active=True)
    defaults.update(kw)
    return Company.objects.create(name=name, **defaults)


def _release(company, title, full_text="", **kw):
    defaults = dict(release_type="other", release_date=date(2026, 9, 20),
                    url="https://example.com/news/1")
    defaults.update(kw)
    return NewsRelease.objects.create(company=company, title=title, full_text=full_text, **defaults)


def _chunk(release, idx=0, text="chunk text"):
    return NewsChunk.objects.create(
        news_release=release, company=release.company, content_type="news_release",
        chunk_index=idx, text=text, token_count=3,
        chroma_id=f"news_release_{release.id}_chunk_{idx}",
        source_title=release.title[:500],
    )


def _processor():
    """NewsContentProcessor without its tokenizer download or ChromaDB."""
    from mcp_servers.news_content_processor import NewsContentProcessor
    proc = NewsContentProcessor.__new__(NewsContentProcessor)
    proc.company_id = None
    proc.user = None
    proc._tools = {}
    proc._chroma_client = None
    proc._embedding_function = None
    proc._collection = None
    return proc


class _FakeEncoder:
    """Cross-encoder stand-in: scores by substring of the passage."""

    def __init__(self, scores, default=-9.0):
        self.scores = scores
        self.default = default

    def predict(self, pairs):
        out = []
        for _, text in pairs:
            out.append(next((s for key, s in self.scores.items() if key in text), self.default))
        return out


# --------------------------------------------------------------------------
# b11: NOT_A_RELEASE verdict clears the body and the chunks
# --------------------------------------------------------------------------

def _batch_result(release_id, text):
    msg = SimpleNamespace(stop_reason="end_turn",
                          content=[SimpleNamespace(type="text", text=text)])
    return SimpleNamespace(custom_id=f"nr-{release_id}",
                           result=SimpleNamespace(type="succeeded", message=msg))


class NotAReleaseVerdictTests(TestCase):
    def setUp(self):
        self.company = _company()
        self.junk = _release(self.company, "Harfang closes placement",
                             full_text="Accept all cookies. Newsroom. Subscribe.")
        _chunk(self.junk, 0)
        _chunk(self.junk, 1)
        self.real = _release(self.company, "Harfang drills 5.2 g/t", full_text=RELEASE_BODY)

    def _apply(self, results):
        from core import news_summaries as ns
        from core.models import NewsSummaryBatch
        row = NewsSummaryBatch.objects.create(batch_id="msgbatch_test", request_count=len(results))
        client = MagicMock()
        client.messages.batches.results.return_value = results
        with patch.object(ns, "_client", return_value=client), \
                patch("core.signals._flush") as flush, \
                self.captureOnCommitCallbacks(execute=True):
            counts = ns.apply(row)
        return counts, flush

    def test_verdict_clears_text_and_chunks_and_vectors(self):
        counts, flush = self._apply([_batch_result(self.junk.id, "NOT_A_RELEASE")])
        self.assertEqual(counts["not_release"], 1)
        self.junk.refresh_from_db()
        self.assertEqual(self.junk.summary_model, "not_a_release")
        self.assertEqual(self.junk.full_text, "")
        self.assertFalse(NewsChunk.objects.filter(news_release=self.junk).exists())
        # core.signals keeps a process-wide queue, so ids another test queued
        # and rolled back may ride along; only these two must be there.
        flushed = {i for call in flush.call_args_list for i in call.args[1]}
        self.assertLessEqual({f"news_release_{self.junk.id}_chunk_0",
                              f"news_release_{self.junk.id}_chunk_1"}, flushed)

    def test_real_summary_keeps_text(self):
        counts, _ = self._apply([_batch_result(self.real.id, "Closed a $2,000,000 placement.")])
        self.assertEqual(counts["written"], 1)
        self.real.refresh_from_db()
        self.assertEqual(self.real.full_text, RELEASE_BODY)
        self.assertEqual(self.real.summary, "Closed a $2,000,000 placement.")

    def test_embed_path_skips_marked_releases(self):
        NewsRelease.objects.filter(id=self.junk.id).update(summary_model="not_a_release", full_text="")
        NewsChunk.objects.filter(news_release=self.junk).delete()
        proc = _processor()
        with patch.object(proc, "_process_news_item", return_value=0) as item:
            proc._process_company_news(self.company.name, limit=10)
        seen = [c.kwargs["source_id"] for c in item.call_args_list]
        self.assertIn(self.real.id, seen)
        self.assertNotIn(self.junk.id, seen)

    def test_recent_verdict_keeps_chunks_so_nightly_embed_does_not_count_it(self):
        # The reviewer's case: a release the 3 AM embed just fetched is marked
        # the same night. If its chunks went, embed_recent_news_for_rag_task
        # (which does not read summary_model) would count its company as
        # pending every night for a week.
        from django.utils import timezone
        from core.tasks import embed_recent_news_for_rag_task
        other = _company(name="Koryx Copper Inc.")
        recent = _release(other, "Koryx newsroom", full_text="Accept all cookies. Subscribe.",
                          release_date=timezone.localdate(), url="https://example.com/news/9")
        _chunk(recent)
        self._apply([_batch_result(recent.id, "NOT_A_RELEASE")])
        recent.refresh_from_db()
        self.assertEqual(recent.summary_model, "not_a_release")
        self.assertEqual(recent.full_text, "")
        self.assertTrue(NewsChunk.objects.filter(news_release=recent).exists())
        result = embed_recent_news_for_rag_task.apply(kwargs={"dry_run": True}).get()
        self.assertEqual(result["companies_pending"], 0)


class PurgeNotAReleaseCommandTests(TestCase):
    def setUp(self):
        self.company = _company()
        self.junk = _release(self.company, "Newsroom", full_text="YouTube Sign in Watch later",
                             summary_model="not_a_release")
        _chunk(self.junk)
        self.spared = _release(self.company, "Drills 12.3 g/t", full_text=RELEASE_BODY,
                               summary_model="not_a_release", url="https://example.com/news/2")
        self.clean = _release(self.company, "Other", full_text=RELEASE_BODY,
                              url="https://example.com/news/3")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _run(self, *args):
        out = StringIO()
        with patch("core.management.commands.purge_not_a_release_bodies.backup_dir",
                   return_value=Path(self.tmp.name)), \
                patch("core.signals._flush"), \
                self.captureOnCommitCallbacks(execute=True):
            call_command("purge_not_a_release_bodies", *args, stdout=out)
        return out.getvalue()

    def test_dry_run_changes_nothing(self):
        out = self._run()
        self.assertIn("2 NOT_A_RELEASE rows", out)
        self.junk.refresh_from_db()
        self.assertTrue(self.junk.full_text)
        self.assertEqual(NewsChunk.objects.count(), 1)
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])

    def test_apply_backs_up_and_clears_except_spared(self):
        self._run("--apply", "--exclude", str(self.spared.id))
        self.junk.refresh_from_db()
        self.spared.refresh_from_db()
        self.clean.refresh_from_db()
        self.assertEqual(self.junk.full_text, "")
        self.assertEqual(self.spared.full_text, RELEASE_BODY)
        self.assertEqual(self.clean.full_text, RELEASE_BODY)
        self.assertEqual(NewsChunk.objects.count(), 0)
        backups = list(Path(self.tmp.name).glob("purge_not_a_release_bodies-*.json"))
        self.assertEqual(len(backups), 1)
        data = json.loads(backups[0].read_text(encoding="utf-8"))
        self.assertEqual([r["id"] for r in data["releases"]], [self.junk.id])
        self.assertEqual(data["releases"][0]["full_text"], "YouTube Sign in Watch later")
        self.assertEqual(len(data["chunks"]), 1)

    def test_rows_inside_the_embed_window_keep_their_chunks(self):
        from django.utils import timezone
        recent = _release(self.company, "Newsroom", full_text="Cookie banner",
                          summary_model="not_a_release", release_date=timezone.localdate(),
                          url="https://example.com/news/5")
        _chunk(recent)
        out = self._run("--apply", "--exclude", str(self.spared.id))
        self.assertIn("1 of them are dated on or after", out)
        recent.refresh_from_db()
        self.assertEqual(recent.full_text, "")
        self.assertTrue(NewsChunk.objects.filter(news_release=recent).exists())
        self.assertFalse(NewsChunk.objects.filter(news_release=self.junk).exists())


# --------------------------------------------------------------------------
# b22: the embed path refuses junk, template and duplicate bodies
# --------------------------------------------------------------------------

class EmbedBodyGateTests(TestCase):
    def setUp(self):
        self.company = _company()
        self.proc = _processor()

    def test_short_challenge_and_not_found_rejected(self):
        r = _release(self.company, "A release")
        self.assertEqual(self.proc._body_rejection("news_release", r.id, self.company, r.title,
                                                   "Too short to be a release." * 5), "short")
        challenge = "Just a moment... Checking your browser before accessing." + " x" * 300
        self.assertEqual(self.proc._body_rejection("news_release", r.id, self.company, r.title,
                                                   challenge), "challenge page")
        missing = "Page not found. The page you are looking for does not exist." + " y" * 300
        self.assertEqual(self.proc._body_rejection("news_release", r.id, self.company, r.title,
                                                   missing), "not-found page")
        self.assertIsNone(self.proc._body_rejection("news_release", r.id, self.company, r.title,
                                                    RELEASE_BODY))

    def test_binary_and_mojibake_bodies_rejected(self):
        r = _release(self.company, "A release")
        pdf_bytes = "%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<< /Type /Catalog >>\nendobj\n" + \
            "".join(chr(b) for b in range(0, 256)) * 6
        self.assertEqual(self.proc._body_rejection("news_release", r.id, self.company, r.title, pdf_bytes),
                         "binary, not text")
        # A page decoded as Latin-1: every curly quote becomes three
        # characters, two of them in the C1 range.
        mojibake = ("Forward-looking statements such as â\u0080\u009cbelievesâ\u0080\u009d, "
                    "â\u0080\u009ccan beâ\u0080\u009d, â\u0080\u009cconceptualâ\u0080\u009d, ") * 20
        self.assertEqual(self.proc._body_rejection("news_release", r.id, self.company, r.title, mojibake),
                         "binary, not text")
        # Numbers-heavy but real text (a results table) passes.
        table = RELEASE_BODY + " Hole DDH-26-01: 12.5 m at 3.2 g/t Au from 41.0 m; 1,250 m planned. " * 20
        self.assertIsNone(self.proc._body_rejection("news_release", r.id, self.company, r.title, table))

    def test_body_already_stored_for_another_headline_rejected(self):
        template = "Goldgroup newsroom. " + "Latest releases and archive listing. " * 120
        _release(self.company, "Goldgroup closes placement", full_text=template)
        other = _release(self.company, "Goldgroup reports drill results",
                         url="https://example.com/news/9")
        self.assertEqual(
            self.proc._body_rejection("news_release", other.id, self.company, other.title, template),
            "same body as a different release")
        # Same headline twice (a duplicate row of one announcement) is fine.
        twin = _release(self.company, "Goldgroup closes placement", url="https://example.com/news/10")
        self.assertIsNone(
            self.proc._body_rejection("news_release", twin.id, self.company, twin.title, template))
        # Another company may legitimately carry similar text.
        other_co = _company("Another Co")
        third = _release(other_co, "Different", url="https://example.com/news/11")
        self.assertIsNone(
            self.proc._body_rejection("news_release", third.id, other_co, third.title, template))

    def test_process_item_does_not_store_a_rejected_fetch(self):
        r = _release(self.company, "Harfang closes placement")
        with patch.object(self.proc, "_fetch_content_from_url", return_value="Cookie banner"):
            self.assertEqual(self.proc._process_news_item(
                "news_release", r.id, self.company, r.title, r.url, r.release_date), 0)
        r.refresh_from_db()
        self.assertEqual(r.full_text, "")

    def test_fetch_skips_an_empty_wrapper_container(self):
        html = (
            "<html><body><article class='wrapper'> </article>"
            f"<div class='post'><article><p>{RELEASE_BODY}</p></article></div>"
            "<div class='sidebar-list'>Other headline one</div></body></html>"
        )
        response = MagicMock(is_redirect=False, headers={"Content-Type": "text/html"}, text=html)
        with patch("mcp_servers.news_content_processor.is_safe_url", return_value=(True, "")), \
                patch("mcp_servers.news_content_processor.requests.get", return_value=response):
            text = self.proc._fetch_content_from_url("https://example.com/news/1")
        self.assertIn("private placement", text)
        self.assertNotIn("Other headline one", text)


# --------------------------------------------------------------------------
# b23: headline check before summarising, and the audit command
# --------------------------------------------------------------------------

class HeadlineCheckTests(TestCase):
    def test_wrong_release_body_is_a_mismatch(self):
        from core.news_summaries import headline_mismatch
        title = "Harfang Exploration Closes Flow-Through Private Placement"
        self.assertTrue(headline_mismatch(title, OTHER_BODY, "Harfang Exploration Inc."))
        self.assertFalse(headline_mismatch(title, RELEASE_BODY, "Harfang Exploration Inc."))

    def test_missing_grade_is_a_mismatch_but_money_is_not(self):
        from core.news_summaries import headline_check, headline_mismatch
        body = "The company drilled hole AX-12 intersecting 4.1 g/t gold over 10.0 metres." * 8
        self.assertTrue(headline_mismatch("Axo Intersects 12.3 g/t Au over 5.0 m", body, "Axo Gold"))
        _, _, numbers = headline_check("Company Closes C$12.5 Million Financing",
                                       "closed a financing of $12,500,000", "Company")
        self.assertEqual(numbers, [])

    def test_title_prefix_of_joined_chunks_is_not_evidence(self):
        from core.news_summaries import headline_mismatch
        title = "Harfang Exploration Closes Flow-Through Private Placement"
        joined = f"Title: {title}\n\n{OTHER_BODY}"
        self.assertTrue(headline_mismatch(title, joined, "Harfang Exploration Inc."))

    def test_prepare_skips_mismatched_and_short_bodies(self):
        from core import news_summaries as ns
        company = _company()
        good = _release(company, "Harfang Exploration Closes Flow-Through Private Placement",
                        full_text=RELEASE_BODY)
        wrong = _release(company, "Harfang Exploration Closes Flow-Through Private Placement II",
                         full_text=OTHER_BODY, url="https://example.com/news/2")
        teaser = _release(company, "Harfang teaser", full_text="Harfang closes placement. " * 12,
                          url="https://example.com/news/3")
        requests, skipped, _ = ns.prepare([good, wrong, teaser])
        self.assertEqual([r["custom_id"] for r in requests], [f"nr-{good.id}"])
        self.assertEqual(skipped, 2)


class AuditNewsBodiesCommandTests(TestCase):
    def setUp(self):
        self.company = _company("Goldgroup Mining Inc.")
        template = "Goldgroup newsroom. " + "Latest releases and archive listing. " * 120
        self.d1 = _release(self.company, "Goldgroup closes placement", full_text=template,
                           summary="A summary of the newsroom.", summary_model="claude-opus-5")
        self.d2 = _release(self.company, "Goldgroup reports drilling at Cerro Prieto",
                           full_text=template, url="https://example.com/news/2")
        self.wrong = _release(self.company, "Goldgroup Closes Flow-Through Private Placement",
                              full_text=OTHER_BODY, url="https://example.com/news/3",
                              summary="Eramet LOI.", summary_model="claude-opus-5")
        _chunk(self.wrong)
        self.ok = _release(self.company, "Harfang Exploration Closes Flow-Through Private Placement",
                           full_text=RELEASE_BODY, url="https://example.com/news/4")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _run(self, *args):
        out = StringIO()
        with patch("core.management.commands.audit_news_bodies.backup_dir",
                   return_value=Path(self.tmp.name)), \
                patch("core.signals._flush"), \
                self.captureOnCommitCallbacks(execute=True):
            call_command("audit_news_bodies", *args, stdout=out)
        return out.getvalue()

    def test_dry_run_flags_duplicates_and_headline_mismatches(self):
        import csv
        csv_path = Path(self.tmp.name) / "out.csv"
        out = self._run("--csv", str(csv_path))
        self.assertIn("duplicate: 2 rows in 1 groups", out)
        with open(csv_path, encoding="utf-8", newline="") as fh:
            flagged = {(row["test"], int(row["id"])) for row in csv.DictReader(fh)}
        self.assertIn(("headline", self.wrong.id), flagged)
        self.assertIn(("duplicate", self.d1.id), flagged)
        self.assertIn(("duplicate", self.d2.id), flagged)
        self.assertNotIn(self.ok.id, {rid for _, rid in flagged})
        self.wrong.refresh_from_db()
        self.assertEqual(self.wrong.summary, "Eramet LOI.")

    def test_apply_needs_explicit_ids(self):
        with self.assertRaises(CommandError):
            self._run("--apply")

    def test_apply_clears_and_marks(self):
        self._run("--apply", "--ids", str(self.wrong.id))
        self.wrong.refresh_from_db()
        self.assertEqual((self.wrong.full_text, self.wrong.summary, self.wrong.summary_model),
                         ("", "", "wrong_body"))
        self.assertFalse(NewsChunk.objects.filter(news_release=self.wrong).exists())
        self.d1.refresh_from_db()
        self.assertTrue(self.d1.full_text)
        backup = next(Path(self.tmp.name).glob("audit_news_bodies-*.json"))
        data = json.loads(backup.read_text(encoding="utf-8"))
        self.assertEqual(data["releases"][0]["summary"], "Eramet LOI.")

    def test_apply_keeps_chunks_inside_the_embed_window(self):
        from django.utils import timezone
        NewsRelease.objects.filter(id=self.wrong.id).update(release_date=timezone.localdate())
        out = self._run("--apply", "--ids", str(self.wrong.id))
        self.wrong.refresh_from_db()
        self.assertEqual(self.wrong.summary_model, "wrong_body")
        self.assertEqual(self.wrong.full_text, "")
        self.assertTrue(NewsChunk.objects.filter(news_release=self.wrong).exists())
        self.assertIn(f"--apply --ids {self.wrong.id}", out)


# --------------------------------------------------------------------------
# b144 / b75: shared company resolver
# --------------------------------------------------------------------------

class ResolveCompanyTests(TestCase):
    def setUp(self):
        self.outcrop = _company("Outcrop Silver & Gold Corp.", ticker_symbol="OCG")
        self.silver_a = _company("Silver Tiger Metals Inc.")
        self.silver_b = _company("Silver Bull Resources")
        self.nobel = _company("Nobel Resources Corp.", legal_name="Nobel Resources Corporation")
        _company("Deleted Gold Ltd.", is_deleted=True)

    def resolve(self, name):
        from mcp_servers.rag_utils import resolve_company
        return resolve_company(name)

    def test_legal_form_difference_resolves(self):
        self.assertEqual(self.resolve("Outcrop Silver & Gold Corporation")[0], self.outcrop)

    def test_ticker_exact_and_unique_substring(self):
        self.assertEqual(self.resolve("ocg")[0], self.outcrop)
        self.assertEqual(self.resolve("Nobel Resources")[0], self.nobel)

    def test_ambiguous_returns_candidates_not_first_row(self):
        company, candidates = self.resolve("Silver")
        self.assertIsNone(company)
        self.assertIn("Silver Tiger Metals Inc.", candidates)
        self.assertIn("Silver Bull Resources", candidates)

    def test_deleted_and_unknown(self):
        self.assertEqual(self.resolve("Deleted Gold Ltd."), (None, []))
        self.assertEqual(self.resolve("Nothing Like It"), (None, []))
        self.assertEqual(self.resolve(""), (None, []))


# --------------------------------------------------------------------------
# b75 / b76: chat news search through the hybrid pipeline
# --------------------------------------------------------------------------

class NewsSearchToolTests(TestCase):
    def setUp(self):
        self.outcrop = _company("Outcrop Silver & Gold Corp.")
        _company("Silver Tiger Metals Inc.")
        _company("Silver Bull Resources")
        self.proc = _processor()

    def _hit(self, text, score, **extra):
        return {"text": text, "distance": 0.0, "rerank_score": score, "title": "T",
                "date": "2026-09-01", "company": "Outcrop Silver & Gold Corp.",
                "metadata": {"content_type": "news_release", "url": "https://x"}, **extra}

    def test_unresolved_company_is_not_found_and_never_searches(self):
        rag = MagicMock()
        with patch("mcp_servers.rag_utils.get_rag_manager", return_value=rag):
            result = self.proc._search_news_content("placement", "Silver")
        self.assertFalse(result["found"])
        self.assertIn("Silver Tiger Metals Inc.", result["candidates"])
        self.assertIn("Silver Bull Resources", result["candidates"])
        rag.search_news.assert_not_called()

    def test_resolved_company_uses_hybrid_search_with_canonical_name(self):
        rag = MagicMock()
        rag.search_news.return_value = [self._hit("placement closed", 3.2)]
        with patch("mcp_servers.rag_utils.get_rag_manager", return_value=rag):
            result = self.proc._search_news_content("placement", "Outcrop Silver & Gold Corporation", 5)
        rag.search_news.assert_called_once_with(
            "placement", n_results=5, filter_company="Outcrop Silver & Gold Corp.")
        self.assertTrue(result["found"])
        self.assertEqual(result["results"][0]["relevance_score"], 1.0)
        self.assertEqual(result["results"][0]["rerank_score"], 3.2)

    def test_below_threshold_hit_is_not_found(self):
        rag = MagicMock()
        rag.search_news.return_value = [self._hit("forward-looking statements", -11.0,
                                                  below_threshold=True)]
        with patch("mcp_servers.rag_utils.get_rag_manager", return_value=rag):
            result = self.proc._search_news_content("placement terms")
            context = self.proc._get_news_context("placement terms")
        self.assertFalse(result["found"])
        self.assertTrue(result["below_threshold"])
        self.assertEqual(len(result["results"]), 1)
        self.assertFalse(context["success"])


# --------------------------------------------------------------------------
# b77: relevance threshold marks its fallback hit
# --------------------------------------------------------------------------

class RelevanceThresholdTests(TestCase):
    def test_all_below_returns_one_marked_copy(self):
        from mcp_servers.retrieval_enhancements import apply_relevance_threshold
        results = [{"text": "a", "rerank_score": -5.0}, {"text": "b", "rerank_score": -7.0}]
        out = apply_relevance_threshold(results)
        self.assertEqual(out, [{"text": "a", "rerank_score": -5.0, "below_threshold": True}])
        self.assertNotIn("below_threshold", results[0])

    def test_passing_results_are_unmarked(self):
        from mcp_servers.retrieval_enhancements import apply_relevance_threshold
        out = apply_relevance_threshold([{"text": "a", "rerank_score": 1.0},
                                         {"text": "b", "rerank_score": -5.0}])
        self.assertEqual(out, [{"text": "a", "rerank_score": 1.0}])


def _rag_manager():
    from mcp_servers.rag_utils import RAGManager
    return RAGManager.__new__(RAGManager)


class DocumentContextTests(TestCase):
    """b77 in get_context_for_query and b141, the guide ride-along."""

    def setUp(self):
        self.company = _company("Nobel Resources Corp.")
        self.rag = _rag_manager()
        self.doc_hit = {"text": "Recovery was 91%.", "rerank_score": 2.0,
                        "metadata": {"document_title": "Nobel 43-101", "document_date": "2026-01-01"}}
        self.guide_hit = {"text": "A PEA is...", "title": "Reading a PEA", "url": "/guides/pea"}

    def test_below_threshold_hit_is_not_context(self):
        weak = {**self.doc_hit, "rerank_score": -8.0, "below_threshold": True}
        with patch.object(self.rag, "search_documents", return_value=[weak]), \
                patch.object(self.rag, "_safe_search_guides", return_value=[]):
            self.assertEqual(self.rag.get_context_for_query("royalty terms"),
                             "No relevant document content found.")

    def test_no_guides_on_a_fact_question_about_a_company(self):
        with patch.object(self.rag, "search_documents", return_value=[self.doc_hit]), \
                patch.object(self.rag, "_safe_search_guides", return_value=[self.guide_hit]) as guides:
            context = self.rag.get_context_for_query("what was the gold recovery", company="Nobel Resources")
        guides.assert_not_called()
        self.assertNotIn("Guide", context)

    def test_guides_on_educational_or_unscoped_questions(self):
        with patch.object(self.rag, "search_documents", return_value=[self.doc_hit]), \
                patch.object(self.rag, "_safe_search_guides", return_value=[self.guide_hit]) as guides:
            self.rag.get_context_for_query("how do I read the resource table", company="Nobel Resources")
            self.rag.get_context_for_query("what was the gold recovery")
        self.assertEqual(guides.call_count, 2)


class DocumentSearchToolTests(TestCase):
    """b140 and b77 in search_documents."""

    def _server(self, hits):
        from mcp_servers.document_search import DocumentSearchServer
        server = DocumentSearchServer()
        server._rag_manager = MagicMock()
        server._rag_manager.search_documents.return_value = hits
        return server

    def _hit(self, **kw):
        return {"text": "t", "metadata": {"document_title": "R", "document_date": "2026-01-01",
                                          "company": "C", "document_type": "ni43101",
                                          "document_id": 1}, **kw}

    def test_scores(self):
        result = self._server([
            self._hit(distance=0.0, rerank_score=4.21234),
            self._hit(distance=None, rerank_score=1.5),
        ])._search_documents("q")
        self.assertTrue(result["found"])
        self.assertEqual(result["results"][0]["relevance_score"], 1.0)
        self.assertEqual(result["results"][0]["rerank_score"], 4.212)
        self.assertIsNone(result["results"][1]["relevance_score"])
        self.assertEqual(result["results"][1]["rerank_score"], 1.5)

    def test_below_threshold_is_not_found(self):
        result = self._server([self._hit(distance=0.4, rerank_score=-9.0,
                                         below_threshold=True)])._search_documents("q")
        self.assertFalse(result["found"])
        self.assertEqual(len(result["results"]), 1)


# --------------------------------------------------------------------------
# b142 / b143: report and financial-statement search
# --------------------------------------------------------------------------

class ReportsVectorSearchTests(TestCase):
    def setUp(self):
        from core.models import Document
        from mcp_servers.ni43101_reports import NI43101ReportsServer
        self.company = _company("Nobel Resources Corp.")
        self.doc = Document.objects.create(company=self.company, title="Nobel PEA",
                                           document_type="ni43101", file_url="https://x/a.pdf")
        self.server = NI43101ReportsServer()
        self.server._rag_manager = MagicMock()

    def _cand(self, score, idx):
        return {"text": f"passage {idx}", "rerank_score": score, "distance": 0.3,
                "metadata": {"document_id": self.doc.id, "chunk_index": idx}}

    def test_threshold_shortened_page_still_widens(self):
        # Full pages (fetch_n candidates) where the threshold keeps only one.
        def search(query, n_results, filter_company, threshold):
            self.assertFalse(threshold)
            return [self._cand(1.0 if i == 0 else -5.0, i) for i in range(n_results)]
        self.server._rag_manager.search_documents.side_effect = search
        result = self.server._vector_search({"query": "recovery", "max_results": 5})
        self.assertEqual(self.server._rag_manager.search_documents.call_count, 2)
        self.assertTrue(result["found"])
        self.assertEqual(result["total_results"], 1)

    def test_all_below_threshold_is_not_found(self):
        self.server._rag_manager.search_documents.return_value = [self._cand(-6.0, 0)]
        result = self.server._vector_search({"query": "royalty", "max_results": 5})
        self.assertFalse(result["found"])
        self.assertTrue(result["results"][0]["below_threshold"])

    def test_financials_search_reranks_and_thresholds(self):
        from core.models import Document, FinancialDocument
        doc = Document.objects.create(company=self.company, title="FY2025 statements",
                                      document_type="financial_stmt", file_url="https://x/fs.pdf")
        FinancialDocument.objects.create(company=self.company, document=doc, doc_kind="annual_fs",
                                         source_url="https://x/fs.pdf",
                                         canonical_url="https://x/fs.pdf", status="processed")
        meta = {"document_id": doc.id, "doc_kind": "annual_fs", "chunk_index": 0}
        self.server._rag_manager.collection.query.return_value = {
            "documents": [["cash table", "audit opinion"]],
            "metadatas": [[meta, {**meta, "chunk_index": 1}]],
            "distances": [[0.2, 0.3]],
        }
        with patch("mcp_servers.retrieval_enhancements._get_cross_encoder",
                   return_value=_FakeEncoder({"cash": 2.5, "audit": -6.0})):
            hit = self.server._financials_search({"query": "cash at year end"})
        self.assertTrue(hit["found"])
        texts = [r["text"] for r in hit["results"]]
        # Since 2026-10-24 the text is quoted as a <source url= title=> block
        # (data_filter.source_block) so the model reads it as third-party
        # material; the chunk itself is the line between the tags.
        self.assertEqual(len(texts), 1)
        self.assertTrue(texts[0].startswith('<source url="https://x/fs.pdf"'), texts[0])
        self.assertEqual(texts[0].split("\n")[1], "cash table")
        with patch("mcp_servers.retrieval_enhancements._get_cross_encoder",
                   return_value=_FakeEncoder({}, default=-8.0)):
            miss = self.server._financials_search({"query": "royalty buyback"})
        self.assertFalse(miss["found"])
        self.assertTrue(miss["below_threshold"])


class CompanyScreenerTests(TestCase):
    def test_rerank_and_below_threshold(self):
        from mcp_servers.mining_data import MiningDataServer
        server = MiningDataServer()
        collection = MagicMock()
        collection.query.return_value = {
            "documents": [["lithium brine in the Argentine puna", "gold in Nevada"]],
            "metadatas": [[{"company_name": "Brine Co", "company_id": 1},
                           {"company_name": "Nevada Co", "company_id": 2}]],
            "distances": [[1.4, 1.2]],
        }
        client = MagicMock()
        client.get_collection.return_value = collection
        with patch("chromadb.HttpClient", return_value=client), \
                patch("mcp_servers.embeddings.get_embedding_function"):
            with patch("mcp_servers.retrieval_enhancements._get_cross_encoder",
                       return_value=_FakeEncoder({"lithium": 3.0, "Nevada": -7.0})):
                hit = server._find_companies_by_description("lithium brine Argentina", 5)
            with patch("mcp_servers.retrieval_enhancements._get_cross_encoder",
                       return_value=_FakeEncoder({}, default=-9.0)):
                miss = server._find_companies_by_description("uranium in Namibia", 5)
        self.assertEqual(collection.query.call_args.kwargs["n_results"], 10)
        self.assertTrue(hit["found"])
        self.assertEqual([m["company"] for m in hit["results"]], ["Brine Co"])
        self.assertEqual(hit["results"][0]["relevance_score"], -0.4)
        self.assertFalse(miss["found"])


# --------------------------------------------------------------------------
# b145 / b144: news keyword tools
# --------------------------------------------------------------------------

class NewsKeywordToolTests(TestCase):
    def setUp(self):
        self.company = _company("Aston Bay Holdings")
        _release(self.company, "Aston Bay Files PEA for Storm", release_date=date.today(),
                 url="https://example.com/a")
        _release(self.company, "Aston Bay Stakes Peak Claims", release_date=date.today(),
                 url="https://example.com/b")
        _release(self.company, "Aston Bay Closes Placement", release_date=date.today(),
                 summary="Proceeds fund drilling at Storm.", url="https://example.com/c")
        _release(self.company, "Aston Bay Drills 12 m of Copper", release_date=date.today(),
                 url="https://example.com/d")

    def _server(self):
        from mcp_servers.news_release_server import NewsReleaseServer
        return NewsReleaseServer()

    def test_whole_word_match(self):
        result = self._server()._search_news_all_companies({"keyword": "PEA", "days_back": 7})
        self.assertEqual([r["title"] for r in result["results"]], ["Aston Bay Files PEA for Storm"])

    def test_word_endings_and_matched_in(self):
        result = self._server()._search_news_all_companies({"keyword": "drill", "days_back": 7})
        matched = {r["title"]: r["matched_in"] for r in result["results"]}
        self.assertEqual(matched, {"Aston Bay Drills 12 m of Copper": "title",
                                   "Aston Bay Closes Placement": "summary"})

    def test_per_company_search_and_ambiguous_name(self):
        _company("Aston Minerals Ltd.")
        server = self._server()
        found = server._search_news({"company_name": "Aston Bay", "keyword": "pea"})
        self.assertEqual(found["count"], 1)
        ambiguous = server._get_latest_news({"company_name": "Aston"})
        self.assertIn("candidates", ambiguous)
        self.assertEqual(len(ambiguous["candidates"]), 2)


# --------------------------------------------------------------------------
# b79: result filter keeps up to 30 rows
# --------------------------------------------------------------------------

class ToolResultFilterTests(TestCase):
    def test_long_list_keeps_thirty_rows(self):
        from claude_integration.client_optimized import OptimizedClaudeClient
        client = OptimizedClaudeClient.__new__(OptimizedClaudeClient)
        client.company_id = None
        client.user_tier = "explorer"  # read by the tier gate (mcp_servers/tool_gates.py)
        client._result_cache = {}
        client._used_tools = set()
        rows = [{"company": f"Co {i}", "title": "x" * 300, "summary": "y" * 500} for i in range(49)]
        with patch.object(client, "_execute_tool", return_value={"results": rows}):
            result = client._route_tool_call("search_news_all_companies", {"keyword": "placement"})
        kept = result["results"]
        self.assertIsInstance(kept, list)
        self.assertEqual(len([r for r in kept if "company" in r]), 30)
        self.assertEqual(kept[-1], {"_truncated": True, "omitted_count": 19})


class MojibakeRepairTests(TestCase):
    def test_wrong_charset_is_undone_and_clean_text_untouched(self):
        from mcp_servers.news_content_processor import NewsContentProcessor as P
        good = "STLLR Gold Intersects 13.00 g/t Au over 22.75 m — “the best hole yet”, said the CEO. Café naïve."
        broken = good.encode("utf-8").decode("latin-1")
        self.assertIn("â\u0080\u009c", broken)
        self.assertEqual(P.fix_mojibake(broken), good)
        self.assertEqual(P.fix_mojibake(good), good)
        # cp1252-read pages carry euro-range characters in the pairs. (A
        # closing curly quote is byte 0x9D, which cp1252 has no character
        # for, so the fixture uses marks that round-trip.)
        good_cp = "Au over 22.75 m \u2014 \u201cbest\u2019 hole, Caf\u00e9 \u2022 2026"
        broken_cp = good_cp.encode("utf-8").decode("cp1252")
        self.assertIn("\u00e2\u20ac", broken_cp)
        self.assertEqual(P.fix_mojibake(broken_cp), good_cp)
        # The sanitiser applies it, so a stored body and its chunks are clean,
        # and the binary gate no longer sees C1 characters.
        proc = P()
        self.assertEqual(proc._sanitize_text(broken), good)
        self.assertFalse(P.looks_binary(proc._sanitize_text(broken * 40)))
        # A French accent that is real, not mojibake, survives.
        self.assertEqual(P.fix_mojibake("Québec, Val-d'Or"), "Québec, Val-d'Or")

