"""
Review 2 (2026-09-29), project aliases: findings 2, 3 and 9.

  2. find_existing_project matches Project.aliases, so a re-scrape reading
     "El Domo" returns Curipamba instead of creating a duplicate.
  3. merge_duplicate_projects carries the duplicates' aliases and names into
     the survivor's aliases, and records the change in its backup.
  9. One alias rule: the report hunter matches aliases through
     core.project_linking.alias_spans, so it and release linking agree on
     whether a headline names an alias.

    DB_NAME=goldventure_r2_alias ./venv/Scripts/python.exe manage.py test core.tests_review2_alias --noinput

Nothing here calls Jev or the network.
"""
import json
import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings

from core import project_linking as pl
from core.claude_validator import find_existing_project
from core.management.commands.merge_duplicate_projects import merge_into, merged_aliases
from core.models import Company, Project
from mcp_servers import report_hunter as rh


def _company(name):
    return Company.objects.create(name=name, is_active=True)


def _project(company, name, aliases=None, **kw):
    kw.setdefault('project_stage', 'resource')
    kw.setdefault('primary_commodity', 'gold')
    kw.setdefault('country', 'Canada')
    return Project.objects.create(company=company, name=name, aliases=aliases or [], **kw)


# ---------------------------------------------------------------------------
# Finding 2: find_existing_project reads Project.aliases
# ---------------------------------------------------------------------------

class FindExistingProjectAliasTests(TestCase):
    def setUp(self):
        self.salazar = _company('Salazar Resources Ltd.')
        self.curipamba = _project(self.salazar, 'Curipamba', ['El Domo'])
        self.pijili = _project(self.salazar, 'Pijili')

    def test_an_alias_finds_its_project(self):
        self.assertEqual(find_existing_project(self.salazar, 'El Domo'), self.curipamba)
        self.assertEqual(find_existing_project(self.salazar, '  EL DOMO '), self.curipamba)

    def test_an_alias_is_normalised_like_a_name(self):
        # Identity tokens after tidying, as for names: structural words,
        # a trailing place and an ownership note do not count.
        self.assertEqual(find_existing_project(self.salazar, 'El Domo Project'), self.curipamba)
        self.assertEqual(find_existing_project(self.salazar, 'El Domo Deposit, Ecuador'), self.curipamba)
        self.assertEqual(find_existing_project(self.salazar, 'El Domo (100% interest)'), self.curipamba)
        # A commodity word is not noise, for aliases as for names.
        self.assertIsNone(find_existing_project(self.salazar, 'El Domo Copper'))

    def test_a_name_match_beats_an_alias_match(self):
        # Stored aliases are checked last, so no name that found a row before
        # this change finds a different one now.
        named = _project(self.salazar, 'El Domo Project')
        self.assertEqual(find_existing_project(self.salazar, 'El Domo'), named)

    def test_aliases_are_per_company(self):
        other = _company('Silvercorp Metals Inc')
        self.assertIsNone(find_existing_project(other, 'El Domo'))

    def test_an_inactive_row_is_found_by_alias(self):
        co = _company('Fireweed Metals')
        hidden = _project(co, 'Macpass Project', ['Macmillan Pass'], is_active=False)
        self.assertEqual(find_existing_project(co, 'Macmillan Pass'), hidden)

    def test_malformed_aliases_are_skipped(self):
        co = _company('Odd Aliases Corp')
        row = _project(co, 'Real Name', [None, 5, '', '  ', 'Other Name'])
        self.assertEqual(find_existing_project(co, 'Other Name'), row)
        self.assertIsNone(find_existing_project(co, 'Nothing Here'))

    def test_rescrape_reading_an_alias_creates_no_duplicate(self):
        from core.views.onboarding import _save_projects
        _save_projects(self.salazar, [{'name': 'El Domo', 'description': 'VMS deposit'}])
        self.assertEqual(Project.objects.filter(company=self.salazar).count(), 2)
        self.curipamba.refresh_from_db()
        self.assertEqual(self.curipamba.name, 'Curipamba')
        self.assertEqual(self.curipamba.description, 'VMS deposit')


# ---------------------------------------------------------------------------
# Finding 3: merging projects keeps aliases
# ---------------------------------------------------------------------------

class MergedAliasesTests(SimpleTestCase):
    def test_survivor_first_then_duplicates_aliases_and_names(self):
        survivor = Project(name='Spur Project', aliases=['Spur Main'])
        dup_a = Project(name='Spur Property', aliases=['SPR', ' spur   main '])
        dup_b = Project(name='SPUR  project', aliases=['Spür Main', 'Spur Hill'])
        self.assertEqual(merged_aliases(survivor, [dup_a, dup_b]),
                         ['Spur Main', 'SPR', 'Spur Property', 'Spur Hill'])

    def test_nothing_to_carry(self):
        survivor = Project(name='Ixtaca', aliases=[])
        self.assertEqual(merged_aliases(survivor, [Project(name='IXTACA', aliases=[])]), [])

    def test_non_strings_and_blanks_are_dropped(self):
        survivor = Project(name='Ixtaca', aliases=None)
        dup = Project(name='Ixtaca Project', aliases=[None, 3, '', '   '])
        self.assertEqual(merged_aliases(survivor, [dup]), ['Ixtaca Project'])


class MergeCarriesAliasesTests(TestCase):
    def setUp(self):
        pl.clear_alias_cache()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        override = override_settings(BASE_DIR=Path(self._tmp.name))
        override.enable()
        self.addCleanup(override.disable)
        self.company = _company('Spur Holdings Ltd.')
        # Equal identity tokens ({spur}); the lower id survives on the tie.
        self.survivor = _project(self.company, 'Spur Project', ['Spur Main'])
        self.dup = _project(self.company, 'Spur Property', ['SPR', 'spur main'])

    def backup(self):
        files = sorted((Path(self._tmp.name) / 'data_backups').glob('merge_duplicate_projects-*.json'))
        self.assertEqual(len(files), 1)
        return json.loads(files[0].read_text(encoding='utf-8'))

    def test_apply_carries_aliases_and_names(self):
        call_command('merge_duplicate_projects', '--apply', stdout=StringIO())
        self.assertFalse(Project.objects.filter(id=self.dup.id).exists())
        self.survivor.refresh_from_db()
        self.assertEqual(self.survivor.aliases, ['Spur Main', 'SPR', 'Spur Property'])

    def test_backup_records_the_alias_change(self):
        call_command('merge_duplicate_projects', '--apply', stdout=StringIO())
        entry = self.backup()[0]
        self.assertEqual(entry['survivor_id'], self.survivor.id)
        self.assertEqual(entry['survivor_aliases_before'], ['Spur Main'])
        self.assertEqual(entry['survivor_aliases_after'], ['Spur Main', 'SPR', 'Spur Property'])
        # The deleted row's own aliases are in its dump too.
        self.assertEqual(entry['deleted'][0]['aliases'], ['SPR', 'spur main'])

    def test_dry_run_leaves_aliases_alone(self):
        call_command('merge_duplicate_projects', stdout=StringIO())
        self.survivor.refresh_from_db()
        self.assertEqual(self.survivor.aliases, ['Spur Main'])

    def test_merged_alias_is_live_for_linking_and_rescrapes(self):
        # Warm the per-process alias cache before the merge: the queryset
        # update sends no signal, so merge_into must clear it.
        self.assertEqual(pl.aliased_projects()[self.survivor.id][2], ('Spur Main',))
        merge_into(self.survivor, [self.dup])
        rows = [(self.survivor.id, self.survivor.name)]
        self.assertEqual(pl.match_project(rows, 'Holdings drills 40 m at SPR',
                                          company_name=self.company.name), self.survivor.id)
        self.assertEqual(find_existing_project(self.company, 'SPR'), self.survivor)

    def test_curated_merge_keeps_the_other_name(self):
        # Almaden's Tuligtic shares no token with Ixtaca; after the curated
        # merge the next scrape and the linker still know the name.
        almaden = _company('Almaden Minerals')
        ixtaca = _project(almaden, 'Ixtaca Project')
        tuligtic = _project(almaden, 'Tuligtic Project')
        merge_into(ixtaca, [tuligtic])
        ixtaca.refresh_from_db()
        self.assertEqual(ixtaca.aliases, ['Tuligtic Project'])
        self.assertEqual(find_existing_project(almaden, 'Tuligtic'), ixtaca)
        self.assertEqual(pl.match_project([(ixtaca.id, ixtaca.name)], 'Almaden drills Tuligtic',
                                          company_name=almaden.name), ixtaca.id)


# ---------------------------------------------------------------------------
# Finding 9: one alias rule
# ---------------------------------------------------------------------------

class AliasVariantTests(SimpleTestCase):
    def test_three_character_stems_stand_alone(self):
        self.assertEqual(pl._alias_variants('IBW'), (('ibw', True),))
        self.assertEqual(pl._alias_variants('PAK Deposit'), (('pak', True),))

    def test_no_bare_fallback_for_long_generic_aliases(self):
        # These used to match as the whole phrase: "silver project" inside
        # every "Keno Silver Project" headline.
        self.assertEqual(pl._alias_variants('Silver Project'), ())
        self.assertEqual(pl._alias_variants('Nevada Projects'), ())
        # A one- or two-character stem keeps its whole phrase (review 3, B2).
        self.assertEqual(pl._alias_variants('JD Project'), (('jd project', True),))

    def test_the_hunters_generic_words_are_generic_here(self):
        for word in ('Lead', 'Tin', 'Coal', 'Iron', 'Moly', 'Rare Earths', 'Critical Minerals',
                     'Portfolio', 'Upper', 'Project', 'Mine'):
            self.assertEqual(pl._alias_variants(word), (), word)
        # A region was never generic for the hunter; now it is for both.
        self.assertEqual(pl._alias_variants('Nevada'), ())

    def test_real_names_keep_their_variants(self):
        # Adding the hunter's words dropped only VR Resources' commodity-group
        # cores on production; ordinary names are untouched.
        self.assertEqual(pl._variants('Loki Flake Graphite Deposit'),
                         (('loki flake graphite', True), ('loki flake', False)))
        self.assertEqual(pl._variants('Critical Metals, Ontario - IOCG KSZ Strategy'),
                         (('critical metals, ontario - iocg ksz strategy', True),))


class AliasPlaceRuleTests(SimpleTestCase):
    def setUp(self):
        # 2-tuples read the alias cache; a TestCase earlier in the run may
        # have left it warm with rows from its own (rolled-back) data.
        pl.clear_alias_cache()

    def test_alias_used_as_a_place_does_not_link(self):
        rows = [(1, 'Macpass Project', ['Macmillan Pass']), (2, 'Gayna Project', [])]
        co = 'Fireweed Metals'
        self.assertIsNone(pl.match_project(
            rows, 'Fireweed Announces Positive Metallurgy from Boundary Zone, Macmillan Pass',
            company_name=co))
        self.assertIsNone(pl.match_project(
            rows, 'Fireweed Discovers More Zinc Mineralization in Macmillan Pass, Yukon', company_name=co))
        self.assertEqual(pl.match_project(
            rows, 'Fireweed Commences 2022 Drill Program At Macmillan Pass', company_name=co), 1)
        # A project word after it makes it the project again.
        self.assertEqual(pl.match_project(
            rows, 'Drilling in Macmillan Pass Zinc Project, Yukon', company_name=co), 1)

    def test_names_are_not_narrowed(self):
        # The place check is for aliases; a stored name links as before, and
        # an alias that repeats a name's variant stays a name variant.
        self.assertEqual(pl.match_project([(1, 'Macmillan Pass Project')],
                                          'Metallurgy from Boundary Zone, Macmillan Pass'), 1)
        self.assertEqual(pl.match_project([(1, 'Macmillan Pass Project', ['Macmillan Pass'])],
                                          'Metallurgy from Boundary Zone, Macmillan Pass'), 1)

    def test_alias_spans_offsets_index_the_folded_text(self):
        title = 'Orosur Mining Inc reports assays in Pepás, Colombia'
        spans = pl.alias_spans('Pepas', title, 'Orosur Mining Inc')
        self.assertEqual(spans, [])     # "in Pepás," is the place reading
        title = 'Orosur drills 62 m at Pepás West'
        (start, end), = pl.alias_spans('Pepas', title, 'Orosur Mining Inc')
        self.assertEqual(rh._fold(title)[start:end], 'pepas')


# (company, {stored name: aliases}, headline, project both must pick or '').
# The first eight are production headlines of 2026-09-29 at the companies
# that have aliases; the rest are the cases where the two rules used to part.
AGREEMENT_CASES = [
    ('Emerita Resources', {'Iberian Belt West Project': ['IBW'], 'Nuevo Tintillo': []},
     'Emerita Reports Latest Drill Results From IBW and Extends Mineralization 100 Metres',
     'Iberian Belt West Project'),
    ('Salazar Resources Ltd.', {'Curipamba': ['El Domo'], 'Los Osos': []},
     'Salazar Provides Update on the Construction of the Mine at the El Domo Project', 'Curipamba'),
    ('Orosur Mining Inc', {'Anzá Project': ['Pepas'], 'El Pantano Project': []},
     'Orosur Mining Inc - Infill drilling hits 104m @ 6.61g/t Au at Pepas', 'Anzá Project'),
    ('Honey Badger Silver', {'PC Silver Mine': ['Prairie Creek'], 'Sunrise Lake': []},
     'Honey Badger talks Prairie Creek operating priorities', 'PC Silver Mine'),
    ('Abasca Resources', {'Loki Flake Graphite Deposit': ['Loki'], 'Key Lake South': []},
     'Abasca Files NI 43-101 Technical Report, Commences Summer Exploration Program at Loki',
     'Loki Flake Graphite Deposit'),
    ('Midnight Sun Mining Corp.', {'Solwezi Project': ['Kazhiba Main', 'Kazhiba']},
     'Midnight Sun Kicks Off Expansion Drilling At Kazhiba-Main Oxide Target', 'Solwezi Project'),
    ('Strategic Metals Ltd.', {'Division Mtn. Coal': ['Division Mountain'], 'Hopper Project': []},
     'Strategic Metals Acquires the Division Mountain Thermal Coal Deposit, Yukon', 'Division Mtn. Coal'),
    # The hunter used to accept this one; the place check now applies to both.
    ('Fireweed Metals', {'Macpass Project': ['Macmillan Pass'], 'Gayna Project': []},
     'Fireweed Announces Positive Metallurgy from Boundary Zone, Macmillan Pass', ''),
    # The linker used to accept this one (no place check for aliases).
    ('Rua Gold', {'Hauraki Goldfield': ['Reefton']},
     'RUA GOLD Announces Positive PEA for the Auld Creek Project in Reefton, New Zealand', ''),
    ('Rua Gold', {'Hauraki Goldfield': ['Reefton']}, 'RUA GOLD Drills Reefton', 'Hauraki Goldfield'),
    # An alias inside the company's name: the hunter rejected it outright,
    # the linker took it as "<alias> Project" only. Now both take rule 3.
    ('Reefton Gold Corp.', {'Hauraki Goldfield': ['Reefton']},
     'Reefton Gold Corp. Announces Closing of Private Placement', ''),
    ('Reefton Gold Corp.', {'Hauraki Goldfield': ['Reefton']},
     'Reefton Gold Files Technical Report for the Reefton Project', 'Hauraki Goldfield'),
    # Generic and region aliases: the hunter took 'Nevada', the linker 'Lead'.
    ('Silver State Corp.', {'Comstock Lode': ['Nevada', 'Lead']},
     'Silver State to lead Nevada drilling this summer', ''),
    # A 2-character alias: the hunter took it before a project word.
    ('JD Holdings Corp.', {'Joyce Dome': ['JD']}, 'Drilling at the JD Project begins', ''),
    # Three characters stand alone for both.
    ('Frontier Lithium Inc.', {'Spark Deposit': ['PAK']}, 'Frontier expands its pak of claims',
     'Spark Deposit'),
]


class OneAliasRuleTests(SimpleTestCase):
    """The hunter and the linker pick the same project for these headlines."""

    def test_hunter_and_linker_agree(self):
        for company, aliases, title, expected in AGREEMENT_CASES:
            names = list(aliases)
            rows = [(i, name, aliases[name]) for i, name in enumerate(names, 1)]
            with self.subTest(title=title):
                _, hunter_raw = rh._match_project_name(title, names, company, aliases)
                linked = pl.match_project(rows, title, company_name=company)
                linker_raw = names[linked - 1] if linked else ''
                self.assertEqual(hunter_raw, expected)
                self.assertEqual(linker_raw, expected)

    def test_alias_match_still_reports_the_stored_name(self):
        self.assertEqual(rh.match_project('Salazar Resources Provides Update for El Domo',
                                          ['Curipamba'], 'Salazar Resources Ltd.',
                                          aliases={'Curipamba': [None, 7, 'El Domo']}), 'curipamba')

    def test_longest_match_still_wins_in_the_hunter(self):
        # Two projects in one headline: the hunter keeps the longest (it needs
        # one project to hunt for); the linker says None (rule 5). That
        # difference is resolution, not alias matching.
        title = 'Strategic Metals Files Technical Reports for its Hopper and Division Mountain projects'
        names = ['Division Mtn. Coal', 'Hopper Project']
        aliases = {'Division Mtn. Coal': ['Division Mountain']}
        self.assertEqual(rh._match_project_name(title, names, 'Strategic Metals Ltd.', aliases)[1],
                         'Division Mtn. Coal')
        self.assertIsNone(pl.match_project([(1, names[0], aliases[names[0]]), (2, names[1], [])],
                                           title, company_name='Strategic Metals Ltd.'))

    def test_names_keep_the_hunters_own_rules(self):
        # Only aliases moved: a stored name still matches across separators
        # and still needs a project word under four characters.
        self.assertEqual(rh.match_project('Abasca drills the Loki-Flake target',
                                          ['Loki Flake']), 'loki flake')
        self.assertEqual(rh.match_project('FEASIBILITY STUDY UPDATE FOR THE PAK LITHIUM PROJECT',
                                          ['PAK Deposit']), 'pak')
        self.assertEqual(rh.match_project('Frontier expands its pak of claims', ['PAK Deposit']), '')
