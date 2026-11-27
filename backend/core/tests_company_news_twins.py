"""
A CompanyNews row whose release is also a NewsRelease is not embedded
(CompanyNews.release_twin, 2026-11-26).

Onboarding and the history scrape write both tables and the news embedder
chunked both, so 9,935 releases were embedded twice (68,979 chunks). Each
copy has its own chunk ids, so news search kept both.
"""
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from core.models import Company, CompanyNews, NewsChunk, NewsRelease


def _company(name='Harfang Exploration Inc.'):
    return Company.objects.create(name=name, status='public', is_active=True)


def _release(company, title, url, day):
    return NewsRelease.objects.create(company=company, title=title, url=url, release_date=day,
                                      release_type='other')


def _news(company, title, url, day):
    return CompanyNews.objects.create(company=company, title=title, source_url=url, publication_date=day)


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


class ReleaseTwinTests(TestCase):
    def setUp(self):
        self.company = _company()
        self.day = timezone.localdate()
        self.release = _release(self.company, 'Harfang Drills 5.2 g/t Gold over 12 Metres at Lake Ewart',
                                'https://harfang.ca/news/2026/drills-5-2', self.day)

    def test_same_address_is_the_twin(self):
        cn = _news(self.company, 'Harfang Drills 5.2 g/t Gold', 'https://harfang.ca/news/2026/drills-5-2', self.day)
        self.assertEqual(cn.release_twin(), self.release)

    def test_same_headline_within_three_days_at_another_address_is_the_twin(self):
        cn = _news(self.company, 'Harfang Drills 5.2 g/t Gold over 12 Metres at Lake Ewart',
                   'https://harfang.ca/wp-content/uploads/2026/drills.pdf', self.day + timedelta(days=2))
        self.assertEqual(cn.release_twin(), self.release)

    def test_another_release_has_no_twin(self):
        cn = _news(self.company, 'Harfang Closes Flow-Through Private Placement of $2,000,000',
                   'https://harfang.ca/news/2026/closes-placement', self.day)
        self.assertIsNone(cn.release_twin())

    def test_another_companys_release_is_not_a_twin(self):
        other = _company('Koryx Copper Inc.')
        cn = _news(other, 'Harfang Drills 5.2 g/t Gold over 12 Metres at Lake Ewart',
                   'https://harfang.ca/news/2026/drills-5-2', self.day)
        self.assertIsNone(cn.release_twin())


class EmbedderSkipsTwinsTests(TestCase):
    def setUp(self):
        self.company = _company()
        self.day = timezone.localdate()
        self.release = _release(self.company, 'Harfang Drills 5.2 g/t Gold over 12 Metres at Lake Ewart',
                                'https://harfang.ca/news/2026/drills-5-2', self.day)
        NewsChunk.objects.create(news_release=self.release, company=self.company, content_type='news_release',
                                 chunk_index=0, text='chunk', token_count=1,
                                 chroma_id=f'news_release_{self.release.id}_chunk_0')
        self.twin = _news(self.company, 'Harfang Drills 5.2 g/t Gold', 'https://harfang.ca/news/2026/drills-5-2',
                          self.day)

    def test_processor_embeds_the_orphan_and_not_the_twin(self):
        orphan = _news(self.company, 'Harfang Closes Flow-Through Private Placement of $2,000,000',
                       'https://harfang.ca/news/2026/closes-placement', self.day)
        proc = _processor()
        with patch.object(proc, '_process_news_item', return_value=0) as item:
            proc._process_company_news(self.company.name, limit=10)
        seen = [(c.kwargs['content_type'], c.kwargs['source_id']) for c in item.call_args_list]
        self.assertIn(('company_news', orphan.id), seen)
        self.assertNotIn(('company_news', self.twin.id), seen)

    def test_nightly_task_does_not_count_a_twin_as_pending(self):
        from core.tasks import embed_recent_news_for_rag_task
        result = embed_recent_news_for_rag_task.apply(kwargs={'dry_run': True}).get()
        self.assertEqual(result['companies_pending'], 0)
        _news(self.company, 'Harfang Closes Flow-Through Private Placement of $2,000,000',
              'https://harfang.ca/news/2026/closes-placement', self.day)
        result = embed_recent_news_for_rag_task.apply(kwargs={'dry_run': True}).get()
        self.assertEqual(result['companies_pending'], 1)

    def test_backfill_does_not_count_a_twin_as_pending(self):
        from core.management.commands.backfill_news_embeddings import Command
        cutoff = self.day - timedelta(days=30)
        self.assertEqual(Command._pending_by_company(cutoff), {})
        _news(self.company, 'Harfang Closes Flow-Through Private Placement of $2,000,000',
              'https://harfang.ca/news/2026/closes-placement', self.day)
        self.assertEqual(Command._pending_by_company(cutoff), {self.company.id: 1})
