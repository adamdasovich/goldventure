"""
What the one technical-reports page (/admin/news-flags-reports, 2026-12-07)
asks of the report-flag API beyond what it already did: a submission with no
report type ("Use this" on a shortlist entry), the type the form opens on,
and the Done tab's newest-decided-first, limited list.
"""
from datetime import date, timedelta
from unittest import mock

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import Company, DocumentProcessingJob, NewsRelease, NewsReportFlag, User
from core.views.news_report_flags import default_report_type


class ReportFlagPageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='owner', email='owner@jmi.test', password='x' * 16,
                                             is_superuser=True, is_staff=True)
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.company = Company.objects.create(name='Acme Silver', status='public', ticker_symbol='ACM',
                                              exchange='TSXV', website='https://acme.com', is_active=True)
        self.n = 0

    def flag(self, title, **kw):
        self.n += 1
        nr = NewsRelease.objects.create(company=self.company, url=f'https://acme.com/news/{self.n}/',
                                        release_date=date(2026, 9, 1), release_type='other', title=title)
        return NewsReportFlag.objects.create(news_release=nr, detected_keywords=['technical report'], **kw)

    def use(self, flag, url, **extra):
        with mock.patch('core.views.news_report_flags.is_safe_url', return_value=(True, '')):
            r = self.client.post(f'/api/news-flags-reports/{flag.id}/process-report/',
                                 dict({'report_url': url, 'notes': 'From the shortlist'}, **extra), format='json')
        flag.refresh_from_db()
        return r

    def test_a_submission_with_no_type_takes_the_headlines(self):
        cases = [
            ('Acme Silver Announces Positive Preliminary Economic Assessment for Tonopah', 'pea', 'pea'),
            ('Acme Silver Announces Pre-Feasibility Study Results', 'pfs', 'ni43101'),
            ('Acme Silver Files NI 43-101 Technical Report', 'ni43101', 'ni43101'),
            # A headline that names no type is filed as the form's default.
            ('Acme Silver Provides Corporate Update', 'ni43101', 'ni43101'),
        ]
        for i, (title, report_type, job_type) in enumerate(cases):
            flag = self.flag(title)
            self.assertEqual(default_report_type(flag), report_type, title)
            r = self.use(flag, f'https://acme.com/reports/report-{i}.pdf')
            self.assertEqual(r.status_code, 201, r.content)
            self.assertEqual((flag.status, flag.report_type), ('reviewed_processed', report_type), title)
            job = DocumentProcessingJob.objects.get(id=r.data['processing_job_id'])
            self.assertEqual((job.document_type, job.status), (job_type, 'pending'), title)

    def test_a_resubmitted_failed_job_is_queued_now(self):
        # The revive resets retry_count to 0 on purpose and keeps the job's
        # first created_at; queued_at is what the GPU orchestrator's 48-hour
        # rule reads, so a months-old job is not overdue at once (2026-12-09).
        url = 'https://acme.com/reports/old.pdf'
        job = DocumentProcessingJob.objects.create(url=url, status='failed', retry_count=2,
                                                   error_message='Download failed: 503')
        long_ago = timezone.now() - timedelta(days=120)
        DocumentProcessingJob.objects.filter(pk=job.pk).update(created_at=long_ago, queued_at=long_ago)
        r = self.use(self.flag('Acme Silver Files NI 43-101 Technical Report'), url)
        self.assertEqual(r.status_code, 201, r.content)
        job.refresh_from_db()
        self.assertEqual((job.status, job.retry_count), ('pending', 0))
        self.assertLess(timezone.now() - job.queued_at, timedelta(minutes=1))
        self.assertEqual(job.created_at, long_ago)

    def test_a_type_that_is_sent_still_wins_and_a_wrong_one_is_refused(self):
        flag = self.flag('Acme Silver Announces Positive Preliminary Economic Assessment for Tonopah')
        r = self.use(flag, 'https://acme.com/reports/a.pdf', report_type='bogus')
        self.assertEqual(r.status_code, 400, r.content)
        self.assertEqual(flag.status, 'pending')
        r = self.use(flag, 'https://acme.com/reports/a.pdf', report_type='mre')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(flag.report_type, 'mre')

    def test_the_list_gives_the_type_the_form_opens_on(self):
        self.flag('Acme Silver Announces Positive Preliminary Economic Assessment for Tonopah')
        self.flag('Acme Silver Provides Corporate Update')
        rows = self.client.get('/api/news-flags-reports/?status=pending').data
        self.assertEqual(sorted(row['suggested_report_type'] for row in rows), ['ni43101', 'pea'])

    def test_reviewed_flags_come_newest_decision_first_and_limit_caps_them(self):
        now = timezone.now()
        flags = [self.flag(f'Acme Silver Files NI 43-101 Technical Report {i}') for i in range(4)]
        # Flagged in one order, decided in another.
        for flag, days_ago in zip(flags, (3, 0, 2, 1)):
            NewsReportFlag.objects.filter(id=flag.id).update(
                status='reviewed_false_positive', reviewed_at=now - timedelta(days=days_ago))
        rows = self.client.get('/api/news-flags-reports/?status=reviewed_false_positive').data
        self.assertEqual([row['id'] for row in rows], [flags[1].id, flags[3].id, flags[2].id, flags[0].id])
        rows = self.client.get('/api/news-flags-reports/?status=reviewed_false_positive&limit=2').data
        self.assertEqual([row['id'] for row in rows], [flags[1].id, flags[3].id])
        # A limit that is not a number is no limit.
        rows = self.client.get('/api/news-flags-reports/?status=reviewed_false_positive&limit=x').data
        self.assertEqual(len(rows), 4)
        # Pending flags keep the model's order: newest flag first.
        a, b = self.flag('Acme Silver Files Technical Report A'), self.flag('Acme Silver Files Technical Report B')
        rows = self.client.get('/api/news-flags-reports/?status=pending').data
        self.assertEqual([row['id'] for row in rows], [b.id, a.id])

    # -- a shortlist row whose PDF a job already holds ------------------------

    def test_a_shortlist_row_is_told_which_job_holds_its_address(self):
        done = DocumentProcessingJob.objects.create(url='https://acme.com/reports/a.pdf', status='completed',
                                                    document_type='ni43101')
        # The same address failed once before it was processed: the live row is the one named.
        DocumentProcessingJob.objects.create(url='https://acme.com/reports/a.pdf', status='failed',
                                             document_type='ni43101')
        failed = DocumentProcessingJob.objects.create(url='https://acme.com/reports/b.pdf', status='failed',
                                                      document_type='ni43101')
        shortlist = [
            {'url': 'https://acme.com/reports/a.pdf?v=3', 'score': 90},    # the site's cache-buster on the link
            {'url': 'https://acme.com/reports/b.pdf', 'score': 40},
            {'url': 'https://acme.com/reports/c.pdf', 'score': 10},
        ]
        flag = self.flag('Acme Silver Files NI 43-101 Technical Report', candidates=shortlist,
                         hunt_status='found')
        rows = self.client.get('/api/news-flags-reports/?status=pending').data
        row = next(r for r in rows if r['id'] == flag.id)
        self.assertEqual([c.get('on_file') for c in row['candidates']],
                         [{'job_id': done.id, 'status': 'completed'},
                          {'job_id': failed.id, 'status': 'failed'}, None])
        # The stored shortlist is not written to.
        flag.refresh_from_db()
        self.assertEqual(flag.candidates, shortlist)
        # "Use this" on the first row does what the row said: the flag closes
        # on that job and nothing new is queued.
        r = self.use(flag, 'https://acme.com/reports/a.pdf?v=3')
        self.assertEqual((r.status_code, r.data['processing_job_id'], r.data['job_created']),
                         (201, done.id, False), r.content)
        self.assertEqual(DocumentProcessingJob.objects.count(), 3)
        # A decided flag's shortlist is listed as stored.
        row = self.client.get('/api/news-flags-reports/?status=reviewed_processed').data[0]
        self.assertTrue(all('on_file' not in c for c in row['candidates']))

    def test_a_card_is_told_which_rows_the_hunt_doubts(self):
        shortlist = [
            # The release itself as a PDF: scored first, linked from the announcement.
            {'url': 'https://acme.com/NR-Acme-Files-NI-43-101-Technical-Report.pdf', 'text': 'PRESS RELEASE ON PDF',
             'score': 90, 'is_negative': True, 'vintage_blocked': False, 'newest_date': '2026-09-01'},
            {'url': 'https://acme.com/reports/Tonopah-NI-43-101-Technical-Report.pdf', 'text': 'Technical Report',
             'score': 60, 'is_negative': False, 'vintage_blocked': False, 'newest_date': '', 'size_mb': 14.2},
            {'url': 'https://acme.com/reports/2021-technical-report.pdf', 'text': 'Technical Report 2021',
             'score': 40, 'is_negative': False, 'vintage_blocked': True, 'newest_date': '2021-12-31'},
            {'url': 'https://acme.com/acme_files_ni-43-101_technical_report.pdf', 'text': 'View PDF',
             'score': 50, 'is_negative': False, 'vintage_blocked': False, 'newest_date': '', 'size_mb': 0.3},
            {'url': 'https://acme.com/Annual-Information-Form-2026.pdf', 'text': 'Annual Information Form',
             'score': 15, 'is_negative': False, 'vintage_blocked': False, 'newest_date': ''},
        ]
        flag = self.flag('Acme Silver Files NI 43-101 Technical Report', candidates=shortlist,
                         hunt_status='found')
        rows = self.client.get('/api/news-flags-reports/?status=pending').data
        row = next(r for r in rows if r['id'] == flag.id)
        self.assertEqual([c.get('doubt') for c in row['candidates']],
                         ['news', None, 'older', 'small', 'unnamed'])
        # Nothing is written to the stored shortlist, and a decided flag's is listed as stored.
        flag.refresh_from_db()
        self.assertEqual(flag.candidates, shortlist)
        self.use(flag, shortlist[1]['url'])
        row = self.client.get('/api/news-flags-reports/?status=reviewed_processed').data[0]
        self.assertTrue(all('doubt' not in c for c in row['candidates']))

    def test_a_card_is_told_which_rows_the_gpu_would_refuse(self):
        shortlist = [
            # Oreterra's row of 2026-12-07: a Google Drive viewer page.
            {'url': 'https://drive.google.com/file/d/10-zlWbxO3s2heCRY371pntKxBqTMHC7C/view?usp=sharing',
             'text': 'Trek - NI 43-101 Technical Report', 'score': 40, 'is_pdf': False, 'jev_pick': True},
            # The company's own site: fetched, with or without ".pdf".
            {'url': 'https://acme.com/reports/Tonopah-NI-43-101-Technical-Report.pdf', 'text': 'Technical Report',
             'score': 60},
            {'url': 'https://www.acme.com/download?file=technical-report', 'text': 'Technical Report', 'score': 30},
            # Another site's PDF, and its page.
            {'url': 'https://consultant.com/files/NI-43-101.pdf', 'text': 'Technical Report', 'score': 20},
            {'url': 'https://consultant.com/reports/ni-43-101', 'text': 'Technical Report', 'score': 10},
        ]
        flag = self.flag('Acme Silver Files NI 43-101 Technical Report', candidates=shortlist,
                         hunt_status='found')
        rows = self.client.get('/api/news-flags-reports/?status=pending').data
        row = next(r for r in rows if r['id'] == flag.id)
        self.assertEqual([c.get('unfetchable') for c in row['candidates']], [True, None, None, None, True])
        flag.refresh_from_db()
        self.assertEqual(flag.candidates, shortlist)
        # A decided flag's shortlist is listed as stored.
        self.use(flag, shortlist[1]['url'])
        row = self.client.get('/api/news-flags-reports/?status=reviewed_processed').data[0]
        self.assertTrue(all('unfetchable' not in c for c in row['candidates']))

    # -- a flag closed on a job that will never deliver ----------------------

    def closed(self, job_status, error='', candidates=None):
        """A flag closed on a job in `job_status` (None: the job row is gone)."""
        flag = self.flag('Acme Silver Files NI 43-101 Technical Report',
                         candidates=candidates or [], hunt_status='auto_queued')
        url = f'https://acme.com/reports/{flag.id}.pdf'
        job = None
        if job_status:
            job = DocumentProcessingJob.objects.create(url=url, status=job_status, document_type='ni43101',
                                                       company_name='Acme Silver', error_message=error)
        flag.mark_as_processed(reviewer=self.user, job=job, report_url=url, report_type='ni43101',
                               notes='Submitted for docling processing from news flag')
        return flag, job

    def reopen(self, flag, client=None):
        r = (client or self.client).post(f'/api/news-flags-reports/{flag.id}/reopen/', {}, format='json')
        flag.refresh_from_db()
        return r

    def test_a_flag_closed_on_a_failed_job_is_reopened_with_its_shortlist(self):
        shortlist = [{'url': 'https://acme.com/reports/a.pdf', 'score': 80}]
        flag, job = self.closed('failed', error='Download failed after 3 attempts:\n certificate has expired',
                                candidates=shortlist)
        r = self.reopen(flag)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data, {'message': 'Flag reopened', 'flag_id': flag.id, 'hunt_status': 'found'})
        self.assertEqual((flag.status, flag.hunt_status, flag.processing_job_id, flag.report_url,
                          flag.report_type, flag.reviewed_by_id, flag.reviewed_at),
                         ('pending', 'found', None, '', '', None, None))
        self.assertEqual(flag.candidates, shortlist)
        # The earlier note stays; what the job said is added under it, on one line.
        self.assertTrue(flag.review_notes.startswith('Submitted for docling processing from news flag\n['),
                        flag.review_notes)
        self.assertTrue(flag.review_notes.endswith(
            f'Reopened by owner: job {job.id} failed (Download failed after 3 attempts: certificate has expired).'),
            flag.review_notes)
        # The job is left as it failed: the hunt's failed-job check reads it.
        job.refresh_from_db()
        self.assertEqual(job.status, 'failed')
        # It is a pending flag again: listed, and a second reopen is refused.
        self.assertIn(flag.id, [row['id'] for row in self.client.get('/api/news-flags-reports/').data])
        self.assertEqual(self.reopen(flag).status_code, 400)

    def test_cancelled_and_missing_jobs_reopen_too_and_no_shortlist_reads_not_found(self):
        cancelled, _ = self.closed('cancelled')
        gone, _ = self.closed(None)
        for flag in (cancelled, gone):
            r = self.reopen(flag)
            self.assertEqual(r.status_code, 200, r.content)
            self.assertEqual((flag.status, flag.hunt_status), ('pending', 'not_found'))
        self.assertIn('the job it closed on is no longer on file', gone.review_notes)

    def test_cancel_keeps_the_notes_and_says_who_queued_the_job(self):
        # 2026-12-07: Cancel wrote "Auto-queued document rejected by ..." over
        # the notes of flags the owner had queued himself from a card.
        def cancel(job, reason=''):
            r = self.client.post(f'/api/document-queue/{job.id}/cancel/', {'reason': reason}, format='json')
            self.assertEqual(r.status_code, 200, r.content)

        mine, mine_job = self.closed('pending')                  # mark_as_processed(reviewer=self.user)
        cancel(mine_job, 'wrong version')
        hunted, hunted_job = self.closed('pending')
        NewsReportFlag.objects.filter(pk=hunted.pk).update(reviewed_by=None)
        cancel(hunted_job)
        for flag in (mine, hunted):
            flag.refresh_from_db()
            self.assertEqual((flag.status, flag.processing_job_id, flag.reviewed_by_id), ('pending', None, None))
            lines = flag.review_notes.split('\n')
            self.assertEqual(lines[0], 'Submitted for docling processing from news flag')
            self.assertNotIn('Auto-queued document rejected', flag.review_notes)
        self.assertIn(f'Job {mine_job.id} (https://acme.com/reports/{mine.id}.pdf), queued by owner, '
                      f'cancelled by owner: wrong version. Returned to review with its shortlist.',
                      mine.review_notes)
        self.assertIn(f'Job {hunted_job.id} (https://acme.com/reports/{hunted.id}.pdf), queued by the report '
                      f'hunt, cancelled by owner. Returned to review with its shortlist.', hunted.review_notes)

    def test_a_job_that_ran_or_may_still_run_is_not_reopened(self):
        for job_status, words in (('completed', 'audit_technical_corpus'),
                                  ('pending', 'Cancel it on the Queue tab'),
                                  ('processing', 'Cancel it on the Queue tab')):
            flag, job = self.closed(job_status)
            r = self.reopen(flag)
            self.assertEqual(r.status_code, 400, r.content)
            self.assertIn(words, r.data['error'])
            self.assertEqual((flag.status, flag.processing_job_id), ('reviewed_processed', job.id))

    def test_only_a_closed_flag_and_only_a_superuser(self):
        pending = self.flag('Acme Silver Files NI 43-101 Technical Report')
        self.assertEqual(self.reopen(pending).status_code, 400)
        dismissed = self.flag('Acme Silver Provides Corporate Update', status='reviewed_false_positive')
        self.assertEqual(self.reopen(dismissed).status_code, 400)
        self.assertEqual(self.client.post('/api/news-flags-reports/999999/reopen/').status_code, 404)
        flag, job = self.closed('failed')
        reader = User.objects.create_user(username='reader', email='reader@jmi.test', password='x' * 16)
        other = APIClient()
        other.force_authenticate(reader)
        self.assertEqual(self.reopen(flag, other).status_code, 403)
        self.assertEqual((flag.status, flag.processing_job_id), ('reviewed_processed', job.id))

    def test_the_list_can_be_asked_for_the_flags_a_reopen_accepts(self):
        failed, _ = self.closed('failed')
        cancelled, _ = self.closed('cancelled')
        gone, _ = self.closed(None)
        self.closed('completed')
        self.closed('pending')
        self.flag('Acme Silver Files NI 43-101 Technical Report')            # pending flag
        rows = self.client.get('/api/news-flags-reports/?status=reviewed_processed&job=failed').data
        self.assertEqual(sorted(row['id'] for row in rows), sorted([failed.id, cancelled.id, gone.id]))
        self.assertEqual(len(self.client.get('/api/news-flags-reports/?status=reviewed_processed').data), 5)
