"""
Report PDFs uploaded from the reviewer's computer (core/report_uploads.py and
the process-report action): what is refused, that the same file is one job,
and what the cleanup removes.
"""
import os
import shutil
import tempfile
from datetime import date, timedelta
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core import report_uploads
from core.models import Company, DocumentProcessingJob, NewsRelease, NewsReportFlag, User

PDF = b'%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< >>\n%%EOF\n'


def _pdf(name='Tonopah West PEA 2026.pdf', body=PDF):
    return SimpleUploadedFile(name, body, content_type='application/pdf')


class ReportUploadTests(TestCase):
    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        settings_override = override_settings(MEDIA_ROOT=self.media, SITE_URL='https://jmi.test')
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        self.user = User.objects.create_user(username='owner', email='owner@jmi.test', password='x' * 16,
                                             is_superuser=True, is_staff=True)
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.company = Company.objects.create(name='Acme Silver', status='public', ticker_symbol='ACM',
                                              exchange='TSXV', website='https://acme.com', is_active=True)

    def flag(self, slug):
        nr = NewsRelease.objects.create(company=self.company, url=f'https://acme.com/news/{slug}/',
                                        release_date=date(2026, 9, 1), release_type='other',
                                        title=f'Acme Silver Files Updated PEA ({slug})')
        return NewsReportFlag.objects.create(news_release=nr, detected_keywords=['pea'])

    def submit(self, flag, upload):
        return self.client.post(f'/api/news-flags-reports/{flag.id}/process-report/',
                                {'report_file': upload, 'report_type': 'pea', 'notes': 'from my laptop'},
                                format='multipart')

    def stored(self):
        return sorted(os.path.join(root, f).replace(self.media, '').replace(os.sep, '/')
                      for root, _, files in os.walk(self.media) for f in files)

    def test_the_same_file_uploaded_for_two_flags_is_one_file_and_one_job(self):
        first, second = self.flag('announced'), self.flag('filed')
        r1 = self.submit(first, _pdf())
        r2 = self.submit(second, _pdf(name='TonopahWest (1).pdf'))   # the browser's second download
        self.assertEqual((r1.status_code, r2.status_code), (201, 201), (r1.content, r2.content))
        self.assertEqual(r1.data['processing_job_id'], r2.data['processing_job_id'])
        self.assertEqual(DocumentProcessingJob.objects.count(), 1)
        self.assertEqual(len(self.stored()), 1)
        job = DocumentProcessingJob.objects.get()
        self.assertTrue(job.url.startswith('https://jmi.test/media/report_uploads/'), job.url)
        self.assertTrue(job.url.endswith('/Tonopah_West_PEA_2026.pdf'), job.url)
        first.refresh_from_db()
        self.assertEqual((first.status, first.report_url), ('reviewed_processed', job.url))

    def test_what_is_refused(self):
        flag = self.flag('announced')
        cases = [
            (_pdf(name='report.docx'), 'report_file must be a PDF'),
            (_pdf(body=b'<html>not a pdf</html>'), 'report_file must be a PDF'),
            (_pdf(body=PDF[:40]), 'not a complete PDF'),               # a download cut short
        ]
        for upload, message in cases:
            r = self.submit(flag, upload)
            self.assertEqual(r.status_code, 400, r.content)
            self.assertIn(message, r.data['error'])
        with mock.patch.object(report_uploads, 'MAX_UPLOAD_BYTES', 32):
            r = self.submit(flag, _pdf())
        self.assertEqual(r.status_code, 400)
        self.assertIn('over the', r.data['error'])
        flag.refresh_from_db()
        self.assertEqual((flag.status, self.stored(), DocumentProcessingJob.objects.count()), ('pending', [], 0))

    def test_a_file_stored_for_a_flag_reviewed_meanwhile_is_removed(self):
        flag = self.flag('announced')
        NewsReportFlag.objects.filter(id=flag.id).update(status='reviewed_false_positive')
        flag.status = 'pending'   # the view's first read saw it pending
        with mock.patch('core.views.news_report_flags.NewsReportFlagViewSet.get_object', return_value=flag):
            r = self.submit(flag, _pdf())
        self.assertEqual(r.status_code, 409, r.content)
        self.assertEqual(self.stored(), [])

    def test_the_cleanup_removes_only_what_nothing_will_use(self):
        now = timezone.now()
        paths = {}
        for name in ('orphan', 'fresh', 'dead', 'retried', 'done'):
            paths[name], url, created = report_uploads.store(_pdf(name=f'{name}.pdf', body=PDF + name.encode()))
            self.assertTrue(created)
            status = {'dead': 'failed', 'retried': 'failed', 'done': 'completed'}.get(name)
            if status:
                DocumentProcessingJob.objects.create(url=url, status=status, document_type='pea')
        DocumentProcessingJob.objects.filter(status__in=['failed', 'completed']).update(
            created_at=now - timedelta(days=30))
        # 'retried' was resubmitted yesterday on a second job.
        DocumentProcessingJob.objects.create(url=report_uploads.url_for(paths['retried']), status='pending',
                                             document_type='pea')
        old = (now - timedelta(days=2)).timestamp()
        os.utime(os.path.join(self.media, paths['orphan']), (old, old))

        removed = report_uploads.purge_orphans(now)
        self.assertEqual(sorted(removed), sorted([paths['orphan'], paths['dead']]))
        self.assertEqual(len(self.stored()), 3)
        self.assertEqual(report_uploads.purge_orphans(now), [])
