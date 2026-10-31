"""NewsRelease.search_vector is a stored generated column (migration 0125):
Postgres computes to_tsvector('english', full_text) itself, so every way a
body reaches the table leaves the vector right, and Python never writes
it. The default manager defers it (no Python reads it, and it is about
three quarters the size of the body), and serialize=False keeps it out of
the repair commands' JSON backups."""

from datetime import date
from unittest.mock import patch

from django.contrib.postgres.search import SearchQuery
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from core.management.commands._release_backup import rows_as_dicts
from core.models import Company, NewsRelease, NewsReleaseFlag


class SearchVectorColumnTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(name='Vector Gold Corp', is_active=True, status='public')

    def _vector(self, pk):
        return NewsRelease.objects.filter(pk=pk).values_list('search_vector', flat=True).get()

    def _matches(self, term, pk):
        return NewsRelease.objects.filter(pk=pk, search_vector=SearchQuery(term, config='english')).exists()

    def _release(self, **kw):
        base = dict(company=self.company, title='Drill results', url='https://x.test/r1',
                    release_date=date(2026, 10, 30), full_text='Intersected visible gold at Dome.')
        base.update(kw)
        return NewsRelease.objects.create(**base)

    # --- the column is always right -------------------------------------

    def test_insert_fills_the_vector(self):
        nr = self._release()
        self.assertIsNotNone(self._vector(nr.pk))
        self.assertTrue(self._matches('dome', nr.pk))

    def test_queryset_update_of_full_text_refills_it(self):
        nr = self._release()
        NewsRelease.objects.filter(pk=nr.pk).update(full_text='Assays pending from the Ridge zone.')
        self.assertTrue(self._matches('ridge', nr.pk))
        self.assertFalse(self._matches('dome', nr.pk))

    def test_save_of_an_instance_without_the_vector_keeps_it(self):
        nr = self._release()
        # An instance built from scratch never loaded the vector; a full
        # save() must not touch the generated column.
        NewsRelease(pk=nr.pk, company=self.company, title=nr.title, url=nr.url,
                    release_date=nr.release_date, full_text=nr.full_text, created_at=nr.created_at).save()
        self.assertIsNotNone(self._vector(nr.pk))
        self.assertTrue(self._matches('dome', nr.pk))

    def test_save_of_a_loaded_instance_with_a_new_body_refills_it(self):
        nr = self._release()
        loaded = NewsRelease.objects.get(pk=nr.pk)
        loaded.full_text = 'The Ridge zone returned high grades.'
        loaded.save()
        self.assertTrue(self._matches('ridge', nr.pk))
        self.assertFalse(self._matches('dome', nr.pk))

    def test_empty_body_is_an_empty_vector_not_null(self):
        nr = self._release(full_text='')
        self.assertEqual(self._vector(nr.pk), '')

    # --- Python never writes it ------------------------------------------

    def test_insert_sql_does_not_return_the_column(self):
        # GeneratedField has db_returning=True; NonReturningGeneratedField
        # keeps the ~13 kB vector out of every INSERT ... RETURNING.
        with CaptureQueriesContext(connection) as ctx:
            self._release()
        inserts = [q['sql'] for q in ctx.captured_queries if q['sql'].startswith('INSERT')]
        self.assertEqual(len(inserts), 1)
        self.assertNotIn('search_vector', inserts[0])

    def test_save_sql_never_names_the_column(self):
        nr = self._release()
        loaded = NewsRelease.objects.get(pk=nr.pk)
        loaded.summary = 'A summary.'
        with CaptureQueriesContext(connection) as ctx:
            loaded.save()
        updates = [q['sql'] for q in ctx.captured_queries if q['sql'].startswith('UPDATE')]
        self.assertEqual(len(updates), 1)
        self.assertNotIn('search_vector', updates[0])

    # --- reads leave it out ------------------------------------------------

    def test_default_manager_defers_the_column(self):
        nr = self._release()
        self.assertIn('search_vector', NewsRelease.objects.get(pk=nr.pk).get_deferred_fields())
        self.assertIn('search_vector', self.company.news_releases.get(pk=nr.pk).get_deferred_fields())

    def test_forward_foreign_key_defers_the_column(self):
        nr = self._release()
        # A new flag's post_save receiver counts against the real daily
        # extraction cap in the shared cache; keep it quiet here.
        with patch('core.tasks_financing.auto_extraction_enabled', return_value=False):
            flag = NewsReleaseFlag.objects.create(news_release=nr, detection_source='keywords')
        flag = NewsReleaseFlag.objects.get(pk=flag.pk)
        self.assertIn('search_vector', flag.news_release.get_deferred_fields())

    def test_only_still_loads_named_columns(self):
        nr = self._release()
        row = NewsRelease.objects.only('title').get(pk=nr.pk)
        self.assertNotIn('title', row.get_deferred_fields())
        self.assertIn('search_vector', row.get_deferred_fields())
        self.assertEqual(row.title, 'Drill results')

    def test_backup_serialisation_omits_the_column(self):
        nr = self._release()
        fields = rows_as_dicts(NewsRelease.objects.filter(pk=nr.pk))[0]['fields']
        self.assertNotIn('search_vector', fields)
        self.assertIn('full_text', fields)
