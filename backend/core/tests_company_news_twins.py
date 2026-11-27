"""
CompanyNews is retired (2026-11-26): nothing writes or embeds it.

Onboarding and the history scrape wrote both tables and the news embedder
chunked both, so 9,935 releases were embedded twice (68,979 chunks). Each
copy had its own chunk ids, so news search kept both. CompanyNews.release_twin
stays for the data move that took the rows found only there into NewsRelease.
"""
from datetime import timedelta
from unittest.mock import AsyncMock, patch

from django.test import TestCase
from django.utils import timezone

from core.models import Company, CompanyNews, NewsRelease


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


class NothingReadsCompanyNewsTests(TestCase):
    """A CompanyNews row with no NewsRelease twin, recent and without chunks:
    before the retirement every one of these paths picked it up."""

    def setUp(self):
        self.company = _company()
        self.day = timezone.localdate()
        self.cn = _news(self.company, 'Harfang Closes Flow-Through Private Placement of $2,000,000',
                        'https://harfang.ca/news/2026/closes-placement', self.day)

    def test_processor_never_embeds_a_company_news_row(self):
        proc = _processor()
        with patch.object(proc, '_process_news_item', return_value=0) as item:
            proc._process_company_news(self.company.name, limit=10)
        self.assertNotIn('company_news', [c.kwargs['content_type'] for c in item.call_args_list])

    def test_nightly_task_does_not_count_it_as_pending(self):
        from core.tasks import embed_recent_news_for_rag_task
        result = embed_recent_news_for_rag_task.apply(kwargs={'dry_run': True}).get()
        self.assertEqual(result['companies_pending'], 0)

    def test_backfill_does_not_count_it_as_pending(self):
        from core.management.commands.backfill_news_embeddings import Command
        self.assertEqual(Command._pending_by_company(self.day - timedelta(days=30)), {})

    def test_management_scraper_reads_release_addresses_from_news_release_only(self):
        from core.tasks_management import _release_urls
        _release(self.company, 'Harfang Drills 5.2 g/t Gold over 12 Metres at Lake Ewart',
                 'https://harfang.ca/news/2026/drills-5-2', self.day)
        self.assertEqual(_release_urls(self.company), ['https://harfang.ca/news/2026/drills-5-2'])


class NothingWritesCompanyNewsTests(TestCase):
    def test_daily_scrape_writes_none(self):
        from core.tasks import scrape_single_company_news_task
        company = _company()
        company.website = 'https://harfang.ca'
        company.save(update_fields=['website'])
        items = [{'title': 'Harfang Drills 5.2 g/t Gold over 12 Metres at Lake Ewart',
                  'url': 'https://harfang.ca/news/2026/drills-5-2', 'date': timezone.localdate().isoformat()}]
        with patch('core.tasks.crawl_news_releases', new=AsyncMock(return_value=(items, None))), \
                patch('core.tasks._maybe_flag_financing'), patch('core.tasks._maybe_flag_report'), \
                patch('core.tasks_news_bodies.enqueue_body_fetch'), \
                patch('core.release_type_decisions.classify_created_release', return_value=None):
            scrape_single_company_news_task(company.id)
        self.assertTrue(NewsRelease.objects.filter(company=company).exists())
        self.assertFalse(CompanyNews.objects.exists())
