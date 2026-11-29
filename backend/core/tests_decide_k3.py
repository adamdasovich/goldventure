"""
Decision follow-ups k3 (2026-09-29): project aliases and rows (b105), the
Stockwatch listing-exchange row (b149), the nightly news-embed sizing and its
time budget (b156),
resync_company_releases --url-only (b24) and Mining.com switched off (b86).

    DB_NAME=goldventure_decide_k3 ./venv/Scripts/python.exe manage.py test core.tests_decide_k3 --noinput

The network, the crawler and Jev are mocked throughout; no test needs a key.
"""
import json
import os
import shutil
import tempfile
from datetime import date
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace
from unittest import mock

from asgiref.sync import async_to_sync
from bs4 import BeautifulSoup
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase

from core import project_linking as pl
from core.models import (
    Company, Financing, NewsRelease, NewsReleaseFlag, NewsScrapeJob, NewsSource, Project,
)
from mcp_servers import report_hunter as rh


def _company(name, **kw):
    kw.setdefault('status', 'public')
    kw.setdefault('website', 'https://example-miner.com')
    return Company.objects.create(name=name, **kw)


def _project(company, name, aliases=None, **kw):
    kw.setdefault('project_stage', 'resource')
    kw.setdefault('primary_commodity', 'gold')
    kw.setdefault('country', 'Canada')
    return Project.objects.create(company=company, name=name, aliases=aliases or [], **kw)


class _CommandTestBase(TestCase):
    def setUp(self):
        pl.clear_alias_cache()
        self.backup_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.backup_dir, ignore_errors=True)

    def run_cmd(self, name, *args):
        out = StringIO()
        call_command(name, *args, '--backup-dir', self.backup_dir, stdout=out)
        return out.getvalue()

    def backups(self):
        out = []
        for name in sorted(os.listdir(self.backup_dir)):
            with open(os.path.join(self.backup_dir, name), encoding='utf-8') as fh:
                out.append(json.load(fh))
        return out


# ---------------------------------------------------------------------------
# b105: aliases in core.project_linking
# ---------------------------------------------------------------------------

class ProjectLinkingAliasTests(TestCase):
    def setUp(self):
        pl.clear_alias_cache()

    def test_alias_in_a_three_tuple(self):
        rows = [(1, 'Curipamba', ['El Domo']), (2, 'Santiago', [])]
        self.assertEqual(pl.match_project(
            rows, 'Salazar Resources Reports El Domo after-Tax NPV (8% Discount Rate) of US$573 Million',
            company_name='Salazar Resources Ltd.'), 1)
        # The same headline and no alias: nothing, as before.
        self.assertIsNone(pl.match_project(
            [(1, 'Curipamba'), (2, 'Santiago')],
            'Salazar Resources Reports El Domo after-Tax NPV', company_name='Salazar Resources Ltd.'))

    def test_a_three_character_alias_stands_alone(self):
        rows = [(1, 'Iberian Belt West Project', ['IBW']), (2, 'Nuevo Tintillo', [])]
        title = 'Emerita Reports Latest Drill Results From IBW and Extends Mineralization'
        self.assertEqual(pl.match_project(rows, title, company_name='Emerita Resources'), 1)
        self.assertIsNone(pl.match_project([(1, 'Iberian Belt West Project')], title,
                                           company_name='Emerita Resources'))
        # Whole words only: 'ibw' inside another word is not the alias.
        self.assertIsNone(pl.match_project(rows, 'Emerita files IBWX update',
                                           company_name='Emerita Resources'))

    def test_generic_aliases_match_nothing(self):
        self.assertEqual(pl._alias_variants('Gold'), ())
        self.assertEqual(pl._alias_variants('JD'), ())
        self.assertIsNone(pl.match_project([(1, 'Loki Flake Graphite Deposit', ['Gold'])],
                                           'Abasca reports gold assays'))

    def test_two_tuples_read_stored_aliases(self):
        co = _company('Abasca Resources')
        loki = _project(co, 'Loki Flake Graphite Deposit', ['Loki'], primary_commodity='graphite')
        kls = _project(co, 'Key Lake South', primary_commodity='uranium')
        rows = list(Project.objects.filter(company=co).values_list('id', 'name'))
        self.assertEqual(pl.match_project(rows, 'Abasca Commences Summer Drilling at Loki',
                                          company_name=co.name), loki.id)
        self.assertEqual(pl.match_project(rows, 'Abasca Drills Key Lake South',
                                          company_name=co.name), kls.id)

    def test_cache_is_dropped_when_a_project_is_saved(self):
        co = _company('Emerita Resources')
        ibw = _project(co, 'Iberian Belt West Project', primary_commodity='zinc')
        rows = [(ibw.id, ibw.name)]
        title = 'Emerita Reports Drill Results From IBW'
        self.assertIsNone(pl.match_project(rows, title, company_name=co.name))
        ibw.aliases = ['IBW']
        ibw.save()   # post_save clears this process's alias map
        self.assertEqual(pl.match_project(rows, title, company_name=co.name), ibw.id)

    def test_aliases_by_name_is_per_company(self):
        a = _company('Salazar Resources Ltd.')
        b = _company('Silvercorp Metals Inc')
        _project(a, 'Curipamba', ['El Domo'])
        _project(b, 'Condor')
        self.assertEqual(pl.aliases_by_name(a.id), {'Curipamba': ('El Domo',)})
        self.assertEqual(pl.aliases_by_name(b.id), {})


class ProjectLinkingWithoutDatabaseTests(SimpleTestCase):
    def test_no_database_means_names_only(self):
        pl.clear_alias_cache()
        # SimpleTestCase forbids queries: the lookup degrades to no aliases.
        self.assertEqual(pl.match_project([(1, 'Fenn-Gib Gold Project')], 'Mayfair Drills Fenn-Gib'), 1)
        self.assertEqual(pl.aliased_projects(), {})


# ---------------------------------------------------------------------------
# b105: aliases in the report hunter
# ---------------------------------------------------------------------------

def _target(title, project, aliases=()):
    return rh.HuntTarget(
        flag_id=1, title=title, news_url='', release_date=date(2026, 7, 15),
        category=rh.classify_release(title), report_type=rh.detect_report_type(title),
        project=project, company_name='', company_website='', project_aliases=list(aliases))


class ReportHunterAliasTests(SimpleTestCase):
    def test_alias_match_reports_the_project(self):
        title = 'Salazar Resources Reports El Domo after-Tax NPV (8% Discount Rate) of US$573 Million'
        names = ['Curipamba', 'Curipamba Project - El Domo Deposit', 'Los Osos']
        self.assertEqual(rh.match_project(title, ['Curipamba', 'Los Osos'], 'Salazar Resources Ltd.'), '')
        self.assertEqual(rh.match_project(title, names, 'Salazar Resources Ltd.',
                                          aliases={'Curipamba': ['El Domo']}), 'curipamba')

    def test_three_character_alias_needs_no_project_word(self):
        title = 'Emerita Reports Latest Drill Results From IBW and Extends Mineralization 100 Metres'
        names = ['Nuevo Tintillo', 'Iberian Belt West Project']
        self.assertEqual(rh.match_project(title, names, 'Emerita Resources'), '')
        self.assertEqual(rh.match_project(title, names, 'Emerita Resources',
                                          aliases={'Iberian Belt West Project': ['IBW']}),
                         'iberian belt west')

    def test_place_rule_still_applies_to_aliases(self):
        # "... in Reefton" names a place, not the project, alias or not.
        title = 'RUA GOLD Announces Positive PEA for the Auld Creek Project in Reefton, New Zealand'
        self.assertEqual(rh.match_project(title, ['Hauraki Goldfield', 'Auld Creek Gold-Antimony Project'],
                                          'Rua Gold', aliases={'Hauraki Goldfield': ['Reefton']}),
                         'auld creek')
        self.assertEqual(rh.match_project('RUA GOLD Drills Reefton', ['Hauraki Goldfield'], 'Rua Gold',
                                          aliases={'Hauraki Goldfield': ['Reefton']}), 'hauraki goldfield')

    def test_score_accepts_an_alias_in_the_filename(self):
        target = _target('Banyan Files NI 43-101 Technical Report for AurMac', 'aurmac', ['banaur'])
        scored = rh.score_candidate(
            {'url': 'https://www.banyangold.com/_resources/BANAUR08E_NI-43-101-Technical-Report-2026.06.26.pdf',
             'text': 'Technical Report', 'is_pdf': True}, target)
        self.assertTrue(scored['project_matched'])
        self.assertIn("matches as 'banaur' (+40)", ' '.join(scored['score_reasons']))
        plain = rh.score_candidate(
            {'url': 'https://www.banyangold.com/_resources/BANAUR08E_NI-43-101-Technical-Report-2026.06.26.pdf',
             'text': 'Technical Report', 'is_pdf': True},
            _target('Banyan Files NI 43-101 Technical Report for AurMac', 'aurmac'))
        self.assertFalse(plain['project_matched'])


class BuildTargetStoredAliasTests(TestCase):
    def setUp(self):
        pl.clear_alias_cache()

    def test_build_target_reads_stored_aliases(self):
        co = _company('Banyan Gold Corp.')
        _project(co, 'Hyland')
        _project(co, 'AurMac Property', ['BANAUR', 'Aurmac-Powerline'])
        news = SimpleNamespace(title='Banyan Files NI 43-101 Technical Report for AurMac Property',
                               url='', release_date=date(2026, 6, 26), company=co, company_id=co.id)
        target = rh.build_target(SimpleNamespace(id=130, news_release=news), ['Hyland', 'AurMac Property'])
        self.assertEqual(target.project, 'aurmac')
        self.assertEqual(target.project_aliases, ['banaur', 'aurmac-powerline'])

    def test_explicit_aliases_override_the_lookup(self):
        co = _company('Salazar Resources Ltd.')
        news = SimpleNamespace(title='Salazar Resources Provides Update for El Domo', url='',
                               release_date=date(2026, 2, 5), company=co, company_id=co.id)
        target = rh.build_target(SimpleNamespace(id=1, news_release=news), ['Curipamba'],
                                 aliases={'Curipamba': ['El Domo']})
        self.assertEqual((target.project, target.project_aliases), ('curipamba', ['el domo']))


# ---------------------------------------------------------------------------
# b105: upsert_project_rows
# ---------------------------------------------------------------------------

class UpsertProjectRowsTests(_CommandTestBase):
    def setUp(self):
        super().setUp()
        self.salazar = _company('Salazar Resources Ltd.')
        self.curipamba = _project(self.salazar, 'Curipamba', is_flagship=True)
        self.pijili = _project(self.salazar, 'Pijili')
        self.ongold = _company('ONGold Resources')
        self.tpk = _project(self.ongold, 'Ti-pa-haa-kaa-king (TPK) Project')
        self.spec_path = os.path.join(tempfile.mkdtemp(), 'spec.json')
        self.addCleanup(shutil.rmtree, os.path.dirname(self.spec_path), ignore_errors=True)

    def write_spec(self, rows):
        with open(self.spec_path, 'w', encoding='utf-8') as fh:
            json.dump({'rows': rows}, fh)

    def test_dry_run_then_apply(self):
        self.write_spec([
            {'company_id': self.salazar.id, 'company': 'Salazar Resources Ltd.', 'name': 'curipamba',
             'aliases': ['El Domo'], 'evidence': [16205]},
            {'company_id': self.ongold.id, 'name': 'Monument Bay Gold Project', 'commodity': 'gold',
             'country': 'Canada', 'province_state': 'Manitoba', 'stage': 'resource',
             'aliases': ['Monument Bay'], 'evidence': [13602, 21404]},
        ])
        out = self.run_cmd('upsert_project_rows', '--file', self.spec_path)
        self.assertIn('Rows to create: 1', out)
        self.assertIn('Existing rows gaining aliases: 1', out)
        self.assertIn('Refused: 0', out)
        self.assertFalse(Project.objects.filter(name='Monument Bay Gold Project').exists())
        self.assertEqual(self.backups(), [])

        self.run_cmd('upsert_project_rows', '--file', self.spec_path, '--apply')
        self.curipamba.refresh_from_db()
        self.assertEqual(self.curipamba.aliases, ['El Domo'])
        self.assertTrue(self.curipamba.is_flagship)
        mb = Project.objects.get(company=self.ongold, name='Monument Bay Gold Project')
        self.assertEqual((mb.primary_commodity, mb.project_stage, mb.province_state, mb.aliases,
                          mb.is_flagship, mb.is_active),
                         ('gold', 'resource', 'Manitoba', ['Monument Bay'], False, True))
        backup = self.backups()[0]
        self.assertEqual(backup['existing_rows_before'][0]['pk'], self.curipamba.id)
        self.assertEqual(backup['existing_rows_before'][0]['fields']['aliases'], [])
        self.assertEqual(backup['created_ids'], [mb.id])
        # The new alias is live for the linker in this process at once.
        self.assertEqual(pl.match_project(
            [(self.curipamba.id, 'Curipamba')], 'Salazar Provides Update on El Domo',
            company_name='Salazar Resources Ltd.'), self.curipamba.id)

        # A second run finds both rows as specified and writes nothing.
        out = self.run_cmd('upsert_project_rows', '--file', self.spec_path, '--apply')
        self.assertIn('Already as specified: 2', out)
        self.assertIn('Refused: 0', out)
        self.assertIn('Nothing to write.', out)
        self.assertEqual(Project.objects.filter(company=self.ongold).count(), 2)

    def test_refusals(self):
        _project(self.ongold, 'Monument Bay')
        self.write_spec([
            # Core name of an existing row.
            {'company_id': self.ongold.id, 'name': 'Monument Bay Gold Project', 'commodity': 'gold',
             'country': 'Canada', 'stage': 'resource'},
            # An alias that is another project's name at the company.
            {'company_id': self.salazar.id, 'name': 'Curipamba', 'aliases': ['Pijili']},
            # Wrong company for the id.
            {'company_id': self.salazar.id, 'company': 'Silvercorp Metals Inc', 'name': 'Curipamba',
             'aliases': ['El Domo']},
            # Unknown commodity, unknown stage.
            {'company_id': self.ongold.id, 'name': 'Domain Project', 'commodity': 'unobtainium',
             'country': 'Canada', 'stage': 'resource'},
            {'company_id': self.ongold.id, 'name': 'Domain Project', 'commodity': 'gold',
             'country': 'Canada', 'stage': 'drilling'},
            # An alias that could never match.
            {'company_id': self.salazar.id, 'name': 'Curipamba', 'aliases': ['Gold']},
        ])
        out = self.run_cmd('upsert_project_rows', '--file', self.spec_path, '--apply')
        self.assertIn('Refused: 6', out)
        self.assertIn('probable duplicate of', out)
        self.assertIn("alias 'Pijili' is already project", out)
        self.assertIn('not a Project.COMMODITY_TYPES key', out)
        self.assertIn('not a Project.PROJECT_STAGES key', out)
        self.assertIn("alias 'Gold' is too short or too generic", out)
        self.assertIn('Nothing to write.', out)
        self.curipamba.refresh_from_db()
        self.assertEqual(self.curipamba.aliases, [])

    def test_project_id_names_the_row(self):
        self.write_spec([{'company_id': self.ongold.id, 'project_id': self.tpk.id, 'aliases': ['TPK']}])
        self.run_cmd('upsert_project_rows', '--file', self.spec_path, '--apply')
        self.tpk.refresh_from_db()
        self.assertEqual(self.tpk.aliases, ['TPK'])
        self.write_spec([{'company_id': self.salazar.id, 'project_id': self.tpk.id, 'aliases': ['X1X']}])
        out = self.run_cmd('upsert_project_rows', '--file', self.spec_path)
        self.assertIn(f'belongs to company {self.ongold.id}', out)


# ---------------------------------------------------------------------------
# b149: Stockwatch listing-exchange row
# ---------------------------------------------------------------------------

# Captured from https://www.stockwatch.com/Quote/Detail?T:ABX and ?V:RPX on
# 2026-09-29 (Sep 28 session), with the per-venue rows cut to the listing
# exchange and one alternative venue; markup otherwise verbatim.
ABX_TABLE = '<table border="1" cellspacing="0" class="Quote xaltrow Generic" id="MainContent_Quote1_Table1_Table1" style="border-collapse:collapse;border-collapse:collapse;"><thead><tr class="xheader"><th class="light">Sym-X</th><th colspan="5">Bid - Ask</th><th>Last</th><th>Chg</th><th>%Ch</th><th>Vol</th><th>$Vol</th><th>#Tr</th><th>Open-Hi-Lo</th><th>Year Hi-Lo</th><th>Last Tr</th><th>News</th><th>Delay</th></tr></thead><tbody><tr class="Upd UpdCABX-"><td class="sym"><a class="qn Name" href="/Quote/Fundamentals?C:ABX">ABX</a><span> - T</span><span class="Name"></span><span></span><button class="atstogglebutton" style="font-weight:bold;">↑ATS</button></td><td class="bs xsmall UpdD UpdDCABX-">0.1</td><td class="xright xdividerbid"><span class="UpdB">58.11</span></td><td class="xcentre xdivider">·</td><td class="xleft xdividerask"><span class="UpdA">58.40</span></td><td class="as xsmall UpdF">2.9</td><td class="UpdL">58.18</td><td class="xred UpdC">-2.52</td><td class="xsmall UpdCP xred">-4.2</td><td class="q-regright UpdV">305,390.4</td><td class="q-smright UpdW">17,893,339</td><td class="xsmall UpdT">26,189</td><td class="xsmall xcentre"><span class="UpdO">58.00</span><span class="UpdH">59.09</span><span class="UpdI">57.55</span></td><td class="xsmall xcentre">74.00\xa0\xa042.62</td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre">Sep 28</td><td class="xsmall xcentre"><span>15 min </span><a href="/Quote/Detail?C:ABX&amp;exchange=T&amp;RT=Y">RT 2¢</a></td></tr><tr class="atsrowCABX-T"><td class="syma">TSX - T</td><td class="bs xsmall UpdD UpdDCABX-">0.1</td><td class="xright xdividerbid"><span class="UpdB">58.11</span></td><td class="xcentre xdivider">·</td><td class="xleft xdividerask"><span class="UpdA">58.40</span></td><td class="as xsmall UpdF">2.9</td><td class="UpdL">58.18</td><td class="xred UpdC">-2.52</td><td class="xsmall UpdCP xred">-4.2</td><td class="q-regright UpdV">3,379.6</td><td class="q-smright UpdW">196,429</td><td class="xsmall UpdT">15,673</td><td class="xsmall xcentre"><span class="UpdO">58.00</span><span class="UpdH">59.09</span><span class="UpdI">57.55</span></td><td class="xsmall xcentre">74.00\xa0\xa042.62</td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td></tr><tr class="atsrowCABX-A"><td class="syma">Alpha - A</td><td colspan="5"></td><td class="UpdL">58.22</td><td class="xred UpdC">-2.48</td><td class="xsmall UpdCP xred">-4.1</td><td class="q-regright UpdV">300,173.9</td><td class="q-smright UpdW">17,590,109</td><td class="xsmall UpdT">1,030</td><td class="xsmall xcentre"><span class="UpdO">58.02</span><span class="UpdH">59.04</span><span class="UpdI">57.58</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td></tr></tbody></table>'

RPX_TABLE = '<table border="1" cellspacing="0" class="Quote xaltrow Generic" id="MainContent_Quote1_Table1_Table1" style="border-collapse:collapse;border-collapse:collapse;"><thead><tr class="xheader"><th class="light">Sym-X</th><th colspan="5">Bid - Ask</th><th>Last</th><th>Chg</th><th>%Ch</th><th>Vol</th><th>$Vol</th><th>#Tr</th><th>Open-Hi-Lo</th><th>Year Hi-Lo</th><th>Last Tr</th><th>News</th><th>Delay</th></tr></thead><tbody><tr class="Upd UpdCRPX-"><td class="sym"><a class="qn Name" href="/Quote/Fundamentals?C:RPX">RPX</a><span> - V</span><span class="Name"></span><span></span><button class="atstogglebutton" style="font-weight:bold;">↑ATS</button></td><td class="bs xsmall UpdD UpdDCRPX-">5.0</td><td class="xright xdividerbid"><span class="UpdB">0.185</span></td><td class="xcentre xdivider">·</td><td class="xleft xdividerask"><span class="UpdA">0.20</span></td><td class="as xsmall UpdF">17.5</td><td class="UpdL">0.185</td><td class="xgreen UpdC">+0.005</td><td class="xsmall UpdCP xgreen">2.8</td><td class="q-regright UpdV">1,263.0</td><td class="q-smright UpdW">207</td><td class="xsmall UpdT">380</td><td class="xsmall xcentre"><span class="UpdO">0.18</span><span class="UpdH">0.195</span><span class="UpdI">0.17</span></td><td class="xsmall xcentre">0.27\xa0\xa00.125</td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre">Sep 16</td><td class="xsmall xcentre"><span>15 min </span><a href="/Quote/Detail?C:RPX&amp;exchange=V&amp;RT=Y">RT 2¢</a></td></tr><tr class="atsrowCRPX-V"><td class="syma">TSX-V - V</td><td class="bs xsmall UpdD UpdDCRPX-">5.0</td><td class="xright xdividerbid"><span class="UpdB">0.185</span></td><td class="xcentre xdivider">·</td><td class="xleft xdividerask"><span class="UpdA">0.20</span></td><td class="as xsmall UpdF">17.5</td><td class="UpdL">0.195</td><td class="xgreen UpdC">+0.015</td><td class="xsmall UpdCP xgreen">8.3</td><td class="q-regright UpdV">397.5</td><td class="q-smright UpdW">67</td><td class="xsmall UpdT">96</td><td class="xsmall xcentre"><span class="UpdO">0.18</span><span class="UpdH">0.195</span><span class="UpdI">0.17</span></td><td class="xsmall xcentre">0.27\xa0\xa00.125</td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td></tr><tr class="atsrowCRPX-U"><td class="syma">NEO ATS - U</td><td colspan="5"></td><td class="UpdL">0.19</td><td class="xgreen UpdC">+0.01</td><td class="xsmall UpdCP xgreen">5.6</td><td class="q-regright UpdV">213.5</td><td class="q-smright UpdW">30</td><td class="xsmall UpdT">112</td><td class="xsmall xcentre"><span class="UpdO">0.18</span><span class="UpdH">0.195</span><span class="UpdI">0.17</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td></tr></tbody></table>'


def _quote_table(html):
    return BeautifulSoup(html, 'html.parser').find('table', class_='Quote')


class StockwatchListingRowTests(SimpleTestCase):
    def setUp(self):
        from mcp_servers.stock_price_scraper import StockPriceScraper
        self.scraper = StockPriceScraper()

    def test_abx_volume_leaves_out_alphas_print(self):
        q = self.scraper._parse_quote_table(_quote_table(ABX_TABLE), 'ABX', 'T')
        # Finding 8: consolidated 305,390,400 less Alpha's 300,173,900 (TSX row alone: 3,379,600).
        self.assertEqual(q['volume'], 5216500)
        self.assertEqual(q['close'], Decimal('58.18'))
        self.assertEqual((q['open'], q['high'], q['low']),
                         (Decimal('58.00'), Decimal('59.09'), Decimal('57.55')))

    def test_rpx_reads_the_tsxv_row(self):
        q = self.scraper._parse_quote_table(_quote_table(RPX_TABLE), 'RPX', 'V')
        self.assertEqual(q['volume'], 1263000)            # every venue (finding 8); TSX-V row: 397,500
        self.assertEqual(q['close'], Decimal('0.195'))    # consolidated last: 0.185
        self.assertEqual(q['change'], Decimal('0.015'))

    def test_listing_letter_comes_from_the_quote_itself(self):
        # Stored under the wrong exchange: Stockwatch's own 'RPX - V' wins, so
        # the TSX-V row's last is read, not the consolidated 0.185. (Volume no
        # longer shows which row was found: it is every venue's since finding 8.)
        q = self.scraper._parse_quote_table(_quote_table(RPX_TABLE), 'RPX', 'T')
        self.assertEqual(q['close'], Decimal('0.195'))
        self.assertEqual(q['change'], Decimal('0.015'))

    def test_consolidated_row_when_the_listing_row_is_missing(self):
        soup = _quote_table(ABX_TABLE)
        soup.find('tr', class_='atsrowCABX-T').decompose()
        q = self.scraper._parse_quote_table(soup, 'ABX', 'T')
        self.assertEqual(q['volume'], 5216500)            # Alpha's print is left out here too
        self.assertEqual(q['close'], Decimal('58.18'))

    def test_consolidated_row_when_the_listing_row_has_no_last(self):
        soup = _quote_table(RPX_TABLE)
        soup.find('tr', class_='atsrowCRPX-V').find('td', class_='UpdL').string = ''
        q = self.scraper._parse_quote_table(soup, 'RPX', 'V')
        self.assertEqual((q['close'], q['volume']), (Decimal('0.185'), 1263000))

    def test_defunct_still_refused(self):
        html = ABX_TABLE.replace('<td class="bs xsmall UpdD UpdDCABX-">0.1</td>', '<td colspan="5">DEFUNCT</td>', 1)
        self.assertIsNone(self.scraper._parse_quote_table(_quote_table(html), 'ABX', 'T'))
        self.assertEqual(self.scraper.last_problem[0], 'defunct')

    def test_fetch_passes_the_exchange_letter(self):
        page = f'<html><body>{ABX_TABLE}</body></html>'
        response = mock.Mock(text=page, raise_for_status=mock.Mock())
        with mock.patch.object(self.scraper.session, 'get', return_value=response) as get:
            q = self.scraper.fetch_quote_stockwatch('ABX', 'tsx')
        self.assertTrue(get.call_args[0][0].endswith('?T:ABX'))
        self.assertEqual(q['volume'], 5216500)


# ---------------------------------------------------------------------------
# b156: nightly news-embed sizing
# ---------------------------------------------------------------------------

class EmbedScheduleTests(SimpleTestCase):
    def test_entry_is_sized_for_the_backlog(self):
        # Since 2026-10-14 the scrape paths store a release's body the moment
        # the row exists (core/news_bodies.py) and the 2:15 sweep retries the
        # window, so the embed run mostly reads stored text and covers every
        # company over 30 days. Rows the fetch has given up on are not
        # pending, and the task's time budget (EmbedTimeBudgetTests) stops it
        # before the soft limit and leaves the rest to the next night, so the
        # old per-company worst case no longer bounds the entry.
        entry = settings.CELERY_BEAT_SCHEDULE['embed-recent-news-daily']
        self.assertEqual(entry['kwargs'], {'days': 30, 'max_companies': 400, 'limit_per_company': 20})
        bodies = settings.CELERY_BEAT_SCHEDULE['fetch-missing-release-bodies']
        # Every year since 2026-11-22 (365 days before): the older releases
        # without a body are worked down at 300 due rows a night.
        self.assertEqual(bodies['kwargs'], {'days': 3650, 'limit': 300})
        self.assertLess(min(bodies['schedule'].hour), min(entry['schedule'].hour))


class EmbedTimeBudgetTests(TestCase):
    """The nightly embed stops drawing companies before the soft limit.

    The clock is mocked: each mocked company advances it by what that
    company is made to take, so a night of 180 s timeouts runs in no time.
    """

    def setUp(self):
        from django.utils import timezone
        today = timezone.localtime().date()
        self.companies = []
        for n in range(70):
            co = _company(f'Embed Budget Co {n}')
            NewsRelease.objects.create(company=co, title=f'Release {n}', release_date=today,
                                       url=f'https://example-miner.com/nr/{n}', release_type='other')
            self.companies.append(co)
        self.now = 0.0
        self.calls = []          # (clock at start, subprocess timeout) per company
        self.industry_at = []

    def run_task(self, seconds_per_company, result=None, **kwargs):
        from core import tasks

        def company(**kw):
            self.calls.append((self.now, kw['timeout']))
            if isinstance(seconds_per_company, BaseException):
                raise seconds_per_company
            self.now += seconds_per_company
            return result or {'success': True, 'result': {'news_items_processed': 1, 'chunks_created': 3}}

        def industry(limit):
            self.industry_at.append(self.now)
            return {'embedded': 8, 'skipped': 0}

        kwargs = {'days': 14, 'max_companies': 70, 'limit_per_company': 10, **kwargs}
        with mock.patch.object(tasks, '_news_embed_clock', side_effect=lambda: self.now), \
                mock.patch('core.chromadb_isolated.process_company_news_isolated', side_effect=company), \
                mock.patch.object(tasks, 'embed_industry_articles', side_effect=industry):
            return tasks.embed_recent_news_for_rag_task(**kwargs)

    def test_a_typical_night_runs_all_seventy(self):
        out = self.run_task(38)
        self.assertEqual((out['companies_processed'], out['companies_left_for_next_run']), (70, 0))
        self.assertEqual((out['news_items_embedded'], out['chunks_created'], out['failed']), (70, 210, 0))
        self.assertEqual(self.industry_at, [70 * 38])

    def test_a_night_of_timeouts_stops_before_the_soft_limit(self):
        from core import tasks
        soft = tasks.embed_recent_news_for_rag_task.soft_time_limit
        timeout = {'success': False, 'error': 'Processing timeout after 180s', 'timeout': True}
        with self.assertLogs('core.tasks', 'WARNING') as logs:
            out = self.run_task(180, result=timeout)
        # 70 x 180 s would be 12,600 s. Company k starts at 180k while
        # 180k + 180 + 120 <= 3540, so k = 0..18.
        self.assertEqual(len(self.calls), 19)
        self.assertEqual((out['companies_processed'], out['companies_left_for_next_run'], out['failed']),
                         (19, 51, 19))
        for start, sub_timeout in self.calls:
            self.assertEqual(sub_timeout, tasks.NEWS_EMBED_COMPANY_TIMEOUT)
            # Even at its full timeout, each subprocess ends with the reserve left.
            self.assertLessEqual(start + sub_timeout, soft - tasks.NEWS_EMBED_TAIL_RESERVE)
        self.assertEqual(self.industry_at, [19 * 180])
        self.assertLess(self.industry_at[0], soft)
        self.assertTrue(any('51 of 70 drawn companies left for the next run' in line
                            for line in logs.output), logs.output)

    def test_soft_time_limit_is_raised_not_counted_as_a_failure(self):
        from celery.exceptions import SoftTimeLimitExceeded
        with self.assertRaises(SoftTimeLimitExceeded):
            self.run_task(SoftTimeLimitExceeded())
        # No second subprocess started, and no industry step after the limit.
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.industry_at, [])

    def test_a_swallowed_soft_limit_ends_the_run(self):
        # process_company_news_isolated catches every Exception, so a soft
        # limit inside it comes back as a failure. The clock then shows the
        # limit passed: no further company, no industry step.
        from core import tasks
        failure = {'success': False, 'error': 'ChromaDB processing failed. Please try again later.'}
        with self.assertLogs('core.tasks', 'WARNING'):
            out = self.run_task(tasks.embed_recent_news_for_rag_task.soft_time_limit + 5, result=failure)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.industry_at, [])
        self.assertEqual((out['companies_left_for_next_run'], out['industry_articles']['deferred_for_time']),
                         (69, True))

    def test_the_cap_still_applies(self):
        out = self.run_task(10, max_companies=15)
        self.assertEqual((len(self.calls), out['companies_left_for_next_run'], out['companies_pending']),
                         (15, 0, 70))


# ---------------------------------------------------------------------------
# b86: Mining.com switched off
# ---------------------------------------------------------------------------

# Since 2026-11-29 Mining.com is read from its feed through the egress proxy
# and DISABLED_SOURCE_HOSTS is empty; these tests keep the switch itself.
class SourceSwitchTests(SimpleTestCase):
    def test_hostnames(self):
        from mcp_servers import news_scraper
        from mcp_servers.news_scraper import source_switched_off
        self.assertFalse(source_switched_off('https://mining.com/'))
        with mock.patch.object(news_scraper, 'DISABLED_SOURCE_HOSTS', frozenset({'mining.com'})):
            self.assertTrue(source_switched_off('https://mining.com/'))
            self.assertTrue(source_switched_off('https://www.mining.com/web/story'))
            for url in ('https://www.northernminer.com/', 'https://www.troilusmining.com/news/',
                        'https://goldmining.com/', 'https://mining.com.evil.example/', ''):
                self.assertFalse(source_switched_off(url), url)


class SwitchedOffSourceJobTests(TestCase):
    def test_job_skips_a_switched_off_source_and_leaves_its_row(self):
        from mcp_servers import news_scraper
        tnm = NewsSource.objects.create(name='The Northern Miner', url='https://www.northernminer.com/')
        mcom = NewsSource.objects.create(name='Mining.com', url='https://mining.com/',
                                         last_scrape_status='success', articles_found_last_scrape=0)
        before = mcom.last_scraped_at
        job = NewsScrapeJob.objects.create(status='pending', is_scheduled=True)
        results = {'articles': [], 'sources_processed': 1, 'articles_found': 0, 'errors': []}
        scrape = mock.AsyncMock(return_value=results)
        with mock.patch.object(news_scraper, 'scrape_all_sources', scrape), \
                mock.patch.object(news_scraper, 'DISABLED_SOURCE_HOSTS', frozenset({'mining.com'})), \
                mock.patch('django.db.close_old_connections'):
            async_to_sync(news_scraper.run_scrape_job)(job_id=job.id)
        self.assertEqual([s['name'] for s in scrape.call_args[0][0]], ['The Northern Miner'])
        mcom.refresh_from_db()
        tnm.refresh_from_db()
        self.assertEqual((mcom.last_scrape_status, mcom.last_scraped_at), ('success', before))
        self.assertTrue(mcom.is_active)
        self.assertEqual(tnm.last_scrape_status, 'success')
        self.assertIsNotNone(tnm.last_scraped_at)


# ---------------------------------------------------------------------------
# b24: resync_company_releases --url-only
# ---------------------------------------------------------------------------

S = 'https://www.voltametals.ca/s/'

# The crawl as it returned on production 2026-09-29 (crawler fix live), cut
# to the items these rows touch.
VOLTA_CRAWL = [
    {'date': '2026-09-15', 'url': S + 'VLTA_NR_2026_09_15_SL26-28_34_36.pdf',
     'title': 'Volta Drills 7.37% Rare Earth Oxide and 252.7 g/t Gallium Oxide over 1.5m at Springer'},
    {'date': '2026-06-01', 'url': S + 'VLTA_NR_MetResultsJune2026.pdf',
     'title': 'Volta Delivers Positive Initial Metallurgical Results at Springer'},
    {'date': '2026-04-27', 'url': S + 'VLTA-NR-2026-04-27.pdf',
     'title': 'Volta Metals Receives $215,000 Grant from Ontario Junior Exploration Program'},
    {'date': '2026-04-20', 'url': S + 'VLTA-NR-April-16-2026-LIFE-Closing.pdf',
     'title': 'Volta Metals Announces Closing of Non-Brokered LIFE Offering'},
    {'date': '2026-04-08', 'url': S + 'VLTA-NR-April-2026-LIFE-Offering-Amendment-FINAL.pdf',
     'title': 'Volta Metals Amends Previously Announced Non-Brokered LIFE Offering and Files '
              'Amended Offering Document'},
    {'date': None, 'url': S + 'Volta-Metals-Ltd-Amended-LIFE-Offering-Document-FINAL.pdf',
     'title': 'Volta Metals Ltd Amended LIFE Offering Document'},
]


class ResyncUrlOnlyTests(_CommandTestBase):
    def setUp(self):
        super().setUp()
        self.co = _company('Volta Metals', website='https://www.voltametals.ca/')

        def rel(title, day, url, rtype='other', **kw):
            return NewsRelease.objects.create(company=self.co, title=title, release_date=day,
                                              url=S + url, release_type=rtype, **kw)
        self.closing = rel('Volta Metals Announces Closing of Non-Brokered LIFE Offering', '2026-04-20',
                           'VLTA_NR_MetResultsJune2026.pdf', 'financing', is_material=True,
                           full_text='Metallurgical results ...', summary='Met results.')
        self.amends = rel('Volta Metals Amends Previously Announced Non-Brokered LIFE Offering and '
                          'Files Amended Offering Document', '2026-04-08', 'VLTA-NR-2026-04-27.pdf',
                          'financing', is_material=True)
        self.drills = rel('Volta Drills 7.37% Rare Earth Oxide and 252.7 g/t Gallium Oxide over 1.5m '
                          'at Springer', '2026-09-15',
                          'Volta-Metals-Ltd-Amended-LIFE-Offering-Document-FINAL.pdf')
        self.acq = rel('Volta Metals Announces Closing of Acquisition of Claims Contiguous to the '
                       'Springer REE Project', '2026-08-19', 'VLTA_NR_2026_09_15_SL26-28_34_36.pdf')
        self.met = rel('Volta Delivers Positive Initial Metallurgical Results at Springer', '2026-06-01',
                       'VLTA-NR-2026-06-15.pdf', 'study_results')
        self.f1163 = NewsReleaseFlag.objects.create(news_release=self.closing, status='reviewed_financing')
        self.f1170 = NewsReleaseFlag.objects.create(news_release=self.amends, status='reviewed_financing')
        self.f706 = NewsReleaseFlag.objects.create(news_release=self.drills, status='reviewed_false_positive')
        self.financing = Financing.objects.create(
            company=self.co, financing_type='private_placement', status='announced',
            announced_date=date(2026, 4, 7), amount_raised_usd=Decimal('3000000'),
            source_news_flag=self.f1163, is_life=True)
        NewsReleaseFlag.objects.filter(id__in=[self.f1163.id, self.f1170.id]).update(
            created_financing=self.financing)

    def crawl(self, *args):
        with mock.patch('core.management.commands.resync_company_releases.crawl',
                        return_value=VOLTA_CRAWL):
            return self.run_cmd('resync_company_releases', '--company-id', str(self.co.id),
                                '--url-only', *args)

    def test_dry_run_sizes_volta(self):
        out = self.crawl()
        self.assertIn('Flagged rows to move to their own document (URL only): 2', out)
        self.assertIn(f'#{self.closing.id} [flag {self.f1163.id} reviewed_financing, '
                      f'financing {self.financing.id}]', out)
        self.assertIn('-> ' + S + 'VLTA-NR-April-16-2026-LIFE-Closing.pdf', out)
        self.assertIn('-> ' + S + 'VLTA-NR-April-2026-LIFE-Offering-Amendment-FINAL.pdf', out)
        self.assertIn('body 25 chars, summary yes, 0 vector chunks', out)
        # The met-results URL 18714 gives up is already stored under its
        # headline; the OJEP grant is not.
        self.assertIn(f'its headline is stored as #{self.met.id}', out)
        self.assertIn('adds it as a new release', out)
        self.assertIn('Flagged rows held back: 1', out)
        self.assertIn(f"is already #{self.acq.id}'s", out)
        self.assertIn('Dry run', out)
        self.closing.refresh_from_db()
        self.assertEqual(self.closing.url, S + 'VLTA_NR_MetResultsJune2026.pdf')
        self.assertEqual(self.backups(), [])

    def test_apply_moves_only_the_url(self):
        self.crawl('--apply')
        for nr in (self.closing, self.amends, self.drills, self.acq):
            nr.refresh_from_db()
        self.assertEqual(self.closing.url, S + 'VLTA-NR-April-16-2026-LIFE-Closing.pdf')
        self.assertEqual(self.amends.url, S + 'VLTA-NR-April-2026-LIFE-Offering-Amendment-FINAL.pdf')
        self.assertEqual((self.closing.title, self.closing.release_date, self.closing.release_type,
                          self.closing.full_text),
                         ('Volta Metals Announces Closing of Non-Brokered LIFE Offering', date(2026, 4, 20),
                          'financing', 'Metallurgical results ...'))
        # Held: the drill headline's document is 21449's.
        self.assertEqual(self.drills.url, S + 'Volta-Metals-Ltd-Amended-LIFE-Offering-Document-FINAL.pdf')
        self.assertEqual(self.acq.url, S + 'VLTA_NR_2026_09_15_SL26-28_34_36.pdf')
        for flag in (self.f1163, self.f1170):
            flag.refresh_from_db()
            self.assertEqual((flag.status, flag.created_financing_id),
                             ('reviewed_financing', self.financing.id))
        backup = self.backups()[0]
        self.assertEqual(backup['mode'], 'url_only')
        self.assertEqual({m['id']: m['old_url'] for m in backup['moves']},
                         {self.closing.id: S + 'VLTA_NR_MetResultsJune2026.pdf',
                          self.amends.id: S + 'VLTA-NR-2026-04-27.pdf'})
        self.assertEqual({r['pk'] for r in backup['rows']}, {self.closing.id, self.amends.id})

    def test_rerun_is_a_no_op(self):
        self.crawl('--apply')
        out = self.crawl('--apply')
        self.assertIn('(URL only): 0', out)
        self.assertIn('Nothing to change.', out)

    def test_two_flagged_rows_holding_each_others_documents_swap(self):
        self.drills.delete()
        self.acq.delete()
        NewsRelease.objects.filter(id=self.closing.id).update(url=S + 'VLTA-NR-April-2026-LIFE-Offering-Amendment-FINAL.pdf')
        NewsRelease.objects.filter(id=self.amends.id).update(url=S + 'VLTA-NR-April-16-2026-LIFE-Closing.pdf')
        self.crawl('--apply')
        self.closing.refresh_from_db()
        self.amends.refresh_from_db()
        self.assertEqual(self.closing.url, S + 'VLTA-NR-April-16-2026-LIFE-Closing.pdf')
        self.assertEqual(self.amends.url, S + 'VLTA-NR-April-2026-LIFE-Offering-Amendment-FINAL.pdf')

    def test_unflagged_rows_are_not_touched(self):
        self.f1163.delete()
        self.financing.delete()
        out = self.crawl('--apply')
        self.closing.refresh_from_db()
        self.assertEqual(self.closing.url, S + 'VLTA_NR_MetResultsJune2026.pdf')
        self.assertIn('(URL only): 1', out)

    def test_cannot_combine_with_include_flagged(self):
        with self.assertRaises(CommandError):
            self.crawl('--include-flagged')
