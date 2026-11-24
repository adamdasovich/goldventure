"""
The two scrape tasks leave a bilingual site's French twin of a release out
(core/tasks.py, core/news_language.py). The function and the
store_news_releases path were tested on 2026-11-17
(core/tests_changes_2026_11_17.py); the skips inside the two task loops,
which is where the daily crawl and the 48-month scrape store, were not.
"""

from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import Company, NewsRelease

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                      'LOCATION': 'tests-scrape-french-skip'}}


def _items():
    day = (timezone.now() - timedelta(days=3)).date().isoformat()
    return [
        {'title': 'Niobay Announces the Appointment of a New Director to its Board',
         'url': 'https://niobay.test/en/news/director', 'date': day},
        {'title': 'NioBay annonce la nomination d’un nouveau membre à son conseil',
         'url': 'https://niobay.test/fr/nouvelles/administrateur', 'date': day},
    ]


@override_settings(CACHES=LOCMEM)
class ScrapeTaskFrenchSkipTests(TestCase):
    def setUp(self):
        cache.clear()
        self.company = Company.objects.create(name='Niobay Metals Inc.', is_active=True, status='public',
                                              website='https://niobay.test/')

    def _run(self, task):
        async def crawl(*args, **kwargs):
            return _items(), 'https://niobay.test/en/news/'

        with mock.patch('core.tasks.crawl_news_releases', side_effect=crawl), \
                mock.patch('core.release_type_decisions.classify_created_release', return_value=None), \
                mock.patch('core.tasks_news_bodies.enqueue_body_fetch', return_value=None):
            task.apply(args=[self.company.id]).get()
        return list(NewsRelease.objects.filter(company=self.company).values_list('url', flat=True))

    def test_the_48_month_scrape_stores_the_english_version_only(self):
        from core.tasks import scrape_company_news_task
        self.assertEqual(self._run(scrape_company_news_task), ['https://niobay.test/en/news/director'])

    def test_the_daily_crawl_stores_the_english_version_only(self):
        from core.tasks import scrape_single_company_news_task
        self.assertEqual(self._run(scrape_single_company_news_task), ['https://niobay.test/en/news/director'])
