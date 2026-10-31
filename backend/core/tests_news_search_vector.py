"""NewsRelease.search_vector is kept by database triggers (migrations 0121,
0123), never by Python. Every way a body reaches the table must leave the
vector filled, including the save() of an instance that never loaded it."""

from datetime import date

from django.contrib.postgres.search import SearchQuery
from django.test import TestCase

from core.models import Company, NewsRelease


class SearchVectorTriggerTests(TestCase):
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

    def test_insert_fills_the_vector(self):
        nr = self._release()
        self.assertIsNotNone(self._vector(nr.pk))
        self.assertTrue(self._matches('dome', nr.pk))

    def test_queryset_update_of_full_text_refills_it(self):
        nr = self._release()
        NewsRelease.objects.filter(pk=nr.pk).update(full_text='Assays pending from the Ridge zone.')
        self.assertTrue(self._matches('ridge', nr.pk))
        self.assertFalse(self._matches('dome', nr.pk))

    def test_save_of_an_instance_without_the_vector_does_not_null_it(self):
        nr = self._release()
        # An instance built from scratch carries search_vector=None and a
        # full save() writes every column: before 0123 this left NULL.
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
