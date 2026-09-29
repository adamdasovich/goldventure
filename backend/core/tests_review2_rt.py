"""Tests for the release-type command fixes of the second 2026-09-29 code
review: findings 1, 4, 5, 6, 7 and 10.

    DB_NAME=goldventure_r2_rt ./venv/Scripts/python.exe manage.py test core.tests_review2_rt --noinput

Jev is always mocked (core.jev.ask or release_type_decisions.assess) and the
resync crawl is patched: no test reaches Jev or the network. Every command
run passes --backup-dir, so nothing lands in backend/data_backups.
"""
import shutil
import tempfile
from datetime import date, timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core import jev
from core import release_type_decisions as rtd
from core.models import Company, NewsRelease
from core.tests_jev_c01 import JEV_ON, FakeJev, response


def assessment(rt='drill_results', conf=0.97, rr=0.9):
    return rtd.ReleaseAssessment(release_type=rt, confidence=conf, reports_result=rr,
                                 model='typesafe/jev-1.13-test', input_tokens=100)


class _TmpDirMixin:
    def tmpdir(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        return d


# ============================================================================
# Finding 1: legacy 'keywords' rows with no Jev answer are re-asked
# ============================================================================

@override_settings(**JEV_ON)
class LegacyKeywordsBackfillTests(_TmpDirMixin, TestCase):

    def setUp(self):
        jev.reset_client()
        self.addCleanup(jev.reset_client)
        self.dir = self.tmpdir()
        self.company = Company.objects.create(name='Legacy Metals Corp.', is_active=True, status='public')
        today = timezone.localtime().date()
        n = iter(range(100))

        def mk(title, source, **kw):
            return NewsRelease.objects.create(
                company=self.company, title=title, url=f'https://legacy.com/{next(n)}', release_date=today,
                release_type=kw.pop('release_type', 'other'), release_type_source=source, **kw)

        # What decide() stored before the fix when Jev never answered.
        self.legacy = mk('Legacy Metals Intersects 12 m of 5 g/t Au', 'keywords',
                         release_type='drill_results', is_material=True)
        # Jev answered below the gate: a real 'keywords' row.
        self.answered_kw = mk('Legacy Metals Named Top Performer', 'keywords', jev_release_type='corporate',
                              jev_release_type_confidence=0.6, jev_reports_result=0.1, jev_model='m')
        self.jev_row = mk('Legacy Metals Reports Q2 Results', 'jev', release_type='corporate',
                          jev_release_type='corporate', jev_release_type_confidence=0.99, jev_model='m')
        self.crawler = mk('Legacy Metals Crawler Typed Release', 'crawler', release_type='financing',
                          is_material=True)
        self.blank = mk('Legacy Metals Closes C$5M Private Placement', '')

    def selected(self, **opts):
        from core.management.commands.jev_release_type_backfill import Command
        base = {'force': False, 'since': None, 'company_id': self.company.id, 'after_id': 0,
                'created_within_days': None}
        return set(Command()._queryset({**base, **opts}).values_list('id', flat=True))

    def run_cmd(self, fake, *args):
        out = StringIO()
        with patch('core.jev.ask', new=fake):
            call_command('jev_release_type_backfill', *args, '--company-id', str(self.company.id),
                         '--backup-dir', self.dir, stdout=out, stderr=out)
        return out.getvalue()

    def test_selection_without_force_includes_legacy_keywords_rows(self):
        self.assertEqual(self.selected(), {self.legacy.id, self.blank.id})
        # The nightly catch-up's window too.
        self.assertEqual(self.selected(created_within_days=14), {self.legacy.id, self.blank.id})

    def test_force_selection_is_unchanged(self):
        self.assertEqual(self.selected(force=True),
                         {self.legacy.id, self.answered_kw.id, self.jev_row.id, self.blank.id})

    def test_apply_classifies_the_legacy_row_and_a_second_run_finds_nothing(self):
        fake = FakeJev({self.legacy.title: response('drill_results', 0.97, 0.92),
                        self.blank.title: response('financing', 0.99, 0.3)})
        out = self.run_cmd(fake, '--apply')
        self.assertEqual({s['headline'] for s, _, _ in fake.calls}, {self.legacy.title, self.blank.title})
        self.assertIn('Updated 2 releases', out)
        self.legacy.refresh_from_db()
        self.assertEqual((self.legacy.release_type, self.legacy.is_material, self.legacy.release_type_source,
                          self.legacy.jev_release_type, self.legacy.jev_reports_result),
                         ('drill_results', True, 'jev', 'drill_results', 0.92))
        for row in (self.answered_kw, self.jev_row, self.crawler):
            before = NewsRelease.objects.filter(pk=row.pk).values().get()
            self.assertEqual(before['release_type_source'], row.release_type_source)
            self.assertEqual(before['jev_release_type'], row.jev_release_type)

        again = FakeJev()
        out = self.run_cmd(again, '--apply')
        self.assertEqual(again.calls, [])
        self.assertIn('Nothing to do', out)

    def test_legacy_row_answered_below_the_gate_is_not_selected_again(self):
        fake = FakeJev({self.legacy.title: response('study_results', 0.6, 0.2),
                        self.blank.title: response('financing', 0.99, 0.3)})
        self.run_cmd(fake, '--apply')
        self.legacy.refresh_from_db()
        # Keyword type kept, Jev's answer now recorded, so it is a real 'keywords' row.
        self.assertEqual((self.legacy.release_type, self.legacy.release_type_source,
                          self.legacy.jev_release_type), ('drill_results', 'keywords', 'study_results'))
        self.assertFalse(self.legacy.is_material)   # reports_result 0.2 decides materiality
        self.assertEqual(self.selected(), set())


# ============================================================================
# Finding 4: classify_news_releases uses the company name and writes is_material
# ============================================================================

class ClassifyNewsReleasesTests(TestCase):

    def setUp(self):
        self.company = Company.objects.create(name='Discovery Silver Corp.', is_active=True, status='public')
        today = timezone.localtime().date()
        n = iter(range(100))

        def mk(title, rt, material, source=''):
            return NewsRelease.objects.create(
                company=self.company, title=title, url=f'https://discovery.com/{next(n)}', release_date=today,
                release_type=rt, is_material=material, release_type_source=source)

        # Without the name, "Discovery" alone makes this drill_results.
        self.mgmt = mk('Discovery Announces Management Changes', 'news_release', True)
        self.pp = mk('Discovery Silver Closes C$5 Million Private Placement', 'news_release', False)
        # Valid type, stale materiality: only --all reaches it.
        self.stale = mk('Discovery Silver Closes C$8 Million Bought Deal', 'financing', False)
        self.jev_row = mk('Discovery Announces Board Changes', 'news_release', True, source='jev')

    def run_cmd(self, *args):
        out = StringIO()
        call_command('classify_news_releases', *args, stdout=out)
        return out.getvalue()

    def state(self, row):
        row.refresh_from_db()
        return row.release_type, row.is_material

    def test_company_name_and_materiality(self):
        self.run_cmd()
        self.assertEqual(self.state(self.mgmt), ('management', False))
        self.assertEqual(self.state(self.pp), ('financing', True))
        self.assertEqual(self.state(self.stale), ('financing', False))       # valid type: not selected
        self.assertEqual(self.state(self.jev_row), ('news_release', True))   # classified: never touched

    def test_all_fixes_materiality_that_disagrees_with_the_type(self):
        out = self.run_cmd('--all')
        self.assertEqual(self.state(self.stale), ('financing', True))
        self.assertEqual(self.state(self.mgmt), ('management', False))
        self.assertEqual(self.state(self.jev_row), ('news_release', True))
        self.assertIn('updated 3 record(s)', out)

    def test_dry_run_writes_nothing(self):
        out = self.run_cmd('--dry-run')
        self.assertIn('management', out)
        self.assertEqual(self.state(self.mgmt), ('news_release', True))
        self.assertEqual(self.state(self.pp), ('news_release', False))


# ============================================================================
# Findings 5 and 7: resync keeps the crawler's type; unreadable answers count
# as unanswered
# ============================================================================

class ResyncFieldsCrawlerTests(SimpleTestCase):

    def test_crawler_row_with_a_new_headline_changes_only_title_and_date(self):
        from types import SimpleNamespace
        from core.management.commands.resync_company_releases import resync_fields
        row = SimpleNamespace(release_type_source='crawler', title='Old Headline', release_type='financing',
                              is_material=True)
        self.assertEqual(resync_fields(row, 'New Headline', '2026-01-02', 'corporate'),
                         {'title': 'New Headline', 'release_date': '2026-01-02'})

    def test_keywords_row_with_a_new_headline_is_still_blanked(self):
        from types import SimpleNamespace
        from core.management.commands.resync_company_releases import resync_fields
        row = SimpleNamespace(release_type_source='keywords', title='Old Headline', release_type='other',
                              is_material=False)
        f = resync_fields(row, 'New Headline', '2026-01-02', 'financing')
        self.assertEqual((f['release_type'], f['is_material'], f['release_type_source']),
                         ('financing', True, ''))


@override_settings(**JEV_ON)
class ResyncCommandCrawlerTests(_TmpDirMixin, TestCase):

    def setUp(self):
        self.company = Company.objects.create(name='Crawl Metals Corp.', is_active=True, status='public',
                                              website='https://crawlmetals.com/')
        self.crawler = NewsRelease.objects.create(
            company=self.company, title='Crawl Metals Closes C$5M Private Placement',
            url='https://crawlmetals.com/n/1.pdf', release_date=date(2026, 5, 1), release_type='financing',
            is_material=True, release_type_source='crawler')
        self.jev_row = NewsRelease.objects.create(
            company=self.company, title='Crawl Metals Commences Drill Program at Hilltop',
            url='https://crawlmetals.com/n/2.pdf', release_date=date(2026, 5, 2), release_type='drill_results',
            is_material=False, release_type_source='jev', jev_release_type='drill_results',
            jev_release_type_confidence=0.99, jev_reports_result=0.05, jev_model='m')
        self.crawled = [
            {'title': 'Crawl Metals Announces Closing of Oversubscribed Offering',
             'url': self.crawler.url, 'date': '2026-05-04'},
            {'title': 'Crawl Metals Intersects 12 m of 5 g/t Au at Hilltop',
             'url': self.jev_row.url, 'date': '2026-05-02'},
        ]
        self.dir = self.tmpdir()

    def run_cmd(self, *args, answer=None):
        out = StringIO()
        with patch('core.management.commands.resync_company_releases.crawl', return_value=self.crawled), \
                patch('core.release_type_decisions.assess', return_value=answer) as assess:
            call_command('resync_company_releases', '--company-id', str(self.company.id), *args,
                         '--backup-dir', self.dir, stdout=out)
        return out.getvalue(), assess

    def test_dry_run_shows_the_crawler_type_it_keeps(self):
        out, assess = self.run_cmd()
        self.assertRegex(out, r'-> 2026-05-04 financing\s+Crawl Metals Announces Closing')
        assess.assert_not_called()

    def test_apply_keeps_the_crawler_row_and_re_asks_only_the_jev_row(self):
        out, assess = self.run_cmd('--apply', answer=assessment('drill_results', 0.97, 0.9))
        self.crawler.refresh_from_db()
        self.assertEqual((self.crawler.title, self.crawler.release_date, self.crawler.release_type,
                          self.crawler.is_material, self.crawler.release_type_source),
                         ('Crawl Metals Announces Closing of Oversubscribed Offering', date(2026, 5, 4),
                          'financing', True, 'crawler'))
        self.assertEqual([c.args[0] for c in assess.call_args_list],
                         ['Crawl Metals Intersects 12 m of 5 g/t Au at Hilltop'])
        self.jev_row.refresh_from_db()
        self.assertEqual((self.jev_row.release_type, self.jev_row.is_material, self.jev_row.release_type_source),
                         ('drill_results', True, 'jev'))
        self.assertIn('1 classified, 0 left on the keyword type', out)


@override_settings(**JEV_ON)
class ResyncReclassifyTests(TestCase):

    def setUp(self):
        self.company = Company.objects.create(name='Resync Two Corp.', is_active=True, status='public')
        today = timezone.localtime().date()
        self.row = NewsRelease.objects.create(
            company=self.company, title='Resync Two Closes C$5M Placement', url='https://r2.com/1',
            release_type='financing', is_material=True, release_date=today, release_type_source='')
        self.other = NewsRelease.objects.create(
            company=self.company, title='Resync Two Names New CFO', url='https://r2.com/2',
            release_type='management', is_material=False, release_date=today, release_type_source='')

    def reclassify(self, answers, rows):
        from core.management.commands.resync_company_releases import Command
        cmd, out = Command(), StringIO()
        cmd.stdout = out
        with patch('core.release_type_decisions.assess', side_effect=answers):
            cmd._reclassify(self.company, [(r.id, r.title, r.release_type) for r in rows])
        for r in rows:
            r.refresh_from_db()
        return out.getvalue()

    def test_unreadable_release_type_counts_as_unanswered_and_is_retried(self):
        unreadable = rtd.ReleaseAssessment(model='m', input_tokens=10)   # release part unreadable
        out = self.reclassify([unreadable, assessment('management', 0.95, 0.1)], [self.row, self.other])
        self.assertIn('1 classified, 1 left on the keyword type', out)
        self.assertIn('jev_release_type_backfill --apply --company-id', out)
        self.assertEqual((self.row.release_type_source, self.row.jev_release_type, self.row.jev_model),
                         ('', '', ''))
        self.assertEqual(self.other.release_type_source, 'jev')

    def test_never_overrides_a_type_set_meanwhile(self):
        NewsRelease.objects.filter(pk=self.row.pk).update(release_type_source='crawler')
        out = self.reclassify([assessment('corporate', 0.99, 0.1)], [self.row])
        self.assertEqual((self.row.release_type, self.row.is_material, self.row.release_type_source),
                         ('financing', True, 'crawler'))
        self.assertIn('0 classified, 0 left on the keyword type, 1 changed by something else', out)


# ============================================================================
# Findings 6 and 10: reclassify_release_types writes conditionally and reads
# only the columns it needs
# ============================================================================

class ReclassifyReleaseTypesTests(_TmpDirMixin, TestCase):

    def setUp(self):
        self.company = Company.objects.create(name='Race Metals Corp.', is_active=True, status='public')
        today = timezone.localtime().date()
        n = iter(range(100))

        def mk(title, rt, material):
            return NewsRelease.objects.create(
                company=self.company, title=title, url=f'https://race.com/{next(n)}',
                release_date=today - timedelta(days=5), release_type=rt, is_material=material,
                full_text='body ' * 2000, summary='summary')

        self.award = mk('Race Metals Named Top Performer', 'drill_results', True)            # -> other
        self.pp = mk('Race Metals Closes C$5M Private Placement', 'other', False)            # -> financing
        self.hole = mk('Race Metals Intersects 12 m of 5 g/t Au', 'other', False)            # -> drill_results
        self.dir = self.tmpdir()

    def run_cmd(self, *args):
        out = StringIO()
        call_command('reclassify_release_types', *args, '--company-id', str(self.company.id),
                     '--backup-dir', self.dir, stdout=out)
        return out.getvalue()

    def state(self, row):
        row.refresh_from_db()
        return row.release_type, row.is_material, row.release_type_source

    def test_a_row_changed_between_scan_and_write_is_left_alone(self):
        from core.management.commands import reclassify_release_types as mod
        real = mod.write_backup

        def meanwhile(*args, **kwargs):
            # The nightly catch-up classifies one row, and something retypes
            # another without provenance, after the scan and before the write.
            NewsRelease.objects.filter(pk=self.award.pk).update(
                release_type='corporate', is_material=False, release_type_source='jev',
                jev_release_type='corporate', jev_release_type_confidence=0.98)
            NewsRelease.objects.filter(pk=self.hole.pk).update(release_type='corporate')
            return real(*args, **kwargs)

        with patch.object(mod, 'write_backup', side_effect=meanwhile):
            out = self.run_cmd('--apply')
        self.assertEqual(self.state(self.award), ('corporate', False, 'jev'))
        self.assertEqual(self.state(self.hole), ('corporate', False, ''))
        self.assertEqual(self.state(self.pp), ('financing', True, ''))
        self.assertIn('Updated 1 releases; 2 were changed by something else', out)

    def test_every_batch_is_written(self):
        from core.management.commands import reclassify_release_types as mod
        with patch.object(mod, 'BATCH', 2):
            out = self.run_cmd('--apply')
        self.assertIn('Updated 3 releases.', out)
        self.assertEqual(self.state(self.award), ('other', False, ''))
        self.assertEqual(self.state(self.pp), ('financing', True, ''))
        self.assertEqual(self.state(self.hole), ('drill_results', True, ''))

    def test_bodies_are_never_loaded(self):
        with CaptureQueriesContext(connection) as ctx:
            out = self.run_cmd()
        self.assertIn('3 releases scanned, 3 would change', out)
        self.assertIn('drill_results -> other', out)
        table = NewsRelease._meta.db_table
        reads = [q['sql'] for q in ctx.captured_queries if table in q['sql']]
        self.assertTrue(reads)
        for sql in reads:
            self.assertNotIn('full_text', sql)
            self.assertNotIn('"summary"', sql)
