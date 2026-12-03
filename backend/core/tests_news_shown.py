"""
Rows the body fetch judged not a release stay off the public news lists
(NewsRelease.shown_q, 2026-12-03).

A row whose every source was judged not a release (`body_status`
'rejected') keeps its place in the table, which is what keeps the address
known to the daily crawl, and had stayed on the company's news tab, its
archive page and /news with its text cleared: 98 at active companies on
2026-12-03 (Purepoint's weekly uranium commentary, interviews, webcasts, a
LIFE offering document). A financing's own release whose text was refused
still shows (Osisko Development's notes closing, behind round #616).
"""

from datetime import timedelta

from django.core.cache import cache
from django.db.models import Count
from django.test import RequestFactory, TestCase, override_settings

from core.models import Company, NewsRelease, NewsReleaseFlag
from core.trading_calendar import today_et
from core.views.company_news import company_news_archive, company_news_releases, news_release_feed

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'news-shown'}}


@override_settings(CACHES=LOCMEM)
class ShownReleasesTests(TestCase):
    def setUp(self):
        cache.clear()
        self.factory = RequestFactory()
        self.company = Company.objects.create(name='Test Uranium Corp', status='public', ticker_symbol='TUC',
                                              exchange='TSXV', website='https://testuranium.com', is_active=True)
        day = today_et() - timedelta(days=2)

        def release(slug, title, release_type='other', body_status='stored'):
            return NewsRelease.objects.create(
                company=self.company, title=title, url=f'https://testuranium.com/{slug}',
                release_date=day, release_type=release_type, body_status=body_status)

        self.real = release('news/drill-results', 'Test Uranium Intersects 12.1% U3O8 Over 4.5 Metres')
        self.blog = release('uranium-spotlight-briefing-12', 'Uranium Spotlight Briefing: Week of November 30',
                            body_status='rejected')
        self.closing = release('news/closes-notes', 'Test Uranium Closes US$225 Million Convertible Notes',
                               release_type='financing', body_status='rejected')
        NewsReleaseFlag.objects.create(news_release=self.closing, status='reviewed_financing')
        self.webcast = release('media/webcast', 'MRE Update Webcast', release_type='financing',
                               body_status='rejected')
        NewsReleaseFlag.objects.create(news_release=self.webcast, status='reviewed_false_positive')

    def ids(self, rows):
        return {r['id'] for r in rows}

    def test_the_news_tab_leaves_out_a_rejected_row(self):
        request = self.factory.get(f'/api/companies/{self.company.id}/news-releases/')
        data = company_news_releases(request, self.company.id).data
        self.assertEqual(self.ids(data['non_financial']), {self.real.id, self.closing.id})
        self.assertEqual(self.ids(data['financial']), {self.closing.id})

    def test_the_archive_leaves_out_a_rejected_row(self):
        request = self.factory.get(f'/api/companies/{self.company.id}/news-archive/')
        data = company_news_archive(request, self.company.id).data
        self.assertEqual(self.ids(data['releases']), {self.real.id, self.closing.id})
        self.assertEqual(data['count'], 2)

    def test_the_cross_company_feed_leaves_out_a_rejected_row(self):
        data = news_release_feed(self.factory.get('/api/news/releases/?days=7')).data
        self.assertEqual(self.ids(data['releases']), {self.real.id, self.closing.id})

    def test_the_rule_as_a_queryset(self):
        shown = set(NewsRelease.objects.filter(NewsRelease.shown_q(), company=self.company)
                    .values_list('id', flat=True))
        self.assertEqual(shown, {self.real.id, self.closing.id})
        counted = Company.objects.filter(id=self.company.id).annotate(
            n=Count('news_releases', filter=NewsRelease.shown_q('news_releases__'), distinct=True))
        self.assertEqual(counted.get().n, 2)
