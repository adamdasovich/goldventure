"""
Group G2 fixes: project merging, release-to-project linking, stages and flagships.

Run:  DB_NAME=goldventure_fix_g2 python manage.py test core.tests_fix_g2 --noinput
"""

import json
import tempfile
from datetime import date, timedelta
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework.test import APIRequestFactory

from core.models import (
    Company, CompanyResource, Document, EconomicStudy, NewsRelease, Project,
    ResourceEstimate,
)
from core.models.mining import normalize_project_stage
from core.project_linking import match_project, project_core_stem


def _company(name='Test Mining Corp.'):
    return Company.objects.create(name=name, is_active=True)


def _project(company, name, **kw):
    kw.setdefault('project_stage', 'early_exploration')
    kw.setdefault('primary_commodity', 'gold')
    kw.setdefault('country', 'Canada')
    return Project.objects.create(company=company, name=name, **kw)


def _release(company, title, project=None, release_type='other', summary='', days_ago=10):
    return NewsRelease.objects.create(
        company=company, project=project, title=title, summary=summary,
        release_type=release_type,
        release_date=date.today() - timedelta(days=days_ago),
    )


def _estimate(project):
    return ResourceEstimate.objects.create(
        project=project, category='indicated', tonnes=1000,
        report_date=date(2025, 1, 1), effective_date=date(2025, 1, 1),
    )


class _TempBackupDir:
    """override_settings(BASE_DIR=...) onto a temp dir, so backups land there."""

    def setUp(self):
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self._override = override_settings(BASE_DIR=Path(self._tmp.name))
        self._override.enable()

    def tearDown(self):
        self._override.disable()
        self._tmp.cleanup()
        super().tearDown()

    def backups(self, prefix):
        folder = Path(self._tmp.name) / 'data_backups'
        return sorted(folder.glob(f'{prefix}-*.json')) if folder.exists() else []


# ---------------------------------------------------------------------------
# b15 / b67: merge_duplicate_projects
# ---------------------------------------------------------------------------

class MergeDuplicateProjectsTests(_TempBackupDir, TestCase):

    def setUp(self):
        super().setUp()
        self.company = _company('Spur Holdings Ltd.')
        # Equal identity tokens ({spur}); the lower id is the empty one.
        self.empty = _project(self.company, 'Spur Property', country='')
        self.busy = _project(self.company, 'Spur Project', is_flagship=False)
        self.releases = [
            _release(self.company, f'Spur drilling {i}', project=self.busy) for i in range(3)
        ]
        self.resource = CompanyResource.objects.create(
            company=self.company, project=self.empty, resource_type='image',
            category='gallery', title='Core photo',
        )
        self.doc = Document.objects.create(
            company=self.company, project=self.empty, title='NI 43-101',
            document_type='ni43101', file_url='https://example.com/r.pdf',
        )
        self.study = EconomicStudy.objects.create(
            project=self.empty, study_type='pea', release_date=date(2024, 1, 1),
        )

    def test_dry_run_is_the_default(self):
        call_command('merge_duplicate_projects', stdout=StringIO())
        self.assertEqual(Project.objects.filter(company=self.company).count(), 2)
        self.assertEqual(self.backups('merge_duplicate_projects'), [])

    def test_survivor_is_the_row_with_release_links(self):
        # b67: estimates tie at 0, so linked releases decide, not the lower id.
        out = StringIO()
        call_command('merge_duplicate_projects', stdout=out)
        self.assertIn('keep "Spur Project"', out.getvalue())

    def test_apply_repoints_every_relation_before_deleting(self):
        # b15: releases were set NULL and CompanyResource rows cascade-deleted.
        call_command('merge_duplicate_projects', '--apply', stdout=StringIO())
        self.assertFalse(Project.objects.filter(id=self.empty.id).exists())
        self.assertEqual(NewsRelease.objects.filter(project=self.busy).count(), 3)
        self.resource.refresh_from_db()
        self.assertEqual(self.resource.project_id, self.busy.id)
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.project_id, self.busy.id)
        self.study.refresh_from_db()
        self.assertEqual(self.study.project_id, self.busy.id)

    def test_releases_on_the_deleted_row_move_too(self):
        # The case the old code lost outright: links on the duplicate side.
        _estimate(self.empty)  # now 'Spur Property' survives on estimates
        call_command('merge_duplicate_projects', '--apply', stdout=StringIO())
        self.assertFalse(Project.objects.filter(id=self.busy.id).exists())
        self.assertEqual(NewsRelease.objects.filter(project=self.empty).count(), 3)
        self.assertEqual(NewsRelease.objects.filter(project__isnull=True).count(), 0)

    def test_apply_writes_a_backup_first(self):
        call_command('merge_duplicate_projects', '--apply', stdout=StringIO())
        files = self.backups('merge_duplicate_projects')
        self.assertEqual(len(files), 1)
        entry = json.loads(files[0].read_text(encoding='utf-8'))[0]
        self.assertEqual(entry['survivor_id'], self.busy.id)
        self.assertEqual([d['id'] for d in entry['deleted']], [self.empty.id])
        self.assertEqual(entry['moved']['CompanyResource.project'], [[self.resource.id, self.empty.id]])

    def test_flag_passes_to_the_survivor(self):
        Project.objects.filter(id=self.empty.id).update(is_flagship=True)
        call_command('merge_duplicate_projects', '--apply', stdout=StringIO())
        self.busy.refresh_from_db()
        self.assertTrue(self.busy.is_flagship)

    def test_dry_run_flag_still_wins_over_apply(self):
        call_command('merge_duplicate_projects', '--apply', '--dry-run', stdout=StringIO())
        self.assertEqual(Project.objects.filter(company=self.company).count(), 2)


# ---------------------------------------------------------------------------
# b55 / b118: match_project
# ---------------------------------------------------------------------------

class MatchProjectTests(TestCase):
    GUNNISON = [(311, 'Gunnison Project'), (312, 'Johnson Camp Mine')]

    def test_company_name_alone_does_not_link(self):
        self.assertIsNone(match_project(
            self.GUNNISON, 'Gunnison Copper Reports Q2 Results',
            company_name='Gunnison Copper Corp.',
        ))
        self.assertIsNone(match_project(
            self.GUNNISON, 'Gunnison Announces Annual Meeting Results',
            company_name='Gunnison Copper Corp.',
        ))

    def test_explicit_project_mention_still_links(self):
        self.assertEqual(match_project(
            self.GUNNISON, 'Gunnison Copper Files PEA for the Gunnison Project',
            company_name='Gunnison Copper Corp.',
        ), 311)
        self.assertEqual(match_project(
            self.GUNNISON, 'Gunnison Copper Restarts Johnson Camp Mine',
            company_name='Gunnison Copper Corp.',
        ), 312)

    def test_company_name_with_a_tail_word_is_not_a_mention(self):
        omai = [(56, 'Omai Property'), (57, 'Wenot Deposit')]
        self.assertIsNone(match_project(
            omai, 'Omai Gold Mines Corp. Closes Financing', company_name='Omai Gold Mines Corp.',
        ))
        self.assertEqual(match_project(
            omai, 'Omai Gold Mines Updates Omai Gold Project Resource',
            company_name='Omai Gold Mines Corp.',
        ), 56)

    def test_project_named_after_the_company_still_links(self):
        # The company's name is blanked only where it is not followed by a
        # project word: "the Spanish Mountain Gold Project" is the project.
        spanish = [(1, 'Spanish Mountain Gold Project')]
        self.assertEqual(match_project(
            spanish,
            'Spanish Mountain Gold Files Pre-Feasibility Study on the Spanish Mountain Gold Project',
            company_name='Spanish Mountain Gold Ltd.',
        ), 1)
        self.assertIsNone(match_project(
            spanish, 'Spanish Mountain Gold Closes Financing',
            company_name='Spanish Mountain Gold Ltd.',
        ))
        self.assertEqual(match_project(
            [(1, 'Dakota Gold Project')], 'Drilling at the Dakota Gold Project',
            company_name='Dakota Gold Corp.',
        ), 1)
        self.assertEqual(match_project(
            [(1, 'Gunnison Copper Project')], 'Gunnison Copper Project Drilling Results',
            company_name='Gunnison Copper Corp.',
        ), 1)
        self.assertIsNone(match_project(
            [(1, 'Gunnison Copper Project')], 'Gunnison Copper Reports Q2 Results',
            company_name='Gunnison Copper Corp.',
        ))
        # A project word glued to a longer word is not one: "Projections".
        self.assertIsNone(match_project(
            spanish, 'Spanish Mountain Gold Projections for 2027',
            company_name='Spanish Mountain Gold Ltd.',
        ))

    def test_summary_only_counts_for_technical_releases(self):
        projects = [(1, 'Antino Project'), (2, 'Da Vinci')]
        title = 'Founders Metals Appoints Chief Financial Officer'
        summary = 'The company is advancing its Antino project in Suriname.'
        self.assertIsNone(match_project(projects, title, summary, release_type='management'))
        self.assertIsNone(match_project(projects, title, summary))
        self.assertEqual(
            match_project(projects, 'Founders Metals Drills 30 m', summary, release_type='drill_results'),
            1,
        )

    def test_two_projects_in_a_title_is_ambiguous(self):
        renforth = [(4, 'Parbec Gold Deposit'), (5, 'Victoria Polymetallic Deposit')]
        self.assertIsNone(match_project(
            renforth,
            'RENFORTH RESOURCES UPDATES VICTORIA POLYMETALLIC DRILL PROGRAM AND PARBEC GOLD DEPOSIT',
            company_name='Renforth Resources Inc.',
        ))

    def test_longer_name_containing_a_shorter_one_wins(self):
        lucy = [(1, 'Lucy Project'), (2, 'Lucy North Project')]
        self.assertEqual(match_project(lucy, 'Drilling at Lucy North expands zone'), 2)
        self.assertEqual(match_project(lucy, 'Drilling at Lucy expands zone'), 1)

    def test_core_name_finds_short_and_translated_forms(self):
        self.assertEqual(project_core_stem('Fenn-Gib Gold Project'), 'fenn-gib')
        self.assertEqual(match_project([(1, 'Fenn-Gib Gold Project')], 'Mayfair Drills Fenn-Gib'), 1)
        self.assertEqual(match_project([(1, 'Corral Copper Project')], 'New Assays at Corral'), 1)
        self.assertEqual(
            match_project([(4, 'Parbec Gold Deposit'), (5, 'Victoria Polymetallic Deposit')],
                          "GISEMENT D'OR PARBEC : nouveaux résultats"),
            4,
        )

    def test_accents_are_ignored(self):
        self.assertEqual(match_project([(1, 'Cármenes Project')], 'Drilling at Carmenes'), 1)
        self.assertEqual(match_project([(1, 'Salamon Project')], 'Bid for SALAMÓN approved'), 1)

    def test_duplicate_rows_resolve_to_the_stem_match(self):
        tiros = [(621, 'Tiros:1.9billiontonneshigh-grade'), (624, 'Tiros Project'),
                 (1484, 'Tiros Titanium-Rare Earths Project')]
        self.assertEqual(match_project(tiros, 'Resouro reports Tiros assays'), 624)

    def test_accent_twins_resolve_to_the_spelling_used(self):
        # Oroco's accentless 'Santo Tomas' row carries the wrong country and
        # commodity; lowest id alone would have picked it.
        oroco = [(10, 'Santo Tomas'), (20, 'Santo Tomás')]
        self.assertEqual(match_project(oroco, 'Advancing the Santo Tomás Project'), 20)
        self.assertEqual(match_project(oroco, 'Santo Tomas drilling'), 10)

    def test_region_only_core_does_not_match(self):
        self.assertIsNone(project_core_stem('Nevada Gold Projects'))
        self.assertIsNone(match_project([(1, 'Nevada Gold Projects')], 'Drilling in Nevada'))

    def test_storage_call_shape_still_works(self):
        # news_release_storage.py passes (projects, title) only.
        self.assertEqual(match_project([(9, 'Ixtaca Project')], 'Ixtaca drilling update'), 9)


class ReleaseLinkCommandTests(_TempBackupDir, TestCase):

    def setUp(self):
        super().setUp()
        self.company = _company('Gunnison Copper Corp.')
        self.gunnison = _project(self.company, 'Gunnison Project')
        self.camp = _project(self.company, 'Johnson Camp Mine')

    def test_link_release_projects_passes_company_and_type(self):
        wrong = _release(self.company, 'Gunnison Copper Reports Q2 Results')
        right = _release(self.company, 'Gunnison Copper Restarts Johnson Camp Mine')
        call_command('link_release_projects', '--apply', stdout=StringIO())
        wrong.refresh_from_db()
        right.refresh_from_db()
        self.assertIsNone(wrong.project_id)
        self.assertEqual(right.project_id, self.camp.id)

    def test_link_release_projects_is_a_dry_run_by_default(self):
        release = _release(self.company, 'Gunnison Copper Restarts Johnson Camp Mine')
        out = StringIO()
        call_command('link_release_projects', stdout=out)
        release.refresh_from_db()
        self.assertIsNone(release.project_id)
        self.assertIn('would link 1', out.getvalue())
        self.assertEqual(self.backups('link_release_projects'), [])

        call_command('link_release_projects', '--apply', '--dry-run', stdout=StringIO())
        release.refresh_from_db()
        self.assertIsNone(release.project_id)
        self.assertEqual(self.backups('link_release_projects'), [])

    def test_link_release_projects_backs_up_and_skips_rows_linked_meanwhile(self):
        from unittest import mock
        first = _release(self.company, 'Johnson Camp Mine cathode output')
        second = _release(self.company, 'Johnson Camp Mine restart')
        calls = []

        def linked_elsewhere_during_scan(*args, **kwargs):
            # The daily scrape links `second` between the scan and the write.
            calls.append(1)
            if len(calls) == 2:
                NewsRelease.objects.filter(id=second.id).update(project_id=self.gunnison.id)
            return self.camp.id

        with mock.patch(
            'core.management.commands.link_release_projects.match_project',
            side_effect=linked_elsewhere_during_scan,
        ):
            out = StringIO()
            call_command('link_release_projects', '--apply', stdout=out)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.project_id, self.camp.id)
        self.assertEqual(second.project_id, self.gunnison.id)  # not overwritten
        self.assertIn('linked 1 of 2', out.getvalue())
        backup = json.loads(self.backups('link_release_projects')[0].read_text(encoding='utf-8'))
        self.assertEqual(
            sorted((b['release_id'], b['project_id']) for b in backup),
            sorted([(first.id, self.camp.id), (second.id, self.camp.id)]),
        )

    def test_relink_clears_matcher_made_wrong_links_only_on_apply(self):
        wrong = _release(self.company, 'Gunnison Copper Reports Q2 Results', project=self.gunnison)
        manual = _release(self.company, 'Quarterly update', project=self.camp)
        right = _release(self.company, 'Johnson Camp Mine cathode output', project=self.camp)

        call_command('relink_release_projects', stdout=StringIO())
        wrong.refresh_from_db()
        self.assertEqual(wrong.project_id, self.gunnison.id)  # dry run
        self.assertEqual(self.backups('relink_release_projects'), [])

        out = StringIO()
        call_command('relink_release_projects', '--apply', stdout=out)
        for r in (wrong, manual, right):
            r.refresh_from_db()
        self.assertIsNone(wrong.project_id)
        self.assertEqual(manual.project_id, self.camp.id)  # not the old matcher's: kept
        self.assertEqual(right.project_id, self.camp.id)
        backup = json.loads(self.backups('relink_release_projects')[0].read_text(encoding='utf-8'))
        self.assertEqual([(b['release_id'], b['old_project_id'], b['new_project_id']) for b in backup],
                         [(wrong.id, self.gunnison.id, None)])
        self.assertIn('1 kept', out.getvalue())


# ---------------------------------------------------------------------------
# b63 / b64: stages
# ---------------------------------------------------------------------------

class ProjectStageTests(_TempBackupDir, TestCase):

    def test_normalize_project_stage(self):
        self.assertEqual(normalize_project_stage('exploration'), 'early_exploration')
        self.assertEqual(normalize_project_stage('feasibility'), 'fs')
        self.assertEqual(normalize_project_stage('Pre-Feasibility'), 'pfs')
        self.assertEqual(normalize_project_stage('operation'), 'production')
        self.assertEqual(normalize_project_stage(''), 'early_exploration')
        self.assertEqual(normalize_project_stage(None), 'early_exploration')
        self.assertEqual(normalize_project_stage('Advanced Exploration'), 'advanced_exploration')
        self.assertEqual(normalize_project_stage('care_maintenance'), 'care_maintenance')

    def test_writers_can_no_longer_store_invalid_stages(self):
        # The verifier's get_or_create defaults to 'exploration'.
        company = _company()
        project, _ = Project.objects.get_or_create(
            company=company, name__iexact='New Find',
            defaults={'name': 'New Find', 'project_stage': 'exploration', 'country': ''},
        )
        project.refresh_from_db()
        self.assertEqual(project.project_stage, 'early_exploration')

    def test_command_dry_run_then_apply(self):
        company = _company()
        legacy = _project(company, 'Legacy')
        mt_todd = _project(company, 'Mt Todd')
        producer = _project(company, 'Los Filos')
        blank = _project(company, 'Blank')
        Project.objects.filter(id=legacy.id).update(project_stage='exploration')
        Project.objects.filter(id=mt_todd.id).update(project_stage='exploration')
        Project.objects.filter(id=producer.id).update(project_stage='production')
        Project.objects.filter(id=blank.id).update(project_stage='')
        EconomicStudy.objects.create(project=mt_todd, study_type='fs', release_date=date(2024, 1, 1))
        EconomicStudy.objects.create(project=producer, study_type='pea', release_date=date(2020, 1, 1))
        _estimate(legacy)

        call_command('normalize_project_stages', stdout=StringIO())
        self.assertEqual(Project.objects.get(id=legacy.id).project_stage, 'exploration')

        call_command('normalize_project_stages', '--apply', stdout=StringIO())
        stages = dict(Project.objects.filter(company=company).values_list('name', 'project_stage'))
        self.assertEqual(stages, {
            'Legacy': 'resource', 'Mt Todd': 'fs', 'Los Filos': 'production', 'Blank': 'early_exploration',
        })
        backup = json.loads(self.backups('normalize_project_stages')[0].read_text(encoding='utf-8'))
        self.assertEqual({b['name']: b['old'] for b in backup},
                         {'Legacy': 'exploration', 'Mt Todd': 'exploration', 'Blank': ''})

    def test_only_floors_lifts_invalid_rows_below_their_floor(self):
        company = _company()
        p = _project(company, 'Gunnison Project')
        other = _project(company, 'Other')
        Project.objects.filter(id__in=[p.id, other.id]).update(project_stage='exploration')
        EconomicStudy.objects.create(project=p, study_type='pea', release_date=date(2025, 1, 1))
        call_command('normalize_project_stages', '--only', 'floors', '--apply', stdout=StringIO())
        self.assertEqual(Project.objects.get(id=p.id).project_stage, 'pea')
        self.assertEqual(Project.objects.get(id=other.id).project_stage, 'exploration')


# ---------------------------------------------------------------------------
# b65 / b126: flagships
# ---------------------------------------------------------------------------

class FlagshipTests(TestCase):

    def test_one_flagship_per_company(self):
        company = _company()
        a = _project(company, 'Alpha', is_flagship=True)
        b = _project(company, 'Beta')
        other_company_flag = _project(_company('Other Co'), 'Gamma', is_flagship=True)
        b.is_flagship = True
        b.save()
        a.refresh_from_db()
        other_company_flag.refresh_from_db()
        self.assertFalse(a.is_flagship)
        self.assertTrue(other_company_flag.is_flagship)
        self.assertEqual(Project.objects.filter(company=company, is_flagship=True).count(), 1)

    def test_flagship_fallback_order(self):
        company = _company()
        low = _project(company, 'Aardvark')      # alphabetical first, lowest id
        busy = _project(company, 'Zulu')
        for i in range(3):
            _release(company, f'Zulu drilling {i}', project=busy)
        _release(company, 'Aardvark 2019', project=low, days_ago=900)  # outside 12 months
        self.assertEqual(Project.flagship_for(company).id, busy.id)

        flagged = _project(company, 'Mike', is_flagship=True)
        self.assertEqual(Project.flagship_for(company).id, flagged.id)

        quiet = _company('Quiet Co')
        first = _project(quiet, 'Zed')
        _project(quiet, 'Able')
        self.assertEqual(Project.flagship_for(quiet).id, first.id)

    def test_inactive_projects_are_never_flagship(self):
        company = _company()
        _project(company, 'Gone', is_flagship=True, is_active=False)
        live = _project(company, 'Live')
        self.assertEqual(Project.flagships_for([company.id])[company.id].id, live.id)

    def test_peer_and_portfolio_tools_use_the_fallback(self):
        from core.views.investor_tools import peer_comparison, portfolio_xray
        company = _company()
        _project(company, 'Aardvark', project_stage='early_exploration', primary_commodity='silver')
        busy = _project(company, 'Zulu', project_stage='pea', primary_commodity='copper')
        _release(company, 'Zulu PEA', project=busy)
        factory = APIRequestFactory()

        peers = peer_comparison(factory.get('/', {'company_ids': str(company.id)})).data['peers']
        self.assertEqual(peers[0]['flagship_stage'], 'pea')

        holdings = portfolio_xray(factory.get('/', {'company_ids': str(company.id)})).data['holdings']
        self.assertEqual((holdings[0]['commodity'], holdings[0]['stage']), ('copper', 'pea'))
