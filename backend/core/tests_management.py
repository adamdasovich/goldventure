"""
Management tab and Financial Statements tab (core/tasks_management.py,
core/management_extraction.py, mcp_servers/management_scraper.py,
core/views/company_tabs.py). No network and no Claude: the crawl and the
call are patched where refresh_company reaches them.
"""

from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from core.management_extraction import (
    apply_people, clean_credentials, clean_people, clean_title, plausible_name,
)
from core.models import (
    Company, CompanyPerson, FinancialDocument, ManagementScrapeState, NewsRelease,
)
from core.tasks_management import (
    _next_ok, due_states, is_management_news, pipeline_config, refresh_company,
    sweep_management_news,
)
from mcp_servers.management_scraper import RenderedPage, TeamPages, discover_team_links, render_page


class ManagementNewsMatcherTests(SimpleTestCase):
    """Titles from the 90 days of releases to 2026-10-01, plus the review's
    false positives."""

    CHANGES = [
        'Pacifica Silver Announces AGM Results; Appoints New CFO and Director',
        'Snowline Gold Publishes 2025 Sustainability Report and Appoints Site General Manager',
        '55 North Mining Inc. Announces Name Change to “55 North Gold Inc.” and Election of Two New Directors',
        'OceanaGold President and CEO to Retire in Q2 2027',
        'Midland nomme Jean-François Larivière au poste de Vice-Président Exploration',
        'XYZ CFO Steps Down',
        'Rackla Metals Strengthens Board of Directors',
        'Sirios Strengthens its Team with the Appointment of a Vice President, Projects',
        'King Copper Discovery Appoints David Burrows to Technical Advisory Team',
        'Premier American Uranium Announces Board Leadership Transition',
        'Jane Doe Joins XYZ Board of Directors',
        'XYZ Names Jane Doe Chief Financial Officer',
        'XYZ Announces Management Changes',
        'Element 29 Announces Election of Randy Smallwood and George Brack to its Board of Directors',
        # Second review: phrase forms the first matcher missed.
        'Announces Changes to its Board of Directors',
        'Board of Directors Changes',
        'Announces Change in Leadership',
        'Chair Transition',
    ]
    NOT_CHANGES = [
        'Board of Directors Approves Name Change and Share Consolidation',
        'Announces Results of Annual General Meeting and Election of Directors',
        'Strengthens Balance Sheet; CEO Comments on Q3',
        'Joins Russell Microcap Index, says President',
        'Change of Director’s Interest Notice - S.Pazuki',
        'Appoints Market Maker',
        'Appoints Haywood Securities as Financial Advisor',
        'XYZ Retires Convertible Debentures',
        'XYZ Strengthens Balance Sheet with $5M Financing Led by CEO',
        'Annual nomination of directors',
        'XYZ Names New Drill Target, CEO to Present at Conference',
        'XYZ Intersects 3.1 g/t Au over 15 m',
        'Announces Retirement of Convertible Debentures Held by Directors',
        'XYZ Retires $2.5 Million of Notes Held by the CEO',
    ]

    def test_changes(self):
        for title in self.CHANGES:
            with self.subTest(title=title):
                self.assertTrue(is_management_news(title))

    def test_not_changes(self):
        for title in self.NOT_CHANGES:
            with self.subTest(title=title):
                self.assertFalse(is_management_news(title))

    def test_classifier_type_always_counts(self):
        self.assertTrue(is_management_news('Corporate Update', 'management'))


class CleaningTests(SimpleTestCase):
    def test_titles_and_credentials(self):
        self.assertEqual(clean_title('CEO & DIRECTOR'), 'CEO & Director')
        self.assertEqual(clean_title('VP, HEALTH, SAFETY AND ENVIRONMENT'), 'VP, Health, Safety and Environment')
        self.assertEqual(clean_title('Vice President, Exploration'), 'Vice President, Exploration')
        self.assertEqual(clean_credentials('Dr., P.Geo.'), 'P.Geo.')

    def test_names(self):
        for junk in ('Yukon Metals Announces', 'Senior Vice', 'High Potential Assets', 'South America',
                     'Read Bio Manish Grigo 2'):
            self.assertFalse(plausible_name(junk), junk)
        for real in ('Laurence (Laurie) Marsland', 'Gary O’Connor', 'Mary-Lynn Oke', 'Jean-Francois Montreuil'):
            self.assertTrue(plausible_name(real), real)

    def test_clean_people_keeps_only_what_the_page_supports(self):
        page = RenderedPage(
            url='https://x.com/team',
            text='## Management\n[image https://x.com/jane.jpg alt="Jane Doe"]\nJane Doe\nCFO\n'
                 'Jane Doe is a Chartered Professional Accountant with twenty years in mining finance.',
            images={'https://x.com/jane.jpg'},
            linkedin=set(),
        )
        raw = [
            {'full_name': 'Jane Doe', 'credentials': 'Dr.', 'title': 'CFO', 'group': 'management',
             'is_director': False, 'photo_url': 'https://x.com/jane.jpg', 'linkedin_url': 'https://linkedin.com/in/x',
             'biography': 'Jane Doe is a Chartered Professional Accountant with twenty years in mining finance.',
             'page': 1},
            {'full_name': 'John Invented', 'credentials': '', 'title': 'CEO', 'group': 'management',
             'is_director': True, 'photo_url': '', 'linkedin_url': '', 'biography': '', 'page': 1},
            {'full_name': 'Jane Doe', 'credentials': '', 'title': 'CFO and Director', 'group': 'board',
             'is_director': True, 'photo_url': '', 'linkedin_url': '',
             'biography': 'A biography that appears nowhere on the page at all, invented by the model.', 'page': 1},
        ]
        people, dropped = clean_people(raw, [page])
        self.assertEqual([p['full_name'] for p in people], ['Jane Doe'])
        jane = people[0]
        self.assertEqual(jane['group'], 'management')           # management wins the merge
        self.assertTrue(jane['is_director'])                     # OR-ed across both listings
        self.assertEqual(jane['title'], 'CFO and Director')      # the longer title
        self.assertEqual(jane['credentials'], '')                # the honorific is not a credential
        self.assertEqual(jane['photo_url'], 'https://x.com/jane.jpg')
        self.assertEqual(jane['linkedin_url'], '')               # not one of the page's links
        self.assertTrue(jane['biography'].startswith('Jane Doe is a Chartered'))
        self.assertTrue(any('John Invented' in d for d in dropped))


class ScraperTests(SimpleTestCase):
    def test_render_page_markers(self):
        html = ('<html><body><nav><a href="/news">News</a></nav><h2>Board</h2>'
                '<img src="/img/jane.jpg" alt="Jane Doe"><p>Jane Doe, Director</p>'
                '<a href="https://www.linkedin.com/in/janedoe?trk=x">in</a><footer>©</footer></body></html>')
        page = render_page(html, 'https://x.com/about/board/')
        self.assertIn('## Board', page.text)
        self.assertIn('[image https://x.com/img/jane.jpg alt="Jane Doe"]', page.text)
        self.assertIn('[linkedin https://www.linkedin.com/in/janedoe]', page.text)
        self.assertNotIn('News', page.text)
        self.assertEqual(page.images, {'https://x.com/img/jane.jpg'})

    def test_discovery_skips_files_and_false_friends(self):
        html = ('<a href="/about/management-team">Management</a>'
                '<a href="/docs/management-information-circular.pdf">Management</a>'
                '<a href="/investors/mda">Management\'s Discussion</a>'
                '<a href="/corporate">Corporate</a>'
                '<a href="https://other.com/board">Board</a>')
        team, about = discover_team_links(html, 'https://x.com/')
        self.assertEqual(team, ['https://x.com/about/management-team'])
        self.assertEqual(about, ['https://x.com/corporate'])


def _people(*names, title='Director', group='board'):
    return [{'full_name': n, 'credentials': '', 'title': title, 'group': group, 'is_director': True,
             'biography': '', 'photo_url': '', 'linkedin_url': '', 'source_url': 'https://x.com/team'}
            for n in names]


class ApplyPeopleTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Test Gold Corp.', is_active=True, status='public',
                                              website='https://x.com')

    def test_first_read_then_a_change(self):
        first = apply_people(self.company, _people('Ann One', 'Bob Two', 'Cy Three', 'Di Four'))
        self.assertTrue(first['first_read'])
        self.assertEqual(first['created'], 4)
        second = apply_people(self.company, _people('Ann One', 'Bob Two', 'Cy Three', 'Ed Five'))
        self.assertFalse(second['first_read'])
        self.assertEqual((second['created'], second['retired']), (1, 1))
        self.assertFalse(CompanyPerson.objects.get(company=self.company, full_name='Di Four').is_current)
        self.assertEqual(CompanyPerson.displayed(self.company.id).count(), 4)

    def test_suspicious_drop_keeps_the_team(self):
        apply_people(self.company, _people('Ann One', 'Bob Two', 'Cy Three', 'Di Four'))
        held = apply_people(self.company, _people('Ann One'))
        self.assertTrue(held['held'])
        self.assertEqual(CompanyPerson.displayed(self.company.id).count(), 4)

    def test_legacy_rows_are_never_displayed(self):
        CompanyPerson.objects.create(company=self.company, full_name='Yukon Metals Announces', role_type='executive')
        self.assertEqual(CompanyPerson.displayed(self.company.id).count(), 0)


class WatchTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Test Gold Corp.', is_active=True, status='public',
                                              website='https://x.com')
        self.cfg = pipeline_config()

    def test_next_ok_while_watched_and_after(self):
        now = timezone.now()
        state = ManagementScrapeState(company=self.company, watch_until=now + timedelta(days=5))
        self.assertEqual(_next_ok(now, self.cfg, state), now + timedelta(days=self.cfg['WATCH_RECHECK_DAYS']))
        state.watch_until = now - timedelta(hours=1)
        nxt = _next_ok(now, self.cfg, state)
        self.assertIsNone(state.watch_until)
        self.assertGreaterEqual(nxt, now + timedelta(days=self.cfg['RECHECK_DAYS']))

    def _read(self, names, text):
        page = RenderedPage(url='https://x.com/team', text=text, images=set(), linkedin=set(), role_hits=9)

        async def crawl(website, override=''):
            return TeamPages(pages=[page], pages_fetched=1, reached_site=True)

        raw = [dict(p, page=1) for p in _people(*names)]
        usage = {'model': 'claude-sonnet-5-5', 'input_tokens': 100, 'output_tokens': 50}
        with mock.patch('mcp_servers.management_scraper.gather_team_pages', crawl), \
                mock.patch('core.management_extraction.call_claude', return_value=(raw, usage)):
            return refresh_company(self.company, force=True)

    def test_first_read_does_not_end_the_watch_a_later_change_does(self):
        watch_end = timezone.now() + timedelta(days=10)
        ManagementScrapeState.objects.create(company=self.company, watch_until=watch_end)
        names = ['Ann One', 'Bob Two', 'Cy Three']
        self._read(names, '\n'.join(f'{n}\nDirector' for n in names))
        state = ManagementScrapeState.objects.get(company=self.company)
        self.assertEqual(state.watch_until, watch_end)
        self.assertLess(state.next_crawl_at, timezone.now() + timedelta(days=3))

        names = ['Ann One', 'Bob Two', 'Cy Three', 'Ed Five']
        self._read(names, '\n'.join(f'{n}\nDirector' for n in names))
        state.refresh_from_db()
        self.assertIsNone(state.watch_until)
        self.assertGreater(state.next_crawl_at, timezone.now() + timedelta(days=20))

    def test_a_read_keeps_edits_made_while_it_ran(self):
        state = ManagementScrapeState.objects.create(company=self.company)
        page = RenderedPage(url='https://x.com/team', text='Ann One\nDirector\nBob Two\nDirector',
                            images=set(), linkedin=set(), role_hits=9)
        later = timezone.now() + timedelta(days=12)

        async def crawl(website, override=''):
            return TeamPages(pages=[page], pages_fetched=1, reached_site=True)

        raw = [dict(p, page=1) for p in _people('Ann One', 'Bob Two')]
        usage = {'model': 'claude-sonnet-5-5', 'input_tokens': 100, 'output_tokens': 50}

        def claude(*args, **kwargs):
            # An admin sets the override, and the news sweep a watch, while
            # the read is between loading the state and saving it.
            ManagementScrapeState.objects.filter(pk=state.pk).update(
                team_url_override='https://x.com/our-team', watch_until=later)
            return raw, usage

        with mock.patch('mcp_servers.management_scraper.gather_team_pages', crawl), \
                mock.patch('core.management_extraction.call_claude', side_effect=claude):
            refresh_company(self.company, force=True)
        state.refresh_from_db()
        self.assertEqual(state.team_url_override, 'https://x.com/our-team')
        self.assertEqual(state.watch_until, later)
        self.assertEqual(state.status, 'ok')


class SweepTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Test Gold Corp.', is_active=True, status='public',
                                              website='https://x.com')
        self.other = Company.objects.create(name='Other Silver Ltd.', is_active=True, status='public',
                                            website='https://y.com')
        self.today = timezone.localdate()

    def _release(self, company, title, days_ago, release_type='corporate'):
        return NewsRelease.objects.create(company=company, title=title, release_type=release_type,
                                          release_date=self.today - timedelta(days=days_ago),
                                          url=f'https://x.com/news/{abs(hash((title, days_ago)))}')

    def test_trigger_once_newest_first(self):
        self._release(self.company, 'Test Gold Appoints Jane Doe as CFO', 5)
        newest = self._release(self.company, 'Test Gold CEO Steps Down', 2)
        self._release(self.other, 'Other Silver Intersects 3 g/t Au', 1)
        triggered = sweep_management_news()
        self.assertEqual([t['release_id'] for t in triggered], [newest.id])
        state = ManagementScrapeState.objects.get(company=self.company)
        self.assertEqual(state.trigger_release_id, newest.id)
        self.assertEqual(timezone.localtime(state.watch_until).date(), newest.release_date + timedelta(days=14))
        self.assertLessEqual(state.next_crawl_at, timezone.now())
        self.assertEqual(sweep_management_news(), [])       # the same release never triggers twice

    def test_old_disabled_and_dry_run(self):
        self._release(self.company, 'Test Gold Appoints Jane Doe as CFO', 20)   # outside the 14-day sweep
        self.assertEqual(sweep_management_news(), [])
        self._release(self.company, 'Test Gold Appoints John Roe as COO', 1)
        self.assertEqual(len(sweep_management_news(dry_run=True)), 1)
        self.assertFalse(ManagementScrapeState.objects.filter(company=self.company).exists())
        ManagementScrapeState.objects.create(company=self.company, status='disabled')
        self.assertEqual(sweep_management_news(), [])

    def test_watched_companies_are_selected_first(self):
        now = timezone.now()
        ManagementScrapeState.objects.create(company=self.other, next_crawl_at=now - timedelta(days=9))
        ManagementScrapeState.objects.create(company=self.company, next_crawl_at=now,
                                             watch_until=now + timedelta(days=5))
        self.assertEqual(list(due_states(now).values_list('company_id', flat=True)),
                         [self.company.id, self.other.id])


class TabEndpointTests(TestCase):
    def setUp(self):
        cache.clear()
        self.company = Company.objects.create(name='Test Gold Corp.', is_active=True, status='public',
                                              website='https://x.com')
        self.today = timezone.localdate()

    def test_recent_changes_prefer_the_english_twin(self):
        # The French twin is created last, so it is the first one read
        # (newest id first) and the preference, not the order, has to win.
        day = self.today - timedelta(days=3)
        english = NewsRelease.objects.create(company=self.company, release_type='management', release_date=day,
                                             title='Test Gold Appoints Jean Tremblay as Vice-President',
                                             url='https://x.com/en/1')
        NewsRelease.objects.create(company=self.company, release_type='management', release_date=day,
                                   title='Test Gold nomme Jean Tremblay au poste de vice-président',
                                   url='https://x.com/fr/1')
        data = self.client.get(f'/api/companies/{self.company.id}/management/').json()
        self.assertEqual([r['id'] for r in data['recent_changes']], [english.id])

    def test_period_key_splits_only_a_label_with_two_period_ends(self):
        def doc(kind, label_q, end, n):
            return FinancialDocument.objects.create(
                company=self.company, doc_kind=kind, fiscal_year=2025, fiscal_quarter=label_q,
                period_end=end, source_url=f'https://x.com/{n}.pdf', canonical_url=f'https://x.com/{n}.pdf',
                status='processed')
        from datetime import date
        doc('interim_fs', 2, date(2025, 6, 30), 'fs-q2')
        doc('interim_mda', 2, None, 'mda-q2')                       # undated MD&A: same period
        doc('interim_fs', 3, date(2025, 9, 30), 'fs-q3-new')
        doc('interim_fs', 3, date(2024, 12, 31), 'fs-q3-old')        # a year-end change: two periods
        data = self.client.get(f'/api/companies/{self.company.id}/financial-statements/').json()
        keys = {f['period_key'] for f in data['filings']}
        self.assertEqual(keys, {'Q2 2025|', 'Q3 2025|2025-09-30', 'Q3 2025|2024-12-31'})


class SecondReviewTests(TestCase):
    """The second code review's findings (2026-10-01)."""

    def setUp(self):
        cache.clear()
        self.company = Company.objects.create(name='Test Gold Corp.', is_active=True, status='public',
                                              website='https://x.com')

    def _read(self, names, crawl_calls=None):
        text = '\n'.join(f'{n}\nDirector' for n in names)
        page = RenderedPage(url='https://x.com/team', text=text, images=set(), linkedin=set(), role_hits=9)

        async def crawl(website, override=''):
            if crawl_calls is not None:
                crawl_calls.append(website)
            return TeamPages(pages=[page], pages_fetched=1, reached_site=True)

        raw = [dict(p, page=1) for p in _people(*names)]
        usage = {'model': 'claude-sonnet-5-5', 'input_tokens': 100, 'output_tokens': 50}
        with mock.patch('mcp_servers.management_scraper.gather_team_pages', crawl), \
                mock.patch('core.management_extraction.call_claude', return_value=(raw, usage)):
            return refresh_company(self.company)

    def test_a_real_drop_is_held_once_then_confirmed(self):
        self._read(['Ann One', 'Bob Two', 'Cy Three', 'Di Four', 'Ed Five'])
        held = self._read(['Ann One', 'Bob Two'])
        self.assertTrue(held['save']['held'])
        self.assertTrue(ManagementScrapeState.objects.get(company=self.company).content_hash.startswith('h'))
        self.assertEqual(CompanyPerson.displayed(self.company.id).count(), 5)
        confirmed = self._read(['Ann One', 'Bob Two'])          # same page text again
        self.assertFalse(confirmed['save']['held'])
        self.assertEqual(confirmed['save']['retired'], 3)
        self.assertEqual(CompanyPerson.displayed(self.company.id).count(), 2)

    def test_a_disabled_company_is_not_read(self):
        ManagementScrapeState.objects.create(company=self.company, status='disabled')
        calls = []
        result = self._read(['Ann One', 'Bob Two'], crawl_calls=calls)
        self.assertEqual(result['outcome'], 'disabled')
        self.assertEqual(calls, [])
        self.assertEqual(ManagementScrapeState.objects.get(company=self.company).status, 'disabled')

    def test_onboarding_saver_never_overwrites_a_verified_person(self):
        from core.views.onboarding import _save_people
        apply_people(self.company, _people('Jane Doe', title='CFO', group='management'))
        _save_people(self.company, [{'full_name': 'Jane Doe', 'title': 'Yukon Metals Announces',
                                     'biography': 'junk'}])
        jane = CompanyPerson.objects.get(company=self.company, full_name='Jane Doe')
        self.assertEqual(jane.title, 'CFO')

    def test_conviction_ignores_people_who_left(self):
        from core.insider_conviction import _executive_names
        CompanyPerson.objects.create(company=self.company, full_name='Old Boss', title='President & CEO',
                                     role_type='executive', is_current=False)
        CompanyPerson.objects.create(company=self.company, full_name='New Boss', title='President & CEO',
                                     role_type='executive')
        names = _executive_names(self.company)
        self.assertIn('New Boss', names)
        self.assertNotIn('Old Boss', names)

    def test_tabs_hide_unapproved_and_inactive_companies(self):
        pending = Company.objects.create(name='Pending Co', is_active=True, website='https://p.com',
                                         approval_status='pending')
        inactive = Company.objects.create(name='Gone Co', is_active=False, website='https://g.com')
        for company in (pending, inactive):
            for tab in ('management', 'financial-statements'):
                self.assertEqual(self.client.get(f'/api/companies/{company.id}/{tab}/').status_code, 404)

    def test_two_english_changes_on_one_day_both_show(self):
        day = timezone.localdate() - timedelta(days=2)
        a = NewsRelease.objects.create(company=self.company, release_type='management', release_date=day,
                                       title='Test Gold Appoints Jane Doe as CFO', url='https://x.com/n/1')
        b = NewsRelease.objects.create(company=self.company, release_type='corporate', release_date=day,
                                       title='Test Gold Announces Resignation of Director John Roe',
                                       url='https://x.com/n/2')
        data = self.client.get(f'/api/companies/{self.company.id}/management/').json()
        self.assertEqual({r['id'] for r in data['recent_changes']}, {a.id, b.id})

    def test_locked_balance_sheet_link_follows_the_gate(self):
        from datetime import date
        from core.models import FinancialDocumentSection

        def doc(q, year, end, status='discovered'):
            return FinancialDocument.objects.create(
                company=self.company, doc_kind='interim_fs', fiscal_year=year, fiscal_quarter=q,
                period_end=end, source_url=f'https://x.com/{year}-{q}.pdf',
                canonical_url=f'https://x.com/{year}-{q}.pdf', status=status)
        for q, end in ((3, date(2026, 9, 30)), (2, date(2026, 6, 30)), (1, date(2026, 3, 31))):
            doc(q, 2026, end)                                   # the three free periods, unprocessed
        old = doc(3, 2025, date(2025, 9, 30), status='processed')
        FinancialDocumentSection.objects.create(financial_document=old, section_type='balance_sheet',
                                                first_chunk_index=0, last_chunk_index=1)
        figures = {'cash': 5e6, 'working_capital': 4e6, 'total_current_assets': 6e6,
                   'total_current_liabilities': 2e6, 'currency': 'CAD'}
        with mock.patch('core.reports.financial_filings.extract_statement_metrics', return_value=figures):
            data = self.client.get(f'/api/companies/{self.company.id}/financial-statements/').json()
        latest = data['latest_balance_sheet']
        self.assertTrue(data['is_locked'])
        self.assertIsNone(latest['cash'])
        self.assertIsNone(latest['source_url'])
        self.assertIsNone(latest['filing_id'])

    def test_onboarding_task_respects_the_switch_and_eligibility(self):
        from django.test import override_settings
        from core.tasks_management import scrape_company_management_task
        with override_settings(MANAGEMENT_PIPELINE={'ENABLED': False}):
            self.assertEqual(scrape_company_management_task(self.company.id)['status'], 'skipped')
        self.company.is_active = False
        self.company.save(update_fields=['is_active'])
        self.assertEqual(scrape_company_management_task(self.company.id)['status'], 'skipped')


class OverrideDiscoveryTests(SimpleTestCase):
    """team_url_override replaces discovery and is kept whatever its size."""

    def test_override_is_read_without_discovery(self):
        import asyncio
        from mcp_servers import management_scraper

        small_team = ('<html><body><h2>Our Team</h2><p>Jane Doe</p><p>President &amp; CEO</p>'
                      '<p>John Roe</p><p>CFO</p></body></html>')                 # 2 role words
        fetched = []

        async def fake_fetch(crawler, url, config):
            fetched.append(url)
            return small_team if url == 'https://x.com/people/' else '<html><body>Home</body></html>'

        class Crawler:
            def __init__(self, *a, **k):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

        with mock.patch.object(management_scraper, '_fetch', fake_fetch), \
                mock.patch.object(management_scraper, 'is_safe_candidate_url', lambda url: True), \
                mock.patch('crawl4ai.AsyncWebCrawler', Crawler):
            result = asyncio.run(management_scraper.gather_team_pages('https://x.com', 'https://x.com/people/'))
        self.assertEqual([p.url for p in result.pages], ['https://x.com/people/'])
        self.assertEqual(fetched, ['https://x.com/people/'])
