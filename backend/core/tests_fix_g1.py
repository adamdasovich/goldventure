"""
Group G1 fixes: onboarding, profile scraping and verification.

Each test names the survey bug it guards. Network, Claude and Jev are mocked
throughout; nothing here reaches a website or an API.
"""

import json
from unittest import mock

from bs4 import BeautifulSoup
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from core.claude_validator import (
    _apply_suggested_ticker,
    _auto_add_missing_projects,
    _basic_project_filter,
    find_existing_project,
    infer_project_stage_from_name,
    normalize_commodity,
    normalize_ticker,
    stage_key_from_text,
    project_name_rejection_reason,
    report_project_defaults,
    tidy_project_name,
    validate_projects_with_claude,
)
from core.models import Company, Project
from mcp_servers.company_scraper import (
    CompanyDataScraper,
    filing_type_from_filename,
    is_valid_company_description,
    normalize_country,
    score_commodity,
    score_location,
)

VALID_COMMODITIES = {k for k, _ in Project.COMMODITY_TYPES}
VALID_STAGES = {k for k, _ in Project.PROJECT_STAGES}


def _company(name='Test Corp', **kwargs):
    return Company.objects.create(name=name, is_active=True, **kwargs)


# ---------------------------------------------------------------------------
# b14 -- stage from the name: 'mine' / 'mill' are not production
# ---------------------------------------------------------------------------

class StageInferenceTests(TestCase):
    def test_mine_and_mill_names_are_not_production(self):
        for name in ['Madsen Mine', 'Coppermine River', 'Miller Gold Project',
                     'Mine Centre', 'Kay Mine Project', 'Scottie Gold Mine Project',
                     'Beacon Gold Mill', 'Mineral Creek Project']:
            self.assertEqual(infer_project_stage_from_name(name), 'early_exploration', name)

    def test_substrings_do_not_fire(self):
        # 'pea' inside Peak, 'fs' inside nothing, 'drill' inside Drillon.
        self.assertEqual(infer_project_stage_from_name('Peak Hill Gold Mine'), 'early_exploration')

    def test_activity_words_still_count(self):
        self.assertEqual(infer_project_stage_from_name('Porcupine Operations'), 'production')
        self.assertEqual(infer_project_stage_from_name('Goose Development Project'), 'development')
        self.assertEqual(infer_project_stage_from_name('Pre-Feasibility Study Project'), 'pfs')
        self.assertEqual(infer_project_stage_from_name('PEA Stage Project'), 'pea')

    def test_default_can_be_blank(self):
        self.assertEqual(infer_project_stage_from_name('Mystery Lake', default=''), '')

    def test_saver_does_not_write_production_for_a_mine_name(self):
        from core.views.onboarding import _save_projects
        company = _company()
        _save_projects(company, [{'name': 'Atlanta Gold Mine'}, {'name': 'Coppermine River'}])
        stages = set(Project.objects.filter(company=company).values_list('project_stage', flat=True))
        self.assertNotIn('production', stages)


# ---------------------------------------------------------------------------
# b58 / b60 -- commodity codes are model keys; no default to gold
# ---------------------------------------------------------------------------

class CommodityNormalizationTests(TestCase):
    def test_legacy_codes_map_to_model_keys(self):
        self.assertEqual(normalize_commodity('ree'), 'rare_earths')
        self.assertEqual(normalize_commodity('pgm'), 'platinum')
        self.assertEqual(normalize_commodity('moly'), 'molybdenum')
        self.assertEqual(normalize_commodity('base metals'), 'multi_metal')
        self.assertEqual(normalize_commodity('potash'), 'other')

    def test_free_text(self):
        self.assertEqual(normalize_commodity('Gold-Copper'), 'gold')
        self.assertEqual(normalize_commodity('copper, gold'), 'copper')
        self.assertEqual(normalize_commodity('Rare Earth Elements'), 'rare_earths')
        self.assertEqual(normalize_commodity('iron_ore'), 'iron_ore')
        self.assertEqual(normalize_commodity('Cu'), 'copper')

    def test_compound_symbols_take_the_first_metal(self):
        self.assertEqual(normalize_commodity('Au-Ag'), 'gold')
        self.assertEqual(normalize_commodity('Cu-Au'), 'copper')
        self.assertEqual(normalize_commodity('Au, Ag'), 'gold')
        # A symbol inside words is still not trusted: "Gold Co" is not cobalt.
        self.assertEqual(normalize_commodity('Gold Co'), 'gold')

    def test_unknown_is_blank_not_gold(self):
        for value in ['', None, 'unknown', 'n/a', 'Mystery']:
            self.assertEqual(normalize_commodity(value), '', value)

    def test_every_output_is_a_model_key(self):
        for value in ['ree', 'pgm', 'moly', 'base metals', 'potash', 'gold', 'U3O8', 'treo']:
            self.assertIn(normalize_commodity(value), VALID_COMMODITIES, value)

    def test_saver_normalizes_scraped_and_guessed_codes(self):
        from core.views.onboarding import _save_projects
        company = _company()
        _save_projects(company, [
            {'name': 'Bandito Project', 'commodity': 'ree'},
            {'name': 'Vital Rare Earth Deposit'},
            {'name': 'Gold Creek Project'},
            {'name': 'Mystery Lake Project'},
        ])
        got = dict(Project.objects.filter(company=company).values_list('name', 'primary_commodity'))
        self.assertEqual(got['Bandito Project'], 'rare_earths')
        self.assertEqual(got['Vital Rare Earth Deposit'], 'rare_earths')
        self.assertEqual(got['Gold Creek Project'], 'gold')      # not 'ree' from "Creek"
        self.assertEqual(got['Mystery Lake Project'], '')        # not a gold default

    def test_stage_normalization(self):
        self.assertEqual(stage_key_from_text('exploration'), '')
        self.assertEqual(stage_key_from_text('Pre-Feasibility'), 'pfs')
        self.assertEqual(stage_key_from_text('operation'), 'production')
        self.assertEqual(stage_key_from_text('early_exploration'), 'early_exploration')


# ---------------------------------------------------------------------------
# b60 / b62 -- the command and the retry view use the view saver
# ---------------------------------------------------------------------------

class OnboardCommandProjectSaveTests(TestCase):
    def test_command_save_path_uses_shared_rules(self):
        from core.management.commands.onboard_company import Command
        data = {
            'company': {'name': 'Creek Gold Corp'},
            'projects': [
                {'name': 'Gold Creek Project'},
                {'name': 'Green Bay Project'},
                {'name': 'Mineral Creek Project'},
                {'name': 'Epworth Au ppm'},
            ],
        }
        company = Command()._save_company_data(data, 'https://example.com', update_existing=False)
        got = dict(Project.objects.filter(company=company).values_list('name', 'primary_commodity'))
        self.assertEqual(got, {
            'Gold Creek Project': 'gold', 'Green Bay Project': '', 'Mineral Creek Project': '',
        })
        self.assertFalse(Project.objects.filter(company=company, project_stage='production').exists())

    def test_command_has_no_private_guessers_left(self):
        from core.management.commands.onboard_company import Command
        for attr in ('_infer_commodity_from_name', '_infer_project_stage_from_name',
                     '_is_invalid_project_name'):
            self.assertFalse(hasattr(Command, attr), attr)


@override_settings(TYPESAFE_API_KEY='')
class RetryFailedDiscoveryTests(TestCase):
    def test_retry_validates_and_saves_through_view_path(self):
        from core.models import FailedCompanyDiscovery
        from core.views.onboarding import retry_failed_discovery

        user = get_user_model().objects.create_user(
            username='staff', email='staff@example.com', password='x' * 16, is_staff=True,
        )
        discovery = FailedCompanyDiscovery.objects.create(
            company_name='Retry Co', website_url='https://retry.example.com',
            failure_reason='timeout',
        )
        scraped = {
            'data': {
                'company': {'name': 'Retry Gold Corp'},
                'projects': [{'name': 'Mineral Creek Project', 'commodity': 'pgm'}],
                'people': [], 'documents': [], 'news': [],
            },
            'errors': [],
        }

        async def fake_scrape(url, sections=None):
            return scraped

        async def fake_news_crawl(url, months=12):
            return [], None

        def fake_validate(data, url):
            fake_validate.called = True
            return data
        fake_validate.called = False

        request = APIRequestFactory().post('/retry/')
        force_authenticate(request, user=user)
        with mock.patch('mcp_servers.company_scraper.scrape_company_website', fake_scrape), \
                mock.patch('mcp_servers.website_crawler.crawl_news_releases', fake_news_crawl), \
                mock.patch('core.claude_validator.validate_scraped_data', fake_validate):
            response = retry_failed_discovery(request, discovery.id)

        self.assertEqual(response.status_code, 200, getattr(response, 'data', None))
        self.assertTrue(fake_validate.called)
        project = Project.objects.get(name='Mineral Creek Project')
        self.assertEqual(project.primary_commodity, 'platinum')
        self.assertNotEqual(project.project_stage, 'production')


# ---------------------------------------------------------------------------
# b57 -- one matching rule
# ---------------------------------------------------------------------------

class FindExistingProjectTests(TestCase):
    def test_variants_resolve_to_the_same_row(self):
        company = _company()
        ixtaca = Project.objects.create(company=company, name='Ixtaca', project_stage='resource',
                                        primary_commodity='gold', country='Mexico')
        self.assertEqual(find_existing_project(company, 'IXTACA'), ixtaca)
        self.assertEqual(find_existing_project(company, 'Ixtaca Project'), ixtaca)
        self.assertEqual(find_existing_project(company, 'Ixtaca (Tuligtic Property)'), ixtaca)
        self.assertIsNone(find_existing_project(company, 'Tuligtic'))

    def test_trailing_location_and_ownership_notes_are_ignored(self):
        company = _company()
        row = Project.objects.create(company=company, name='Silver-1 Mine, Ecuador',
                                     project_stage='', primary_commodity='', country='')
        self.assertEqual(find_existing_project(company, 'Silver-1 Mine'), row)
        crow = Project.objects.create(company=company, name='Pickle Crow',
                                      project_stage='', primary_commodity='', country='')
        self.assertEqual(find_existing_project(company, 'Pickle Crow (30% interest)'), crow)

    def test_inactive_rows_block_recreation(self):
        company = _company()
        hidden = Project.objects.create(company=company, name='Old Junk Project', is_active=False,
                                        project_stage='', primary_commodity='', country='')
        self.assertEqual(find_existing_project(company, 'old junk'), hidden)

    def test_commodity_words_are_not_noise(self):
        company = _company()
        Project.objects.create(company=company, name='Rice Island Property',
                               project_stage='', primary_commodity='', country='')
        self.assertIsNone(find_existing_project(company, 'Nickel Island Property'))

    def test_rescrape_with_variant_spelling_does_not_duplicate(self):
        from core.views.onboarding import _save_projects
        company = _company()
        _save_projects(company, [{'name': 'True North Gold Mine'}])
        _save_projects(company, [{'name': 'TRUE NORTH GOLD MINE'}, {'name': 'True North Gold Mine'}])
        self.assertEqual(Project.objects.filter(company=company).count(), 1)


# ---------------------------------------------------------------------------
# b61 -- report-created projects: no invented gold / exploration / Unknown
# ---------------------------------------------------------------------------

class ReportProjectDefaultsTests(TestCase):
    def test_defaults_are_blank_or_evidence_based(self):
        got = report_project_defaults({'project_name': 'X', 'location': 'somewhere'}, [])
        self.assertEqual(got, {'country': '', 'project_stage': '', 'primary_commodity': ''})

    def test_values_come_from_the_report(self):
        got = report_project_defaults(
            {'country': 'Nevada', 'stage': 'exploration'},
            [{'mineral_type': 'Silver'}],
        )
        self.assertEqual(got['country'], 'USA')
        self.assertEqual(got['project_stage'], '')        # 'exploration' is not a key
        self.assertEqual(got['primary_commodity'], 'silver')
        got = report_project_defaults(
            {'location': '40 km north of Timmins, Ontario', 'stage': 'development'}, [])
        self.assertEqual(got['country'], 'Canada')
        self.assertEqual(got['project_stage'], 'development')


class ExtractResourcesResolveProjectTests(TestCase):
    def _cmd(self):
        from core.management.commands.extract_resources import Command
        return Command()

    def _doc(self, company):
        from core.models import Document
        from datetime import date
        return Document.objects.create(company=company, title='NI 43-101', document_type='ni43101',
                                       document_date=date(2025, 1, 1), file_url='https://x/y.pdf')

    def test_new_project_has_no_gold_default(self):
        company = _company()
        project = self._cmd()._resolve_project(self._doc(company), {
            'project_name': 'Cyclone Project', 'primary_commodity': None,
            'mineral_resources': [{'category': 'inferred'}],
        })
        self.assertEqual(project.primary_commodity, '')
        self.assertEqual(project.project_stage, 'resource')
        self.assertIn(project.project_stage, VALID_STAGES)

    def test_study_type_sets_stage_and_commodity_is_normalized(self):
        company = _company()
        project = self._cmd()._resolve_project(self._doc(company), {
            'project_name': 'Elida', 'primary_commodity': 'Copper',
            'economic_study': {'study_type': 'pea'}, 'country': 'Peru',
        })
        self.assertEqual((project.primary_commodity, project.project_stage, project.country),
                         ('copper', 'pea', 'Peru'))

    def test_unnamed_report_is_not_attached_to_an_arbitrary_project(self):
        company = _company()
        Project.objects.create(company=company, name='Alpha', project_stage='', primary_commodity='', country='')
        Project.objects.create(company=company, name='Beta', project_stage='', primary_commodity='', country='')
        self.assertIsNone(self._cmd()._resolve_project(self._doc(company), {'project_name': None}))

    def test_inactive_flagship_is_skipped(self):
        company = _company()
        Project.objects.create(company=company, name='Hidden', is_flagship=True, is_active=False,
                               project_stage='', primary_commodity='', country='')
        only = Project.objects.create(company=company, name='Live', project_stage='',
                                      primary_commodity='', country='')
        self.assertEqual(self._cmd()._resolve_project(self._doc(company), {}), only)

    def test_existing_names_are_offered_to_the_model(self):
        cmd = self._cmd()
        cmd.client = mock.Mock()
        message = mock.Mock(stop_reason='end_turn')
        message.content = [mock.Mock(type='text', text='{"project_name": "Alpha"}')]
        message.usage = mock.Mock(input_tokens=1, output_tokens=1)
        cmd.client.messages.create.return_value = message
        cmd.model = 'm'
        cmd._ask_claude('excerpt', ['Alpha Project', 'Beta'])
        sent = cmd.client.messages.create.call_args.kwargs['messages'][0]['content']
        self.assertIn('- Alpha Project', sent)
        self.assertIn('- Beta', sent)


# ---------------------------------------------------------------------------
# b66 -- verifier auto-adds pass the save-time rules
# ---------------------------------------------------------------------------

class VerifierAutoAddTests(TestCase):
    PAGE = ('Our projects: Klow Property in British Columbia and the Nevada Gold '
            'Projects. We also explore near James Bay. Black Pine is our flagship.')

    def test_junk_is_logged_not_added(self):
        company = _company('Klow Resources')
        fixes, issues = _auto_add_missing_projects(company, [
            {'name': 'Nevada Gold Projects', 'country': 'USA'},
            {'name': 'James Bay'},
            {'name': 'Invented Ridge Project'},          # not on the page
            {'name': 'District Drill Targets'},
        ], self.PAGE)
        self.assertEqual(fixes, [])
        self.assertEqual(len(issues), 4)
        self.assertFalse(Project.objects.filter(company=company).exists())

    def test_grounded_name_is_added_tidied_with_valid_fields(self):
        company = _company('Klow Resources')
        fixes, _ = _auto_add_missing_projects(company, [
            {'name': 'Klow Property, British Columbia', 'country': '', 'province_state': 'British Columbia'},
            'Black Pine',
        ], self.PAGE)
        self.assertEqual(fixes, ['Added project: Klow Property', 'Added project: Black Pine'])
        klow = Project.objects.get(company=company, name='Klow Property')
        self.assertEqual(klow.country, 'Canada')
        self.assertNotEqual(klow.project_stage, 'exploration')
        self.assertIn(klow.project_stage, VALID_STAGES | {''})

    def test_variant_of_saved_project_is_not_added(self):
        company = _company('Klow Resources')
        Project.objects.create(company=company, name='Black Pine Project', project_stage='',
                               primary_commodity='', country='')
        fixes, _ = _auto_add_missing_projects(company, ['Black Pine'], self.PAGE)
        self.assertEqual(fixes, [])
        self.assertEqual(Project.objects.filter(company=company).count(), 1)

    def test_a_project_on_file_under_its_deposit_type_is_not_added_again(self):
        # Vizsla Copper, 2026-12-02: "Palmer VMS Project" beside Palmer
        # Project, "Poplar Porphyry Project" beside Poplar.
        from core.claude_validator import find_project_under_deposit_type
        company = _company('Vizsla Copper')
        palmer = Project.objects.create(company=company, name='Palmer Project', project_stage='',
                                        primary_commodity='', country='')
        poplar = Project.objects.create(company=company, name='Poplar', project_stage='',
                                        primary_commodity='', country='')
        thorn = Project.objects.create(company=company, name='Thorn Porphyry Copper-Gold Project', project_stage='',
                                       primary_commodity='', country='')
        page = ('Palmer VMS Project in Alaska, the Poplar Porphyry Project and the Thorn Project in British '
                'Columbia. Porphyry Ridge Project is new, as is the Redgold Project.')
        fixes, issues = _auto_add_missing_projects(company, [
            'Palmer VMS Project', 'Poplar Porphyry Project', 'Thorn Project', 'Porphyry Ridge Project',
            'Redgold Project'], page)
        self.assertEqual(fixes, ['Added project: Porphyry Ridge Project', 'Added project: Redgold Project'])
        self.assertEqual(len(issues), 3)
        self.assertIn("reads as 'Palmer Project'", issues[0]['message'])
        self.assertEqual(Project.objects.filter(company=company).count(), 5)
        self.assertEqual(find_project_under_deposit_type(company, 'Palmer VMS Project'), palmer)
        self.assertEqual(find_project_under_deposit_type(company, 'Poplar Porphyry'), poplar)
        self.assertEqual(find_project_under_deposit_type(company, 'Thorn'), thorn)
        # Not a deposit type standing last: no match, and an exact name is find_existing_project's.
        self.assertIsNone(find_project_under_deposit_type(company, 'Porphyry Creek Project'))
        self.assertIsNone(find_project_under_deposit_type(company, 'Palmer Project'))

    def test_add_limit(self):
        company = _company('Many Co')
        names = [f'Lake {c} Project' for c in 'ABCDEFG']
        page = ' '.join(names)
        fixes, issues = _auto_add_missing_projects(company, names, page)
        self.assertEqual(len(fixes), 5)
        self.assertEqual(len(issues), 2)


# ---------------------------------------------------------------------------
# b119 -- commodity scorer
# ---------------------------------------------------------------------------

class ScoreCommodityTests(TestCase):
    def test_cueq_counts_for_copper(self):
        text = ('1,489.0 m grading 0.58% CuEq (0.44% Cu, 0.04% Mo, 4.09 g/t Ag) at the '
                'Elida porphyry Cu-Mo-Ag deposit')
        self.assertEqual(score_commodity(text), 'copper')

    def test_tie_goes_to_first_named(self):
        text = 'Copper and Gold. ' + 'copper-gold porphyry. ' * 3 + 'gold and copper'
        self.assertEqual(score_commodity(text), 'copper')

    def test_niobium_and_rare_earths_are_known(self):
        self.assertEqual(score_commodity('The Crevier niobium project: 0.2% Nb2O5 over 40 m'), 'niobium')
        self.assertEqual(score_commodity('REE-Niobium target. REE and TREO grades'), 'rare_earths')

    def test_outputs_are_model_keys(self):
        for text in ['molybdenum molybdenum', 'platinum palladium', 'rare earth rare earths',
                     'antimony stibnite']:
            self.assertIn(score_commodity(text), VALID_COMMODITIES, text)


# ---------------------------------------------------------------------------
# b122 -- structural project-name rules
# ---------------------------------------------------------------------------

class ProjectNameRulesTests(TestCase):
    def test_structural_rejects(self):
        for name in ['District Drill Targets', 'Project 3D Animations', 'Miner Mountain Zones',
                     'Drill Results Highlights']:
            self.assertTrue(project_name_rejection_reason(name), name)

    def test_real_names_pass(self):
        for name in ['Zymo', 'Pickle Crow', 'Figure Lake Project', 'Uravan Properties',
                     'Granby Zone']:
            self.assertEqual(project_name_rejection_reason(name), '', name)

    def test_strict_mode_rejects_groups_and_places(self):
        self.assertTrue(project_name_rejection_reason('Nevada Gold Projects', strict=True))
        self.assertTrue(project_name_rejection_reason('James Bay', strict=True))
        self.assertTrue(project_name_rejection_reason('Nevada', strict=True))
        self.assertEqual(project_name_rejection_reason('Black Pine', strict=True), '')

    def test_tidy(self):
        self.assertEqual(tidy_project_name('Pickle Crow (30% interest)'), ('Pickle Crow', ''))
        self.assertEqual(tidy_project_name('TahuehuetoMine'), ('Tahuehueto Mine', ''))
        self.assertEqual(tidy_project_name('Klow Property, British Columbia'), ('Klow Property', 'Canada'))
        self.assertEqual(tidy_project_name('Victoria (Au-Ag)'), ('Victoria (Au-Ag)', ''))
        self.assertEqual(tidy_project_name('Smith, Jones Claims'), ('Smith, Jones Claims', ''))

    def test_basic_filter_applies_structural_rules(self):
        kept = _basic_project_filter([{'name': 'District Drill Targets'}, {'name': 'Black Pine'}])
        self.assertEqual([p['name'] for p in kept], ['Black Pine'])

    def test_post_process_keeps_short_and_annotated_names_and_drops_people(self):
        scraper = CompanyDataScraper()
        scraper.extracted_data['company'] = {'name': 'Test Gold'}
        scraper.extracted_data['people'] = [{'full_name': 'David Tafel', 'title': 'CEO'}]
        scraper.extracted_data['projects'] = [
            {'name': 'Zymo'}, {'name': 'Pickle Crow (30% interest)'}, {'name': 'David Tafel'},
            {'name': 'District Drill Targets'}, {'name': 'Project 3D Animations'},
        ]
        scraper._post_process_data()
        names = [p['name'] for p in scraper.extracted_data['projects']]
        self.assertEqual(names, ['Zymo', 'Pickle Crow'])


# ---------------------------------------------------------------------------
# b123 -- Claude project filter keeps reformatted names
# ---------------------------------------------------------------------------

class ClaudeProjectFilterTests(TestCase):
    def _run(self, reply, names):
        client = mock.Mock()
        client.messages.create.return_value = mock.Mock(content=[mock.Mock(text=reply)])
        with mock.patch('core.claude_validator.get_claude_client', return_value=client), \
                self.assertLogs('core.claude_validator', level='INFO') as logs:
            kept = validate_projects_with_claude([{'name': n} for n in names], 'Test Co')
        return [p['name'] for p in kept], logs.output

    def test_indexes(self):
        kept, logs = self._run('[0, 2]', ['GOLDEN SUMMIT PROJECT', 'Contact Us', 'Shorty Creek'])
        self.assertEqual(kept, ['GOLDEN SUMMIT PROJECT', 'Shorty Creek'])
        self.assertTrue(any('Contact Us' in line for line in logs))

    def test_reformatted_names_still_match(self):
        kept, _ = self._run('["golden summit project", "Join Us"]',
                            ['GOLDEN SUMMIT PROJECT', 'Contact Us'])
        self.assertEqual(kept, ['GOLDEN SUMMIT PROJECT'])


# ---------------------------------------------------------------------------
# b124 -- country: scored, normalised, never overwritten
# ---------------------------------------------------------------------------

class CountryTests(TestCase):
    def test_normalize_country(self):
        self.assertEqual(normalize_country('Nevada'), 'USA')
        self.assertEqual(normalize_country('Ontario, Canada'), 'Canada')
        self.assertEqual(normalize_country("Cote d'Ivoire"), "Côte d'Ivoire")
        self.assertEqual(normalize_country("Côte d’Ivoire"), "Côte d'Ivoire")
        self.assertEqual(normalize_country('Unknown'), '')
        self.assertEqual(normalize_country('Greenland'), 'Greenland')
        self.assertEqual(normalize_country('Greenland', keep_unknown=False), '')
        self.assertEqual(normalize_country('Peru Gold', keep_unknown=False), '')

    def test_score_location_prefers_evidence_over_list_order(self):
        text = 'Rio Silver, a TSX-V company based in Canada, explores in Peru. Peru. Peru.'
        self.assertEqual(score_location(text), 'Peru')

    def test_saver_fills_blank_but_never_overwrites_country(self):
        from core.views.onboarding import _save_projects
        company = _company()
        Project.objects.create(company=company, name='Niñobamba', country='Peru',
                               project_stage='', primary_commodity='')
        Project.objects.create(company=company, name='Blank Lake', country='Unknown',
                               project_stage='', primary_commodity='')
        _save_projects(company, [{'name': 'Niñobamba', 'location': 'Canada'},
                                 {'name': 'Blank Lake', 'location': 'Ontario'}])
        self.assertEqual(Project.objects.get(name='Niñobamba').country, 'Peru')
        self.assertEqual(Project.objects.get(name='Blank Lake').country, 'Canada')


# ---------------------------------------------------------------------------
# b127 -- flagship heading
# ---------------------------------------------------------------------------

class FlagshipTests(TestCase):
    def _find(self, html):
        return CompanyDataScraper()._find_homepage_flagship(BeautifulSoup(html, 'html.parser'))

    def test_heading_then_name(self):
        self.assertEqual(self._find('<h2>Flagship Project</h2><h3>Golden Summit</h3>'), 'Golden Summit')

    def test_name_in_heading(self):
        self.assertEqual(self._find('<h2>Flagship Project: Shorty Creek</h2>'), 'Shorty Creek')

    def test_plural_heading_names_no_flagship(self):
        self.assertIsNone(self._find('<h2>Flagship Projects</h2><h3>Golden Summit</h3>'))
        self.assertIsNone(self._find('<h2>Flagship Gold Projects</h2><h3>Golden Summit</h3>'))

    def test_descriptive_heading_is_a_label(self):
        # Review of the first fix: these came out "Gold Project" / "Copper
        # Asset" and were made the flagship.
        self.assertEqual(self._find('<h2>Flagship Gold Project</h2><h3>Golden Summit</h3>'), 'Golden Summit')
        self.assertIsNone(self._find('<h2>Flagship Copper Asset</h2>'))
        self.assertEqual(self._find('<h2>Our Flagship Copper Asset</h2><h3>Elida</h3>'), 'Elida')
        self.assertEqual(
            self._find('<h2>Flagship Silver-Gold Project in Mexico</h2><h3>Cerro Las Minitas</h3>'),
            'Cerro Las Minitas',
        )

    def test_name_needs_a_separator(self):
        self.assertEqual(self._find('<h2>Flagship Project | Shorty Creek</h2>'), 'Shorty Creek')
        self.assertEqual(self._find('<h2>Flagship - Shorty Creek</h2>'), 'Shorty Creek')
        # No separator: the name cannot be told from the label, so none is read.
        self.assertIsNone(self._find('<h2>Flagship Golden Summit Project</h2><h3>Other Lake</h3>'))

    def test_generic_names_are_not_flagships(self):
        self.assertEqual(self._find('<h2>Flagship: Gold Project</h2><h3>Golden Summit</h3>'), 'Golden Summit')
        self.assertEqual(
            self._find('<h2>Flagship Project</h2><h3>Copper Asset</h3><h3>Golden Summit</h3>'),
            'Golden Summit',
        )

    def test_label_headings_are_recognised_for_the_homepage_loop(self):
        # The homepage heading loop skips whatever this recognises, because
        # _is_valid_project_name passes "Flagship Gold Project" as a name.
        parse = CompanyDataScraper._parse_flagship_heading
        self.assertEqual(parse('Flagship Gold Project'), (False, ''))
        self.assertEqual(parse('Flagship Project: Shorty Creek'), (False, 'Shorty Creek'))
        self.assertEqual(parse('Flagship Projects'), (True, ''))
        self.assertIsNone(parse('Golden Summit Project'))
        self.assertIsNone(parse('Flagship Golden Summit Project'))

    def test_saver_sets_one_flagship(self):
        from core.views.onboarding import _save_projects
        company = _company()
        _save_projects(company, [{'name': 'Golden Summit', 'is_flagship': True},
                                 {'name': 'Other Lake', 'is_flagship': True}])
        self.assertEqual(
            list(Project.objects.filter(company=company, is_flagship=True).values_list('name', flat=True)),
            ['Golden Summit'],
        )


# ---------------------------------------------------------------------------
# b151 -- verifier tickers
# ---------------------------------------------------------------------------

class TickerTests(TestCase):
    def test_normalize_ticker(self):
        self.assertEqual(normalize_ticker('WLF.V'), ('WLF', 'tsxv'))
        self.assertEqual(normalize_ticker('OGC.TO'), ('OGC', 'tsx'))
        self.assertEqual(normalize_ticker('TSX-V: GLB'), ('GLB', 'tsxv'))
        self.assertEqual(normalize_ticker('nuag'), ('NUAG', ''))
        for junk in ['Unknown', 'TSX-V', '', None, 'NOT CAPTURED']:
            self.assertEqual(normalize_ticker(junk), ('', ''), junk)

    def test_suffix_only_change_is_not_applied(self):
        company = _company(ticker_symbol='WLF')
        fix, issue = _apply_suggested_ticker(company, 'WLF.V', 'TSX-V: WLF')
        self.assertEqual((fix, issue), ('', None))
        company.refresh_from_db()
        self.assertEqual(company.ticker_symbol, 'WLF')

    def test_junk_suggestion_is_an_issue(self):
        company = _company(ticker_symbol='')
        fix, issue = _apply_suggested_ticker(company, 'Unknown', 'whatever')
        self.assertEqual(fix, '')
        self.assertIsNotNone(issue)
        company.refresh_from_db()
        self.assertEqual(company.ticker_symbol, '')

    def test_grounded_change_is_applied_bare(self):
        company = _company(ticker_symbol='THE')
        fix, _ = _apply_suggested_ticker(company, 'GLB.V', 'Goldbank Mining TSX-V: GLB')
        self.assertEqual(fix, 'Fixed ticker: THE -> GLB')
        company.refresh_from_db()
        self.assertEqual(company.ticker_symbol, 'GLB')

    def test_ungrounded_change_is_not_applied(self):
        company = _company(ticker_symbol='ABC')
        fix, issue = _apply_suggested_ticker(company, 'XYZ', 'TSX-V: ABC')
        self.assertEqual(fix, '')
        self.assertEqual(issue['field'], 'ticker')


# ---------------------------------------------------------------------------
# b152 -- description bio check
# ---------------------------------------------------------------------------

class DescriptionTests(TestCase):
    def test_company_overview_is_valid(self):
        desc = ('Alaska Silver is a mineral exploration company focused on high-grade silver '
                'targets in the Illinois Creek district of western Alaska.')
        self.assertTrue(is_valid_company_description(desc, 'Alaska Silver Corp'))
        self.assertTrue(is_valid_company_description(
            'The Company is a Canadian junior focused on gold exploration in the Yukon territory.'))

    def test_person_bio_is_still_rejected(self):
        self.assertFalse(is_valid_company_description(
            'John Smith brings over twenty-five years of capital markets and mining finance to the board.'))
        self.assertFalse(is_valid_company_description(
            'Dr. Jane Doe has led exploration programs across three continents for major producers.'))


# ---------------------------------------------------------------------------
# b153 -- filing types from file names
# ---------------------------------------------------------------------------

class FilingTypeTests(TestCase):
    def test_file_names(self):
        cases = {
            'VIEW https://x.com/wp-content/uploads/2026/08/Q32024_FS.pdf': 'quarterly_report',
            'VIEW https://x.com/uploads/MDA-YE-2024.pdf': 'financial_report',
            'VIEW https://x.com/Hercules_Silver_Q3_Sept_30_2023_MDA_v3.pdf': 'quarterly_report',
            'VIEW https://x.com/FS-Annual-2023.pdf': 'financial_report',
            'AIF https://x.com/2021-aif-vlcl.pdf': 'annual_report',
            'Download https://x.com/Snowline_-_YE%202023_Annual_Information_Form.pdf': 'annual_report',
            'x https://whiterocklithium.com/pdf/2024-01-17-NR-WR.pdf': 'news_release',
            'Information Circular https://x.com/xgc_information_circular_agm_2024.pdf': 'other',
            'Honey Badger FS summary https://x.com/feasibility-fs-2024.pdf': 'other',
            # Review of b153: feasibility studies named without "feasibility".
            'VIEW https://x.com/NI_43_101_FS_2023.pdf': 'other',
            'VIEW https://x.com/Project-FS-2023.pdf': 'other',
            'VIEW https://x.com/FS-Technical-Report-2023.pdf': 'other',
            # A bare "statement" is not financial unless beside a quarter.
            'ESG statement 2023 https://x.com/esg-statement-2023.pdf': 'other',
            'VIEW https://x.com/proxy-statements-2024.pdf': 'other',
            'VIEW https://x.com/Q3-2024-Statements.pdf': 'quarterly_report',
            'VIEW https://x.com/Consolidated-Statements-2023.pdf': 'financial_report',
        }
        for text, expected in cases.items():
            self.assertEqual(filing_type_from_filename(text.lower()), expected, text)

    def test_classifier_uses_file_names(self):
        link = BeautifulSoup('<a href="/docs/MDA-Q1-2025.pdf">VIEW</a>', 'html.parser').a
        doc = CompanyDataScraper()._classify_document(link, 'https://x.com/investors/')
        self.assertEqual(doc['document_type'], 'quarterly_report')


# ---------------------------------------------------------------------------
# Remediation commands: dry run writes nothing; --apply backs up first
# ---------------------------------------------------------------------------

class RemediationCommandTests(TestCase):
    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._override = override_settings(BASE_DIR=self._tmp.name)
        self._override.enable()
        self.addCleanup(self._override.disable)

    def _call(self, name, *args):
        from io import StringIO
        from django.core.management import call_command
        out = StringIO()
        call_command(name, *args, stdout=out)
        return out.getvalue()

    def _backups(self, prefix):
        from pathlib import Path
        folder = Path(self._tmp.name) / 'data_backups'
        return sorted(folder.glob(f'{prefix}-*.json')) if folder.exists() else []

    def test_normalize_project_fields(self):
        company = _company()
        # update(), not create(): Project.save() may normalise on the way in,
        # and these rows reproduce what older writers left in the table.
        p = Project.objects.create(company=company, name='Bandito', project_stage='', primary_commodity='gold', country='')
        Project.objects.filter(id=p.id).update(primary_commodity='ree', country='Unknown')
        q = Project.objects.create(company=company, name='Abidjan', project_stage='', primary_commodity='', country='')
        Project.objects.filter(id=q.id).update(country="Cote d'Ivoire")

        self._call('normalize_project_fields')
        p.refresh_from_db()
        self.assertEqual(p.primary_commodity, 'ree')              # dry run
        self.assertEqual(self._backups('normalize_project_fields'), [])

        self._call('normalize_project_fields', '--apply')
        p.refresh_from_db()
        q.refresh_from_db()
        self.assertEqual((p.primary_commodity, p.country), ('rare_earths', ''))
        self.assertEqual(q.country, "Côte d'Ivoire")
        backup = json.loads(self._backups('normalize_project_fields')[0].read_text(encoding='utf-8'))
        self.assertEqual(len(backup), 3)

    def test_normalize_company_tickers(self):
        wlf = _company('Wolfden', ticker_symbol='WLF.V', exchange='tsxv')
        ocg = _company('Outcrop', ticker_symbol='OCG.V', exchange='tsx')
        unk = _company('Ni-Co', ticker_symbol='Unknown')
        out = self._call('normalize_company_tickers')
        self.assertIn('suffix says tsxv', out)
        wlf.refresh_from_db()
        self.assertEqual(wlf.ticker_symbol, 'WLF.V')
        self._call('normalize_company_tickers', '--apply')
        for company, expected in ((wlf, 'WLF'), (ocg, 'OCG'), (unk, '')):
            company.refresh_from_db()
            self.assertEqual(company.ticker_symbol, expected)
        ocg.refresh_from_db()
        self.assertEqual(ocg.exchange, 'tsx')                      # exchange never changed
        self.assertEqual(len(self._backups('normalize_company_tickers')), 1)

    def test_reclassify_company_documents(self):
        from core.models import CompanyDocument
        company = _company()
        mda = CompanyDocument.objects.create(company=company, document_type='other', title='VIEW',
                                             source_url='https://x.com/MDA-Q2-2025.pdf')
        circ = CompanyDocument.objects.create(company=company, document_type='other', title='Circular',
                                              source_url='https://x.com/agm-circular-2024.pdf')
        self._call('reclassify_company_documents', '--apply')
        mda.refresh_from_db()
        circ.refresh_from_db()
        self.assertEqual(mda.document_type, 'quarterly_report')
        self.assertEqual(circ.document_type, 'other')

    def test_review_production_stages_needs_ids(self):
        from django.core.management.base import CommandError
        company = _company()
        p = Project.objects.create(company=company, name='Kay Mine Project', project_stage='production',
                                   primary_commodity='', country='')
        out = self._call('review_production_stages')
        self.assertIn('Kay Mine Project', out)
        with self.assertRaises(CommandError):
            self._call('review_production_stages', '--apply')
        self._call('review_production_stages', '--apply', '--ids', str(p.id))
        p.refresh_from_db()
        self.assertEqual(p.project_stage, 'early_exploration')

    def test_audit_verifier_projects_hides_only_unlinked_flagged_rows(self):
        from core.models import CompanyVerificationLog, Document
        from datetime import date
        company = _company('Klow Resources')
        junk = Project.objects.create(company=company, name='Nevada Gold Projects', project_stage='',
                                      primary_commodity='', country='')
        linked = Project.objects.create(company=company, name='James Bay', project_stage='',
                                        primary_commodity='', country='')
        good = Project.objects.create(company=company, name='Black Pine', project_stage='',
                                      primary_commodity='', country='')
        Document.objects.create(company=company, project=linked, title='r', document_type='ni43101',
                                document_date=date(2024, 1, 1), file_url='https://x/r.pdf')
        CompanyVerificationLog.objects.create(
            company=company, status='incomplete', overall_score=60, issues=[],
            fixes_applied=['Added project: Nevada Gold Projects', 'Added project: James Bay',
                           'Added project: Black Pine'],
        )
        self._call('audit_verifier_projects', '--apply')
        for project, active in ((junk, False), (linked, True), (good, True)):
            project.refresh_from_db()
            self.assertEqual(project.is_active, active, project.name)
