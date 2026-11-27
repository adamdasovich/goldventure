"""
fts_query (mcp_servers/retrieval_enhancements.py) and the news search's
match cap (``total_matches_capped`` in socrates_tools._news_search).

Both had no direct test since 2026-10-31 (BACKLOG): fts_query builds the
tsquery for the three keyword searches, and the cap needed more than 1,000
matching rows to trip. Here the cap is lowered for the test instead.
"""

from datetime import date, timedelta
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase

from core.models import Company, NewsRelease
from core.tests_socrates_tools import _SyncExecutor
from mcp_servers.retrieval_enhancements import fts_query
from mcp_servers.socrates_tools import SocratesToolsServer


class FtsQueryArgumentTests(SimpleTestCase):
    def test_no_terms_is_none(self):
        self.assertIsNone(fts_query([]))
        self.assertIsNone(fts_query([], op='|'))

    def test_an_unknown_operator_is_refused(self):
        with self.assertRaises(ValueError):
            fts_query(['gold'], op='xor')


class FtsQueryMatchTests(TestCase):
    """Against the stored generated column the searches filter on
    (NewsRelease.search_vector: full_text, english config)."""

    @classmethod
    def setUpTestData(cls):
        co = Company.objects.create(name='Acme Gold Corp.', is_active=True, status='public')
        today = date.today()

        def rel(n, text):
            return NewsRelease.objects.create(
                company=co, title=f'Release {n}', url=f'https://acme.example/r{n}',
                release_date=today - timedelta(days=n), full_text=text)

        cls.drill_gold = rel(1, 'Drilling at the gold project intersected high-grade gold.')
        cls.gold_only = rel(2, 'The gold project closed a financing.')
        cls.drill_copper = rel(3, 'Copper drilling results from the north zone.')

    def ids(self, terms, op):
        return set(NewsRelease.objects.filter(search_vector=fts_query(terms, op=op))
                   .values_list('id', flat=True))

    def test_and_needs_every_term(self):
        self.assertEqual(self.ids(['drilling', 'gold'], '&'), {self.drill_gold.id})

    def test_or_takes_any_term(self):
        self.assertEqual(self.ids(['gold', 'copper'], '|'),
                         {self.drill_gold.id, self.gold_only.id, self.drill_copper.id})

    def test_words_are_spelled_out_as_and_or(self):
        self.assertEqual(self.ids(['drilling', 'gold'], 'and'), self.ids(['drilling', 'gold'], '&'))
        self.assertEqual(self.ids(['gold', 'copper'], 'OR'), self.ids(['gold', 'copper'], '|'))

    def test_terms_are_stemmed_by_the_english_config(self):
        # "drill" matches "Drilling" and "drilling": both stem to drill.
        self.assertEqual(self.ids(['drill'], '&'), {self.drill_gold.id, self.drill_copper.id})

    def test_one_term(self):
        self.assertEqual(self.ids(['copper'], '&'), {self.drill_copper.id})


class NewsSearchCapTests(TestCase):
    """total_matches is exact up to MAX_COUNTED_MATCHES, then reads the cap
    with total_matches_capped and a hint to narrow the search."""

    @classmethod
    def setUpTestData(cls):
        cache.clear()
        co = Company.objects.create(name='Acme Gold Corp.', ticker_symbol='ACG', exchange='tsxv',
                                    is_active=True, status='public')
        today = date.today()
        for n in range(3):
            NewsRelease.objects.create(
                company=co, title=f'Tantalum update {n}', url=f'https://acme.example/t{n}',
                release_date=today - timedelta(days=n),
                full_text='The tantalum zone was extended along strike. ' * 5)

    def setUp(self):
        patcher = mock.patch('mcp_servers.socrates_tools.ThreadPoolExecutor', _SyncExecutor)
        patcher.start()
        self.addCleanup(patcher.stop)

    def search(self, cap):
        with mock.patch('mcp_servers.socrates_tools.MAX_COUNTED_MATCHES', cap):
            return SocratesToolsServer().execute_tool(
                'news_search', {'keyword': 'tantalum', 'fetch_missing': False})

    def test_more_matches_than_the_cap(self):
        r = self.search(2)
        self.assertEqual(r['total_matches'], 2)
        self.assertTrue(r['total_matches_capped'])
        self.assertIn('More than 2 releases match', r['hint'])

    def test_matches_at_the_cap_are_exact(self):
        r = self.search(3)
        self.assertEqual(r['total_matches'], 3)
        self.assertNotIn('total_matches_capped', r)
        self.assertNotIn('More than', r['hint'])
        self.assertEqual(r['returned'], 3)
