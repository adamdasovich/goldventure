"""Release date flags (core/release_date_flags.py, 2026-11-28).

A stored date and the dateline of the release's own text on the same day of
the year in different years is flagged for a person, never changed by
itself: Targa's and Kuya's history crawls stored releases of 2023 under
this year, and Nuvau's January 2026 release is datelined "2025".
"""
from datetime import date
from unittest import mock

from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.test import RequestFactory, SimpleTestCase, TestCase

from core.models import Company, NewsRelease, ReleaseDateFlag
from core.release_date_flags import check_release, scan, year_mismatch

BODY = ("Targa Exploration Drills 12 m of 4.1 g/t Au at Coyote\n"
        "Vancouver, British Columbia (October 26, 2023) - Targa Exploration Corp. is pleased to report... " * 3)


class YearMismatchTests(SimpleTestCase):
    def test_the_signature(self):
        self.assertTrue(year_mismatch(date(2026, 10, 26), date(2023, 10, 26)))
        self.assertTrue(year_mismatch(date(2026, 10, 26), date(2023, 10, 28)))   # a listing day off by two
        self.assertFalse(year_mismatch(date(2026, 10, 26), date(2026, 10, 25)))  # same year: a day's slip
        self.assertFalse(year_mismatch(date(2026, 10, 26), date(2023, 4, 2)))    # another day of the year
        self.assertFalse(year_mismatch(date(2026, 10, 26), None))

    def test_a_leap_day(self):
        self.assertTrue(year_mismatch(date(2025, 2, 28), date(2024, 2, 29)))


class FlagTests(TestCase):
    def setUp(self):
        self.co = Company.objects.create(name='Targa Exploration Corp.', ticker_symbol='TEX', exchange='cse')
        self.rel = NewsRelease.objects.create(company=self.co, title='Targa Exploration Drills 12 m of 4.1 g/t Au at Coyote',
                                              url='https://targaexploration.com/news/coyote-drills',
                                              release_date=date(2026, 10, 26), full_text=BODY)

    def test_flagged_once_and_never_changed(self):
        self.assertEqual(check_release(self.rel), 'flagged')
        self.assertEqual(check_release(self.rel), 'exists')
        flag = ReleaseDateFlag.objects.get(release=self.rel)
        self.assertEqual((flag.stored_date, flag.dateline_date, flag.status), (date(2026, 10, 26), date(2023, 10, 26), 'open'))
        self.rel.refresh_from_db()
        self.assertEqual(self.rel.release_date, date(2026, 10, 26))

    def test_a_dateline_of_the_stored_year_is_not_flagged(self):
        self.rel.release_date = date(2023, 10, 26)
        self.assertIsNone(check_release(self.rel))

    def test_scan_dry_run_then_apply(self):
        qs = NewsRelease.objects.filter(company=self.co)
        self.assertEqual(len(scan(qs)['found']), 1)
        self.assertFalse(ReleaseDateFlag.objects.exists())
        self.assertEqual(scan(qs, apply=True)['flagged'], 1)
        self.assertEqual(scan(qs, apply=True)['flagged'], 0)

    def test_the_admin_sets_the_date_or_dismisses(self):
        from core.admin import ReleaseDateFlagAdmin
        check_release(self.rel)
        admin = ReleaseDateFlagAdmin(ReleaseDateFlag, AdminSite())
        request = RequestFactory().post('/')
        request.user = get_user_model().objects.create_superuser('ed', 'ed@example.com', 'x' * 14)
        with mock.patch.object(admin, 'message_user'), \
                mock.patch('core.frontend_cache.revalidate', return_value={'ok': True}) as revalidate:
            admin.set_to_dateline(request, ReleaseDateFlag.objects.all())
        self.rel.refresh_from_db()
        self.assertEqual(self.rel.release_date, date(2023, 10, 26))
        self.assertEqual(ReleaseDateFlag.objects.get().status, 'applied')
        revalidate.assert_called_once()
        # a settled flag is not opened again by the next fetch
        self.assertEqual(check_release(self.rel), None)

    def test_a_check_that_fails_does_not_raise(self):
        with mock.patch('core.release_date_flags.dates_of', side_effect=RuntimeError('boom')):
            self.assertIsNone(check_release(self.rel))
