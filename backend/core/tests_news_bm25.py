"""The keyword arm of the news retriever finds old chunks through the
full-text index instead of scoring only the 2,000 newest."""

from django.test import TestCase

from core.models import Company, NewsChunk
from mcp_servers.retrieval_enhancements import _fts_terms, _has_fts_index, bm25_search_postgres


class FtsTermsTests(TestCase):
    def test_terms_drop_question_words_and_keep_names(self):
        self.assertEqual(_fts_terms("how many financings has David Harquail been involved with"),
                         ["many", "financings", "david", "harquail", "involved"])
        self.assertEqual(_fts_terms("what did they say about the news"), [])
        self.assertTrue(_has_fts_index(NewsChunk))


class Bm25CandidateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.gt = Company.objects.create(name="Gold Terra Resource Corp.", is_active=True, status="public")
        cls.other = Company.objects.create(name="Other Corp.", is_active=True, status="public")
        rows = [NewsChunk(company=cls.gt, content_type="news_release", chunk_index=0, token_count=20,
                          source_title="Gold Terra LIFE offering",
                          text="The offering includes significant participation from strategic shareholder David Harquail.")]
        for i in range(2100):
            rows.append(NewsChunk(company=cls.other, content_type="news_release", chunk_index=i, token_count=20,
                                  source_title=f"Drill release {i}",
                                  text=f"Drill hole {i} returned 1.2 g/t gold over 10 metres at the project."))
        NewsChunk.objects.bulk_create(rows)
        cls.old = NewsChunk.objects.order_by("id").first()

    def test_an_old_chunk_is_found_by_name_without_a_company_filter(self):
        hits = bm25_search_postgres("David Harquail", NewsChunk, top_k=5)
        self.assertEqual([h["id"] for h in hits][:1], [self.old.id])

    def test_the_company_filter_still_narrows(self):
        hits = bm25_search_postgres("David Harquail", NewsChunk, top_k=5, filter_company_id=self.other.id)
        self.assertNotIn(self.old.id, [h["id"] for h in hits])

    def test_a_query_of_stop_words_keeps_the_newest_window(self):
        hits = bm25_search_postgres("what did they say", NewsChunk, top_k=5)
        self.assertEqual(len(hits), 5)
        self.assertNotIn(self.old.id, [h["id"] for h in hits])
