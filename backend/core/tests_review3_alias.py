"""
Review 3 (2026-09-30), project aliases and the hunter's name matching:
findings AL1, D5, B2, S7 and R5.

  AL1. A company-named alias never identifies a project in the hunter: when
       the stored name sits inside the company's name, an alias that does too
       is dropped rather than reported as the key to hunt for.
  D5.  Alias matching is separator-insensitive: "St. Robert" is found in
       "St Robert", "Kazhiba Main" in "Kazhiba-Main", "Carey's" in "Carey’s".
  B2.  An alias whose stem is one or two characters keeps its whole phrase
       ("K2 Deposit", "JD Project"); a bare "JD" still matches nothing.
  S7.  One place rule: core.project_linking.is_place_mention is what the
       hunter applies to names and the linker to aliases.
  R5.  find_existing_project ignores accents on both sides.

    DB_NAME=gv_r3_alias ./venv/Scripts/python.exe manage.py test core.tests_review3_alias --noinput

Nothing here calls Jev or the network.
"""
import json
import os
import re
import shutil
import tempfile
from datetime import date
from io import StringIO
from types import SimpleNamespace

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from core import project_linking as pl
from core.claude_validator import find_existing_project
from core.models import Company, Project
from mcp_servers import report_hunter as rh


def _company(name):
    return Company.objects.create(name=name, is_active=True)


def _project(company, name, aliases=None, **kw):
    kw.setdefault('project_stage', 'resource')
    kw.setdefault('primary_commodity', 'gold')
    kw.setdefault('country', 'Canada')
    return Project.objects.create(company=company, name=name, aliases=aliases or [], **kw)


def _hunter(title, aliases, company):
    """(project key, stored name) the hunter picks for `title`."""
    return rh._match_project_name(title, list(aliases), company, aliases)


def _linker(title, aliases, company):
    """The stored name the linker picks for `title`, or ''."""
    names = list(aliases)
    rows = [(i, name, aliases[name]) for i, name in enumerate(names, 1)]
    linked = pl.match_project(rows, title, company_name=company)
    return names[linked - 1] if linked else ''


# ---------------------------------------------------------------------------
# AL1: a company-named alias never identifies a project in the hunter
# ---------------------------------------------------------------------------

DAKOTA_TITLE = 'Dakota Gold Corp. Files NI 43-101 Technical Report for the Dakota Gold Project'
RICHMOND_HILL_PDF = ('https://dakotagoldcorp.com/wp-content/uploads/2026/06/'
                     'Richmond-Hill-NI-43-101-Technical-Report-June-2026.pdf')


class AL1CompanyNamedAliasTests(SimpleTestCase):
    def _dakota_target(self, aliases):
        company = SimpleNamespace(name='Dakota Gold Corp.', website='https://dakotagoldcorp.com')
        news = SimpleNamespace(title=DAKOTA_TITLE, release_date=date(2026, 6, 15),
                               url='https://dakotagoldcorp.com/news/2026/06/technical-report',
                               company=company, company_id=None)
        return rh.build_target(SimpleNamespace(id=1, news_release=news), ['Dakota Gold Project'],
                               aliases={'Dakota Gold Project': aliases})

    def test_AL1_company_named_alias_identifies_nothing(self):
        for alias in ('Dakota Gold Property', 'Dakota Gold Mine', 'Dakota Gold'):
            with self.subTest(alias=alias):
                self.assertEqual(_hunter(DAKOTA_TITLE, {'Dakota Gold Project': [alias]},
                                         'Dakota Gold Corp.'), ('', ''))
        self.assertEqual(_hunter('Omai Gold Mines Corp. Files Report for the Omai Project',
                                 {'Omai Project': ['Omai Property']}, 'Omai Gold Mines Corp.'), ('', ''))

    def test_AL1_richmond_hill_report_is_not_auto_queueable(self):
        target = self._dakota_target(['Dakota Gold Property'])
        self.assertEqual((target.project, target.project_aliases), ('', []))
        candidate = {'url': RICHMOND_HILL_PDF, 'text': 'Technical Report', 'is_pdf': True,
                     'size_mb': 18.0, 'source_page': target.news_url}
        scored = rh.score_candidate(dict(candidate), target)
        self.assertFalse(scored['project_matched'])
        self.assertFalse(rh.is_auto_queueable(scored))
        # The same candidate with 'dakota' as the key is what the bug queued:
        # the key is in every URL on the company's own domain.
        wrong = rh.HuntTarget(flag_id=1, title=target.title, news_url=target.news_url,
                              release_date=target.release_date, category=target.category,
                              report_type=target.report_type, project='dakota',
                              company_name=target.company_name, company_website=target.company_website)
        self.assertTrue(rh.is_auto_queueable(rh.score_candidate(dict(candidate), wrong)))

    def test_AL1_an_identifying_alias_still_stands_in_for_a_company_named_row(self):
        # The stored name identifies nothing, the alias does: the alias is the key.
        self.assertEqual(_hunter('Dakota Gold Corp. Files Technical Report for Richmond Hill',
                                 {'Dakota Gold Project': ['Richmond Hill']}, 'Dakota Gold Corp.'),
                         ('richmond hill', 'Dakota Gold Project'))

    def test_AL1_an_alias_match_still_reports_an_identifying_stored_name(self):
        # Rule 3's explicit form at a company named after the alias (the
        # tests_review2_alias agreement case): the key hunted is the stored
        # name, which identifies something, so nothing changes here.
        aliases = {'Hauraki Goldfield': ['Reefton']}
        self.assertEqual(_hunter('Reefton Gold Files Technical Report for the Reefton Project',
                                 aliases, 'Reefton Gold Corp.'), ('hauraki goldfield', 'Hauraki Goldfield'))
        self.assertEqual(_linker('Reefton Gold Files Technical Report for the Reefton Project',
                                 aliases, 'Reefton Gold Corp.'), 'Hauraki Goldfield')


# ---------------------------------------------------------------------------
# D5: separator-insensitive alias matching
# ---------------------------------------------------------------------------

SEPARATOR_CASES = [
    # (stored alias, how the headline writes it)
    ('St. Robert', 'St Robert'),
    ('St Robert', 'St. Robert'),
    ("Carey's Pond", 'Carey’s Pond'),
    ('Carey’s Pond', "Carey's Pond"),
    ('Kazhiba Main', 'Kazhiba-Main'),
    ('Kazhiba-Main', 'Kazhiba Main'),
    ('El Domo', 'El-Domo'),
    ('Loki Flake', 'Loki – Flake'),
    ('Loki Flake', 'Loki-Flake'),
]


class D5SeparatorTests(SimpleTestCase):
    def test_D5_hunter_and_linker_match_an_alias_across_separators(self):
        for alias, written in SEPARATOR_CASES:
            aliases = {'Metals Creek Project': [alias]}
            title = f'Example Gold Files NI 43-101 Technical Report for {written}'
            with self.subTest(alias=alias, written=written):
                self.assertEqual(_hunter(title, aliases, 'Example Gold Corp.'),
                                 ('metals creek', 'Metals Creek Project'))
                self.assertEqual(_linker(title, aliases, 'Example Gold Corp.'), 'Metals Creek Project')

    def test_D5_spans_index_the_folded_headline(self):
        title = 'Drilling at Carey’s Pond, Newfoundland'
        (start, end), = pl.alias_spans("Carey's Pond", title, 'Example Gold Corp.')
        self.assertEqual(rh._fold(title)[start:end], 'carey’s pond')
        title = 'Kazhiba - Main oxide target'
        (start, end), = pl.alias_spans('Kazhiba Main', title, 'Midnight Sun Mining Corp.')
        self.assertEqual(rh._fold(title)[start:end], 'kazhiba - main')

    def test_D5_words_still_stand_whole(self):
        # A separator run joins the alias's words; it does not let them bleed
        # into their neighbours or run together.
        for title in ('Report for St Robertson', 'Report for StRobert', 'Report for Strobert',
                      'Report for Mount St Robert Falls'):
            with self.subTest(title=title):
                self.assertEqual(_linker(title, {'Metals Creek Project': ['St. Robert']},
                                         'Example Gold Corp.'),
                                 'Metals Creek Project' if 'Mount' in title else '')

    def test_D5_rule_3_reads_the_company_name_across_separators(self):
        # An alias inside the company's name (however it is punctuated there)
        # counts only as "<alias> Project".
        aliases = {'Metals Creek Project': ['St Robert']}
        self.assertEqual(_hunter('St. Robert Gold Corp. Closes Financing', aliases, 'St. Robert Gold Corp.'),
                         ('', ''))
        self.assertEqual(_hunter('St. Robert Gold Files Report for the St Robert Project', aliases,
                                 'St. Robert Gold Corp.'), ('metals creek', 'Metals Creek Project'))

    def test_D5_an_alias_of_separators_alone_matches_nothing(self):
        self.assertEqual(pl._alias_variants('---'), ())
        self.assertEqual(pl._alias_variants("'''"), ())
        self.assertIsNone(pl.match_project([(1, 'Real Name', ['....'])], 'Anything at all'))


# ---------------------------------------------------------------------------
# B2: a short stem keeps its whole phrase
# ---------------------------------------------------------------------------

class B2ShortStemTests(SimpleTestCase):
    def test_B2_short_stem_with_a_tail_is_its_whole_phrase(self):
        self.assertEqual(pl._alias_variants('K2 Deposit'), (('k2 deposit', True),))
        self.assertEqual(pl._alias_variants('JD Project'), (('jd project', True),))
        self.assertEqual(pl._alias_variants('A1 Mine'), (('a1 mine', True),))
        self.assertEqual(pl._alias_variants('Mo  Project'), (('mo project', True),))
        self.assertEqual(pl._alias_variants('JD Projects'), (('jd projects', True),))

    def test_B2_a_bare_short_alias_still_matches_nothing(self):
        for alias in ('JD', 'K2', 'A', 'Mo'):
            self.assertEqual(pl._alias_variants(alias), (), alias)

    def test_B2_the_other_rules_are_unchanged(self):
        self.assertEqual(pl._alias_variants('IBW'), (('ibw', True),))
        self.assertEqual(pl._alias_variants('PAK Deposit'), (('pak', True),))
        for alias in ('Silver Project', 'Nevada Projects', 'North Deposit', 'Tin Mine', 'Gold'):
            self.assertEqual(pl._alias_variants(alias), (), alias)

    def test_B2_linker_and_hunter_match_the_phrase(self):
        aliases = {'Kalinka Project': ['K2 Deposit']}
        title = 'Acme files K2 Deposit MRE'
        self.assertEqual(_hunter(title, aliases, 'Acme Mining'), ('kalinka', 'Kalinka Project'))
        self.assertEqual(_linker(title, aliases, 'Acme Mining'), 'Kalinka Project')
        # The phrase, not the stem: a bare "K2" is not the alias.
        self.assertEqual(_hunter('Acme files K2 MRE', aliases, 'Acme Mining'), ('', ''))
        self.assertEqual(_linker('Acme files K2 MRE', aliases, 'Acme Mining'), '')
        aliases = {'Joyce Dome': ['JD Project']}
        self.assertEqual(_hunter('Drilling at the JD Project begins', aliases, 'JD Holdings Corp.'),
                         ('joyce dome', 'Joyce Dome'))
        self.assertEqual(_linker('Drilling at the JD Project begins', aliases, 'JD Holdings Corp.'),
                         'Joyce Dome')


class B2UpsertAcceptsShortStemTests(TestCase):
    def setUp(self):
        pl.clear_alias_cache()
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.company = _company('Acme Mining Corp.')
        self.kalinka = _project(self.company, 'Kalinka Project')
        self.joyce = _project(self.company, 'Joyce Dome')

    def run_upsert(self, rows, *args):
        path = os.path.join(self.tmp, 'spec.json')
        with open(path, 'w', encoding='utf-8') as fh:
            json.dump({'rows': rows}, fh)
        out = StringIO()
        call_command('upsert_project_rows', '--file', path, '--backup-dir', self.tmp, *args, stdout=out)
        return out.getvalue()

    def test_B2_upsert_accepts_a_short_stem_alias_with_a_tail(self):
        out = self.run_upsert([
            {'company_id': self.company.id, 'name': 'Kalinka Project', 'aliases': ['K2 Deposit']},
            {'company_id': self.company.id, 'name': 'Joyce Dome', 'aliases': ['JD Project']},
        ], '--apply')
        self.assertIn('Existing rows gaining aliases: 2', out)
        self.assertIn('Refused: 0', out)
        self.kalinka.refresh_from_db()
        self.joyce.refresh_from_db()
        self.assertEqual(self.kalinka.aliases, ['K2 Deposit'])
        self.assertEqual(self.joyce.aliases, ['JD Project'])
        self.assertEqual(pl.match_project([(self.kalinka.id, 'Kalinka Project')], 'Acme files K2 Deposit MRE',
                                          company_name=self.company.name), self.kalinka.id)

    def test_B2_upsert_still_refuses_a_bare_short_alias(self):
        out = self.run_upsert([
            {'company_id': self.company.id, 'name': 'Joyce Dome', 'aliases': ['JD']},
            {'company_id': self.company.id, 'name': 'Kalinka Project', 'aliases': ['Silver Project']},
        ], '--apply')
        self.assertIn("alias 'JD' is too short or too generic", out)
        self.assertIn("alias 'Silver Project' is too short or too generic", out)
        self.assertIn('Refused: 2', out)
        self.joyce.refresh_from_db()
        self.assertEqual(self.joyce.aliases, [])


# ---------------------------------------------------------------------------
# S7: one place rule for names and aliases
# ---------------------------------------------------------------------------

# What follows "drilling in reefton" and whether that reads as a place. The
# hunter's rule is the reference: 'district', 'prospect', 'complex' and
# 'discovery' are not project words, any run of descriptors before a project
# word is, and tantalum, niobium and moly are descriptors.
AFTER_MENTION = [
    (' prospect', True), (' district', True), (' complex', True), (' discovery', True),
    (' properties', True), (', new zealand', True), ('', True),
    (' project', False), (' tantalum project', False), (' niobium project', False),
    (' moly project', False), (' lithium-tantalum project', False),
    (' gold silver copper zinc project', False), (' titanium project', True),
    (' ree project', True), (' iron ore project', True), (' zone', False), (' goldfield', False),
    (' mine', False), (' claims', False), (' projections', True),
]


class S7OnePlaceRuleTests(SimpleTestCase):
    def test_S7_hunter_and_linker_share_the_pattern(self):
        self.assertIs(rh._PROJECT_WORD_AHEAD, pl.project_word_ahead())

    def test_S7_names_and_aliases_read_one_rule(self):
        for after, is_place in AFTER_MENTION:
            text = 'drilling in reefton' + after
            match = re.search('reefton', text)
            with self.subTest(after=after):
                self.assertEqual(rh._is_place_mention(text, match), is_place)
                self.assertEqual(pl.is_place_mention(text, match.span()), is_place)
                # The same headline through both matchers: name and alias agree.
                names_verdict = rh.match_project(text, ['Reefton'])
                aliases_verdict = _hunter(text, {'Auld Creek': ['Reefton']}, 'Rua Gold')[1]
                self.assertEqual(bool(names_verdict), not is_place)
                self.assertEqual(bool(aliases_verdict), not is_place)
                self.assertEqual(bool(_linker(text, {'Auld Creek': ['Reefton']}, 'Rua Gold')), not is_place)

    def test_S7_comma_bracketed_mentions_are_places(self):
        text = 'metallurgy from boundary zone, macmillan pass'
        self.assertTrue(pl.is_place_mention(text, (31, 45)))
        self.assertTrue(pl.is_place_mention(text + ', yukon', (31, 45)))
        self.assertFalse(pl.is_place_mention(text + ' zinc project', (31, 45)))
        self.assertFalse(pl.is_place_mention('drill program at macmillan pass', (17, 31)))

    def test_S7_fireweed_hunts_mactung(self):
        title = 'Fireweed Drills Mactung in Macmillan Pass District'
        aliases = {'Macpass Project': ['Macmillan Pass'], 'Mactung': []}
        self.assertEqual(_hunter(title, aliases, 'Fireweed Metals'), ('mactung', 'Mactung'))
        self.assertEqual(_linker(title, aliases, 'Fireweed Metals'), 'Mactung')

    def test_S7_reefton_tantalum_project_is_the_project(self):
        title = 'Maiden Resource in Reefton Tantalum Project'
        aliases = {'Hauraki Goldfield': ['Reefton']}
        self.assertEqual(_hunter(title, aliases, 'Rua Gold'), ('hauraki goldfield', 'Hauraki Goldfield'))
        self.assertEqual(_linker(title, aliases, 'Rua Gold'), 'Hauraki Goldfield')
        # And stored as a name, the same verdict.
        self.assertEqual(rh.match_project(title, ['Reefton Project']), 'reefton')

    def test_S7_a_name_and_an_alias_in_one_call_agree(self):
        title = 'Maiden Resource in Reefton Prospect'
        self.assertEqual(rh._match_project_name(title, ['Reefton', 'Auld Creek'], 'Rua Gold',
                                                {'Auld Creek': ['Reefton']}), ('', ''))
        title = 'Maiden Resource in Reefton Tantalum Project'
        self.assertEqual(rh._match_project_name(title, ['Reefton', 'Auld Creek'], 'Rua Gold',
                                                {'Auld Creek': ['Reefton']})[1], 'Reefton')

    def test_S7_the_hunters_own_place_cases_still_hold(self):
        self.assertEqual(rh.match_project(
            'RUA GOLD Announces Positive PEA for the Auld Creek Gold-Antimony Project in '
            'Reefton, New Zealand', ['Hauraki Goldfield', 'Reefton Goldfield', 'Reefton Project']), '')
        self.assertEqual(rh.match_project(
            'Gold Terra Announces Filing of Technical Report on the Yellowknife Project, NWT',
            ['Yellowknife Project']), 'yellowknife')
        self.assertEqual(rh.match_project('FEASIBILITY STUDY UPDATE FOR THE PAK LITHIUM PROJECT',
                                          ['PAK Deposit']), 'pak')


# ---------------------------------------------------------------------------
# R5: accents are ignored when a name is looked up
# ---------------------------------------------------------------------------

class R5AccentFoldingTests(TestCase):
    def setUp(self):
        pl.clear_alias_cache()
        self.orosur = _company('Orosur Mining Inc')
        self.anza = _project(self.orosur, 'Anzá Project', ['Pepas'])
        self.pantano = _project(self.orosur, 'El Pantano Project')

    def test_R5_an_accentless_name_finds_the_accented_row(self):
        self.assertEqual(find_existing_project(self.orosur, 'Anza Project'), self.anza)
        self.assertEqual(find_existing_project(self.orosur, 'ANZA'), self.anza)
        self.assertEqual(find_existing_project(self.orosur, 'Anza Project, Colombia'), self.anza)

    def test_R5_an_accented_name_finds_the_accentless_alias(self):
        self.assertEqual(find_existing_project(self.orosur, 'Pepás Project'), self.anza)
        self.assertEqual(find_existing_project(self.orosur, 'Pepás'), self.anza)
        # NFC and NFD spellings of one accent are the same name.
        self.assertEqual(find_existing_project(self.orosur, 'Pepás'), self.anza)

    def test_R5_an_accented_alias_finds_the_accentless_input(self):
        row = _project(self.orosur, 'Cebollal Project', ['Anzá'])
        self.assertEqual(find_existing_project(self.orosur, 'Anza Project'), self.anza)  # name first
        self.assertEqual(find_existing_project(self.orosur, 'Cebollal'), row)
        sao = _project(self.orosur, 'Northern Claims', ['São Jorge'])
        self.assertEqual(find_existing_project(self.orosur, 'Sao Jorge Project'), sao)

    def test_R5_folding_does_not_widen_the_match(self):
        self.assertIsNone(find_existing_project(self.orosur, 'Anza Copper Project'))
        self.assertIsNone(find_existing_project(self.orosur, 'Pantano Norte'))
        other = _company('Another Miner')
        self.assertIsNone(find_existing_project(other, 'Anza Project'))

    def test_R5_rescrape_with_an_accent_variant_creates_no_duplicate(self):
        from core.views.onboarding import _save_projects
        _save_projects(self.orosur, [{'name': 'Anza Project', 'description': 'Gold, Colombia'}])
        self.assertEqual(Project.objects.filter(company=self.orosur).count(), 2)
        self.anza.refresh_from_db()
        self.assertEqual(self.anza.name, 'Anzá Project')

    def test_R5_upsert_reports_an_accent_variant_alias_as_present(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = os.path.join(tmp, 'spec.json')
        with open(path, 'w', encoding='utf-8') as fh:
            json.dump({'rows': [{'company_id': self.orosur.id, 'name': 'Anza Project',
                                 'aliases': ['Pepás', 'ANZA PROJECT']}]}, fh)
        out = StringIO()
        call_command('upsert_project_rows', '--file', path, '--backup-dir', tmp, '--apply', stdout=out)
        self.assertIn('Already as specified: 1', out.getvalue())
        self.assertIn('Refused: 0', out.getvalue())
        self.anza.refresh_from_db()
        self.assertEqual(self.anza.aliases, ['Pepas'])
