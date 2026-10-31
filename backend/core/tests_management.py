"""
Management tab and Financial Statements tab (core/tasks_management.py,
core/management_extraction.py, mcp_servers/management_scraper.py,
core/views/company_tabs.py). No network and no Claude: the crawl and the
call are patched where refresh_company reaches them.
"""

import asyncio
import json
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from core.management_extraction import (
    _better_title, _fold, _grounded_bio, _listed, _on_page, apply_people, clean_credentials, clean_name, clean_people,
    clean_title, mark_seen, name_key, names_text, plausible_name,
)
from core.models import (
    Company, CompanyPerson, FinancialDocument, FinancialDocumentSection, ManagementScrapeState,
    NewsRelease,
)
from core.tasks_management import (
    CHANGE_STEMS_SQL, RUN_LOCK, _next_ok, due_states, eligible_companies, is_management_news, night_after,
    MIN_CONFIRM_GAP, READ_LOCK_S, CacheLock, RunLock, confirmable, pending_map, pipeline_config, read_now_mark,
    refresh_company,
    refresh_management_task, scrape_company_management_task, stored_pending, sweep_management_news,
)
from mcp_servers import management_scraper
from mcp_servers.management_scraper import (
    MAX_PAGE_CHARS, RenderedPage, TeamPages, _not_photo, _pick_srcset, content_hash, discover_team_links,
    MAX_TOTAL_CHARS, _within_budget, looks_like_post, loose_key, page_key, parse_html, release_keys,
    render_page,
)


# Every title the matcher is held to, with why: core/test_data/management_news_cases.json.
# Groups: 'change' / 'not_change' (curated, from every review so far), 'typed'
# (a stored release_type and its source), 'limit' (known limits, pinned so a
# change to them is seen), 'real' (last year's candidate titles from prod on
# which the fallback decides as Jev's answer of 2026-10-10 would) and
# 'fallback_differs' (the 16 on which it does not, pinned at the fallback's
# answer, Jev's in jev_said).
MANAGEMENT_NEWS_CASES = json.loads(
    (Path(__file__).parent / 'test_data' / 'management_news_cases.json').read_text(encoding='utf-8'))


class ManagementNewsMatcherTests(SimpleTestCase):
    """The news matcher is a1d391e's (an action near a role) plus a few
    positive patterns and exclusions. Rounds 10-13 each changed it, and each
    review found titles the last change had flipped: so every title any of
    them named is in the fixture file, and a change to the matcher is judged
    by it. A new rule needs a new case; a failing case is a regression unless
    its why says otherwise."""

    def test_every_case_in_the_fixture_file(self):
        for case in MANAGEMENT_NEWS_CASES:
            with self.subTest(group=case['group'], title=case['t']):
                self.assertEqual(is_management_news(case['t'], case.get('rt', ''), case.get('src', ''),
                                                    case.get('jev')),
                                 case['want'], case['why'])

    def test_the_fixture_file_is_whole(self):
        groups = {}
        for case in MANAGEMENT_NEWS_CASES:
            groups[case['group']] = groups.get(case['group'], 0) + 1
        self.assertEqual(groups, {'change': 112, 'not_change': 53, 'typed': 18, 'jev': 11, 'limit': 37,
                                  'real': 2341, 'fallback_differs': 16})
        keys = {(c['t'], c.get('rt', ''), c.get('src', ''), c.get('jev')) for c in MANAGEMENT_NEWS_CASES}
        self.assertEqual(len(keys), len(MANAGEMENT_NEWS_CASES))      # no case twice
        for case in MANAGEMENT_NEWS_CASES:
            self.assertTrue(case.get('why'), case['t'])                # every case says why

    def test_the_sql_prefilter_covers_every_untyped_change(self):
        stems = re.compile(CHANGE_STEMS_SQL, re.IGNORECASE)
        for case in MANAGEMENT_NEWS_CASES:
            if case['want'] and not case.get('rt') and case.get('jev') is None:
                with self.subTest(title=case['t']):
                    self.assertTrue(stems.search(case['t']))

    def test_jevs_answer_decides_and_the_threshold_is_a_setting(self):
        self.assertTrue(is_management_news('XYZ Provides Update', 'corporate', 'jev', 0.5))
        with override_settings(JEV={'MANAGEMENT_CHANGE_THRESHOLD': 0.7}):
            self.assertFalse(is_management_news('XYZ Provides Update', 'corporate', 'jev', 0.5))
            self.assertTrue(is_management_news('XYZ Provides Update', 'corporate', 'jev', 0.7))

    def test_a_departure_beside_a_firm_is_found_in_every_order(self):
        roles = ['CFO', 'CEO', 'Director', 'Corporate Secretary', 'President', 'Chief Operating Officer']
        templates = ['{r} Resignation and Change of Auditor', '{r} Resigns Following Auditor Change',
                     'Announces Resignation of {r} and Change of Registrar', '{r} Retires; Transfer Agent Changes',
                     '{r} Steps Down and Auditors Replaced',
                     'Announces {r} Retirement and Appointment of New Auditors',
                     'Auditor Change and {r} Resignation']
        for r in roles:
            for t in templates:
                title = 'XYZ Announces ' + t.format(r=r)
                self.assertTrue(is_management_news(title), title)

    def test_an_officer_beside_a_firm_is_found_in_either_order(self):
        # Generated: 3 verbs x 10 officers x 7 firms x 3 joins, the officer
        # first and, when it is within reach of the verb, the firm first.
        import itertools
        verbs = ['XYZ Appoints', 'XYZ Announces Appointment of', 'XYZ Announces the Appointment of']
        officers = ['Chief Financial Officer', 'CFO', 'New CEO', 'Vice President Exploration',
                    'Jane Doe as Director', 'Jane Doe as Independent Director', 'Jane Doe to the Board',
                    'a New Corporate Secretary', 'Jane Doe as Chief Operating Officer', 'Jane Doe CFO']
        firms = ['Change of Auditor', 'New Auditors', 'Davidson & Company LLP as Auditors', 'a New Transfer Agent',
                 'Red Cloud as Market Maker', 'Scrutineer',
                 'Smythe LLP, Chartered Professional Accountants, as Auditors']
        for v, o, f, j in itertools.product(verbs, officers, firms, [' and ', ', ', ' & ']):
            title = f'{v} {o}{j}{f}'
            self.assertTrue(is_management_news(title), title)
            if len(f'{f}{j}{o}'.split()) <= 9:                   # a role further on is out of reach
                title = f'{v} {f}{j}{o}'
                self.assertTrue(is_management_news(title), title)



class CleaningTests(SimpleTestCase):
    def test_titles_and_credentials(self):
        self.assertEqual(clean_title('CEO & DIRECTOR'), 'CEO & Director')
        self.assertEqual(clean_title('VP, HEALTH, SAFETY AND ENVIRONMENT'), 'VP, Health, Safety and Environment')
        self.assertEqual(clean_title('Vice President, Exploration'), 'Vice President, Exploration')
        self.assertEqual(clean_credentials('Dr., P.Geo.'), 'P.Geo.')

    def test_all_caps_is_recased_across_separators(self):
        self.assertEqual(clean_title('PRESIDENT/CEO'), 'President/CEO')
        self.assertEqual(clean_title('PRESIDENT,CEO, DIRECTOR'), 'President,CEO, Director')
        self.assertEqual(clean_title('CFO/CORPORATE SECRETARY'), 'CFO/Corporate Secretary')
        self.assertEqual(clean_title('DIRECTOR (INDEPENDENT)'), 'Director (Independent)')
        self.assertEqual(clean_title('CHEF DE LA DIRECTION ET ADMINISTRATEUR'),
                         'Chef de la Direction et Administrateur')
        self.assertEqual(clean_name('JOHN (JACK) SMITH'), 'John (Jack) Smith')
        self.assertEqual(clean_name('J.R. SMITH'), 'J.R. Smith')
        self.assertEqual(clean_name("JEAN-FRANÇOIS O'NEIL"), "Jean-François O'Neil")
        self.assertEqual(clean_name('JOHN SMITH III'), 'John Smith III')

    def test_a_french_officer_title_beats_a_board_title(self):
        self.assertEqual(_better_title('Chef des finances', 'Administratrice non indépendante'),
                         'Chef des finances')
        self.assertEqual(_better_title('Administrateur', 'Directeur général'), 'Directeur général')

    def test_a_name_is_on_the_page_as_whole_words(self):
        page = names_text('Ann Lindsay, CEO. John (Jack) Smith, CFO. J. Patrick (Pat) Smith. Mary A. Jones. '
                          '我们的团队：王建国先生。 ROE, Richard. Peter Brown¹, Director. 李明 (Ming Li), COO')
        self.assertFalse(_on_page('Ann Li', page))                 # a truncated name
        for name in ('Ann Lindsay', 'John Smith', 'Jack Smith', 'John (Jack) Smith', 'J. Patrick Smith',
                     'J. Patrick (Pat) Smith', 'Mary Jones', 'Mary A. Jones', '王建国', 'Richard Roe',
                     'Peter Brown',                                 # a footnote mark glued to the name
                     'Ming Li (李明)', 'Ming Li', '李明'):
            self.assertTrue(_on_page(name, page), name)
        self.assertFalse(_on_page('John Jones', page))
        self.assertTrue(_on_page('Ming Li (李明)', names_text('Ming Li, COO')))   # the other script absent

    def test_names_in_every_script_are_found_on_their_own_page(self):
        text = ('Our Team 김철수 CEO | ジョン・スミス, CFO | ガブリエル・ブラウン | สมชาย ใจดี, COO | '
                'Muthu A/L Krishnan | Siti binti A/P Rahman | 约翰·史密斯 | 王建国先生 | Gabriel Brown')
        page = names_text(text)
        for name in ('김철수', 'ジョン・スミス', 'ガブリエル・ブラウン', 'สมชาย ใจดี', 'Muthu A/L Krishnan',
                     '约翰·史密斯', '王建国', 'Gabriel Brown'):
            self.assertTrue(_on_page(name, page), name)
        for absent in ('김철민', 'ジョン・スミセ', 'สมชาย ใจเย็น', 'Muthu Krishnan Rahman'):
            self.assertFalse(_on_page(absent, page), absent)
        # An open final syllable is not a closed one: 김철수 is not on a page that lists 김철숙.
        self.assertFalse(_on_page('김철수', names_text('김철숙, CFO')))
        for absent in ():
            self.assertFalse(_on_page(absent, page), absent)

    def test_a_middle_name_or_quoted_nickname_the_model_left_out(self):
        page = names_text("Mark Timothy Smith | James 'Jim' Smith | Mary-Ann Jones | Juan Pérez García | "
                          "Gary O'Connor | Peter Smith (CEO), John Brown")
        page_two = names_text("James 'Big Jim' Smith | Anna (Annie Lou) Lee")
        for name in ('James Smith', 'Anna Lee'):
            self.assertTrue(_on_page(name, page_two), name)    # a nickname of two words
        for name in ('Mark Smith', 'James Smith', "James 'Jim' Smith", 'Mary Jones', 'Juan García',
                     "Gary O'Connor", 'John Brown'):
            self.assertTrue(_on_page(name, page), name)
        # (A surname-first reading of 'Peter Smith (CEO), John Brown' is the
        # one known stitch, as it was before this round.)
        for name in ('Gary Connor', 'J.R. Smith', 'Peter Brown', 'Mark Jones'):
            self.assertFalse(_on_page(name, page), name)
        # A mangled apostrophe surname is not the surname.
        o_names = names_text("Gary O'Connor, Mark D'Arcy, Paul O’Neil")
        for name in ("Gary O'Connor", "Mark D'Arcy", 'Paul O’Neil'):
            self.assertTrue(_on_page(name, o_names), name)
        for name in ('Gary Connor', 'Mark Arcy', 'Paul Neil'):
            self.assertFalse(_on_page(name, o_names), name)
        # An initial the model leaves out, with or without its dot, and a
        # surname-first table of apostrophe surnames.
        initials = names_text("John A Smith, CEO | Mary J. Watson | Peter R M Brown | O'BRIEN, Patrick | "
                              "D'AMATO, Dan")
        for name in ('John Smith', 'Mary Watson', 'Peter Brown', "Patrick O'Brien", "Dan D'Amato"):
            self.assertTrue(_on_page(name, initials), name)

    def test_an_admin_corrected_korean_row_is_still_listed_under_the_sites_spelling(self):
        # read_name_key is folded (jamo): it recomposes to the syllables on the page.
        row = SimpleNamespace(full_name='김철순', read_name_key=name_key('김철수'))
        self.assertTrue(_listed(row, names_text('김철수, CFO')))
        self.assertFalse(_listed(row, names_text('김철민, CFO')))

    def test_a_name_does_not_span_the_two_sides_of_the_page_text(self):
        # The text is folded twice (as written, and without nicknames and
        # initials), joined by a mark: the end of the one and the start of
        # the other are not neighbours.
        page = names_text('Ann Lee | Bob Roe')
        self.assertFalse(_on_page('Ann Roe', page))
        self.assertFalse(_on_page('Roe Ann', page))
        self.assertTrue(_on_page('Bob Roe', page))

    def test_a_bio_that_changes_a_number_is_not_on_the_page(self):
        page = 'Ms Smith has over 35 years of experience in mining, including senior roles at Barrick Gold from 1995 to 2012.'
        same = 'Ms Smith has over 35 years of experience in mining, including senior roles at Barrick Gold from 1995 to 2012.'
        years = same.replace('35', '30')
        folded = _fold(page, digits=True)
        self.assertEqual(_grounded_bio(same, folded), same)
        self.assertEqual(_grounded_bio(years, folded), '')

    def test_a_row_keyed_under_the_old_fold_still_matches_its_person(self):
        from core.management_extraction import row_key
        old = SimpleNamespace(read_name_key='peter brown1', full_name='Peter Brown')     # digits were kept
        self.assertEqual(row_key(old), 'peter brown')
        self.assertEqual(row_key(SimpleNamespace(read_name_key='', full_name='Peter Brown¹')), 'peter brown')

    def test_neighbours_in_a_list_are_not_one_name(self):
        page = names_text('John Smith / Mary Jones / Peter Brown / Susan Lee')
        for stitched in ('John Jones', 'Mary Brown', 'Peter Lee', 'Smith Mary'):
            self.assertFalse(_on_page(stitched, page), stitched)
        self.assertTrue(_on_page('Mary Jones', page))

    def test_a_long_bio_is_cut_at_a_real_sentence_end(self):
        bio = ' '.join(['Mr. Smith has over 30 years in mining, including senior roles.'] * 40)
        cut = _grounded_bio(bio, _fold(bio, digits=True))
        self.assertLessEqual(len(cut), 1500)
        self.assertTrue(cut.endswith('senior roles.'), cut[-30:])
        quoted = ' '.join(['He says “we build mines.”'] * 80)
        self.assertTrue(_grounded_bio(quoted, _fold(quoted, digits=True)).endswith('mines.”'))
        degree = ' '.join(['He holds a B.Sc. from UBC and was at Acme Inc. in Vancouver for years.'] * 30)
        self.assertTrue(_grounded_bio(degree, _fold(degree, digits=True)).endswith('for years.'))
        # A sentence can end on 'Ltd.' or 'P.Geo.' when a capital follows.
        firm = 'He has thirty years in mining. ' * 8 + 'He was a director of Acme Ltd. ' + 'X' * 1600
        self.assertTrue(_grounded_bio(firm, _fold(firm, digits=True)).endswith('Acme Ltd.'))
        qp = 'Jane has thirty years in mining. ' * 8 + 'She is Jane Doe, P.Geo. ' + 'X' * 1600
        self.assertTrue(_grounded_bio(qp, _fold(qp, digits=True)).endswith('P.Geo.'))
        french = ' '.join(['Il dit « nous construisons des mines. »'] * 60)
        self.assertTrue(_grounded_bio(french, _fold(french, digits=True)).endswith('mines. »'))

    def test_names(self):
        # One token is a name only in a script written without spaces.
        for junk in ('Yukon Metals Announces', 'Senior Vice', 'High Potential Assets', 'South America',
                     'Read Bio Manish Grigo 2', 'Read More', 'Chief Executive', 'Leadership', 'Vacant', 'Jo',
                     'Vacancy', 'TBC', 'N/A', 'Treasurer', 'Kpmg', 'Smith', 'Sukarno', '董事会', '管理团队',
                     '이사회', '이사', '경영진', '委員会', '董事长', '独立董事', '总经理', '副总裁', '董事会成员',
                     '代表取締役', '대표이사', '사외이사', '董事会：', '联系我们：'):
            self.assertFalse(plausible_name(junk), junk)
        # A label as a substring of a real given name is still a name.
        for real in ('이사랑', '이사벨', '이경영', '임원식', '김팀', '김철수', 'ジョン・スミス'):
            self.assertTrue(plausible_name(real), real)
        for real in ('Laurence (Laurie) Marsland', 'Gary O’Connor', 'Mary-Lynn Oke', 'Jean-Francois Montreuil',
                     'David Read', 'Peter Senior', 'Thomas More', 'Ma. del Carmen Pérez de la Fuente García',
                     '王 伟', '王建国'):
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

    def test_a_site_header_inside_a_wrapper_is_dropped(self):
        html = ('<html><body><div id="page"><div class="site-header">TSXV: ABC Last updated Oct 1</div>'
                '<p>Jane Doe</p><p>CFO</p></div></body></html>')
        self.assertNotIn('TSXV', render_page(html, 'https://x.com/team').text)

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

    def test_a_long_page_keeps_what_was_cut(self):
        html = ('<html><body>' + ''.join(f'<p>Person number {i}, a Director of things</p>' for i in range(1500))
                + '<p>Zed Last</p></body></html>')
        page = render_page(html, 'https://x.com/team')
        self.assertLessEqual(len(page.text), MAX_PAGE_CHARS + 30)
        self.assertIn('Zed Last', page.cut_text)

    def test_srcset_and_photo_names(self):
        self.assertEqual(_pick_srcset('https://c.com/upload/c_fill,w_150/j.jpg 150w, '
                                      'https://c.com/upload/c_fill,w_300/j.jpg 300w, '
                                      'https://c.com/upload/c_fill,w_600/j.jpg 600w'),
                         'https://c.com/upload/c_fill,w_300/j.jpg')
        for person in ('/john-barrow.jpg', '/d-sparrow.png', '/Ian-Bannerman.jpg', '/Scott-Maple.jpg',
                       '/jane-doe-closeup.jpg', '/Peter-Flagg.jpg', '/close-up-portrait.jpg', '/jane-close.jpg'):
            self.assertFalse(_not_photo(person), person)
        for icon in ('/site-logo.png', '/icon-arrow.jpg', '/linkedin.png', '/logo2.jpg', '/menu-close.png',
                     '/home-banner-bg.jpg', '/banner2.jpg', '/team-banner.jpg', '/about-us-banner.jpg',
                     '/management-background.jpg', '/banner-scaled.jpg', '/project-map.jpg', '/social-share.jpg',
                     '/canada-flag.png', '/close-btn-white.png'):
            self.assertTrue(_not_photo(icon), icon)

    def test_a_mobile_linkedin_link_is_a_profile(self):
        page = render_page('<html><body><p>Jane Doe, CFO <a href="https://m.linkedin.com/in/janedoe">in</a></p>'
                           '</body></html>', 'https://x.com/team')
        self.assertEqual(page.linkedin, {'https://m.linkedin.com/in/janedoe'})

    def test_hash_ignores_share_prices_and_dates(self):
        def page(price, day):
            return RenderedPage(url='https://x.com/team',
                                text=f'Market Price: ${price}\nLast Update: 2026-10-{day}\nJane Doe\nCFO')
        self.assertEqual(content_hash([page('0.42', '01')]), content_hash([page('0.43', '02')]))
        self.assertNotEqual(content_hash([page('0.42', '01')]),
                            content_hash([RenderedPage(url='https://x.com/team', text='John Roe\nCFO')]))

    def test_hash_ignores_dates_in_words_and_follows_the_salt(self):
        def page(stamp):
            return RenderedPage(url='https://x.com/team', text=f'Jane Doe\nCFO\nLast updated {stamp}')
        self.assertEqual(content_hash([page('Oct 1, 2026 4:00 PM EDT Up 0.01')]),
                         content_hash([page('Nov 3, 2026 4:00 PM EST Down 0.02')]))
        self.assertNotEqual(content_hash([page('x')], salt='a'), content_hash([page('x')], salt='b'))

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

    def test_a_team_link_is_a_label_not_a_headline(self):
        html = ('<a href="/military-metals-announces-thomas-huser-appointed-as-executive-chairman/">'
                'Military Metals Announces Thomas Huser Appointed as Executive Chairman</a>'
                '<a href="/2025/06/02/xyz-welcomes-jane-doe-to-leadership-team/">XYZ welcomes Jane Doe to '
                'leadership team</a>'
                '<a href="/esg/our-people-and-communities/">Our People and Communities</a>'
                '<a href="/investors/events/meet-management-at-pdac/">Meet Management at PDAC</a>'
                '<a href="/wordpress/about/management-team/">Team</a>'
                '<a href="/notre-equipe/">Notre équipe</a>'
                '<a href="/xyz-leadership/">XYZ Leadership</a>')
        team, _ = discover_team_links(html, 'https://x.com/')
        self.assertEqual(team, ['https://x.com/wordpress/about/management-team/', 'https://x.com/notre-equipe/',
                                'https://x.com/xyz-leadership/'])

    def test_a_post_is_recognised_by_its_markup(self):
        self.assertTrue(looks_like_post(parse_html('<html><body class="single single-post postid-5"></body></html>')))
        self.assertTrue(looks_like_post(parse_html(
            '<html><head><script type="application/ld+json">{"@graph": [{"@type": "WebPage"}, '
            '{"@type": "NewsArticle"}]}</script></head><body class="page"></body></html>')))
        self.assertFalse(looks_like_post(parse_html(
            '<html><head><script type="application/ld+json">{"@graph": [{"@type": "WebPage"}]}</script>'
            '</head><body class="page page-id-4 single-team"></body></html>')))

    def test_release_keys_leave_out_team_labels_and_the_homepage(self):
        keys = release_keys(['/xyz-announces-new-cfo/', 'https://x.com/management/', '/', '/?p=12',
                             '/?page_id=7', '/about-us/', '/who-we-are/', '/company-profile/'], 'x.com')
        self.assertEqual(keys, {loose_key(page_key('https://x.com/xyz-announces-new-cfo/')),
                                loose_key(page_key('https://x.com/?p=12'))})
        # A website with a path is the website, whatever the news scrape stored.
        self.assertEqual(release_keys(['/en/', 'https://x.com/en'], 'https://x.com/en/'), set())

    def test_a_query_names_a_release_whatever_its_path(self):
        keys = release_keys(['/news/releases/index.php?content_id=1141', '/en/?p=55', '/management/?lang=en',
                             '/index.php?page_id=4', '/about/management/?hsLang=en', '/team/?ver=2',
                             '/index.php?option=com_content&view=article&id=123',
                             '/index.php?option=com_content&view=article&id=1141:xyz-appoints-ceo&catid=8',
                             '/index.aspx?NewsID=55', '/?articleid=77'], 'https://x.com')
        self.assertEqual(keys, {'x.com/news/releases/index.php?content_id=1141', 'x.com/en?p=55',
                                'x.com/index.php?option=com_content&view=article&id=123',
                                'x.com/index.php?option=com_content&view=article&id=1141:xyz-appoints-ceo&catid=8',
                                'x.com/index.aspx?NewsID=55', 'x.com?articleid=77'})

    def test_three_cut_pages_all_fit(self):
        pages = [RenderedPage(url=f'https://x.com/{n}', text='x' * MAX_PAGE_CHARS + '\n[... page truncated]')
                 for n in ('management', 'board', 'advisors')]
        crawl = _within_budget(TeamPages(pages=pages))
        self.assertEqual((len(crawl.pages), crawl.overflow), (3, []))

    def test_release_keys_ignore_the_scheme(self):
        self.assertEqual(release_keys(['http://x.com/xyz-appoints-a-new-cfo/'], 'https://x.com'),
                         {'x.com/xyz-appoints-a-new-cfo'})

    def test_french_and_compound_release_paths_are_not_team_links(self):
        html = ('<a href="/fr/communiques-de-presse/nomination-au-conseil/">Nomination au conseil</a>'
                '<a href="/newsroom/board-changes/">Board Changes</a>'
                '<a href="/pressroom/new-director/">New Director</a>'
                '<a href="/wordpress/about/management-team/">Team</a>')
        team, _ = discover_team_links(html, 'https://x.com/')
        self.assertEqual(team, ['https://x.com/wordpress/about/management-team/'])


class PendingChangeTests(SimpleTestCase):
    def test_the_map_reads_both_stored_forms(self):
        now = timezone.now()
        old = now - timedelta(days=2)
        legacy = pending_map({'add': ['ann one'], 'remove': [], 'since': (now - timedelta(hours=1)).isoformat()}, now)
        self.assertEqual(legacy['add'], {'ann one': now - timedelta(hours=1)})
        self.assertEqual(confirmable(pending_map({'add': ['ann one'], 'remove': []}, now), now)['add'], {'ann one'})
        per_key = pending_map({'add': {'ann one': old.isoformat()}, 'remove': {'bob two': now.isoformat()}}, now)
        self.assertEqual(confirmable(per_key, now), {'add': {'ann one'}, 'remove': set()})

    def test_stored_names_keep_their_first_sighting_and_the_rest_drop(self):
        now = timezone.now()
        seen = now - timedelta(hours=5)
        pmap = {'add': {'ann one': seen}, 'remove': {'old one': seen}}
        stored = stored_pending(pmap, {'add': ['ann one', 'new one'], 'remove': []}, now)
        self.assertEqual(stored, {'add': {'ann one': seen.isoformat(), 'new one': now.isoformat()},
                                  'remove': {}})
        self.assertGreater(MIN_CONFIRM_GAP, timedelta(hours=5))


class CacheLockTests(SimpleTestCase):
    def test_a_redis_lock_that_is_no_longer_ours_is_neither_renewed_nor_released(self):
        class LockError(Exception):
            pass

        lock = mock.Mock()
        lock.acquire.return_value = True
        lock.reacquire.side_effect = LockError('not owned')
        lock.release.side_effect = LockError('not owned')
        fake_cache = mock.Mock(lock=mock.Mock(return_value=lock))
        with mock.patch('core.tasks_management.cache', fake_cache):
            held = CacheLock('mgmt-run-lock', 60, 'nightly')
            self.assertTrue(held.acquire())
            lock.acquire.assert_called_once_with(blocking=False)
            self.assertFalse(held.renew())
            held.release()                              # swallowed: someone else's now
        fake_cache.lock.assert_called_once_with('mgmt-run-lock', timeout=60, thread_local=False)


class _FakeCrawler:
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _gather(pages, website='https://x.com', override='', known=None, exclude=None, plain=None, waited=None,
            deadline=None):
    """Run gather_team_pages over a dict {url: html or (html, served url)};
    returns (result, fetched). `plain`: {url: html} a plain HTTP request
    answers with (nothing by default). `waited`: {url: html} the browser is
    served when it waits out a challenge (the same page again by default)."""
    fetched = []

    def fake_plain(url, proxy_url=''):
        return ((plain or {})[url], url) if url in (plain or {}) else None

    async def fake_fetch(crawler, url, config):
        fetched.append(url)
        patient = getattr(config, 'delay_before_return_html', 0) >= management_scraper._CHALLENGE_WAIT_S
        got = (waited or {}).get(url, pages.get(url)) if patient else pages.get(url)
        if got is None or got is management_scraper._NOT_LOADED:
            return got
        return got if isinstance(got, tuple) else (got, url)

    with mock.patch.object(management_scraper, '_fetch_page', fake_fetch), \
            mock.patch.object(management_scraper, '_fetch_plain', fake_plain), \
            mock.patch.object(management_scraper, 'is_safe_candidate_url', lambda url: True), \
            mock.patch.object(management_scraper, '_PER_PAGE_DELAY_S', 0), \
            mock.patch('crawl4ai.AsyncWebCrawler', _FakeCrawler):
        result = asyncio.run(management_scraper.gather_team_pages(website, override, known, exclude=exclude,
                                                                  deadline=deadline))
    return result, fetched


TEAM = ('<html><body><h2>Management</h2><p>Jane Doe</p><p>President &amp; CEO</p><p>John Roe</p><p>CFO</p>'
        '<p>Ann Lee</p><p>VP Exploration</p><p>Bob Ray</p><p>Corporate Secretary</p>'
        '<a href="/board">Board of Directors</a></body></html>')
BOARD = ('<html><body><h2>Board</h2><p>Ed Fox</p><p>Chair</p><p>Di Lo</p><p>Director</p><p>Al Ng</p>'
         '<p>Director</p><p>Cy Po</p><p>Director</p><a href="/management">Management</a></body></html>')
RELEASE = ('<html><body class="single single-post postid-9"><h1>XYZ Appoints Jane Doe as Executive Chairman'
           '</h1><p>Jane Doe joins as Chairman and Director.</p><p>Scott Eldridge</p>'
           '<p>President and Chief Executive Officer</p></body></html>')


class DiscoveryTests(SimpleTestCase):
    def test_override_is_read_without_discovery(self):
        small = '<html><body><h2>Our Team</h2><p>Jane Doe</p><p>President &amp; CEO</p></body></html>'
        result, fetched = _gather({'https://x.com/people/': small}, override='https://x.com/people/')
        self.assertEqual([p.url for p in result.pages], ['https://x.com/people/'])
        self.assertEqual(fetched, ['https://x.com/people/'])

    def test_a_team_link_that_did_not_load_is_a_failure_to_look_at_again(self):
        home = '<html><body><a href="/management">Management</a></body></html>'
        result, _ = _gather({'https://x.com': home, 'https://x.com/management': management_scraper._NOT_LOADED})
        self.assertEqual((result.failed, result.reached_site), (['https://x.com/management'], True))
        # ... a page that is gone (404 / 410) is not: the site has no such page.
        result, _ = _gather({'https://x.com': home})
        self.assertEqual(result.failed, [])

    def test_a_sibling_that_did_not_load_does_not_fail_a_recheck_of_known_pages(self):
        home = '<html><body><a href="/management">Management</a></body></html>'
        result, fetched = _gather({'https://x.com': home, 'https://x.com/management': TEAM,
                                   'https://x.com/board': management_scraper._NOT_LOADED},
                                  known=['https://x.com/management'])
        self.assertEqual((result.failed, [p.url for p in result.pages]), ([], ['https://x.com/management']))
        self.assertNotIn('https://x.com', fetched)                   # the known-pages early return held

    def test_a_bot_challenge_on_a_labelled_team_link_is_a_failure_to_look_at_again(self):
        home = '<html><body><a href="/management">Management</a></body></html>'
        challenge = ('<html><body><h1>Just a moment...</h1><p>Checking your browser before accessing the site. '
                     'Please enable JavaScript and cookies to continue.</p></body></html>')
        result, _ = _gather({'https://x.com': home, 'https://x.com/management': challenge})
        self.assertEqual(result.failed, ['https://x.com/management'])
        # ... unless a plain request is answered with the page (Chesapeake
        # Gold challenges the headless browser only): then it is read.
        result, _ = _gather({'https://x.com': home, 'https://x.com/management': challenge},
                            plain={'https://x.com/management': TEAM})
        self.assertEqual((result.failed, [p.url for p in result.pages]), ([], ['https://x.com/management']))
        # The challenge's own script passes when the browser waits (SiteGround,
        # the 'One moment, please...' loader): the page is read, no plain request.
        result, fetched = _gather({'https://x.com': home, 'https://x.com/management': challenge},
                                  waited={'https://x.com/management': TEAM})
        self.assertEqual((result.failed, [p.url for p in result.pages]), ([], ['https://x.com/management']))
        self.assertEqual(fetched[:3], ['https://x.com', 'https://x.com/management', 'https://x.com/management'])
        # A challenge known by its title alone; every challenged page gets
        # its own wait until the read's allowance of waits is spent.
        robot = '<html><head><title>Robot Challenge Screen</title></head><body><p>Verifying</p></body></html>'
        self.assertEqual(management_scraper._unusable(parse_html(robot)), 'challenge')
        two = '<html><body><a href="/management">Management</a><a href="/board">Board</a></body></html>'
        pages = {'https://x.com': two, 'https://x.com/management': robot, 'https://x.com/board': robot}
        result, fetched = _gather(pages)
        self.assertEqual((fetched.count('https://x.com/management'), fetched.count('https://x.com/board')), (2, 2))
        with mock.patch.object(management_scraper, '_CHALLENGE_WAITS_PER_READ', 1):
            result, fetched = _gather(pages)
        self.assertEqual((fetched.count('https://x.com/management'), fetched.count('https://x.com/board')), (2, 1))
        self.assertEqual(result.failed, ['https://x.com/management', 'https://x.com/board'])
        # Gone once the wait is past the challenge (a 404, or a soft 404):
        # the site has no such page, which is not a failure to look at again.
        result, _ = _gather({'https://x.com': home, 'https://x.com/management': challenge},
                            waited={'https://x.com/management': None})
        self.assertEqual(result.failed, [])
        gone = '<html><body><h1>Page not found</h1></body></html>'
        result, _ = _gather({'https://x.com': home, 'https://x.com/management': challenge},
                            waited={'https://x.com/management': gone})
        self.assertEqual(result.failed, [])
        # A plain answer without the team in it (a script shell) is not the
        # page: taken as loaded it would read as the page without its people.
        shell = '<html><body><a href="/board">Board of Directors</a><div id="app"></div></body></html>'
        result, _ = _gather({'https://x.com': home, 'https://x.com/management': challenge},
                            plain={'https://x.com/management': shell})
        self.assertEqual((result.failed, result.pages), (['https://x.com/management'], []))
        # ... the admin's override included: the browser route runs the
        # page's script, the plain one does not, so a plain shell of the
        # override would read as the team gone and two reads would retire
        # it. A plain answer with two role words is a page that did not load;
        # one with the team in it is read whatever else it holds.
        small = '<html><body><h2>Board</h2><p>Ann Lee</p><p>Director</p><p>Bob Ray</p><p>Director</p></body></html>'
        result, _ = _gather({'https://x.com/people/': challenge}, override='https://x.com/people/',
                            plain={'https://x.com/people/': small})
        self.assertEqual((result.pages, result.failed), ([], ['https://x.com/people/']))
        result, _ = _gather({'https://x.com/people/': challenge}, override='https://x.com/people/',
                            plain={'https://x.com/people/': BOARD})
        self.assertEqual(([p.url for p in result.pages], result.failed), (['https://x.com/people/'], []))
        # A refused shell on the homepage does not count as reaching the
        # site, so no conventional-path sweep starts on a challenged host.
        result, fetched = _gather({'https://x.com': challenge}, plain={'https://x.com': shell})
        self.assertEqual((result.reached_site, result.pages), (False, []))
        self.assertEqual(set(fetched), {'https://x.com'})
        # A retry redirected to a page this read already loaded is that page:
        # it gains the URL as a key and is not rendered a second time.
        both = '<html><body><a href="/management">Management</a><a href="/board">Board</a></body></html>'
        result, _ = _gather({'https://x.com': both, 'https://x.com/management': TEAM, 'https://x.com/board': challenge},
                            waited={'https://x.com/board': (TEAM, 'https://x.com/management')})
        self.assertEqual([p.url for p in result.pages], ['https://x.com/management'])
        self.assertEqual(result.pages[0].keys, {page_key('https://x.com/management'), page_key('https://x.com/board')})
        # Neither route starts when the read's deadline would pass before it
        # could finish: the wait is the page timeout plus the wait itself.
        with mock.patch.object(management_scraper.time, 'monotonic', return_value=100.0):
            result, fetched = _gather({'https://x.com': home, 'https://x.com/management': challenge},
                                      waited={'https://x.com/management': TEAM},
                                      plain={'https://x.com/management': TEAM}, deadline=130.0)
        self.assertEqual((result.pages, fetched.count('https://x.com/management')), ([], 1))
        with mock.patch.object(management_scraper.time, 'monotonic', return_value=100.0):
            result, fetched = _gather({'https://x.com': home, 'https://x.com/management': challenge},
                                      waited={'https://x.com/management': TEAM}, deadline=150.0)
        self.assertEqual(([p.url for p in result.pages], fetched.count('https://x.com/management')),
                         (['https://x.com/management'], 2))
        # A plain request answered with a challenge too changes nothing.
        result, _ = _gather({'https://x.com': home, 'https://x.com/management': challenge},
                            plain={'https://x.com/management': challenge})
        self.assertEqual(result.failed, ['https://x.com/management'])

    def test_a_second_known_url_served_as_a_loaded_page_is_one_of_its_keys(self):
        # /board now 301s to /management, which this read loaded first: the
        # people read from /board are from that page (so a departed director
        # is found gone, and someone past its cut is not retired at 75 days).
        result, _ = _gather({'https://x.com/management': TEAM, 'https://x.com/board': (TEAM, 'https://x.com/management')},
                            known=['https://x.com/management', 'https://x.com/board'])
        self.assertEqual([p.url for p in result.pages], ['https://x.com/management'])
        self.assertEqual(result.pages[0].keys, {page_key('https://x.com/management'), page_key('https://x.com/board')})

    def test_a_fetch_tells_a_gone_page_from_one_that_did_not_load(self):
        from crawl4ai import AsyncWebCrawler  # noqa: F401  (the fake below replaces it)

        class Result:
            def __init__(self, status, ok=True, html='<html></html>'):
                self.status_code, self.success, self.html, self.redirected_url = status, ok, html, None

        def fetch(result):
            class Crawler:
                async def arun(self, url, config):
                    if isinstance(result, Exception):
                        raise result
                    return result
            return asyncio.run(management_scraper._fetch_page(Crawler(), 'https://x.com/t', None))

        self.assertEqual(fetch(Result(200)), ('<html></html>', 'https://x.com/t'))
        for gone in (404, 410):
            self.assertIsNone(fetch(Result(gone)))
        for lasting in (Result(503), Result(429), Result(403), Result(200, ok=False), Result(200, html=''),
                        TimeoutError('25 s')):
            self.assertIs(fetch(lasting), management_scraper._NOT_LOADED)
        soup = parse_html('<html><body><h1>Just a moment...</h1><p>Checking your browser before accessing the '
                          'site. Please enable JavaScript and cookies to continue.</p></body></html>')
        self.assertEqual(management_scraper._unusable(soup), 'challenge')
        self.assertEqual(management_scraper._unusable(parse_html(TEAM)), '')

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

    def test_two_known_pages_that_link_each_other_are_a_complete_read(self):
        result, fetched = _gather({'https://x.com/management': TEAM, 'https://x.com/board': BOARD},
                                  known=['https://x.com/management', 'https://x.com/board'])
        self.assertEqual(result.failed, [])
        self.assertEqual(fetched, ['https://x.com/management', 'https://x.com/board'])

    def test_a_stored_release_is_refused_and_discovery_finds_the_team(self):
        home = '<html><body><a href="/about-us/management">Management</a></body></html>'
        release = 'https://x.com/xyz-appoints-jane-doe-as-executive-chairman'
        result, _ = _gather({'https://x.com': home, release: RELEASE,
                             'https://x.com/about-us/management': TEAM, 'https://x.com/board': BOARD},
                            known=[release])
        self.assertEqual((result.refused, result.failed), ([release], []))
        self.assertEqual({p.url for p in result.pages},
                         {'https://x.com/about-us/management', 'https://x.com/board'})

    def test_a_release_stored_beside_the_team_pages_is_dropped_without_a_sweep(self):
        release = 'https://x.com/xyz-strengthens-board-of-directors/'
        result, fetched = _gather({'https://x.com/management': TEAM, 'https://x.com/board': BOARD},
                                  known=['https://x.com/management', 'https://x.com/board', release],
                                  exclude=release_keys([release], 'https://x.com'))
        self.assertEqual((result.refused, result.failed), ([release], []))
        self.assertEqual(fetched, ['https://x.com/management', 'https://x.com/board'])

    def test_the_companys_own_releases_are_never_loaded(self):
        home = ('<html><body><a href="/board-changes/">Board Changes</a>'
                '<a href="/management">Management</a></body></html>')
        result, fetched = _gather({'https://x.com': home, 'https://x.com/management': TEAM,
                                   'https://x.com/board': BOARD},
                                  exclude=release_keys(['/board-changes/'], 'https://x.com'))
        self.assertNotIn('https://x.com/board-changes/', fetched)
        self.assertIn('https://x.com/management', [p.url for p in result.pages])

    def test_a_release_stored_over_http_is_refused_over_https(self):
        release = 'https://x.com/xyz-strengthens-board-of-directors/'
        result, fetched = _gather({'https://x.com/management': TEAM, 'https://x.com/board': BOARD},
                                  known=['https://x.com/management', 'https://x.com/board', release],
                                  exclude=release_keys(['http://x.com/xyz-strengthens-board-of-directors/'],
                                                       'https://x.com'))
        self.assertEqual(result.refused, [release])
        self.assertNotIn(release, fetched)

    def test_a_new_domain_reached_first_by_a_redirect_is_where_paths_are_guessed(self):
        home = '<html><body><p>Welcome</p></body></html>'
        result, fetched = _gather({'https://new.com/about/management': (home, 'https://new.com/'),
                                   'https://old.com': (home, 'https://new.com/')},
                                  website='https://old.com', known=['https://new.com/about/management'])
        guesses = fetched[2:]
        self.assertTrue(guesses)
        self.assertTrue(all(u.startswith('https://new.com/') for u in guesses), guesses)

    def test_a_bilingual_site_is_read_in_one_language(self):
        en_team = TEAM.replace('/board', '/en/board').replace('</body>', '<a href="/fr/equipe">Équipe</a></body>')
        known = ['https://x.com/en/team', 'https://x.com/en/board', 'https://x.com/fr/equipe',
                 'https://x.com/fr/conseil']
        result, fetched = _gather({'https://x.com/en/team': en_team, 'https://x.com/en/board': BOARD,
                                   'https://x.com/fr/equipe': TEAM, 'https://x.com/fr/conseil': BOARD},
                                  known=known)
        self.assertEqual([p.url for p in result.pages], ['https://x.com/en/team', 'https://x.com/en/board'])
        self.assertEqual((result.failed, result.refused), ([], []))

    def test_a_known_page_now_redirecting_home_still_finds_the_new_page(self):
        home = '<html><body><a href="/company/leadership-team">Leadership Team</a></body></html>'
        result, fetched = _gather({'https://x.com/about/management': (home, 'https://x.com/'),
                                   'https://x.com/company/leadership-team': TEAM, 'https://x.com/board': BOARD},
                                  known=['https://x.com/about/management'])
        self.assertEqual(result.failed, ['https://x.com/about/management'])
        self.assertIn('https://x.com/company/leadership-team', [p.url for p in result.pages])
        self.assertNotIn('https://x.com', fetched)          # the redirect already loaded the homepage

    def test_a_website_that_moved_domain_is_read_on_the_new_one(self):
        home = '<html><body><a href="/about/management">Management</a></body></html>'
        result, _ = _gather({'https://old.com': (home, 'https://new.com/'),
                             'https://new.com/about/management': TEAM, 'https://new.com/board': BOARD},
                            website='https://old.com')
        self.assertEqual({p.url for p in result.pages},
                         {'https://new.com/about/management', 'https://new.com/board'})

    def test_an_about_page_that_is_a_team_page_has_its_board_followed(self):
        home = '<html><body><a href="/about-us">About Us</a></body></html>'
        result, _ = _gather({'https://x.com': home, 'https://x.com/about-us': TEAM, 'https://x.com/board': BOARD})
        self.assertEqual({p.url for p in result.pages}, {'https://x.com/about-us', 'https://x.com/board'})

    def test_a_dead_site_skips_the_conventional_sweep(self):
        result, fetched = _gather({})
        self.assertFalse(result.reached_site)
        self.assertEqual(fetched, ['https://x.com'])

    def test_no_page_loads_after_the_deadline(self):
        with mock.patch('crawl4ai.AsyncWebCrawler', _FakeCrawler):
            result = asyncio.run(management_scraper.gather_team_pages(
                'https://x.com', deadline=time.monotonic() - 1))
        self.assertTrue(result.out_of_time)
        self.assertEqual(result.pages_fetched, 0)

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


class SharedCrawlerTests(SimpleTestCase):
    def _shared(self, alive, results):
        shared = management_scraper.SharedCrawler.__new__(management_scraper.SharedCrawler)
        shared.started = time.monotonic()
        shared.restarts = []

        def restart(why):
            shared.restarts.append(why)
            shared.started = time.monotonic()
            alive[0] = True
        shared._restart = restart
        shared.alive = lambda: alive[0]
        shared._run = lambda *a: results.pop(0)
        return shared

    def test_a_dead_browser_is_replaced_and_the_read_done_again(self):
        alive = [True]
        results = [TeamPages(reached_site=False), TeamPages(reached_site=True)]
        shared = self._shared(alive, results)

        def run(*a):
            alive[0] = False                   # the browser dies during this read
            return TeamPages(reached_site=False)
        shared._run = lambda *a: run() if not shared.restarts else TeamPages(reached_site=True)
        self.assertTrue(shared.gather('https://x.com').reached_site)
        self.assertEqual(len(shared.restarts), 1)

    def test_an_unreachable_site_with_a_live_browser_is_not_read_twice(self):
        shared = self._shared([True], [TeamPages(reached_site=False)])
        self.assertFalse(shared.gather('https://x.com').reached_site)
        self.assertEqual(shared.restarts, [])

    def test_an_old_browser_is_replaced_before_the_cleanup_task_kills_it(self):
        shared = self._shared([True], [TeamPages(reached_site=True)])
        shared.started = time.monotonic() - shared.RECYCLE_AFTER_S - 1
        shared.gather('https://x.com')
        self.assertEqual(len(shared.restarts), 1)


# cache.clear() and the read / run locks must never touch a shared Redis.
LOCAL_CACHE = override_settings(CACHES={'default': {
    'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'tests-management'}})


def _people(*names, title='Director', group='board', source='https://x.com/team'):
    return [{'full_name': n, 'credentials': '', 'title': title, 'group': group, 'is_director': True,
             'biography': '', 'photo_url': '', 'linkedin_url': '', 'source_url': source}
            for n in names]


def _shown(company):
    return set(CompanyPerson.displayed(company.id).values_list('full_name', flat=True))


@LOCAL_CACHE
class ApplyPeopleTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Test Gold Corp.', is_active=True, status='public',
                                              website='https://x.com')

    def test_a_change_applies_when_the_next_read_agrees(self):
        first = apply_people(self.company, _people('Ann One', 'Bob Two', 'Cy Three', 'Di Four'))
        self.assertTrue(first['first_read'])
        self.assertEqual(first['created'], 4)
        second = apply_people(self.company, _people('Ann One', 'Bob Two', 'Cy Three', 'Ed Five'))
        self.assertTrue(second['held'])
        self.assertEqual(second['pending'], {'add': ['ed five'], 'remove': ['di four']})
        self.assertEqual((second['created'], second['retired']), (0, 0))
        self.assertEqual(_shown(self.company), {'Ann One', 'Bob Two', 'Cy Three', 'Di Four'})
        third = apply_people(self.company, _people('Ann One', 'Bob Two', 'Cy Three', 'Ed Five'),
                             pending=second['pending'])
        self.assertFalse(third['held'])
        self.assertEqual((third['created'], third['retired']), (1, 1))
        self.assertEqual(_shown(self.company), {'Ann One', 'Bob Two', 'Cy Three', 'Ed Five'})

    def test_a_change_the_next_read_does_not_show_is_dropped(self):
        apply_people(self.company, _people('Ann One', 'Bob Two', 'Cy Three', 'Di Four'))
        missed = apply_people(self.company, _people('Ann One', 'Bob Two', 'Cy Three'))   # the model skipped Di
        back = apply_people(self.company, _people('Ann One', 'Bob Two', 'Cy Three', 'Di Four'),
                            pending=missed['pending'])
        self.assertFalse(back['held'])
        self.assertEqual(back['retired'], 0)
        self.assertEqual(len(_shown(self.company)), 4)

    def test_a_big_drop_and_a_new_team_both_wait(self):
        apply_people(self.company, _people('Ann One', 'Bob Two', 'Cy Three', 'Di Four'))
        held = apply_people(self.company, _people('Zed Acquirer', 'Yan Acquirer'))
        self.assertTrue(held['held'])
        self.assertEqual(_shown(self.company), {'Ann One', 'Bob Two', 'Cy Three', 'Di Four'})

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
        self.assertFalse(saved['held'])
        self.assertEqual(CompanyPerson.displayed(self.company.id).count(), 5)

    def test_someone_past_the_cut_is_still_listed(self):
        apply_people(self.company, _people('Ann One', 'Bob Two', 'Cy Three', 'Di Four'))
        team = page_key('https://x.com/team')
        saved = apply_people(self.company, _people('Ann One', 'Bob Two', 'Cy Three'), pages_read={team},
                             beyond_cut={team: 'di four director'})
        self.assertFalse(saved['held'])
        self.assertEqual(len(_shown(self.company)), 4)

    def test_someone_unseen_for_months_is_retired_on_the_second_read(self):
        apply_people(self.company, _people('Ann One', 'Bob Two', source='https://x.com/old-board'))
        CompanyPerson.objects.filter(full_name='Bob Two').update(
            last_seen_at=timezone.now() - timedelta(days=80))
        first = apply_people(self.company, _people('Ann One', source='https://x.com/board'),
                             pages_read={page_key('https://x.com/board')})
        self.assertEqual((first['retired'], first['pending']['remove']), (0, ['bob two']))
        second = apply_people(self.company, _people('Ann One', source='https://x.com/board'),
                              pages_read={page_key('https://x.com/board')}, pending=first['pending'])
        self.assertEqual(second['retired'], 1)
        self.assertFalse(CompanyPerson.objects.get(full_name='Bob Two').is_current)

    def test_an_admins_edits_survive_reads(self):
        apply_people(self.company, _people('Ann One', 'Bob Two'))
        CompanyPerson.objects.filter(full_name='Ann One').update(full_name='Anne One', title='Chair',
                                                                 admin_locked=True)
        CompanyPerson.objects.filter(full_name='Bob Two').update(is_current=False, admin_locked=True)
        for _ in range(2):
            saved = apply_people(self.company, _people('Ann One', 'Bob Two'))
            self.assertFalse(saved['held'])
        self.assertEqual(CompanyPerson.objects.filter(company=self.company).count(), 2)
        self.assertEqual(CompanyPerson.objects.get(full_name='Anne One').title, 'Chair')
        self.assertEqual(_shown(self.company), {'Anne One'})

    def test_a_name_clash_keeps_the_admins_current_row(self):
        apply_people(self.company, _people('Ann One', 'Bob Two'))
        CompanyPerson.objects.filter(full_name='Bob Two').update(is_current=False)
        CompanyPerson.objects.create(company=self.company, full_name='Bob Two', role_type='board_director',
                                     read_name_key='bob two', admin_locked=True, is_current=True,
                                     last_seen_at=timezone.now(), title='Chair')
        for _ in range(2):
            apply_people(self.company, _people('Ann One', 'Bob Two'))
        self.assertEqual(list(CompanyPerson.displayed(self.company.id).filter(full_name='Bob Two')
                              .values_list('title', flat=True)), ['Chair'])

    def test_retiring_marks_the_row_changed(self):
        apply_people(self.company, _people('Ann One', 'Bob Two'))
        before = CompanyPerson.objects.get(full_name='Bob Two').updated_at
        first = apply_people(self.company, _people('Ann One'))
        apply_people(self.company, _people('Ann One'), pending=first['pending'])
        self.assertGreater(CompanyPerson.objects.get(full_name='Bob Two').updated_at, before)

    def test_a_shown_locked_row_is_never_retired_by_a_read(self):
        apply_people(self.company, _people('Ann One', 'Bob Two'))
        CompanyPerson.objects.filter(full_name='Bob Two').update(admin_locked=True)
        saved = apply_people(self.company, _people('Ann One'))
        saved = apply_people(self.company, _people('Ann One'), pending=saved['pending'])
        self.assertEqual(saved['retired'], 0)
        CompanyPerson.objects.update(last_seen_at=timezone.now() - timedelta(days=80))
        mark_seen(self.company, set())
        self.assertIn('Bob Two', _shown(self.company))

    def test_past_the_cut_is_checked_by_the_site_spelling(self):
        apply_people(self.company, _people('Ann One', 'Jhon Smith'))
        CompanyPerson.objects.filter(full_name='Jhon Smith').update(full_name='John Smith')
        team = page_key('https://x.com/team')
        saved = apply_people(self.company, _people('Ann One'), pages_read={team},
                             beyond_cut={team: 'jhon smith director'})
        self.assertFalse(saved['held'])

    def test_an_admin_rename_keeps_the_site_spelling(self):
        from core.admin import CompanyPersonAdmin
        apply_people(self.company, _people('Ann One', 'Jhon Smith'))
        row = CompanyPerson.objects.get(full_name='Jhon Smith')
        CompanyPerson.objects.filter(pk=row.pk).update(read_name_key='')    # a row read before 0102
        row.refresh_from_db()
        row.full_name = 'John Smith'
        form = SimpleNamespace(changed_data=['full_name'], initial={'full_name': 'Jhon Smith'})
        CompanyPersonAdmin(CompanyPerson, None).save_model(None, row, form, True)
        row.refresh_from_db()
        self.assertEqual((row.read_name_key, row.admin_locked), ('jhon smith', True))
        saved = apply_people(self.company, _people('Ann One', 'Jhon Smith'))
        self.assertFalse(saved['held'])
        self.assertEqual(CompanyPerson.objects.filter(company=self.company).count(), 2)

    def test_an_unchanged_read_confirms_only_the_pages_it_read(self):
        apply_people(self.company, _people('Ann One', source='https://x.com/management')
                     + _people('Bob Two', source='https://x.com/advisors')
                     + _people('Cy Three', source='https://x.com/advisors'))
        CompanyPerson.objects.update(last_seen_at=timezone.now() - timedelta(days=80))
        CompanyPerson.objects.filter(full_name='Cy Three').update(
            last_seen_at=timezone.now() - timedelta(days=30))
        counts = mark_seen(self.company, {page_key('https://x.com/management')})
        self.assertEqual(counts, {'seen': 1, 'retired': 1})
        self.assertEqual(_shown(self.company), {'Ann One', 'Cy Three'})
        cy = CompanyPerson.objects.get(full_name='Cy Three')
        self.assertLess(cy.last_seen_at, timezone.now() - timedelta(days=29))   # not re-stamped

    def test_a_read_naming_nobody_keeps_the_legacy_rows(self):
        legacy = CompanyPerson.objects.create(company=self.company, full_name='Tim Clark', title='CEO',
                                              role_type='executive')
        apply_people(self.company, [])
        legacy.refresh_from_db()
        self.assertTrue(legacy.is_current)                      # still the conviction score's fallback
        apply_people(self.company, _people('Ann One'))
        legacy.refresh_from_db()
        self.assertFalse(legacy.is_current)                     # a team was read to replace it

    def test_a_read_without_bios_keeps_the_bios_on_record(self):
        apply_people(self.company, [dict(p, biography='Ann has thirty years in mining.')
                                    for p in _people('Ann One')])
        apply_people(self.company, _people('Ann One'), keep_bios=True)
        self.assertEqual(CompanyPerson.objects.get(full_name='Ann One').biography,
                         'Ann has thirty years in mining.')
        apply_people(self.company, _people('Ann One'))          # a full read that has none empties it
        self.assertEqual(CompanyPerson.objects.get(full_name='Ann One').biography, '')

    def test_a_read_without_bios_does_not_publish_an_onboarding_bio(self):
        CompanyPerson.objects.create(company=self.company, full_name='Ann One', role_type='executive',
                                     biography='The next person on the page: Bob has twenty years ...')
        apply_people(self.company, _people('Ann One'), keep_bios=True)
        row = CompanyPerson.objects.get(full_name='Ann One')
        self.assertEqual((row.biography, row.last_seen_at is not None), ('', True))

    def test_past_the_cut_means_the_whole_name(self):
        apply_people(self.company, _people('Jo Smith', 'Ann One'))
        CompanyPerson.objects.filter(full_name='Jo Smith').update(read_name_key='jo smith')
        stats = apply_people(self.company, _people('Ann One'), pages_read={page_key('https://x.com/team')},
                             beyond_cut={page_key('https://x.com/team'): names_text('Jo Smithers, CFO')})
        self.assertEqual(stats['pending']['remove'], ['jo smith'])

    def test_legacy_rows_are_never_displayed(self):
        CompanyPerson.objects.create(company=self.company, full_name='Yukon Metals Announces', role_type='executive')
        self.assertEqual(CompanyPerson.displayed(self.company.id).count(), 0)


def _crawl_returning(pages, calls=None, failed=(), reached=True, refused=()):
    async def crawl(website, override='', known_urls=None, crawler=None, exclude=None, deadline=None,
                    proxy_url=''):
        if calls is not None:
            calls.append({'website': website, 'known': list(known_urls or [])})
        return TeamPages(pages=pages, pages_fetched=max(1, len(pages)), reached_site=reached,
                         failed=list(failed), refused=list(refused),
                         refused_keys={page_key(u) for u in refused})
    return crawl


@LOCAL_CACHE
class RefreshTests(TestCase):
    def setUp(self):
        cache.clear()
        self.company = Company.objects.create(name='Test Gold Corp.', is_active=True, status='public',
                                              website='https://x.com')
        self.cfg = pipeline_config()

    def _page(self, names):
        return RenderedPage(url='https://x.com/team', text='\n'.join(f'{n}\nDirector' for n in names),
                            images=set(), linkedin=set(), role_hits=9)

    def _read(self, names, claude=None, failed=(), reached=True, calls=None, refused=(), **kwargs):
        raw = [dict(p, page=1) for p in _people(*names)]
        usage = {'model': 'claude-sonnet-5-5', 'input_tokens': 100, 'output_tokens': 50}
        claude = claude or mock.Mock(return_value=(raw, usage))
        crawl = _crawl_returning([self._page(names)] if names else [], calls, failed, reached, refused)
        with mock.patch('mcp_servers.management_scraper.gather_team_pages', crawl), \
                mock.patch('core.management_extraction.call_claude', claude):
            return refresh_company(self.company, **kwargs)

    def _state(self):
        return ManagementScrapeState.objects.get(company=self.company)

    def _age_pending(self, hours=48):
        # The confirming read comes days after the read that saw the change.
        state = self._state()
        old = (timezone.now() - timedelta(hours=hours)).isoformat()
        aged = {side: {key: old for key in (state.pending_change.get(side) or {})}
                for side in ('add', 'remove')}
        ManagementScrapeState.objects.filter(pk=state.pk).update(pending_change=aged)

    def test_next_ok_while_watched_and_after(self):
        now = timezone.now()
        state = ManagementScrapeState(company=self.company, watch_until=now + timedelta(days=5))
        self.assertEqual(_next_ok(now, self.cfg, state), night_after(now, self.cfg['WATCH_RECHECK_DAYS']))
        state.watch_until = now - timedelta(hours=1)
        nxt = _next_ok(now, self.cfg, state)
        self.assertIsNone(state.watch_until)
        self.assertGreaterEqual(nxt, night_after(now, self.cfg['RECHECK_DAYS']))

    def test_a_visit_falls_due_at_midnight_of_its_night_across_dst(self):
        toronto = ZoneInfo('America/Toronto')
        run = datetime(2027, 3, 13, 1, 30, tzinfo=toronto)                # EST
        due = night_after(run, 2)
        self.assertEqual(due, datetime(2027, 3, 15, 0, 0, tzinfo=toronto))  # EDT by then
        self.assertLessEqual(due, datetime(2027, 3, 15, 1, 30, tzinfo=toronto))
        late = datetime(2026, 10, 1, 1, 50, tzinfo=toronto)                 # a run that started late
        self.assertLessEqual(night_after(late, 2), datetime(2026, 10, 3, 1, 30, tzinfo=toronto))

    def test_next_visit_counts_from_the_run_start(self):
        run_start = timezone.now() - timedelta(minutes=30)
        ManagementScrapeState.objects.create(company=self.company,
                                             watch_until=timezone.now() + timedelta(days=10))
        self._read(['Ann One', 'Bob Two'], schedule_from=run_start)
        # Due by the run two nights later, whatever minute this read took.
        self.assertLessEqual(self._state().next_crawl_at, run_start + timedelta(days=2))

    def test_first_read_does_not_end_the_watch_a_confirmed_change_does(self):
        watch_end = timezone.now() + timedelta(days=10)
        ManagementScrapeState.objects.create(company=self.company, watch_until=watch_end)
        self._read(['Ann One', 'Bob Two', 'Cy Three'], force=True)
        state = self._state()
        self.assertEqual(state.watch_until, watch_end)
        self.assertEqual(state.next_crawl_at, night_after(state.last_crawl_at, 2))
        self._read(['Ann One', 'Bob Two', 'Cy Three', 'Ed Five'])
        state.refresh_from_db()
        self.assertEqual((state.status, state.watch_until), ('held', watch_end))
        self._age_pending()
        self._read(['Ann One', 'Bob Two', 'Cy Three', 'Ed Five'])    # same text: still asked, to confirm
        state.refresh_from_db()
        self.assertIsNone(state.watch_until)
        self.assertEqual(state.status, 'ok')
        self.assertGreater(state.next_crawl_at, timezone.now() + timedelta(days=20))

    def test_a_watched_company_with_no_page_is_rechecked_in_two_days(self):
        ManagementScrapeState.objects.create(company=self.company,
                                             watch_until=timezone.now() + timedelta(days=10))
        self._read([])
        state = self._state()
        self.assertEqual(state.status, 'no_page')
        self.assertEqual(state.next_crawl_at, night_after(state.last_crawl_at, 2))

    def test_a_drop_is_held_once_then_confirmed(self):
        self._read(['Ann One', 'Bob Two', 'Cy Three', 'Di Four', 'Ed Five'])
        held = self._read(['Ann One', 'Bob Two'])
        self.assertTrue(held['save']['held'])
        self.assertEqual(self._state().status, 'held')
        self.assertEqual(CompanyPerson.displayed(self.company.id).count(), 5)
        self._age_pending()
        confirmed = self._read(['Ann One', 'Bob Two'])          # the next read agrees
        self.assertFalse(confirmed['save']['held'])
        self.assertEqual(confirmed['save']['retired'], 3)
        self.assertEqual(CompanyPerson.displayed(self.company.id).count(), 2)

    def test_a_known_page_that_did_not_load_waits_a_night(self):
        claude = mock.Mock(return_value=([dict(p, page=1) for p in _people('Ann One', 'Bob Two')],
                                         {'model': 'claude-sonnet-5-5', 'input_tokens': 1, 'output_tokens': 1}))
        self._read(['Ann One', 'Bob Two'], claude=claude)
        partial = self._read(['Ann One', 'Bob Two'], claude=claude, failed=['https://x.com/board'])
        self.assertEqual(partial['outcome'], 'partial')
        self.assertLess(self._state().next_crawl_at, timezone.now() + timedelta(days=2))
        again = self._read(['Ann One', 'Bob Two'], claude=claude, failed=['https://x.com/board'])
        self.assertEqual(again['outcome'], 'ok')                # twice: the pages that load are the team
        self.assertEqual(claude.call_count, 1)                   # and their text is unchanged

    def test_a_refused_release_does_not_wait_a_night(self):
        self._read(['Ann One', 'Bob Two'])
        result = self._read(['Ann One', 'Bob Two'], refused=['https://x.com/xyz-strengthens-board/'])
        self.assertEqual(result['outcome'], 'ok')

    def test_an_outage_between_two_reads_costs_no_call(self):
        claude = mock.Mock(return_value=([dict(p, page=1) for p in _people('Ann One', 'Bob Two')],
                                         {'model': 'claude-sonnet-5-5', 'input_tokens': 1, 'output_tokens': 1}))
        self._read(['Ann One', 'Bob Two'], claude=claude)
        self.assertEqual(self._read([], reached=False)['outcome'], 'unreachable')
        back = self._read(['Ann One', 'Bob Two'], claude=claude)
        self.assertEqual(back['result'], 'unchanged; 2 people')
        self.assertEqual(claude.call_count, 1)

    def test_a_changed_website_is_discovered_afresh(self):
        calls = []
        self._read(['Ann One', 'Bob Two'], calls=calls)
        self._read(['Ann One', 'Bob Two'], calls=calls)
        self.company.website = 'https://y.com'
        self.company.save(update_fields=['website'])
        self._read(['Ann One', 'Bob Two'], calls=calls)
        self.assertEqual([c['known'] for c in calls], [[], ['https://x.com/team'], []])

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

    def test_past_the_deadline_nothing_is_called_or_recorded(self):
        claude = mock.Mock(side_effect=AssertionError('no call past the deadline'))
        result = self._read(['Ann One', 'Bob Two'], claude=claude, deadline=time.monotonic() - 1)
        self.assertEqual(result['outcome'], 'deferred')
        state = self._state()
        self.assertEqual(state.status, 'pending')
        self.assertIsNone(state.next_crawl_at)

    def test_a_switched_off_company_is_not_read(self):
        ManagementScrapeState.objects.create(company=self.company, enabled=False)
        calls = []
        with mock.patch('mcp_servers.management_scraper.gather_team_pages', _crawl_returning([], calls)):
            result = refresh_company(self.company)
        self.assertEqual(result['outcome'], 'disabled')
        self.assertEqual(calls, [])
        self.assertFalse(self._state().enabled)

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

    def test_read_on_the_next_run_during_a_read_stands(self):
        self._read(['Ann One', 'Bob Two'])
        state = self._state()
        # Pressed before this read started, and again (override changed)
        # while it runs: the second press must survive the read.
        ManagementScrapeState.objects.filter(pk=state.pk).update(
            next_crawl_at=read_now_mark(timezone.now() - timedelta(minutes=5)))
        second = read_now_mark()

        def claude(*args, **kwargs):
            ManagementScrapeState.objects.filter(pk=state.pk).update(next_crawl_at=second)
            return [dict(p, page=1) for p in _people('Ann One', 'Bob Two')], \
                {'model': 'claude-sonnet-5-5', 'input_tokens': 1, 'output_tokens': 1}

        self._read(['Ann One', 'Bob Two'], claude=mock.Mock(side_effect=claude), force=True)
        state.refresh_from_db()
        self.assertEqual(state.next_crawl_at, second)

    def test_every_known_page_failing_is_partial_not_no_page(self):
        self._read(['Ann One', 'Bob Two'])
        result = self._read([], failed=['https://x.com/team'])
        self.assertEqual(result['outcome'], 'partial')
        self.assertLess(self._state().next_crawl_at, timezone.now() + timedelta(days=2))

    def test_people_read_from_a_refused_release_go_on_the_second_read(self):
        release = 'https://x.com/xyz-appoints-zed-quoted-as-ceo/'
        apply_people(self.company, _people('Ann One', 'Bob Two') + _people('Zed Quoted', source=release))
        first = self._read(['Ann One', 'Bob Two'], refused=[release])
        self.assertEqual(first['save']['pending']['remove'], ['zed quoted'])
        self._age_pending()
        second = self._read(['Ann One', 'Bob Two'], refused=[release])
        self.assertEqual(second['save']['retired'], 1)
        self.assertEqual(_shown(self.company), {'Ann One', 'Bob Two'})

    def test_people_from_a_refused_release_go_even_with_no_team_page(self):
        release = 'https://x.com/xyz-appoints-zed-quoted-as-ceo/'
        apply_people(self.company, _people('Zed Quoted', 'Yan Quoted', source=release))
        self.assertEqual(self._read([], refused=[release])['outcome'], 'held')
        state = self._state()
        self.assertEqual(sorted(state.pending_change['remove']), ['yan quoted', 'zed quoted'])
        self.assertEqual(state.next_crawl_at, night_after(state.last_crawl_at, 2))
        self._age_pending()
        self._read([], refused=[release])
        self.assertEqual(_shown(self.company), set())

    def test_a_second_look_minutes_later_confirms_nothing(self):
        self._read(['Ann One', 'Bob Two'])
        self._read(['Ann One', 'Bob Two', 'Cy Three'])
        again = self._read(['Ann One', 'Bob Two', 'Cy Three'])      # an overlapping run, a re-onboard
        self.assertEqual((again['outcome'], again['save']), ('held', None))   # unchanged text: no call
        forced = self._read(['Ann One', 'Bob Two', 'Cy Three'], force=True)
        self.assertEqual((forced['outcome'], forced['save']['created']), ('held', 0))
        self.assertNotIn('Cy Three', _shown(self.company))
        self._age_pending()
        self.assertEqual(self._read(['Ann One', 'Bob Two', 'Cy Three'])['save']['created'], 1)
        self.assertIn('Cy Three', _shown(self.company))

    def test_a_page_over_the_size_budget_keeps_its_people(self):
        big = RenderedPage(url='https://x.com/team', text='Ann One\nDirector\n' + 'x' * (MAX_TOTAL_CHARS - 20),
                           role_hits=9)
        advisors = RenderedPage(url='https://x.com/advisors', text='Zed Adviser\nAdvisor\nDirector', role_hits=9)
        crawl = _within_budget(TeamPages(pages=[big, advisors]))
        self.assertEqual(([p.url for p in crawl.pages], [p.url for p in crawl.overflow]),
                         (['https://x.com/team'], ['https://x.com/advisors']))
        apply_people(self.company, _people('Ann One') + _people('Zed Adviser', source='https://x.com/advisors'))
        crawl.reached_site, crawl.pages_fetched = True, 2

        async def gather(*args, **kwargs):
            return crawl
        raw = [dict(p, page=1) for p in _people('Ann One')]
        with mock.patch('mcp_servers.management_scraper.gather_team_pages', gather), \
                mock.patch('core.management_extraction.call_claude', mock.Mock(return_value=(
                    raw, {'model': 'claude-sonnet-5-5', 'input_tokens': 1, 'output_tokens': 1}))):
            result = refresh_company(self.company, force=True)
        self.assertFalse(result['save']['held'])                       # Zed is on the page not sent
        self.assertEqual(_shown(self.company), {'Ann One', 'Zed Adviser'})
        self.assertEqual(self._state().team_urls, ['https://x.com/team', 'https://x.com/advisors'])
        CompanyPerson.objects.update(last_seen_at=timezone.now() - timedelta(days=80))
        counts = mark_seen(self.company, {page_key('https://x.com/team')},
                           listed={page_key('https://x.com/advisors'): 'zed adviser advisor director'})
        self.assertEqual(counts, {'seen': 2, 'retired': 0})

    def test_a_read_that_raises_backs_off_and_says_so(self):
        self._read(['Ann One', 'Bob Two'])
        stored = self._state()
        # Raised after the new digest is in memory (saving the people), so a
        # read that kept it would pair it with the old answer.
        with mock.patch('core.management_extraction.apply_people', side_effect=RuntimeError('boom')),                 self.assertLogs('core.tasks_management', 'ERROR'):
            result = self._read(['Ann One', 'Bob Two', 'Cy Three'])
        state = self._state()
        self.assertEqual((result['outcome'], state.status, state.consecutive_failures, state.last_result),
                         ('failed', 'failed', 1, 'error: boom'))
        self.assertLess(state.next_crawl_at, timezone.now() + timedelta(days=2))
        # The memo is what was stored: a digest of text never answered is not.
        self.assertEqual((state.content_hash, state.content_outcome),
                         (stored.content_hash, stored.content_outcome))
        with mock.patch('core.management_extraction.apply_people', side_effect=RuntimeError('boom')),                 self.assertLogs('core.tasks_management', 'ERROR'):
            self._read(['Ann One', 'Bob Two', 'Cy Three'])
        self.assertGreater(self._state().next_crawl_at, timezone.now() + timedelta(days=2))   # 3-day backoff

    def test_a_read_that_raises_while_partial_stays_partial(self):
        self._read(['Ann One', 'Bob Two'])
        ManagementScrapeState.objects.filter(company=self.company).update(status='partial')
        boom = mock.Mock(side_effect=RuntimeError('boom'))
        with self.assertLogs('core.tasks_management', 'ERROR'):
            self._read(['Ann One', 'Bob Two', 'Cy Three'], claude=boom)
        self.assertEqual(self._state().status, 'partial')

    def test_a_raise_keeps_read_on_the_next_run(self):
        self._read(['Ann One', 'Bob Two'])
        state = self._state()
        mark = read_now_mark()

        def boom(*args, **kwargs):
            ManagementScrapeState.objects.filter(pk=state.pk).update(next_crawl_at=mark)
            raise RuntimeError('boom')
        with self.assertLogs('core.tasks_management', 'ERROR'):
            self._read(['Ann One', 'Bob Two', 'Cy Three'], claude=mock.Mock(side_effect=boom))
        self.assertEqual(self._state().next_crawl_at, mark)

    def test_each_name_keeps_its_own_first_seen_time(self):
        self._read(['Ann One', 'Bob Two', 'Cy Three'])
        self._read(['Ann One', 'Bob Two', 'Cy Three', 'Xi Flake'], force=True)    # Xi seen once
        self._age_pending(hours=10)
        # Xi is not seen again; Cy is seen leaving: a new change, timed now.
        self._read(['Ann One', 'Bob Two'], force=True)
        pending = self._state().pending_change
        self.assertEqual((pending['add'], list(pending['remove'])), ({}, ['cy three']))
        # Cy's own sighting, not Xi's (10 h earlier).
        self.assertGreater(datetime.fromisoformat(pending['remove']['cy three']),
                           timezone.now() - timedelta(minutes=5))
        self._age_pending(hours=3)      # 13 h after Xi, 3 h after Cy's first sighting
        forced = self._read(['Ann One', 'Bob Two'], force=True)
        self.assertEqual(forced['save']['retired'], 0)
        self.assertIn('Cy Three', _shown(self.company))

    def test_a_no_page_night_holds_only_its_own_change(self):
        release = 'https://x.com/xyz-appoints-zed-quoted-as-ceo/'
        apply_people(self.company, _people('Ann One', 'Bob Two') + _people('Zed Quoted', source=release))
        self._read(['Ann One'], force=True)                      # Bob seen leaving /team
        self.assertEqual(list(self._state().pending_change['remove']), ['bob two'])
        result = self._read([], refused=[release])
        pending = self._state().pending_change
        # Bob's page was not read: he drops out (and stays shown), as on any
        # read that does not see him leave again.
        self.assertEqual((result['outcome'], list(pending['remove'])), ('held', ['zed quoted']))
        self.assertIn('Bob Two', _shown(self.company))

    def test_a_no_page_night_with_nothing_of_its_own_is_not_held(self):
        release = 'https://x.com/xyz-appoints-zed-quoted-as-ceo/'
        apply_people(self.company, _people('Ann One', 'Bob Two'))
        self._read(['Ann One'], force=True)                      # Bob pending from /team
        result = self._read([], refused=[release])               # nobody was read from the release
        self.assertEqual(result['outcome'], 'no_page')
        self.assertGreater(self._state().next_crawl_at, timezone.now() + timedelta(days=20))

    def test_a_read_that_skips_a_page_drops_its_pending_names(self):
        apply_people(self.company, _people('Ann One', 'Bob Two', source='https://x.com/board'))
        crawl = _crawl_returning([RenderedPage(url='https://x.com/board', text='Ann One\nDirector', role_hits=9)])
        raw = [dict(p, page=1) for p in _people('Ann One', source='https://x.com/board')]
        claude = mock.Mock(return_value=(raw, {'model': 'claude-sonnet-5-5', 'input_tokens': 1, 'output_tokens': 1}))
        with mock.patch('mcp_servers.management_scraper.gather_team_pages', crawl), \
                mock.patch('core.management_extraction.call_claude', claude):
            refresh_company(self.company, force=True)
        self.assertEqual(list(self._state().pending_change['remove']), ['bob two'])
        self._read(['Ann One'], force=True)                      # only /team read: Bob's /board is not
        self.assertEqual(self._state().pending_change['remove'], {})
        self.assertIn('Bob Two', _shown(self.company))

    def test_a_confirming_read_that_fails_keeps_the_answer_for_the_text(self):
        from core.management_extraction import ManagementExtractionError
        self._read(['Ann One', 'Bob Two', 'Cy Three'])
        self._read(['Ann One', 'Bob Two'])                       # Cy pending removal
        self._age_pending()
        stored = self._state()
        declined = mock.Mock(side_effect=ManagementExtractionError('declined', deterministic=True))
        self.assertEqual(self._read(['Ann One', 'Bob Two'], claude=declined)['outcome'], 'failed')
        state = self._state()
        self.assertEqual((state.content_hash, state.content_outcome), (stored.content_hash, 'ok'))
        empty = mock.Mock(return_value=([], {'model': 'claude-sonnet-5-5', 'input_tokens': 1, 'output_tokens': 1}))
        # A second failure in a row: the change is dropped, not asked again
        # (a billed call per visit on text that keeps failing).
        dropped = self._read(['Ann One', 'Bob Two'], claude=empty)
        state = self._state()
        self.assertEqual((dropped['outcome'], state.content_outcome, state.pending_change), ('ok', 'ok', {}))
        self.assertIn('Cy Three', _shown(self.company))
        later = mock.Mock(side_effect=AssertionError('no call: the text is answered and nothing pends'))
        self.assertEqual(self._read(['Ann One', 'Bob Two'], claude=later)['outcome'], 'ok')

    def test_a_confirming_read_that_fails_once_is_retried(self):
        from core.management_extraction import ManagementExtractionError
        self._read(['Ann One', 'Bob Two', 'Cy Three'])
        self._read(['Ann One', 'Bob Two'])                       # Cy pending removal
        self._age_pending()
        declined = mock.Mock(side_effect=ManagementExtractionError('overloaded'))
        self.assertEqual(self._read(['Ann One', 'Bob Two'], claude=declined)['outcome'], 'failed')
        self._read(['Ann One', 'Bob Two'])                       # the retry confirms
        self.assertNotIn('Cy Three', _shown(self.company))

    def test_no_team_page_for_months_retires_the_old_team_on_two_reads(self):
        self._read(['Ann One', 'Bob Two'])
        CompanyPerson.objects.update(last_seen_at=timezone.now() - timedelta(days=80))
        first = self._read([])                                   # the site loads, no team page
        self.assertEqual(first['outcome'], 'held')
        self.assertEqual(sorted(self._state().pending_change['remove']), ['ann one', 'bob two'])
        self._age_pending()
        self.assertEqual(self._read([])['outcome'], 'no_page')
        self.assertEqual(_shown(self.company), set())

    def test_a_page_naming_nobody_for_months_retires_the_old_team_too(self):
        self._read(['Ann One', 'Bob Two'])
        CompanyPerson.objects.update(last_seen_at=timezone.now() - timedelta(days=80))
        empty = mock.Mock(return_value=([], {'model': 'claude-sonnet-5-5', 'input_tokens': 1, 'output_tokens': 1}))
        self.assertEqual(self._read(['Board Committees'], claude=empty)['outcome'], 'held')
        self._age_pending()
        self._read(['Board Committees'], claude=empty)           # settled 'no_people': no call
        self.assertEqual(empty.call_count, 1)
        self.assertEqual(_shown(self.company), set())

    def test_a_no_page_night_keeps_the_conviction_fallback(self):
        from core.insider_conviction import _executive_names
        CompanyPerson.objects.create(company=self.company, full_name='Tim Clark', title='President & CEO',
                                     role_type='executive')
        self.assertEqual(self._read([])['outcome'], 'no_page')
        self.assertIn('Tim Clark', _executive_names(self.company))

    def test_a_team_read_without_bios_keeps_the_bios_on_record(self):
        self._read(['Ann One', 'Bob Two'])
        CompanyPerson.objects.filter(full_name='Ann One').update(biography='Ann has thirty years in mining.')
        raw = [dict(p, page=1) for p in _people('Ann One', 'Bob Two')]
        brief = mock.Mock(return_value=(raw, {'model': 'claude-sonnet-5-5', 'input_tokens': 200,
                                              'output_tokens': 16100, 'brief': True, 'brief_reason': 'max_tokens'}))
        out = self._read(['Ann One', 'Bob Two'], claude=brief, force=True)
        self.assertIn('without bios', out['result'])
        self.assertEqual(CompanyPerson.objects.get(full_name='Ann One').biography,
                         'Ann has thirty years in mining.')

    def test_a_team_cut_off_once_is_read_without_bios_until_it_shrinks(self):
        raw = [dict(p, page=1) for p in _people('Ann One', 'Bob Two')]
        usage = {'model': 'claude-sonnet-5-5', 'input_tokens': 200, 'output_tokens': 17000}
        cut = mock.Mock(return_value=(raw, dict(usage, brief=True, brief_reason='max_tokens')))
        self._read(['Ann One', 'Bob Two'], claude=cut)
        self.assertTrue(self._state().read_without_bios)
        again = mock.Mock(return_value=(raw, dict(usage, brief=True)))
        self._read(['Ann One', 'Bob Two'], claude=again, force=True)
        self.assertTrue(again.call_args.kwargs['brief'])          # no doomed full call first
        self.assertFalse(self._state().read_without_bios)          # two people: try with bios next time

    def test_a_team_still_large_keeps_being_read_without_bios(self):
        names = [f'Person {chr(65 + i)}{chr(97 + i)} Name' for i in range(25)]
        raw = [dict(p, page=1) for p in _people(*names)]
        usage = {'model': 'claude-sonnet-5-5', 'input_tokens': 200, 'output_tokens': 9000, 'brief': True}
        ManagementScrapeState.objects.create(company=self.company, read_without_bios=True)
        self._read(names, claude=mock.Mock(return_value=(raw, usage)))
        self.assertTrue(self._state().read_without_bios)             # 25 people: still too many for bios

    def test_a_brief_retry_that_hits_the_deadline_still_remembers_the_cut_off(self):
        from core.management_extraction import ManagementExtractionError
        error = ManagementExtractionError('out of time for a Claude call', {
            'model': 'claude-sonnet-5-5', 'input_tokens': 30000, 'output_tokens': 16000}, out_of_time=True)
        error.cut_off = True
        out = self._read(['Ann One', 'Bob Two'], claude=mock.Mock(side_effect=error))
        self.assertEqual(out['outcome'], 'deferred')
        self.assertTrue(self._state().read_without_bios)             # saved although nothing else is

    def test_an_api_failure_on_a_confirming_read_does_not_count_against_the_change(self):
        # Overloaded, rate limited, a rotated key, a retired model, a stall: the
        # API's, not the text's. Only a text that defeats the call (deterministic)
        # or names nobody is dropped after CONFIRM_ATTEMPTS.
        from core.management_extraction import ManagementExtractionError
        self._read(['Ann One', 'Bob Two', 'Cy Three'])
        self._read(['Ann One', 'Bob Two'])                           # Cy pending removal
        self._age_pending()
        out = self._read(['Ann One', 'Bob Two'],
                         claude=mock.Mock(side_effect=ManagementExtractionError('Claude API overloaded')))
        self.assertEqual(out['outcome'], 'failed')
        state = self._state()
        self.assertEqual(list(state.pending_change['remove']), ['cy three'])   # still waiting
        self.assertNotIn('failed_confirms', state.pending_change)
        self.assertIn('Cy Three', _shown(self.company))

    def test_a_confirming_read_the_text_defeats_is_dropped_after_two_tries(self):
        from core.management_extraction import ManagementExtractionError
        self._read(['Ann One', 'Bob Two', 'Cy Three'])
        self._read(['Ann One', 'Bob Two'])
        self._age_pending()
        declined = ManagementExtractionError('Claude declined to read these pages', deterministic=True)
        for _ in range(2):
            self._read(['Ann One', 'Bob Two'], claude=mock.Mock(side_effect=declined))
        self.assertEqual(self._state().pending_change, {})
        self.assertEqual(self._state().content_outcome, 'ok')

    def test_a_deterministic_failure_is_memoised_as_repeatable(self):
        from core.management_extraction import ManagementExtractionError
        cut = ManagementExtractionError('cut off', deterministic=True)
        self._read(['Ann One', 'Bob Two'], claude=mock.Mock(side_effect=cut))
        state = self._state()
        self.assertEqual((state.status, state.content_outcome), ('failed', 'repeatable'))

    def test_a_small_team_read_without_bios_is_asked_again_with_them_in_two_days(self):
        # read_without_bios was set by an earlier cut-off; the team has shrunk.
        ManagementScrapeState.objects.create(company=self.company, read_without_bios=True)
        raw = [dict(p, page=1) for p in _people('Ann One', 'Bob Two')]
        usage = {'model': 'claude-sonnet-5-5', 'input_tokens': 200, 'output_tokens': 800, 'brief': True}
        out = self._read(['Ann One', 'Bob Two'], claude=mock.Mock(return_value=(raw, usage)))
        state = self._state()
        self.assertEqual((out['outcome'], state.read_without_bios, state.content_hash, state.content_outcome),
                         ('ok', False, '', ''))
        self.assertEqual(state.next_crawl_at, night_after(state.last_crawl_at, 2))
        full = mock.Mock(return_value=(raw, {'model': 'claude-sonnet-5-5', 'input_tokens': 1, 'output_tokens': 1}))
        self._read(['Ann One', 'Bob Two'], claude=full)
        self.assertFalse(full.call_args.kwargs['brief'])               # with bios this time

    def test_a_timed_out_read_that_names_nobody_is_memoised_like_a_cut_off(self):
        usage = {'model': 'claude-sonnet-5-5', 'input_tokens': 200, 'output_tokens': 10, 'brief': True,
                 'brief_reason': 'timeout'}
        self._read(['Board Committees'], claude=mock.Mock(return_value=([], usage)))
        state = self._state()
        self.assertEqual((state.content_outcome, state.read_without_bios), ('no_people', True))

    def test_a_cut_off_found_through_the_real_call_sets_the_flag(self):
        # call_claude's own reason, not a hand-built usage dict.
        from core import management_extraction
        cut = SimpleNamespace(model='claude-sonnet-5-5', stop_reason='max_tokens',
                              usage=SimpleNamespace(input_tokens=10, output_tokens=16000),
                              content=[SimpleNamespace(type='text', text='{"people": [{"full_name": "A')])
        answer = SimpleNamespace(model='claude-sonnet-5-5', stop_reason='end_turn',
                                 usage=SimpleNamespace(input_tokens=10, output_tokens=900),
                                 content=[SimpleNamespace(type='text', text=json.dumps({'people': [
                                     {'full_name': 'Ann One', 'credentials': '', 'title': 'Director', 'group': 'board',
                                      'is_director': True, 'biography': '', 'photo_url': '', 'linkedin_url': '',
                                      'page': 1}]}))])
        client = mock.Mock()
        client.with_options.return_value.beta.messages.create.side_effect = [cut, answer]
        crawl = _crawl_returning([self._page(['Ann One'])])
        with mock.patch('core.claude_validator.get_claude_client', return_value=client), \
                mock.patch('mcp_servers.management_scraper.gather_team_pages', crawl):
            out = refresh_company(self.company)
        self.assertEqual(out['outcome'], 'ok')
        self.assertTrue(self._state().read_without_bios)
        self.assertEqual(management_extraction.EXTRACTION_VERSION.split('|')[0], 'claude-sonnet-5-5')

    def test_a_person_whose_page_moved_back_is_seen_on_the_page_read(self):
        # Day 0 read from A; day 30 A redirected to B (rows re-pointed to B);
        # day 60 the site serves A again and B is gone. The unchanged-text read
        # of A reads nobody's page by URL, but their names are on it.
        apply_people(self.company, _people('Ann One', 'Bob Two', source='https://x.com/about/team'))
        CompanyPerson.objects.update(last_seen_at=timezone.now() - timedelta(days=80))
        text = names_text('Ann One\nDirector\nBob Two\nDirector')
        counts = mark_seen(self.company, {page_key('https://x.com/team')}, read_text=text)
        self.assertEqual(counts, {'seen': 2, 'retired': 0})
        CompanyPerson.objects.update(last_seen_at=timezone.now() - timedelta(days=80))
        stats = apply_people(self.company, _people('Ann One', source='https://x.com/team'),
                             pages_read={page_key('https://x.com/team')}, read_text=text)
        self.assertEqual((stats['pending']['remove'], stats['retired']), ([], 0))   # Bob is on the page read

    def test_a_name_in_a_bio_claude_read_does_not_keep_a_person_whose_page_is_gone(self):
        # Bob's row points at a page no longer served. His name on text
        # Claude was not sent keeps him; his name in a bio Claude read and
        # answered without him does not.
        apply_people(self.company, _people('Ann One', title='CEO', source='https://x.com/team')
                     + _people('Bob Two', title='CEO', source='https://x.com/board'))
        raw = [dict(p, page=1) for p in _people('Ann One', title='CEO')]
        usage = {'model': 'claude-sonnet-5-5', 'input_tokens': 100, 'output_tokens': 50}
        for text, cut, removed in (('Ann One\nCEO', 'Bob Two\nDirector', 0),
                                   ('Ann One\nCEO\nAnn One succeeded Bob Two as CEO in 2026.', '', 1)):
            CompanyPerson.objects.update(last_seen_at=timezone.now() - timedelta(days=80))
            page = RenderedPage(url='https://x.com/team', text=text, cut_text=cut, images=set(), linkedin=set(),
                                role_hits=9)
            with mock.patch('mcp_servers.management_scraper.gather_team_pages', _crawl_returning([page])), \
                    mock.patch('core.management_extraction.call_claude', mock.Mock(return_value=(raw, usage))):
                out = refresh_company(self.company, force=True)
            self.assertEqual(len(out['save']['pending']['remove']), removed, text)

    def test_a_team_page_served_from_another_url_keeps_its_people_findable(self):
        # Day 0: five people from A. Day 30: A redirects to B and Cy has left. The
        # confirming read asks only B: Cy's row must say B, or it is never found gone.
        a, b = 'https://x.com/team', 'https://x.com/about/team'
        people = _people('Ann One', 'Bob Two', 'Cy Three', 'Di Four', 'Ed Five', source=a)
        apply_people(self.company, people)
        page = RenderedPage(url=b, text='\n'.join(f'{n}\nDirector' for n in ('Ann One', 'Bob Two', 'Di Four',
                                                                            'Ed Five')),
                            images=set(), linkedin=set(), role_hits=9)
        page.keys = {page_key(a), page_key(b)}
        raw = [dict(p, page=1) for p in _people('Ann One', 'Bob Two', 'Di Four', 'Ed Five')]
        usage = {'model': 'claude-sonnet-5-5', 'input_tokens': 100, 'output_tokens': 50}
        crawl = _crawl_returning([page])
        with mock.patch('mcp_servers.management_scraper.gather_team_pages', crawl), \
                mock.patch('core.management_extraction.call_claude', mock.Mock(return_value=(raw, usage))):
            first = refresh_company(self.company)
        self.assertEqual(first['outcome'], 'held')                     # Cy pending removal
        self.assertEqual(set(CompanyPerson.objects.values_list('source_url', flat=True)), {b})
        self._age_pending()
        page2 = RenderedPage(url=b, text=page.text, images=set(), linkedin=set(), role_hits=9)   # only B now
        page2.keys = {page_key(b)}
        crawl2 = _crawl_returning([page2])
        with mock.patch('mcp_servers.management_scraper.gather_team_pages', crawl2), \
                mock.patch('core.management_extraction.call_claude', mock.Mock(return_value=(raw, usage))):
            second = refresh_company(self.company, force=True)
        self.assertEqual(second['outcome'], 'ok')
        self.assertNotIn('Cy Three', _shown(self.company))

    def test_the_run_lock_is_renewed_before_every_company(self):
        from core.tasks_management import _run_due
        other = Company.objects.create(name='Other Corp.', is_active=True, status='public', website='https://y.com')
        run_lock = mock.Mock()
        run_lock.renew.side_effect = [True, False]
        read = mock.Mock(return_value={'outcome': 'ok', 'result': '', 'people': [], 'usage': None})
        with mock.patch('core.tasks_management.plan_run', return_value=([], [self.company, other])), \
                mock.patch('core.resource_guard.wait_for_headroom', return_value=(True, 0, {})), \
                mock.patch('mcp_servers.management_scraper.SharedCrawler'), \
                mock.patch('core.tasks_management.refresh_company', read):
            stats = _run_due(self.cfg, run_lock)
        self.assertEqual((run_lock.renew.call_count, read.call_count, stats['stopped_for_lock']), (2, 1, True))
        self.assertEqual(RunLock.TTL_S, READ_LOCK_S)                  # and its TTL outlasts one read

    def test_a_team_whose_full_answer_timed_out_is_read_without_bios_from_then_on(self):
        # A full-length attempt that ran out of time is a long answer still
        # being written: the same bookkeeping as a cut-off, no 2-day loop of
        # doomed full calls (review of ac030a5).
        names = [f'Person {chr(65 + i)}{chr(97 + i)} Name' for i in range(25)]
        raw = [dict(p, page=1) for p in _people(*names)]
        usage = {'model': 'claude-sonnet-5-5', 'input_tokens': 200, 'output_tokens': 800, 'brief': True,
                 'brief_reason': 'timeout'}
        self._read(names, claude=mock.Mock(return_value=(raw, usage)))
        state = self._state()
        self.assertEqual((state.read_without_bios, state.content_outcome), (True, 'ok'))
        self.assertGreater(state.next_crawl_at, timezone.now() + timedelta(days=29))
        again = mock.Mock(return_value=(raw, dict(usage, brief_reason=None)))
        self._read(names, claude=again)
        self.assertEqual(again.call_count, 0)                        # unchanged text: free
        self._read(names, claude=again, force=True)
        self.assertTrue(again.call_args.kwargs['brief'])             # and brief when it is asked

    def test_a_small_team_whose_full_answer_timed_out_is_not_memoised(self):
        # A stall, not a long answer: the flag stays (the next visit's call is
        # brief, cheap) but the answer is not memoised, so an unchanged page
        # does not keep a small team without bios until its text changes.
        raw = [dict(p, page=1) for p in _people('Ann One', 'Bob Two')]
        usage = {'model': 'claude-sonnet-5-5', 'input_tokens': 200, 'output_tokens': 50, 'brief': True,
                 'brief_reason': 'timeout'}
        self._read(['Ann One', 'Bob Two'], claude=mock.Mock(return_value=(raw, usage)))
        state = self._state()
        self.assertEqual((state.read_without_bios, state.content_hash, state.content_outcome), (True, '', ''))
        again = mock.Mock(return_value=(raw, dict(usage, brief_reason=None)))
        self._read(['Ann One', 'Bob Two'], claude=again)
        self.assertEqual(again.call_count, 1)                        # unchanged text, still asked
        self.assertTrue(again.call_args.kwargs['brief'])
        self.assertFalse(self._state().read_without_bios)            # and with bios in two days

    def test_a_failed_brief_retry_still_remembers_the_cut_off(self):
        from core.management_extraction import ManagementExtractionError
        error = ManagementExtractionError('Claude API overloaded', {'model': 'claude-sonnet-5-5',
                                                                    'input_tokens': 30000, 'output_tokens': 16000})
        error.cut_off = True
        out = self._read(['Ann One', 'Bob Two'], claude=mock.Mock(side_effect=error))
        self.assertEqual(out['outcome'], 'failed')
        self.assertTrue(self._state().read_without_bios)
        self.assertEqual(self._state().output_tokens, 16000)

    def test_a_person_past_the_cut_or_on_an_unsent_page_is_found_in_any_script(self):
        apply_people(self.company, _people('Ann One') + _people('김철수', 'ジョン・スミス', 'Peter Brown')
                     + _people('สมชาย ใจดี', 'Mary Jones', source='https://x.com/advisors'))
        CompanyPerson.objects.update(last_seen_at=timezone.now() - timedelta(days=80))
        page = RenderedPage(url='https://x.com/team', text='Ann One\nDirector',
                            cut_text='김철수, CFO | ジョン・スミス, COO | Peter Brown¹, VP', role_hits=9)
        advisors = RenderedPage(url='https://x.com/advisors',
                                text='สมชาย ใจดี, Advisor | Mary (Big Em) Jones, Advisor', role_hits=9)
        crawl = TeamPages(pages=[page], overflow=[advisors], pages_fetched=2, reached_site=True)

        async def gather(*args, **kwargs):
            return crawl
        raw = [dict(p, page=1) for p in _people('Ann One')]
        with mock.patch('mcp_servers.management_scraper.gather_team_pages', gather), \
                mock.patch('core.management_extraction.call_claude', mock.Mock(return_value=(
                    raw, {'model': 'claude-sonnet-5-5', 'input_tokens': 1, 'output_tokens': 1}))):
            refresh_company(self.company, force=True)
        # Nobody is pending removal: the names are on the text Claude was not sent.
        pending = self._state().pending_change
        self.assertEqual((pending.get('add'), pending.get('remove')), ({}, {}))
        self.assertEqual(_shown(self.company), {'Ann One', '김철수', 'ジョン・スミス', 'Peter Brown', 'สมชาย ใจดี',
                                                'Mary Jones'})

    def test_a_night_that_looks_at_nothing_keeps_a_pending_change(self):
        self._read(['Ann One', 'Bob Two', 'Cy Three'])
        self._read(['Ann One', 'Bob Two'])                       # Cy pending removal
        before = self._state().pending_change
        self.assertEqual(self._read([], reached=False)['outcome'], 'unreachable')
        self.assertEqual(self._state().pending_change, before)

    def test_a_site_fixing_the_name_an_admin_fixed_is_the_same_person(self):
        self._read(['Ann One', 'Jonh Smith'])
        CompanyPerson.objects.filter(full_name='Jonh Smith').update(full_name='John Smith', admin_locked=True)
        for _ in range(2):
            self._read(['Ann One', 'John Smith'])
            self._age_pending()
        self.assertEqual(CompanyPerson.objects.filter(company=self.company).count(), 2)
        row = CompanyPerson.objects.get(full_name='John Smith')
        self.assertEqual(row.read_name_key, 'john smith')

    def test_people_an_admin_added_do_not_hold_the_first_read(self):
        from core.admin import CompanyPersonAdmin
        row = CompanyPerson(company=self.company, full_name='Zed Added', role_type='executive')
        CompanyPersonAdmin(CompanyPerson, None).save_model(None, row, SimpleNamespace(changed_data=[], initial={}),
                                                           False)
        first = self._read(['Ann One', 'Bob Two'])
        self.assertEqual((first['outcome'], first['save']['created']), ('ok', 2))
        self.assertEqual(_shown(self.company), {'Ann One', 'Bob Two', 'Zed Added'})

    def test_a_read_that_raises_counts_one_more_failure(self):
        self._read(['Ann One', 'Bob Two'])
        ManagementScrapeState.objects.filter(company=self.company).update(consecutive_failures=2)
        with mock.patch('core.management_extraction.apply_people', side_effect=RuntimeError('boom')), \
                self.assertLogs('core.tasks_management', 'ERROR'):
            self._read(['Ann One', 'Bob Two', 'Cy Three'])
        self.assertEqual(self._state().consecutive_failures, 3)

    def test_a_read_releases_only_its_own_lock(self):
        key = f'mgmt-read-lock:{self.company.id}'

        def claude(*args, **kwargs):
            # This read's lock expires and another read takes it.
            cache.delete(key)
            cache.add(key, 'other', 60)
            return [dict(p, page=1) for p in _people('Ann One')], \
                {'model': 'claude-sonnet-5-5', 'input_tokens': 1, 'output_tokens': 1}
        self._read(['Ann One'], claude=mock.Mock(side_effect=claude))
        self.assertEqual(cache.get(key), 'other')

    def test_an_unchanged_held_read_does_not_see_whom_it_holds_as_leaving(self):
        self._read(['Ann One', 'Bob Two', 'Cy Three'])
        self._read(['Ann One', 'Bob Two'])                       # Cy pending removal
        before = CompanyPerson.objects.get(full_name='Cy Three').last_seen_at
        again = self._read(['Ann One', 'Bob Two'])               # same text, too soon to confirm
        self.assertEqual(again['outcome'], 'held')
        self.assertEqual(CompanyPerson.objects.get(full_name='Cy Three').last_seen_at, before)

    def test_one_run_at_a_time(self):
        cache.add(RUN_LOCK, 'nightly', 60)
        self.assertEqual(refresh_management_task(), {'status': 'already running'})

    def test_the_run_lock_is_its_holders(self):
        first, second = RunLock('nightly'), RunLock('command')
        self.assertTrue(first.acquire())
        self.assertFalse(second.acquire())
        second.release()                                # not its lock: nothing happens
        self.assertTrue(first.renew())
        cache.delete(RUN_LOCK)                          # expired
        self.assertTrue(second.acquire())
        self.assertFalse(first.renew())                 # the first run must stop
        first.release()
        self.assertEqual(cache.get(RUN_LOCK), second.token)

    def test_no_claude_call_starts_that_cannot_end_before_the_limit(self):
        from core import management_extraction
        client = mock.Mock()
        with mock.patch('core.claude_validator.get_claude_client', return_value=client):
            with self.assertRaises(management_extraction.ManagementExtractionError) as caught:
                management_extraction.call_claude('X', 'https://x.com', [SimpleNamespace(url='u', text='t')],
                                                  deadline=time.monotonic() + 10)
        self.assertTrue(caught.exception.out_of_time)
        client.with_options.return_value.beta.messages.create.assert_not_called()
        out_of_time = mock.Mock(side_effect=management_extraction.ManagementExtractionError(
            'out of time for a Claude call', out_of_time=True))
        result = self._read(['Ann One', 'Bob Two'], claude=out_of_time)
        self.assertEqual(result['outcome'], 'deferred')
        self.assertEqual(self._state().status, 'pending')


@LOCAL_CACHE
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

    def test_jevs_answer_triggers_and_overrides_the_title(self):
        # A change Jev typed by its lead event, with no stem the title test
        # knows, is swept on Jev's answer; a title the fallback would match is
        # not when Jev said no.
        yes = self._release(self.company, 'Test Gold Upsizes Private Placement; Provides Corporate Update', 2,
                            'financing', 'jev')
        NewsRelease.objects.filter(pk=yes.pk).update(jev_management_change=0.9)
        no = self._release(self.other, 'Other Silver Appoints Jane Doe as CFO', 1, 'corporate', 'jev')
        NewsRelease.objects.filter(pk=no.pk).update(jev_management_change=0.1)
        self.assertEqual([t['release_id'] for t in sweep_management_news()], [yes.id])
        tab = self.client.get(f'/api/companies/{self.company.id}/management/').json()
        self.assertEqual([r['id'] for r in tab['recent_changes']], [yes.id])
        tab = self.client.get(f'/api/companies/{self.other.id}/management/').json()
        self.assertEqual(tab['recent_changes'], [])

    def test_keyword_typed_false_positives_do_not_trigger(self):
        self._release(self.company, 'Change of Director’s Interest Notice - J.Doe', 1, 'management', 'keywords')
        self._release(self.other, 'Other Silver Appoints Auditor', 1, 'management', 'keywords')
        self.assertEqual(sweep_management_news(), [])

    def test_a_release_dated_in_the_future_triggers_nothing(self):
        self._release(self.company, 'Test Gold Appoints Jane Doe as CFO', -60)     # misparsed: 60 days ahead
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

    def test_read_on_the_next_run_goes_ahead_of_the_overdue(self):
        now = timezone.now()
        ManagementScrapeState.objects.create(company=self.other, next_crawl_at=now - timedelta(days=9))
        ManagementScrapeState.objects.create(company=self.company, next_crawl_at=read_now_mark(now))
        self.assertEqual(list(due_states(now).values_list('company_id', flat=True)),
                         [self.company.id, self.other.id])

    def test_unapproved_companies_are_never_read(self):
        pending = Company.objects.create(name='Pending Co', is_active=True, website='https://p.com',
                                         approval_status='pending')
        self.assertNotIn(pending, eligible_companies())


@LOCAL_CACHE
class TabEndpointTests(TestCase):
    def setUp(self):
        cache.clear()
        self.company = Company.objects.create(name='Test Gold Corp.', is_active=True, status='public',
                                              website='https://x.com')
        self.today = timezone.localdate()

    def _read_once(self, **fields):
        # A read has answered for this company (what makes a date a confirmation).
        return ManagementScrapeState.objects.create(company=self.company, last_extracted_at=timezone.now(),
                                                    **fields)

    def _doc(self, kind, year, quarter, end, n, status='processed', error=''):
        return FinancialDocument.objects.create(
            company=self.company, doc_kind=kind, fiscal_year=year, fiscal_quarter=quarter, period_end=end,
            source_url=f'https://x.com/{n}.pdf', canonical_url=f'https://x.com/{n}.pdf', status=status,
            classification_score=80, error_message=error)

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

    def test_change_pending_only_while_the_recheck_is_days_away(self):
        apply_people(self.company, _people('Ann One', 'Bob Two'))
        state = ManagementScrapeState.objects.create(
            company=self.company, status='held',
            pending_change={'add': {'cy three': timezone.now().isoformat()}, 'remove': {}})
        url = f'/api/companies/{self.company.id}/management/'
        self.assertTrue(self.client.get(url).json()['change_pending'])
        for change in ({'status': 'unreachable'}, {'status': 'held', 'enabled': False}):
            ManagementScrapeState.objects.filter(pk=state.pk).update(**change)
            cache.clear()
            self.assertFalse(self.client.get(url).json()['change_pending'], change)

    def test_an_admin_save_is_not_a_confirmation(self):
        from core.admin import CompanyPersonAdmin
        apply_people(self.company, _people('Ann One'))
        self._read_once()
        CompanyPerson.objects.update(last_seen_at=timezone.now() - timedelta(days=9))
        seen = CompanyPerson.objects.get(full_name='Ann One').last_seen_at
        row = CompanyPerson(company=self.company, full_name='Zed Added', role_type='executive')
        CompanyPersonAdmin(CompanyPerson, None).save_model(None, row, SimpleNamespace(changed_data=[], initial={}),
                                                           False)
        data = self.client.get(f'/api/companies/{self.company.id}/management/').json()
        self.assertEqual(data['last_checked_date'], timezone.localdate(seen).isoformat())

    def test_last_checked_counts_reads_of_locked_rows(self):
        apply_people(self.company, _people('Ann One', 'Bob Two'))
        self._read_once()
        CompanyPerson.objects.filter(full_name='Bob Two').update(last_seen_at=timezone.now() - timedelta(days=40))
        CompanyPerson.objects.filter(full_name='Ann One').update(admin_locked=True)
        data = self.client.get(f'/api/companies/{self.company.id}/management/').json()
        self.assertEqual(data['last_checked_date'], timezone.localdate().isoformat())

    def test_last_checked_is_the_last_confirmation(self):
        apply_people(self.company, _people('Ann One', 'Bob Two'))
        seen = CompanyPerson.objects.filter(company=self.company).first().last_seen_at
        self._read_once(status='failed', last_crawl_at=timezone.now() + timedelta(days=3))
        data = self.client.get(f'/api/companies/{self.company.id}/management/').json()
        self.assertEqual(data['last_checked_date'], timezone.localdate(seen).isoformat())

    def test_cards_only_an_admin_added_are_not_confirmed(self):
        from core.admin import CompanyPersonAdmin
        row = CompanyPerson(company=self.company, full_name='Zed Added', role_type='executive')
        CompanyPersonAdmin(CompanyPerson, None).save_model(None, row, SimpleNamespace(changed_data=[], initial={}),
                                                           False)
        data = self.client.get(f'/api/companies/{self.company.id}/management/').json()
        self.assertEqual(([p['name'] for p in data['people']], data['last_checked']), (['Zed Added'], None))

    def test_an_empty_tab_says_what_the_last_read_found(self):
        url = f'/api/companies/{self.company.id}/management/'
        data = self.client.get(url).json()
        self.assertEqual((data['last_read_outcome'], data['last_read_date']), (None, None))
        # A state the news sweep created, before any read ran.
        state = ManagementScrapeState.objects.create(company=self.company, status='held')
        data = self.client.get(url).json()
        self.assertEqual((data['last_read_outcome'], data['last_read_date']), (None, None))
        ManagementScrapeState.objects.filter(pk=state.pk).update(status='no_page', last_crawl_at=timezone.now())
        data = self.client.get(url).json()
        self.assertEqual((data['last_read_outcome'], data['last_read_date']),
                         ('no_page', timezone.localdate().isoformat()))

    def test_a_person_added_in_admin_goes_after_the_team(self):
        from core.admin import CompanyPersonAdmin, CompanyPersonAdminForm
        apply_people(self.company, _people('Ann One', 'Bob Two', group='management'))
        admin_ = CompanyPersonAdmin(CompanyPerson, None)

        def add(name, order):
            form = CompanyPersonAdminForm(data={'company': self.company.pk, 'full_name': name,
                                                'role_type': 'executive', 'extraction_confidence': 1.0,
                                                'display_order': order, 'is_current': 'on'})
            self.assertTrue(form.is_valid(), form.errors)
            admin_.save_model(None, form.save(commit=False), form, False)
            return CompanyPerson.objects.get(full_name=name).display_order

        self.assertEqual(add('Zed Added', ''), 2)          # blank: after everyone
        self.assertEqual(add('Al First', '0'), 0)          # 0 typed: the admin's place
        self.assertIsNone(CompanyPersonAdminForm().initial['display_order'])

    def test_the_schedule_flags_follow_the_state(self):
        apply_people(self.company, _people('Ann One'))
        state = self._read_once(watch_until=timezone.now() + timedelta(days=5))
        url = f'/api/companies/{self.company.id}/management/'
        data = self.client.get(url).json()
        self.assertEqual((data['checks_enabled'], data['news_watch']), (True, True))
        ManagementScrapeState.objects.filter(pk=state.pk).update(enabled=False)
        data = self.client.get(url).json()
        self.assertEqual((data['checks_enabled'], data['news_watch']), (False, False))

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

    def test_a_failed_balance_sheet_read_is_not_kept_for_the_day(self):
        doc = self._doc('interim_fs', 2025, 3, date(2025, 9, 30), '2025-3')
        FinancialDocumentSection.objects.create(financial_document=doc, section_type='balance_sheet',
                                                first_chunk_index=0, last_chunk_index=1)
        from core.views import company_tabs
        with mock.patch('core.reports.financial_filings.extract_statement_metrics',
                        side_effect=RuntimeError('connection reset')), \
                mock.patch.object(company_tabs.cache, 'set') as cache_set, \
                self.assertLogs('core.views.company_tabs', 'ERROR'):
            self.client.get(f'/api/companies/{self.company.id}/financial-statements/')
        ttls = [c.args[2] for c in cache_set.call_args_list if str(c.args[0]).startswith('company-balance-sheet:')]
        self.assertTrue(ttls)
        self.assertTrue(all(ttl <= 300 for ttl in ttls))

    def test_a_period_shows_one_chip_per_kind(self):
        old = 'period ended before the backfill window (2019-01-01)'
        self._doc('interim_fs', 2017, 3, date(2017, 9, 30), 'final-fs', status='archived', error=old)
        self._doc('interim_fs', 2017, 3, date(2017, 9, 30), 'final-fs-1', status='archived', error=old)
        self._doc('interim_mda', 2017, 3, date(2017, 9, 30), 'final-mda', status='archived', error=old)
        self._doc('annual_fs', 2025, 4, date(2025, 12, 31), 'copy', status='discovered')
        self._doc('annual_fs', 2025, 4, date(2025, 12, 31), 'read')                 # processed, found later
        data = self.client.get(f'/api/companies/{self.company.id}/financial-statements/').json()
        urls = sorted(f['source_url'].rsplit('/', 1)[-1] for f in data['filings'])
        self.assertEqual(urls, ['final-fs.pdf', 'final-mda.pdf', 'read.pdf'])

    def test_undated_filings_of_one_kind_are_all_listed(self):
        for n in ('mda-a', 'mda-b', 'mda-c'):
            self._doc('interim_mda', 2024, None, None, n, status='discovered')    # quarter unknown
        for n in ('fs-x', 'fs-y'):
            self._doc('interim_fs', None, None, None, n, status='discovered')     # no period at all
        data = self.client.get(f'/api/companies/{self.company.id}/financial-statements/').json()
        self.assertEqual(len(data['filings']), 5)

    def test_filings_on_an_edge_blocked_host_are_listed(self):
        self._doc('annual_fs', 2025, None, date(2025, 12, 31), 'edge-archived', status='archived',
                  error='host blocks the server at the edge (EDGE_BLOCKED_HOSTS)')
        listed = set(FinancialDocument.public_filings(self.company.id).values_list('source_url', flat=True))
        self.assertEqual(listed, {'https://x.com/edge-archived.pdf'})

    def test_filings_whose_link_is_dead_are_not_listed(self):
        self._doc('annual_fs', 2025, None, date(2025, 12, 31), 'gone', status='failed',
                  error='HTTP error downloading document: 404 - Client Error: Not Found')
        self._doc('annual_fs', 2024, None, date(2024, 12, 31), 'edge', status='failed',
                  error='HTTP error downloading document: 403 - Client Error: Forbidden')
        self._doc('annual_fs', 2023, None, date(2023, 12, 31), 'wronghost', status='failed',
                  error="Download failed after 3 attempts: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify "
                        "failed: Hostname mismatch, certificate is not valid for 'www.x.com'")
        self._doc('annual_fs', 2022, None, date(2022, 12, 31), 'chain', status='failed',
                  error='Download failed after 3 attempts: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify '
                        'failed: unable to get local issuer certificate')
        listed = set(FinancialDocument.public_filings(self.company.id).values_list('source_url', flat=True))
        self.assertEqual(listed, {'https://x.com/edge.pdf', 'https://x.com/chain.pdf'})

    def test_tabs_hide_unapproved_and_inactive_companies(self):
        pending = Company.objects.create(name='Pending Co', is_active=True, website='https://p.com',
                                         approval_status='pending')
        inactive = Company.objects.create(name='Gone Co', is_active=False, website='https://g.com')
        for company in (pending, inactive):
            for tab in ('management', 'financial-statements'):
                self.assertEqual(self.client.get(f'/api/companies/{company.id}/{tab}/').status_code, 404)


@LOCAL_CACHE
class OnboardingAndConvictionTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Test Gold Corp.', is_active=True, status='public',
                                              website='https://x.com')

    def test_onboarding_saver_knows_the_site_spelling_of_a_renamed_person(self):
        from core.views.onboarding import _save_people
        apply_people(self.company, _people('Jon Smyth', title='CFO', group='management'))
        CompanyPerson.objects.filter(full_name='Jon Smyth').update(full_name='John Smyth', admin_locked=True)
        _save_people(self.company, [{'full_name': 'Jon Smyth', 'title': 'CFO'}])
        self.assertEqual(CompanyPerson.objects.filter(company=self.company).count(), 1)

    def test_a_person_added_in_admin_is_shown_and_kept(self):
        from core.admin import CompanyPersonAdmin
        apply_people(self.company, _people('Ann One'))
        row = CompanyPerson(company=self.company, full_name='Zed Missed', role_type='board_director',
                            title='Director')
        CompanyPersonAdmin(CompanyPerson, None).save_model(
            None, row, SimpleNamespace(changed_data=['full_name'], initial={}), False)
        self.assertIn('Zed Missed', _shown(self.company))
        for _ in range(2):
            apply_people(self.company, _people('Ann One'))
        self.assertIn('Zed Missed', _shown(self.company))

    def test_editing_an_onboarding_row_does_not_publish_it(self):
        from core.admin import CompanyPersonAdmin
        row = CompanyPerson.objects.create(company=self.company, full_name='Yukon Metals Announces',
                                           role_type='executive')
        row.title = 'CEO'
        CompanyPersonAdmin(CompanyPerson, None).save_model(
            None, row, SimpleNamespace(changed_data=['title'], initial={}), True)
        row.refresh_from_db()
        self.assertTrue(row.admin_locked)
        self.assertIsNone(row.last_seen_at)
        self.assertEqual(_shown(self.company), set())

    def test_show_on_the_tab_publishes_an_onboarding_row(self):
        from core.admin import CompanyPersonAdmin
        apply_people(self.company, _people('Ann One'))
        row = CompanyPerson.objects.create(company=self.company, full_name='Jane Doe', role_type='executive',
                                           title='CFO')
        CompanyPersonAdmin(CompanyPerson, None).save_model(
            None, row, SimpleNamespace(changed_data=['show_on_tab'], initial={},
                                       cleaned_data={'show_on_tab': True}), True)
        row.refresh_from_db()
        self.assertTrue(row.admin_locked)
        self.assertEqual(row.last_seen_at, CompanyPerson.objects.get(full_name='Ann One').last_seen_at)
        self.assertIn('Jane Doe', _shown(self.company))

    def test_show_on_the_tab_brings_back_a_retired_onboarding_row(self):
        from core.admin import CompanyPersonAdmin
        apply_people(self.company, _people('Ann One'))
        row = CompanyPerson.objects.create(company=self.company, full_name='John Smith', role_type='executive',
                                           is_current=False)
        CompanyPersonAdmin(CompanyPerson, None).save_model(
            None, row, SimpleNamespace(changed_data=['show_on_tab'], initial={},
                                       cleaned_data={'show_on_tab': True}), True)
        self.assertIn('John Smith', _shown(self.company))
        apply_people(self.company, _people('Ann One', 'John Smith'))       # and reads keep him
        self.assertIn('John Smith', _shown(self.company))

    def test_a_states_company_cannot_be_changed(self):
        from core.admin import ManagementScrapeStateAdmin
        state = ManagementScrapeState.objects.create(company=self.company)
        admin_ = ManagementScrapeStateAdmin(ManagementScrapeState, None)
        self.assertIn('company', admin_.get_readonly_fields(None, state))
        self.assertNotIn('company', admin_.get_readonly_fields(None, None))

    def test_a_reonboard_leaves_an_admins_unverified_row_alone(self):
        from core.views.onboarding import _save_people
        row = CompanyPerson.objects.create(company=self.company, full_name='John Smith', role_type='executive',
                                           title='Chief Financial Officer', admin_locked=True,
                                           read_name_key='john smith')
        _save_people(self.company, [{'full_name': 'John Smith', 'title': 'Read more'}])
        row.refresh_from_db()
        self.assertEqual(row.title, 'Chief Financial Officer')
        self.assertEqual(CompanyPerson.objects.filter(company=self.company).count(), 1)

    def test_an_admin_added_person_keeps_the_onboarding_executives(self):
        from core.admin import CompanyPersonAdmin
        from core.insider_conviction import _executive_names
        CompanyPerson.objects.create(company=self.company, full_name='Tim Clark', title='President & CEO',
                                     role_type='executive')
        added = CompanyPerson(company=self.company, full_name='Jane Doe', title='VP Exploration',
                              role_type='executive')
        CompanyPersonAdmin(CompanyPerson, None).save_model(None, added, SimpleNamespace(changed_data=[], initial={}),
                                                           False)
        self.assertIn('Tim Clark', _executive_names(self.company))

    def test_conviction_ignores_a_person_the_admin_hid(self):
        from core.insider_conviction import _executive_names
        apply_people(self.company, _people('Real Boss', 'Wrong Boss', title='President & CEO', group='management'))
        CompanyPerson.objects.filter(full_name='Wrong Boss').update(is_current=False, admin_locked=True)
        names = _executive_names(self.company)
        self.assertIn('Real Boss', names)
        self.assertNotIn('Wrong Boss', names)

    def _form(self, instance=None, **data):
        from core.admin import CompanyPersonAdminForm
        fields = {'company': self.company.pk, 'full_name': 'Jane Doe', 'role_type': 'executive',
                  'extraction_confidence': 1.0, 'display_order': 0, 'is_current': 'on'}
        fields.update(data)
        return CompanyPersonAdminForm(data=fields, instance=instance)

    def test_the_admin_form_refuses_a_second_row_for_one_person(self):
        apply_people(self.company, _people('Jane Doe'))
        self.assertFalse(self._form(full_name='Dr. Jane Doe').is_valid())
        self.assertTrue(self._form(full_name='Zed Other').is_valid())
        CompanyPerson.objects.create(company=self.company, full_name='Old Row', role_type='executive')
        form = self._form(full_name='Old Row')
        self.assertFalse(form.is_valid())
        self.assertIn("Show on the tab", str(form.errors))

    def test_the_admin_form_refuses_an_edit_a_read_overtook(self):
        apply_people(self.company, _people('Jane Doe', title='Director'))
        row = CompanyPerson.objects.get(full_name='Jane Doe')
        opened = self._form(instance=row).fields['loaded_version'].initial
        CompanyPerson.objects.filter(pk=row.pk).update(is_current=False, updated_at=timezone.now() + timedelta(seconds=1))
        row.refresh_from_db()
        self.assertFalse(self._form(instance=row, loaded_version=opened, biography='Fixed').is_valid())
        fresh = self._form(instance=row).fields['loaded_version'].initial
        self.assertTrue(self._form(instance=row, loaded_version=fresh, biography='Fixed').is_valid())

    def test_the_onboarding_read_runs_on_the_scrape_worker(self):
        from django.conf import settings
        route = settings.CELERY_TASK_ROUTES['core.tasks_management.scrape_company_management_task']
        self.assertEqual(route['queue'], 'scrape')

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


class ClaudeCallTests(SimpleTestCase):
    def _client(self, *effects):
        client = mock.Mock()
        client.with_options.return_value.beta.messages.create.side_effect = list(effects)
        return client

    def _status_error(self, status):
        import anthropic
        import httpx
        response = httpx.Response(status, request=httpx.Request('POST', 'https://api.anthropic.com/v1/messages'))
        return anthropic.APIStatusError('error', response=response, body=None)

    def _answer(self):
        return SimpleNamespace(model='claude-sonnet-5-5', stop_reason='end_turn',
                               usage=SimpleNamespace(input_tokens=1, output_tokens=1),
                               content=[SimpleNamespace(type='text', text='{"people": []}')])

    def test_the_soft_time_limit_is_not_swallowed_by_retries(self):
        import anthropic
        from celery.exceptions import SoftTimeLimitExceeded

        from core import management_extraction

        limit = SoftTimeLimitExceeded()
        error = anthropic.APIConnectionError(request=mock.Mock())
        error.__cause__ = limit
        client = self._client(error)
        with mock.patch('core.claude_validator.get_claude_client', return_value=client):
            with self.assertRaises(SoftTimeLimitExceeded):
                management_extraction.call_claude('X', 'https://x.com', [SimpleNamespace(url='u', text='t')])

    def _cut_off(self, output_tokens=16000):
        return SimpleNamespace(model='claude-sonnet-5-5', stop_reason='max_tokens',
                               usage=SimpleNamespace(input_tokens=10, output_tokens=output_tokens),
                               content=[SimpleNamespace(type='text', text='{"people": [{"full_name": "A')])

    def test_a_cut_off_answer_is_asked_again_without_bios(self):
        from core import management_extraction
        answer = self._answer()
        answer.content = [SimpleNamespace(type='text', text='{"people": [{"full_name": "Ann One", '
                                                              '"biography": "Ann has thirty years."}]}')]
        client = self._client(self._cut_off(), answer)
        with mock.patch('core.claude_validator.get_claude_client', return_value=client):
            people, usage = management_extraction.call_claude('X', 'https://x.com',
                                                              [SimpleNamespace(url='u', text='t')])
        self.assertEqual(people, [{'full_name': 'Ann One', 'biography': ''}])
        self.assertEqual((usage['input_tokens'], usage['output_tokens'], usage['brief']), (11, 16001, True))
        prompts = [c.kwargs['messages'][0]['content']
                   for c in client.with_options.return_value.beta.messages.create.call_args_list]
        self.assertEqual([management_extraction.BRIEF_NOTE in p for p in prompts], [False, True])

    def _timed(self, effects):
        """A client whose calls take the time they are given, on a fake clock
        that `sleep` advances too, so the arithmetic is production's. An
        effect is a response, an exception (a timeout spends its timeout),
        or (seconds, response): a call that takes that long."""
        import anthropic

        from core import management_extraction

        class Clock:
            now = 1000.0
        client = mock.Mock()
        queue = list(effects)

        def create(**kwargs):
            effect = queue.pop(0)
            if isinstance(effect, tuple):
                Clock.now += effect[0]
                effect = effect[1]
            if isinstance(effect, anthropic.APITimeoutError):
                Clock.now += kwargs['timeout']
            if isinstance(effect, Exception):
                raise effect
            return effect

        def sleep(seconds):
            Clock.now += seconds
        client.with_options.return_value.beta.messages.create.side_effect = create
        patches = (mock.patch('core.claude_validator.get_claude_client', return_value=client),
                   mock.patch.object(management_extraction.time, 'sleep', sleep),
                   mock.patch.object(management_extraction.time, 'monotonic', lambda: Clock.now))
        return client, patches, Clock

    def _timeout(self):
        import anthropic
        import httpx
        return anthropic.APITimeoutError(request=httpx.Request('POST', 'https://api.anthropic.com/v1/messages'))

    def _timeouts(self, client):
        return [c.kwargs['timeout'] for c in client.with_options.return_value.beta.messages.create.call_args_list]

    def _call(self, patches, **kwargs):
        from core import management_extraction
        with patches[0], patches[1], patches[2]:
            return management_extraction.call_claude('X', 'https://x.com', [SimpleNamespace(url='u', text='t')],
                                                     **kwargs)

    def test_a_full_attempt_that_times_out_is_asked_without_bios(self):
        from core import management_extraction
        client, patches, _ = self._timed([self._timeout(), self._answer()])
        people, usage = self._call(patches)
        create = client.with_options.return_value.beta.messages.create
        self.assertEqual((create.call_count, usage['brief_reason']), (2, 'timeout'))
        self.assertIn(management_extraction.BRIEF_NOTE, create.call_args.kwargs['messages'][0]['content'])
        self.assertEqual(self._timeouts(client), [360, 360])

    def test_a_timeout_in_a_short_window_is_a_plain_retry_not_a_brief_question(self):
        # With 100 s to the deadline the attempt is 100 s long: its timeout says
        # nothing about the answer's length.
        from core import management_extraction
        client, patches, _ = self._timed([self._timeout(), self._answer()])
        with self.assertRaises(management_extraction.ManagementExtractionError) as raised:
            self._call(patches, deadline=1000.0 + 100)
        self.assertTrue(raised.exception.out_of_time)               # nothing left for a second attempt
        self.assertEqual(self._timeouts(client), [100])
        create = client.with_options.return_value.beta.messages.create
        self.assertNotIn(management_extraction.BRIEF_NOTE, create.call_args.kwargs['messages'][0]['content'])

    def test_a_read_asked_for_brief_asks_without_bios_from_the_start(self):
        from core import management_extraction
        client, patches, _ = self._timed([self._answer()])
        people, usage = self._call(patches, brief=True)
        create = client.with_options.return_value.beta.messages.create
        self.assertEqual(create.call_count, 1)
        self.assertIn(management_extraction.BRIEF_NOTE, create.call_args.kwargs['messages'][0]['content'])
        self.assertTrue(usage['brief'])

    def test_a_read_that_spends_its_budget_is_stalled_not_deferred(self):
        from core import management_extraction
        # The full attempt times out (360 s), then the brief one (360 s): the
        # 720 s are spent, so its retry has none.
        client, patches, _ = self._timed([self._timeout(), self._timeout(), self._timeout()])
        with self.assertRaises(management_extraction.ManagementExtractionError) as raised:
            self._call(patches)
        self.assertFalse(raised.exception.out_of_time)
        self.assertIn('budget', str(raised.exception))
        self.assertEqual(self._timeouts(client), [360, 360])

    def test_a_read_that_runs_out_of_its_deadline_is_deferred(self):
        from core import management_extraction
        client, patches, _ = self._timed([self._answer()])
        with self.assertRaises(management_extraction.ManagementExtractionError) as raised:
            self._call(patches, deadline=1000.0 + 30)
        self.assertTrue(raised.exception.out_of_time)

    def test_the_brief_attempt_shares_the_budget_and_the_deadline_of_the_full_one(self):
        client, patches, _ = self._timed([(400, self._cut_off()), self._answer()])
        self._call(patches, deadline=1000.0 + 5000)
        self.assertEqual(self._timeouts(client), [360, 320])                  # 720 - 400 spent
        client, patches, _ = self._timed([(400, self._cut_off()), self._answer()])
        self._call(patches, deadline=1000.0 + 700)
        self.assertEqual(self._timeouts(client), [360, 300])                  # the deadline, not the budget

    def test_a_cut_off_followed_by_the_deadline_still_says_it_was_cut_off(self):
        from core import management_extraction
        client, patches, _ = self._timed([(300, self._cut_off())])
        with self.assertRaises(management_extraction.ManagementExtractionError) as raised:
            self._call(patches, deadline=1000.0 + 330)
        self.assertEqual((raised.exception.out_of_time, raised.exception.cut_off), (True, True))
        self.assertEqual(raised.exception.usage['output_tokens'], 16000)     # billed, and kept

    def test_a_failed_brief_retry_says_the_full_answer_was_cut_off(self):
        from core import management_extraction
        client, patches, _ = self._timed([self._cut_off(), self._status_error(400)])
        with self.assertRaises(management_extraction.ManagementExtractionError) as raised:
            self._call(patches)
        self.assertTrue(raised.exception.cut_off)
        self.assertEqual(raised.exception.usage['output_tokens'], 16000)
        # ... but not after a timeout, which proves nothing about the team's size.
        client, patches, _ = self._timed([self._timeout(), self._status_error(400)])
        with self.assertRaises(management_extraction.ManagementExtractionError) as raised:
            self._call(patches)
        self.assertTrue(raised.exception.cut_off)                   # a full-length timeout is a long answer

    def test_which_failures_are_the_texts(self):
        # Through the real _ask: a bad key, a retired model, a rate limit, a
        # reset and a stall are not deterministic; a refusal, an unreadable
        # answer and a brief cut-off are.
        from core import management_extraction
        for effects in ([self._status_error(401)], [self._status_error(404)],
                        [self._status_error(429)] * 3, [self._status_error(529)] * 3,
                        [self._timeout(), self._timeout(), self._timeout()]):
            client, patches, _ = self._timed(effects)
            with self.assertRaises(management_extraction.ManagementExtractionError) as raised:
                self._call(patches)
            self.assertFalse(raised.exception.deterministic, effects[0])
        refusal = self._answer()
        refusal.stop_reason = 'refusal'
        unreadable = self._answer()
        unreadable.content = [SimpleNamespace(type='text', text='not json')]
        for effects in ([refusal], [unreadable], [self._cut_off(), self._cut_off(9000)]):
            client, patches, _ = self._timed(effects)
            with self.assertRaises(management_extraction.ManagementExtractionError) as raised:
                self._call(patches)
            self.assertTrue(raised.exception.deterministic)

    def test_a_brief_answer_cut_off_too_is_repeatable(self):
        from core import management_extraction
        client = self._client(self._cut_off(), self._cut_off(9000))
        with mock.patch('core.claude_validator.get_claude_client', return_value=client):
            with self.assertRaises(management_extraction.ManagementExtractionError) as raised:
                management_extraction.call_claude('X', 'https://x.com', [SimpleNamespace(url='u', text='t')])
        self.assertTrue(raised.exception.deterministic)
        self.assertEqual(raised.exception.usage['output_tokens'], 25000)

    def test_overloaded_is_retried_and_a_bad_request_is_not(self):
        from core import management_extraction
        page = [SimpleNamespace(url='u', text='t')]
        client = self._client(self._status_error(529), self._answer())
        with mock.patch('core.claude_validator.get_claude_client', return_value=client), \
                mock.patch.object(management_extraction.time, 'sleep'):
            people, _ = management_extraction.call_claude('X', 'https://x.com', page)
        self.assertEqual(people, [])
        client = self._client(self._status_error(400), self._answer())
        with mock.patch('core.claude_validator.get_claude_client', return_value=client), \
                mock.patch.object(management_extraction.time, 'sleep'):
            with self.assertRaises(management_extraction.ManagementExtractionError):
                management_extraction.call_claude('X', 'https://x.com', page)
        self.assertEqual(client.with_options.return_value.beta.messages.create.call_count, 1)
