"""
Management tab and Financial Statements tab (core/tasks_management.py,
core/management_extraction.py, mcp_servers/management_scraper.py,
core/views/company_tabs.py). No network and no Claude: the crawl and the
call are patched where refresh_company reaches them.
"""

import asyncio
import re
from datetime import date, timedelta
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from core.management_extraction import (
    apply_people, clean_credentials, clean_name, clean_people, clean_title, name_key, plausible_name,
)
from core.models import (
    Company, CompanyPerson, FinancialDocument, FinancialDocumentSection, ManagementScrapeState,
    NewsRelease,
)
from core.tasks_management import (
    CHANGE_STEMS_SQL, SCHEDULE_SLACK, _next_ok, due_states, eligible_companies, is_management_news,
    pipeline_config, refresh_company, scrape_company_management_task, sweep_management_news,
)
from mcp_servers import management_scraper
from mcp_servers.management_scraper import (
    RenderedPage, TeamPages, _not_photo, _pick_srcset, content_hash, discover_team_links, page_key,
    render_page,
)


class ManagementNewsMatcherTests(SimpleTestCase):
    """Titles from the 90 days of releases to 2026-10-01, plus the reviews'
    false positives and misses."""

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
        'Announces Changes to its Board of Directors',
        'Board of Directors Changes',
        'Announces Change in Leadership',
        'Chair Transition',
        # Third review: role lists that disagreed, and French C-suite wording.
        'XYZ Announces COO Transition',
        'Announces Officer Changes',
        'Chief Executive Officer Transition',
        'Change of Vice President',
        'Sirios nomme un nouveau chef de la direction financière',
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

    def test_stored_type_counts_only_from_jev_or_a_person(self):
        self.assertTrue(is_management_news('Corporate Update', 'management', 'jev'))
        self.assertTrue(is_management_news('Corporate Update', 'management', 'manual'))
        # The keyword fallback types these 'management'; the title decides.
        for title in ('XYZ Appoints Auditor', 'XYZ Appoints Red Cloud as Market Maker'):
            self.assertFalse(is_management_news(title, 'management', 'keywords'))
            self.assertFalse(is_management_news(title, 'management', ''))
        # Never a change, whatever typed it.
        self.assertFalse(is_management_news('Change of Director’s Interest Notice', 'management', 'jev'))

    def test_sql_prefilter_covers_every_change(self):
        stems = re.compile(CHANGE_STEMS_SQL, re.IGNORECASE)
        for title in self.CHANGES:
            with self.subTest(title=title):
                self.assertTrue(stems.search(title))


class CleaningTests(SimpleTestCase):
    def test_titles_and_credentials(self):
        self.assertEqual(clean_title('CEO & DIRECTOR'), 'CEO & Director')
        self.assertEqual(clean_title('VP, HEALTH, SAFETY AND ENVIRONMENT'), 'VP, Health, Safety and Environment')
        self.assertEqual(clean_title('Vice President, Exploration'), 'Vice President, Exploration')
        self.assertEqual(clean_credentials('Dr., P.Geo.'), 'P.Geo.')

    def test_names(self):
        for junk in ('Yukon Metals Announces', 'Senior Vice', 'High Potential Assets', 'South America',
                     'Read Bio Manish Grigo 2', 'Read More', 'Chief Executive'):
            self.assertFalse(plausible_name(junk), junk)
        for real in ('Laurence (Laurie) Marsland', 'Gary O’Connor', 'Mary-Lynn Oke', 'Jean-Francois Montreuil',
                     'David Read', 'Peter Senior', 'Thomas More', 'Ma. del Carmen Pérez de la Fuente García',
                     '王 伟'):
            self.assertTrue(plausible_name(real), real)
        self.assertEqual(clean_name('Hon Kwok Lee'), 'Hon Kwok Lee')
        self.assertEqual(clean_name('The Hon. Jane Doe'), 'Jane Doe')
        self.assertEqual(clean_name('Dr. Jane Doe'), 'Jane Doe')
        self.assertEqual(name_key('王 伟'), '王 伟')

    def test_clean_people_keeps_only_what_the_page_supports(self):
        page = RenderedPage(
            url='https://x.com/team',
            text='## Management\n[image https://x.com/jane.jpg alt="Jane Doe"]\nJane Doe\nCFO\n'
                 'Jane Doe is a Chartered Professional Accountant with twenty years in mining finance.\n'
                 '## Board\nSMITH, John\nDirector',
            images={'https://x.com/jane.jpg'},
            linkedin=set(),
        )
        raw = [
            {'full_name': 'Jane Doe', 'credentials': 'Dr.', 'title': 'Chief Financial Officer', 'group': 'management',
             'is_director': False, 'photo_url': 'https://x.com/jane.jpg', 'linkedin_url': 'https://linkedin.com/in/x',
             'biography': 'Jane Doe is a Chartered Professional Accountant with twenty years in mining finance.',
             'page': 1},
            {'full_name': 'John Invented', 'credentials': '', 'title': 'CEO', 'group': 'management',
             'is_director': True, 'photo_url': '', 'linkedin_url': '', 'biography': '', 'page': 1},
            {'full_name': 'Jane Doe', 'credentials': '', 'title': 'Non-Independent Director, Audit Committee',
             'group': 'board', 'is_director': True, 'photo_url': '', 'linkedin_url': '',
             'biography': 'A biography that appears nowhere on the page at all, invented by the model.', 'page': 1},
            {'full_name': 'John Smith', 'credentials': '', 'title': 'Director', 'group': 'board',
             'is_director': True, 'photo_url': '', 'linkedin_url': '', 'biography': '', 'page': 1},
        ]
        people, dropped = clean_people(raw, [page])
        self.assertEqual([p['full_name'] for p in people], ['Jane Doe', 'John Smith'])  # surname-first table
        jane = people[0]
        self.assertEqual(jane['group'], 'management')           # management wins the merge
        self.assertTrue(jane['is_director'])                     # OR-ed across both listings
        self.assertEqual(jane['title'], 'Chief Financial Officer')  # the officer title, not the longer one
        self.assertEqual(jane['credentials'], '')                # the honorific is not a credential
        self.assertEqual(jane['photo_url'], 'https://x.com/jane.jpg')
        self.assertEqual(jane['linkedin_url'], '')               # not one of the page's links
        self.assertTrue(jane['biography'].startswith('Jane Doe is a Chartered'))
        self.assertTrue(any('John Invented' in d for d in dropped))


class ScraperTests(SimpleTestCase):
    def test_render_page_markers(self):
        html = ('<html><body><header><div>TSXV: ABC $0.42</div></header><nav><a href="/news">News</a></nav>'
                '<h2>Board</h2><img src="/img/jane.jpg" alt="Jane Doe"><p>Jane Doe, Director</p>'
                '<a href="https://www.linkedin.com/in/janedoe?trk=x">in</a><aside>Latest news</aside>'
                '<footer>©</footer></body></html>')
        page = render_page(html, 'https://x.com/about/board/')
        self.assertIn('## Board', page.text)
        self.assertIn('[image https://x.com/img/jane.jpg alt="Jane Doe"]', page.text)
        self.assertIn('[linkedin https://www.linkedin.com/in/janedoe]', page.text)
        for gone in ('News', 'TSXV', 'Latest news'):
            self.assertNotIn(gone, page.text)
        self.assertEqual(page.images, {'https://x.com/img/jane.jpg'})

    def test_forms_and_buttons_are_unwrapped(self):
        webforms = ('<html><body><form id="aspnetForm"><h3>Jane Doe</h3><p>President, CEO and Director</p>'
                    '<h3>John Roe</h3><p>CFO and Corporate Secretary</p></form></body></html>')
        self.assertIn('Jane Doe', render_page(webforms, 'https://x.com/t').text)
        accordion = ('<html><body><h2>Board</h2><h3><button class="accordion-button">John Smith - Chairman '
                     '&amp; Director</button></h3><div>Mr. Smith has 30 years.</div></body></html>')
        self.assertIn('John Smith - Chairman & Director', render_page(accordion, 'https://x.com/b').text)

    def test_base_href_resolves_relative_images(self):
        html = '<html><head><base href="https://x.com/team/"></head><body><img src="jane.jpg"></body></html>'
        self.assertEqual(render_page(html, 'https://x.com/team').images, {'https://x.com/team/jane.jpg'})

    def test_french_team_page_is_a_team_page(self):
        html = ('<html><body><h2>Équipe</h2><p>Président et chef de la direction</p><p>Chef des finances</p>'
                '<p>Vice-président, exploration</p><p>Administratrice indépendante</p></body></html>')
        self.assertTrue(render_page(html, 'https://x.com/fr/equipe').is_team_page)

    def test_srcset_and_photo_names(self):
        self.assertEqual(_pick_srcset('https://c.com/upload/c_fill,w_150/j.jpg 150w, '
                                      'https://c.com/upload/c_fill,w_300/j.jpg 300w, '
                                      'https://c.com/upload/c_fill,w_600/j.jpg 600w'),
                         'https://c.com/upload/c_fill,w_300/j.jpg')
        for person in ('/john-barrow.jpg', '/d-sparrow.png', '/Ian-Bannerman.jpg', '/Scott-Maple.jpg',
                       '/jane-doe-closeup.jpg', '/Peter-Flagg.jpg'):
            self.assertFalse(_not_photo(person), person)
        for icon in ('/site-logo.png', '/icon-arrow.jpg', '/linkedin.png', '/logo2.jpg'):
            self.assertTrue(_not_photo(icon), icon)

    def test_hash_ignores_share_prices_and_dates(self):
        def page(price, day):
            return RenderedPage(url='https://x.com/team',
                                text=f'Market Price: ${price}\nLast Update: 2026-10-{day}\nJane Doe\nCFO')
        self.assertEqual(content_hash([page('0.42', '01')]), content_hash([page('0.43', '02')]))
        self.assertNotEqual(content_hash([page('0.42', '01')]),
                            content_hash([RenderedPage(url='https://x.com/team', text='John Roe\nCFO')]))

    def test_discovery_skips_files_and_false_friends(self):
        html = ('<a href="/about/management-team">Management</a>'
                '<a href="/docs/management-information-circular.pdf">Management</a>'
                '<a href="/investors/mda">Management\'s Discussion</a>'
                '<a href="/corporate">Corporate</a>'
                '<a href="/fr/conseil-d-administration">Conseil d\'administration</a>'
                '<a href="https://other.com/board">Board</a>')
        team, about = discover_team_links(html, 'https://x.com/')
        self.assertEqual(team, ['https://x.com/about/management-team', 'https://x.com/fr/conseil-d-administration'])
        self.assertEqual(about, ['https://x.com/corporate'])


class _FakeCrawler:
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _gather(pages, website='https://x.com', override='', known=None):
    """Run gather_team_pages over a dict {url: html}; returns (result, fetched)."""
    fetched = []

    async def fake_fetch(crawler, url, config):
        fetched.append(url)
        html = pages.get(url)
        return (html, url) if html is not None else None

    with mock.patch.object(management_scraper, '_fetch_page', fake_fetch), \
            mock.patch.object(management_scraper, 'is_safe_candidate_url', lambda url: True), \
            mock.patch('crawl4ai.AsyncWebCrawler', _FakeCrawler):
        result = asyncio.run(management_scraper.gather_team_pages(website, override, known))
    return result, fetched


TEAM = ('<html><body><h2>Management</h2><p>Jane Doe</p><p>President &amp; CEO</p><p>John Roe</p><p>CFO</p>'
        '<p>Ann Lee</p><p>VP Exploration</p><p>Bob Ray</p><p>Corporate Secretary</p>'
        '<a href="/board">Board of Directors</a></body></html>')
BOARD = ('<html><body><h2>Board</h2><p>Ed Fox</p><p>Chair</p><p>Di Lo</p><p>Director</p><p>Al Ng</p>'
         '<p>Director</p><p>Cy Po</p><p>Director</p></body></html>')


class DiscoveryTests(SimpleTestCase):
    def test_override_is_read_without_discovery(self):
        small = '<html><body><h2>Our Team</h2><p>Jane Doe</p><p>President &amp; CEO</p></body></html>'
        result, fetched = _gather({'https://x.com/people/': small}, override='https://x.com/people/')
        self.assertEqual([p.url for p in result.pages], ['https://x.com/people/'])
        self.assertEqual(fetched, ['https://x.com/people/'])

    def test_a_dead_override_falls_back_to_discovery(self):
        home = '<html><body><a href="/management">Management</a></body></html>'
        result, fetched = _gather({'https://x.com': home, 'https://x.com/management': TEAM,
                                   'https://x.com/board': BOARD}, override='https://x.com/gone/')
        self.assertEqual(result.failed, ['https://x.com/gone/'])
        self.assertIn('https://x.com/management', [p.url for p in result.pages])

    def test_known_pages_skip_discovery_and_follow_siblings(self):
        result, fetched = _gather({'https://x.com/management': TEAM, 'https://x.com/board': BOARD},
                                  known=['https://x.com/management'])
        self.assertEqual([p.url for p in result.pages], ['https://x.com/management', 'https://x.com/board'])
        self.assertNotIn('https://x.com', fetched)

    def test_an_about_page_that_is_a_team_page_has_its_board_followed(self):
        home = '<html><body><a href="/about-us">About Us</a></body></html>'
        result, _ = _gather({'https://x.com': home, 'https://x.com/about-us': TEAM, 'https://x.com/board': BOARD})
        self.assertEqual({p.url for p in result.pages}, {'https://x.com/about-us', 'https://x.com/board'})

    def test_a_dead_site_skips_the_conventional_sweep(self):
        result, fetched = _gather({})
        self.assertFalse(result.reached_site)
        self.assertEqual(fetched, ['https://x.com'])

    def test_error_and_soft_404_pages_do_not_load(self):
        class Result:
            def __init__(self, status, html):
                self.success, self.status_code, self.html, self.redirected_url = True, status, html, None

        class Crawler:
            def __init__(self, result):
                self.result = result

            async def arun(self, url, config):
                return self.result

        fetch = management_scraper._fetch_page
        self.assertIsNone(asyncio.run(fetch(Crawler(Result(404, '<p>x</p>')), 'https://x.com/a', None)))
        self.assertEqual(asyncio.run(fetch(Crawler(Result(200, '<p>x</p>')), 'https://x.com/a', None))[1],
                         'https://x.com/a')
        soup = management_scraper.parse_html('<html><body><h1>Page not found</h1></body></html>')
        self.assertTrue(management_scraper._unusable(soup))


def _people(*names, title='Director', group='board', source='https://x.com/team'):
    return [{'full_name': n, 'credentials': '', 'title': title, 'group': group, 'is_director': True,
             'biography': '', 'photo_url': '', 'linkedin_url': '', 'source_url': source}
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

    def test_a_page_that_did_not_load_retires_nobody(self):
        board = 'https://x.com/board'
        apply_people(self.company, _people('Ann One', 'Bob Two', title='CFO', group='management',
                                           source='https://x.com/management')
                     + _people('Cy Three', 'Di Four', 'Ed Five', source=board))
        # Only /management was read; the board page timed out.
        saved = apply_people(self.company, _people('Ann One', 'Bob Two', title='CFO', group='management',
                                                   source='https://x.com/management'),
                             pages_read={page_key('https://x.com/management')})
        self.assertEqual(saved['retired'], 0)
        self.assertEqual(CompanyPerson.displayed(self.company.id).count(), 5)

    def test_someone_unseen_for_months_is_retired(self):
        apply_people(self.company, _people('Ann One', 'Bob Two', source='https://x.com/old-board'))
        CompanyPerson.objects.filter(full_name='Bob Two').update(
            last_seen_at=timezone.now() - timedelta(days=80))
        saved = apply_people(self.company, _people('Ann One', source='https://x.com/board'),
                             pages_read={page_key('https://x.com/board')})
        self.assertEqual(saved['retired'], 1)
        self.assertFalse(CompanyPerson.objects.get(full_name='Bob Two').is_current)

    def test_legacy_rows_are_never_displayed(self):
        CompanyPerson.objects.create(company=self.company, full_name='Yukon Metals Announces', role_type='executive')
        self.assertEqual(CompanyPerson.displayed(self.company.id).count(), 0)


def _crawl_returning(pages, calls=None):
    async def crawl(website, override='', known_urls=None, crawler=None):
        if calls is not None:
            calls.append(website)
        return TeamPages(pages=pages, pages_fetched=max(1, len(pages)), reached_site=True)
    return crawl


class RefreshTests(TestCase):
    def setUp(self):
        cache.clear()
        self.company = Company.objects.create(name='Test Gold Corp.', is_active=True, status='public',
                                              website='https://x.com')
        self.cfg = pipeline_config()

    def _page(self, names):
        return RenderedPage(url='https://x.com/team', text='\n'.join(f'{n}\nDirector' for n in names),
                            images=set(), linkedin=set(), role_hits=9)

    def _read(self, names, claude=None, **kwargs):
        raw = [dict(p, page=1) for p in _people(*names)]
        usage = {'model': 'claude-sonnet-5-5', 'input_tokens': 100, 'output_tokens': 50}
        claude = claude or mock.Mock(return_value=(raw, usage))
        with mock.patch('mcp_servers.management_scraper.gather_team_pages',
                        _crawl_returning([self._page(names)] if names else [])), \
                mock.patch('core.management_extraction.call_claude', claude):
            return refresh_company(self.company, **kwargs)

    def test_next_ok_while_watched_and_after(self):
        now = timezone.now()
        state = ManagementScrapeState(company=self.company, watch_until=now + timedelta(days=5))
        self.assertEqual(_next_ok(now, self.cfg, state),
                         now + timedelta(days=self.cfg['WATCH_RECHECK_DAYS']) - SCHEDULE_SLACK)
        state.watch_until = now - timedelta(hours=1)
        nxt = _next_ok(now, self.cfg, state)
        self.assertIsNone(state.watch_until)
        self.assertGreaterEqual(nxt, now + timedelta(days=self.cfg['RECHECK_DAYS']) - SCHEDULE_SLACK)

    def test_next_visit_counts_from_the_run_start(self):
        run_start = timezone.now() - timedelta(minutes=30)
        ManagementScrapeState.objects.create(company=self.company,
                                             watch_until=timezone.now() + timedelta(days=10))
        self._read(['Ann One', 'Bob Two'], schedule_from=run_start)
        state = ManagementScrapeState.objects.get(company=self.company)
        # Due by the run two nights later, whatever minute this read took.
        self.assertLessEqual(state.next_crawl_at, run_start + timedelta(days=2))

    def test_first_read_does_not_end_the_watch_a_later_change_does(self):
        watch_end = timezone.now() + timedelta(days=10)
        ManagementScrapeState.objects.create(company=self.company, watch_until=watch_end)
        self._read(['Ann One', 'Bob Two', 'Cy Three'], force=True)
        state = ManagementScrapeState.objects.get(company=self.company)
        self.assertEqual(state.watch_until, watch_end)
        self.assertLess(state.next_crawl_at, timezone.now() + timedelta(days=3))
        self._read(['Ann One', 'Bob Two', 'Cy Three', 'Ed Five'], force=True)
        state.refresh_from_db()
        self.assertIsNone(state.watch_until)
        self.assertGreater(state.next_crawl_at, timezone.now() + timedelta(days=20))

    def test_a_watched_company_with_no_page_is_rechecked_in_two_days(self):
        ManagementScrapeState.objects.create(company=self.company,
                                             watch_until=timezone.now() + timedelta(days=10))
        self._read([])
        state = ManagementScrapeState.objects.get(company=self.company)
        self.assertEqual(state.status, 'no_page')
        self.assertLess(state.next_crawl_at, timezone.now() + timedelta(days=3))

    def test_a_drop_is_held_once_then_confirmed(self):
        self._read(['Ann One', 'Bob Two', 'Cy Three', 'Di Four', 'Ed Five'])
        held = self._read(['Ann One', 'Bob Two'])
        self.assertTrue(held['save']['held'])
        self.assertEqual(ManagementScrapeState.objects.get(company=self.company).status, 'held')
        self.assertEqual(CompanyPerson.displayed(self.company.id).count(), 5)
        confirmed = self._read(['Ann One', 'Bob Two'])          # the next read agrees
        self.assertFalse(confirmed['save']['held'])
        self.assertEqual(confirmed['save']['retired'], 3)
        self.assertEqual(CompanyPerson.displayed(self.company.id).count(), 2)

    def test_nobody_read_twice_costs_one_call(self):
        apply_people(self.company, _people('Ann One', 'Bob Two'))
        empty = mock.Mock(return_value=([], {'model': 'claude-sonnet-5-5', 'input_tokens': 9,
                                             'output_tokens': 1}))
        names = ['Board Committees']                            # a page naming nobody
        first = self._read(names, claude=empty)
        self.assertEqual(first['outcome'], 'no_people')
        second = self._read(names, claude=empty)
        self.assertEqual(second['result'], 'unchanged; nobody read')
        self.assertEqual(empty.call_count, 1)
        self.assertEqual(CompanyPerson.displayed(self.company.id).count(), 2)

    def test_a_dry_run_makes_no_call_and_writes_nothing(self):
        claude = mock.Mock(side_effect=AssertionError('no call on a dry run'))
        result = self._read(['Ann One', 'Bob Two'], claude=claude, dry_run=True)
        self.assertEqual(result['outcome'], 'estimate')
        self.assertTrue(result['usage']['estimated'])
        self.assertFalse(ManagementScrapeState.objects.filter(company=self.company).exists())

    def test_a_switched_off_company_is_not_read(self):
        ManagementScrapeState.objects.create(company=self.company, enabled=False)
        calls = []
        with mock.patch('mcp_servers.management_scraper.gather_team_pages', _crawl_returning([], calls)):
            result = refresh_company(self.company)
        self.assertEqual(result['outcome'], 'disabled')
        self.assertEqual(calls, [])
        self.assertFalse(ManagementScrapeState.objects.get(company=self.company).enabled)

    def test_two_reads_at_once(self):
        cache.add(f'mgmt-read-lock:{self.company.id}', 1, 60)
        self.assertEqual(self._read(['Ann One', 'Bob Two'])['outcome'], 'busy')

    def test_a_read_keeps_what_the_sweep_and_admin_wrote_meanwhile(self):
        state = ManagementScrapeState.objects.create(company=self.company)
        release = NewsRelease.objects.create(company=self.company, title='Test Gold Appoints Jane Doe as CFO',
                                             release_type='management', release_date=timezone.localdate(),
                                             url='https://x.com/n/1')
        later = timezone.now() + timedelta(days=12)
        due_now = timezone.now()
        raw = [dict(p, page=1) for p in _people('Ann One', 'Bob Two')]
        usage = {'model': 'claude-sonnet-5-5', 'input_tokens': 100, 'output_tokens': 50}

        def claude(*args, **kwargs):
            # The admin sets the override, and the sweep a trigger, mid-read.
            ManagementScrapeState.objects.filter(pk=state.pk).update(
                team_url_override='https://x.com/our-team', trigger_release=release,
                watch_until=later, next_crawl_at=due_now)
            return raw, usage

        self._read(['Ann One', 'Bob Two'], claude=mock.Mock(side_effect=claude))
        state.refresh_from_db()
        self.assertEqual(state.team_url_override, 'https://x.com/our-team')
        self.assertEqual(state.watch_until, later)
        self.assertEqual(state.next_crawl_at, due_now)
        self.assertEqual(state.status, 'ok')


class SweepTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Test Gold Corp.', is_active=True, status='public',
                                              website='https://x.com')
        self.other = Company.objects.create(name='Other Silver Ltd.', is_active=True, status='public',
                                            website='https://y.com')
        self.today = timezone.localdate()

    def _release(self, company, title, days_ago, release_type='corporate', source=''):
        return NewsRelease.objects.create(company=company, title=title, release_type=release_type,
                                          release_type_source=source,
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

    def test_keyword_typed_false_positives_do_not_trigger(self):
        self._release(self.company, 'Change of Director’s Interest Notice - J.Doe', 1, 'management', 'keywords')
        self._release(self.other, 'Other Silver Appoints Auditor', 1, 'management', 'keywords')
        self.assertEqual(sweep_management_news(), [])

    def test_old_switched_off_and_dry_run(self):
        self._release(self.company, 'Test Gold Appoints Jane Doe as CFO', 20)   # outside the 14-day sweep
        self.assertEqual(sweep_management_news(), [])
        self._release(self.company, 'Test Gold Appoints John Roe as COO', 1)
        self.assertEqual(len(sweep_management_news(dry_run=True)), 1)
        self.assertFalse(ManagementScrapeState.objects.filter(company=self.company).exists())
        ManagementScrapeState.objects.create(company=self.company, enabled=False)
        self.assertEqual(sweep_management_news(), [])

    def test_watched_companies_are_selected_first(self):
        now = timezone.now()
        ManagementScrapeState.objects.create(company=self.other, next_crawl_at=now - timedelta(days=9))
        ManagementScrapeState.objects.create(company=self.company, next_crawl_at=now,
                                             watch_until=now + timedelta(days=5))
        self.assertEqual(list(due_states(now).values_list('company_id', flat=True)),
                         [self.company.id, self.other.id])

    def test_unapproved_companies_are_never_read(self):
        pending = Company.objects.create(name='Pending Co', is_active=True, website='https://p.com',
                                         approval_status='pending')
        self.assertNotIn(pending, eligible_companies())


class TabEndpointTests(TestCase):
    def setUp(self):
        cache.clear()
        self.company = Company.objects.create(name='Test Gold Corp.', is_active=True, status='public',
                                              website='https://x.com')
        self.today = timezone.localdate()

    def _doc(self, kind, year, quarter, end, n, status='processed'):
        return FinancialDocument.objects.create(
            company=self.company, doc_kind=kind, fiscal_year=year, fiscal_quarter=quarter, period_end=end,
            source_url=f'https://x.com/{n}.pdf', canonical_url=f'https://x.com/{n}.pdf', status=status,
            classification_score=80)

    def test_recent_changes_prefer_the_english_twin(self):
        # The French twin is created last, so it is the first one read
        # (newest id first) and the preference, not the order, has to win.
        day = self.today - timedelta(days=3)
        english = NewsRelease.objects.create(company=self.company, release_type='management', release_date=day,
                                             release_type_source='jev',
                                             title='Test Gold Appoints Jean Tremblay as Vice-President',
                                             url='https://x.com/en/1')
        NewsRelease.objects.create(company=self.company, release_type='management', release_date=day,
                                   release_type_source='jev',
                                   title='Test Gold nomme Jean Tremblay au poste de vice-président',
                                   url='https://x.com/fr/1')
        data = self.client.get(f'/api/companies/{self.company.id}/management/').json()
        self.assertEqual([r['id'] for r in data['recent_changes']], [english.id])

    def test_two_english_changes_on_one_day_both_show(self):
        day = self.today - timedelta(days=2)
        a = NewsRelease.objects.create(company=self.company, release_type='management', release_date=day,
                                       title='Test Gold Appoints Jane Doe as CFO', url='https://x.com/n/1')
        b = NewsRelease.objects.create(company=self.company, release_type='corporate', release_date=day,
                                       title='Test Gold Announces Resignation of Director John Roe',
                                       url='https://x.com/n/2')
        data = self.client.get(f'/api/companies/{self.company.id}/management/').json()
        self.assertEqual({r['id'] for r in data['recent_changes']}, {a.id, b.id})

    def test_last_checked_is_the_last_confirmation(self):
        apply_people(self.company, _people('Ann One', 'Bob Two'))
        seen = CompanyPerson.objects.filter(company=self.company).first().last_seen_at
        ManagementScrapeState.objects.create(company=self.company, status='failed',
                                             last_crawl_at=timezone.now() + timedelta(days=3))
        data = self.client.get(f'/api/companies/{self.company.id}/management/').json()
        self.assertEqual(data['last_checked_date'], timezone.localdate(seen).isoformat())

    def test_periods_group_a_statement_with_its_mda_and_sort_newest_first(self):
        self._doc('interim_fs', 2025, 2, date(2025, 6, 30), 'fs-q2')
        self._doc('interim_mda', 2025, 2, None, 'mda-q2')                  # undated MD&A: same period
        self._doc('interim_fs', 2025, 3, date(2025, 9, 30), 'fs-q3-new')
        self._doc('interim_mda', 2025, None, date(2025, 9, 30), 'mda-q3')  # quarter unresolved
        self._doc('interim_fs', 2025, 3, date(2024, 12, 31), 'fs-q3-old')  # a year-end change
        self._doc('interim_fs', 2026, 1, None, 'fs-2026-q1')               # newest, not dated yet
        data = self.client.get(f'/api/companies/{self.company.id}/financial-statements/').json()
        rows = {}
        for f in data['filings']:
            rows.setdefault(f['period_key'], []).append(f)
        self.assertEqual(set(rows), {'end:2025-06-30', 'end:2025-09-30', 'end:2024-12-31', 'fq:2026:1'})
        self.assertEqual({f['period_name'] for f in rows['end:2025-09-30']}, {'Q3 2025'})
        self.assertEqual(len(rows['end:2025-06-30']), 2)
        self.assertEqual(data['filings'][0]['period_name'], 'Q1 2026')

    def test_filings_are_free_and_only_the_figures_are_locked(self):
        for q, end in ((3, date(2026, 9, 30)), (2, date(2026, 6, 30)), (1, date(2026, 3, 31))):
            self._doc('interim_fs', 2026, q, end, f'2026-{q}', status='discovered')
        old = self._doc('interim_fs', 2025, 3, date(2025, 9, 30), '2025-3')
        FinancialDocumentSection.objects.create(financial_document=old, section_type='balance_sheet',
                                                first_chunk_index=0, last_chunk_index=1)
        figures = {'cash': 5e6, 'working_capital': 4e6, 'total_current_assets': 6e6,
                   'total_current_liabilities': 2e6, 'currency': 'CAD'}
        with mock.patch('core.reports.financial_filings.extract_statement_metrics', return_value=figures):
            data = self.client.get(f'/api/companies/{self.company.id}/financial-statements/').json()
        self.assertTrue(data['is_locked'])
        self.assertTrue(all(f['source_url'] for f in data['filings']))
        self.assertIsNone(data['latest_balance_sheet']['cash'])
        self.assertEqual(data['latest_balance_sheet']['source_url'], 'https://x.com/2025-3.pdf')

    def test_tabs_hide_unapproved_and_inactive_companies(self):
        pending = Company.objects.create(name='Pending Co', is_active=True, website='https://p.com',
                                         approval_status='pending')
        inactive = Company.objects.create(name='Gone Co', is_active=False, website='https://g.com')
        for company in (pending, inactive):
            for tab in ('management', 'financial-statements'):
                self.assertEqual(self.client.get(f'/api/companies/{company.id}/{tab}/').status_code, 404)


class OnboardingAndConvictionTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Test Gold Corp.', is_active=True, status='public',
                                              website='https://x.com')

    def test_onboarding_saver_never_overwrites_a_verified_person(self):
        from core.views.onboarding import _save_people
        apply_people(self.company, _people('John Smith', title='CFO', group='management'))
        _save_people(self.company, [{'full_name': 'Mr. John Smith', 'title': 'Yukon Metals Announces'},
                                    {'full_name': 'John Smith', 'title': 'Read more'}])
        self.assertEqual(CompanyPerson.objects.filter(company=self.company).count(), 1)
        self.assertEqual(CompanyPerson.objects.get(company=self.company).title, 'CFO')

    def test_conviction_counts_current_and_recently_departed_executives(self):
        from core.insider_conviction import _executive_names
        apply_people(self.company, _people('New Boss', 'Old Boss', 'Long Gone', title='President & CEO',
                                           group='management'))
        CompanyPerson.objects.filter(full_name__in=['Old Boss', 'Long Gone']).update(is_current=False)
        CompanyPerson.objects.filter(full_name='Long Gone').update(
            last_seen_at=timezone.now() - timedelta(days=120))
        CompanyPerson.objects.create(company=self.company, full_name='Legacy Row', title='CEO',
                                     role_type='executive')
        names = _executive_names(self.company)
        self.assertIn('New Boss', names)
        self.assertIn('Old Boss', names)             # left within the 90-day window
        self.assertNotIn('Long Gone', names)
        self.assertNotIn('Legacy Row', names)        # unverified, and the company has been read

    def test_onboarding_task_respects_the_switch_and_eligibility(self):
        with override_settings(MANAGEMENT_PIPELINE={'ENABLED': False}):
            self.assertEqual(scrape_company_management_task(self.company.id)['status'], 'skipped')
        self.company.is_active = False
        self.company.save(update_fields=['is_active'])
        self.assertEqual(scrape_company_management_task(self.company.id)['status'], 'skipped')


class SoftLimitTests(SimpleTestCase):
    def test_the_soft_time_limit_is_not_swallowed_by_retries(self):
        import anthropic
        from celery.exceptions import SoftTimeLimitExceeded

        from core import management_extraction

        limit = SoftTimeLimitExceeded()
        error = anthropic.APIConnectionError(request=mock.Mock())
        error.__cause__ = limit
        client = mock.Mock()
        client.with_options.return_value.beta.messages.create.side_effect = error
        with mock.patch('core.claude_validator.get_claude_client', return_value=client):
            with self.assertRaises(SoftTimeLimitExceeded):
                management_extraction.call_claude('X', 'https://x.com', [SimpleNamespace(url='u', text='t')])
