"""The release admin's "Not a release" action (2026-12-04): an editor's verdict
through news_bodies.reject_by_hand, from the release list. Rows tied to a
financing flag or round are left alone; the rows are backed up first."""

import tempfile
from pathlib import Path
from datetime import date
from unittest import mock

from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.test import RequestFactory, TestCase

from core.models import Company, Financing, NewsRelease, NewsReleaseFlag
from core.news_summaries import EDITOR_REJECTED_MARK


class NotAReleaseActionTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Acme Gold Corp.', website='https://acme.test/', is_active=True)
        day = date(2026, 11, 28)

        def row(title, slug, **kw):
            return NewsRelease.objects.create(company=self.company, title=title, release_type='other',
                                              release_date=day, url=f'https://acme.test/{slug}/',
                                              full_text='Some text ' * 50, body_status='stored', **kw)
        self.letter = row("Investor's Brief - November 2026", 'newsletter/investors-brief-november-2026')
        self.flagged = row('Acme Gold Announces Private Placement', 'news/acme-placement')
        NewsReleaseFlag.objects.create(news_release=self.flagged, detected_keywords=['private placement'])
        self.funded = row('Acme Gold Closes Private Placement', 'news/acme-closes')
        Financing.objects.create(company=self.company, financing_type='private_placement', status='closed',
                                 amount_raised_usd=1000000, announced_date=day, press_release_url=self.funded.url)
        self.request = RequestFactory().post('/')
        self.request.user = get_user_model().objects.create_superuser('ed', 'ed@example.com', 'x' * 14)
        self.request.session = {}
        self.request._messages = FallbackStorage(self.request)

    def run_action(self, rows):
        from core.admin import NewsReleaseAdmin
        admin = NewsReleaseAdmin(NewsRelease, AdminSite())
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch('core.management.commands._release_backup.default_backup_dir', return_value=Path(tmp)), \
                mock.patch('core.frontend_cache.revalidate_companies', return_value={'ok': True}) as drop, \
                self.captureOnCommitCallbacks(execute=True):
            admin.mark_not_a_release(self.request, NewsRelease.objects.filter(id__in=[r.id for r in rows]))
            import os
            backups = os.listdir(tmp)
        return drop, backups, [str(m) for m in self.request._messages]

    def test_it_rejects_the_row_and_keeps_it(self):
        drop, backups, notes = self.run_action([self.letter])
        self.letter.refresh_from_db()
        self.assertEqual((self.letter.body_status, self.letter.summary_model, self.letter.full_text),
                         ('rejected', EDITOR_REJECTED_MARK, ''))
        self.assertTrue(NewsRelease.objects.filter(id=self.letter.id).exists())
        self.assertEqual(len(backups), 1)
        self.assertTrue(backups[0].startswith('admin_not_a_release-'))
        drop.assert_called_once_with({self.company.id})
        self.assertIn('1 row(s) marked not a release.', notes)

    def test_rows_tied_to_a_financing_are_left(self):
        drop, backups, notes = self.run_action([self.letter, self.flagged, self.funded])
        for r in (self.flagged, self.funded):
            r.refresh_from_db()
            self.assertEqual(r.body_status, 'stored')
            self.assertTrue(r.full_text)
        self.letter.refresh_from_db()
        self.assertEqual(self.letter.body_status, 'rejected')
        self.assertTrue(any(f'R{self.flagged.id}' in n and f'R{self.funded.id}' in n for n in notes), notes)

    def test_a_row_already_marked_is_not_touched_again(self):
        self.run_action([self.letter])
        drop, backups, notes = self.run_action([self.letter])
        self.assertEqual(backups, [])
        drop.assert_not_called()
        self.assertIn('1 row(s) were already marked.', notes)
