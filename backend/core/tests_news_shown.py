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


@override_settings(CACHES=LOCMEM)
class ShownBeyondTheListsTests(ShownReleasesTests):
    """The same rule where readers see releases outside the public lists
    (2026-12-03): the dashboard briefing and its 'since last visit' count, the
    alerts digest (and so the Friday Snapshot's watchlist block), the weekly
    report's release lists, and Socrates' keyword search and dossier."""

    def setUp(self):
        super().setUp()
        NewsRelease.objects.filter(company=self.company).update(is_material=True)
        self.shown_titles = {self.real.title, self.closing.title}

    def test_the_briefing(self):
        from core.views.dashboard import build_briefing
        data = build_briefing(None, companies=[self.company], watchlist_name='Sample', use_ai=False)
        titles = {n['title'] for block in data['companies'] for n in block['news']}
        self.assertEqual(titles, self.shown_titles)

    def test_the_alerts_digest(self):
        from django.contrib.auth import get_user_model
        from django.utils import timezone

        from core.models import Watchlist
        from core.tasks_alerts import collect_alerts
        user = get_user_model().objects.create_user(username='reader', email='r@x.test', password='x' * 14)
        Watchlist.objects.create(user=user, name='Mine', is_default=True).companies.add(self.company)
        now = timezone.now()
        digest = collect_alerts(user, now - timedelta(hours=24), now + timedelta(minutes=1), today_et(),
                                prefs={'news': True, 'financings': False, 'insiders': False, 'documents': False,
                                       'price_move_pct': None})
        self.assertEqual({n['title'] for n in digest['companies'][0]['news']}, self.shown_titles)

    def test_the_weekly_report(self):
        from core.reports.weekly_industry import get_material_releases
        rows = get_material_releases(today_et() + timedelta(days=1))
        self.assertEqual({r['release_id'] for r in rows}, {self.real.id, self.closing.id})

    def test_socrates_keyword_search_and_dossier(self):
        from mcp_servers.socrates_tools import SocratesToolsServer
        srv = SocratesToolsServer()
        found = srv.execute_tool('news_search', {'company': 'Test Uranium', 'keyword': 'Uranium',
                                                 'mode': 'keyword', 'fetch_missing': False})
        self.assertNotIn('Uranium Spotlight Briefing', str(found))
        self.assertIn('Intersects 12.1% U3O8', str(found))
        dossier = srv.execute_tool('company_dossier', {'company': 'Test Uranium'})
        self.assertEqual({r['title'] for r in dossier['latest_releases']}, self.shown_titles)
        self.assertEqual(dossier['releases_on_file'], 2)
