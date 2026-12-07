"""
Review 3 of the report-pick approval flow (core/report_queue.py, the hunt,
the flag views and the backlog/replay commands): findings C2, E-2, A5, M2,
M17, E-5, S3, D7, M4, B3, R2 and M15.

Same fixture shape as tests_jev_approval (copied, not imported, so the two
files stay independent): core.jev.ask, the crawl, HEAD, DNS and mail are
mocked; no test needs a TYPESAFE_API_KEY or the network.
"""
import io
import json
from datetime import date, timedelta
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.core.management import call_command
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from core import jev, notifications, report_hunt_digest, report_queue
from core.models import Company, DocumentProcessingJob, NewsRelease, NewsReportFlag, Project, User
from core.views.news_report_flags import NewsReportFlagViewSet
from mcp_servers import report_hunter as rh


def _jev(**overrides):
    conf = dict(settings.JEV)
    conf.update({'ENABLED': True, 'REPORT_PICK_ENABLED': True, 'REPORT_PICK_MIN_CONFIDENCE': 0.70,
                 'REPORT_PICK_REQUIRE_APPROVAL': True})
    conf.update(overrides)
    return override_settings(TYPESAFE_API_KEY='test-key', JEV=conf)


def _response(choice, confidence):
    return SimpleNamespace(
        answers={'pick': SimpleNamespace(choice=choice, confidence=confidence,
                                         probabilities={choice: confidence, 'none': round(1 - confidence, 2)})},
        model='typesafe/jev-test', usage=SimpleNamespace(input_tokens=1500))


def _picks(filename, confidence):
    """A mocked jev.ask that picks the option whose file is `filename`."""
    def ask(state, questions, purpose=''):
        key = next(k for k, v in state['candidates'].items() if v['file'] == filename)
        return _response(key, confidence)
    return ask


def _offers(offered):
    """A mocked jev.ask that records what it was shown and picks nothing."""
    def ask(state, questions, purpose=''):
        offered.extend(v['url'] for v in state['candidates'].values())
        return _response('none', 0.9)
    return ask


# A PEA results release whose report file says "Technical Report", not "PEA":
# the regex type gate refuses it, so only Jev can pick it.
REPORT_FILE = 'Rio-Blanco-Technical-Report-2026.pdf'
PEA_FILE = 'Rio-Blanco-PEA-2026.pdf'
RELEASE = date(2026, 8, 10)


def _urls(domain):
    return {
        'news': f'https://{domain}/news/rio-blanco-pea/',
        'project': f'https://{domain}/projects/rio-blanco/',
        'report': f'https://{domain}/wp-content/uploads/2026/08/{REPORT_FILE}',
        'pea': f'https://{domain}/wp-content/uploads/2026/08/{PEA_FILE}',
        'deck': f'https://{domain}/wp-content/uploads/2026/08/Corporate-Presentation.pdf',
    }


def _raw(domain, regex_pick=False):
    u = _urls(domain)
    if regex_pick:
        return [{'url': u['pea'], 'text': 'Rio Blanco PEA', 'is_pdf': True, 'source_page': u['news']}]
    return [
        {'url': u['deck'], 'text': 'Corporate presentation', 'is_pdf': True, 'source_page': u['news']},
        {'url': u['report'], 'text': 'Technical Report', 'is_pdf': True, 'source_page': u['project']},
    ]


def _size(url):
    if url.endswith('Corporate-Presentation.pdf'):
        return 6.0
    return 14.2


class _Fixture:
    def setUp(self):
        jev.reset_client()

    def make_flag(self, name='Acme Gold', domain='acme.com', release=RELEASE, **kw):
        company = Company.objects.create(name=name, status='public', ticker_symbol=name[:3].upper(),
                                         exchange='TSXV', website=f'https://{domain}', is_active=True)
        Project.objects.create(company=company, name='Rio Blanco Project', country='Chile',
                               primary_commodity='gold')
        nr = NewsRelease.objects.create(
            company=company, url=_urls(domain)['news'], release_date=release, release_type='other',
            title=f'{name} Announces Positive Preliminary Economic Assessment for the Rio Blanco Project')
        return NewsReportFlag.objects.create(news_release=nr, detected_keywords=['pea'], **kw)

    def hunt(self, response=None, flag_ids=None, regex_pick=False, deliver=None, raw=None,
             patches=(), **jev_overrides):
        """One hunt with the crawl, HEAD, DNS, Jev and mail mocked."""
        async def gather(website, targets):
            domain = website.split('//', 1)[-1]
            return {t.flag_id: [dict(c) for c in (raw or _raw(domain, regex_pick))] for t in targets}

        ask_kw = {'side_effect': response} if callable(response) else {'return_value': response}
        deliver = deliver or mock.Mock(return_value=True)
        from core.tasks import hunt_technical_reports_task
        with _jev(**jev_overrides), \
                mock.patch.object(rh, 'gather_company_candidates', mock.AsyncMock(side_effect=gather)) as crawl, \
                mock.patch.object(rh, 'is_safe_candidate_url', return_value=True), \
                mock.patch.object(rh, 'head_size_mb', side_effect=_size), \
                mock.patch('core.security_utils.is_safe_url', return_value=(True, '')), \
                mock.patch('core.jev.ask', **ask_kw) as ask, \
                mock.patch.object(notifications, '_deliver', deliver):
            for p in patches:
                p.start()
            try:
                stats = hunt_technical_reports_task(flag_ids=flag_ids)
            finally:
                for p in patches:
                    p.stop()
        return SimpleNamespace(stats=stats, ask=ask, crawl=crawl, deliver=deliver)

    def held(self, **kw):
        """A flag the hunt left awaiting approval on Jev's pick of the report."""
        flag = self.make_flag(**kw)
        self.hunt(_picks(REPORT_FILE, 0.93), flag_ids=[flag.id])
        flag.refresh_from_db()
        self.assertEqual(flag.hunt_status, 'awaiting_approval')
        return flag

    @staticmethod
    def pick_of(flag):
        return next(c for c in flag.candidates if c.get('jev_pick'))

    def client_for(self, superuser=True, name=None):
        name = name or ('owner' if superuser else 'reader')
        user = User.objects.filter(username=name).first() or User.objects.create_user(
            username=name, email=f'{name}@jmi.test', password='x' * 16,
            is_superuser=superuser, is_staff=superuser)
        client = APIClient()
        client.force_authenticate(user)
        return client, user

    def approve(self, flag, superuser=True, process_now=False, name=None):
        client, user = self.client_for(superuser, name)
        body = {'process_now': True} if process_now else {}
        with _jev(), mock.patch.object(rh, 'head_size_mb') as head:
            r = client.post(f'/api/news-flags-reports/{flag.id}/approve-pick/', body, format='json')
        head.assert_not_called()  # approval re-checks from the stored fields, no request
        flag.refresh_from_db()
        return r, user

    def reject(self, flag, reason='', superuser=True):
        client, user = self.client_for(superuser)
        with _jev():
            r = client.post(f'/api/news-flags-reports/{flag.id}/reject-pick/', {'reason': reason},
                            format='json')
        flag.refresh_from_db()
        return r, user

    def submit(self, flag, url, report_type='pea', notes='by hand'):
        client, user = self.client_for()
        with mock.patch('core.views.news_report_flags.is_safe_url', return_value=(True, '')):
            r = client.post(f'/api/news-flags-reports/{flag.id}/process-report/',
                            {'report_url': url, 'report_type': report_type, 'notes': notes}, format='json')
        flag.refresh_from_db()
        return r, user

    def dismiss(self, flag, notes='not a report'):
        client, user = self.client_for()
        r = client.post(f'/api/news-flags-reports/{flag.id}/dismiss/', {'notes': notes}, format='json')
        flag.refresh_from_db()
        return r, user


# ---------------------------------------------------------------------------
# M15: approve defers to the nightly hunt; process_now queues at once
# ---------------------------------------------------------------------------

@override_settings(ADMIN_EMAIL='ops@jmi.test')
class M15ApprovalDefersTests(_Fixture, TestCase):

    def test_M15_approve_default_defers_and_the_nightly_hunt_queues_it(self):
        held = self.held()
        r, user = self.approve(held)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data, {'message': "Pick approved; it will be queued with tonight's hunt",
                                  'flag_id': held.id, 'hunt_status': 'approved',
                                  'report_url': _urls('acme.com')['report']})
        self.assertEqual((held.status, held.hunt_status, held.next_hunt_at), ('pending', 'approved', None))
        self.assertFalse(DocumentProcessingJob.objects.exists())
        pick = self.pick_of(held)
        self.assertEqual((pick['jev_verdict'], pick['approved_by']), ('approved', 'owner'))
        self.assertIn(f"Approved by {user.username}; queued with the next nightly hunt (04:00 ET). "
                      f"Use 'Process now' on /admin/news-flags-reports", held.review_notes)
        self.assertIs(report_queue.held_pick(held), next(c for c in held.candidates if c.get('jev_pick')))

        # Never re-hunted while approved.
        run = self.hunt(_picks(REPORT_FILE, 0.99), flag_ids=[held.id])
        run.crawl.assert_not_called()
        self.assertEqual(run.stats['considered'], 0)

        # The scheduled sweep queues it before crawling anything.
        run = self.hunt(_picks(REPORT_FILE, 0.99))
        held.refresh_from_db()
        run.crawl.assert_not_called()
        self.assertEqual((run.stats['approved_queued'], run.stats['approved_bounced']), (1, 0))
        self.assertEqual((held.status, held.hunt_status), ('reviewed_processed', 'auto_queued'))
        self.assertEqual(held.reviewed_by, user)
        job = held.processing_job
        self.assertEqual((job.url, job.status, job.document_type), (_urls('acme.com')['report'], 'pending', 'pea'))
        self.assertTrue(held.review_notes.endswith('Approved by owner, queued by the nightly hunt.'),
                        held.review_notes)
        self.assertEqual(self.pick_of(held)['jev_verdict'], 'queued')
        run.deliver.assert_called_once()
        subject, text = run.deliver.call_args.args[:2]
        self.assertIn('1 approved and queued', subject)
        self.assertIn('APPROVED PICKS QUEUED TONIGHT (1)', text)
        self.assertIn(f'#{held.id} Acme Gold', text)
        self.assertIn(f'Approved by owner. Job {job.id}: new, pending for the GPU.', text)
        self.assertIn('JEV PICK: confidence 0.93', text)
        self.assertIn('approved_queued 1', text)

    def test_M15_process_now_queues_at_once(self):
        held = self.held()
        r, user = self.approve(held, process_now=True)
        self.assertEqual(r.status_code, 201, r.content)
        self.assertTrue(r.data['job_created'])
        self.assertEqual((held.status, held.hunt_status), ('reviewed_processed', 'auto_queued'))
        self.assertEqual(held.processing_job.status, 'pending')
        self.assertEqual(held.reviewed_by, user)
        self.assertTrue(held.review_notes.endswith('Approved by owner.'), held.review_notes)
        pick = self.pick_of(held)
        self.assertEqual((pick['jev_verdict'], pick['approved_by']), ('queued', 'owner'))

    def test_M15_an_approved_flag_is_queued_at_once_on_a_second_approve(self):
        held = self.held()
        self.assertEqual(self.approve(held)[0].status_code, 200)
        r, _ = self.approve(held, name='second')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(held.status, 'reviewed_processed')
        self.assertEqual(held.reviewed_by.username, 'second')
        self.assertTrue(held.review_notes.endswith('Approved by owner, queued now by second.'), held.review_notes)
        self.assertEqual(self.pick_of(held)['approved_by'], 'owner')
        self.assertEqual(self.approve(held)[0].status_code, 400)

    def test_M15_reject_unapproves(self):
        held = self.held()
        self.assertEqual(self.approve(held)[0].status_code, 200)
        r, _ = self.reject(held, reason='wrong report')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((held.status, held.hunt_status), ('pending', 'found'))
        self.assertTrue(self.pick_of(held)['approval_rejected'])
        run = self.hunt(_picks(REPORT_FILE, 0.99))
        self.assertEqual(run.stats['approved_queued'], 0)
        self.assertFalse(DocumentProcessingJob.objects.exists())

    def test_M15_a_conflict_at_night_sends_the_flag_back_to_awaiting_approval(self):
        held = self.held()
        self.assertEqual(self.approve(held)[0].status_code, 200)
        # A job for the URL failed since the approval.
        DocumentProcessingJob.objects.create(url=_urls('acme.com')['report'], status='failed',
                                             error_message='docling crashed')
        run = self.hunt(_picks(REPORT_FILE, 0.99))
        held.refresh_from_db()
        self.assertEqual((run.stats['approved_queued'], run.stats['approved_bounced']), (0, 1))
        self.assertEqual((held.status, held.hunt_status), ('pending', 'awaiting_approval'))
        self.assertEqual(self.pick_of(held)['jev_verdict'], 'awaiting approval')
        self.assertIn('The nightly hunt did not queue the pick approved by owner: existing job',
                      held.review_notes)
        self.assertIn('is failed', held.review_notes)
        # ... and the digest lists it as still waiting.
        subject, text = run.deliver.call_args.args[:2]
        self.assertIn('1 still waiting', subject)
        self.assertIn('STILL AWAITING YOUR APPROVAL (1)', text)

    def test_M15_a_conflict_at_approval_is_reported_at_once(self):
        held = self.held()
        DocumentProcessingJob.objects.create(url=_urls('acme.com')['report'], status='failed')
        r, _ = self.approve(held)
        self.assertEqual(r.status_code, 409)
        self.assertIn('is failed', r.data['error'])
        self.assertEqual(held.hunt_status, 'awaiting_approval')

    def test_M15_approved_flags_are_excluded_by_the_backlog_and_replay(self):
        held = self.held()
        self.assertEqual(self.approve(held)[0].status_code, 200)
        out = io.StringIO()
        call_command('report_hunt_backlog', '--apply', stdout=out)
        held.refresh_from_db()
        self.assertEqual(held.hunt_status, 'approved')
        self.assertIn('Nothing to reopen.', out.getvalue())
        out = io.StringIO()
        with _jev(), mock.patch('core.jev.ask') as ask:
            call_command('jev_report_pick_replay', '--include-found', stdout=out)
        ask.assert_not_called()


# ---------------------------------------------------------------------------
# C2 / E-2: duplicate job rows, concurrent creation
# ---------------------------------------------------------------------------

class C2DuplicateJobRowsTests(_Fixture, TestCase):

    def test_C2_duplicate_job_rows_no_longer_500_and_the_live_row_wins(self):
        url = _urls('acme.com')['report']
        cancelled = DocumentProcessingJob.objects.create(url=url, status='cancelled')
        live = DocumentProcessingJob.objects.create(url=url, status='completed')
        failed = DocumentProcessingJob.objects.create(url=url, status='failed')
        self.assertEqual(report_queue.existing_job(url).id, live.id)
        # A cancelled row is a gate of its own (the hunt never offers a
        # cancelled URL), so it goes before the crawl; among the completed
        # and failed twins the hunt holds the pick on the live row, not
        # whichever one a plain .first() read.
        cancelled.delete()
        flag = self.make_flag()
        run = self.hunt(_picks(REPORT_FILE, 0.93), flag_ids=[flag.id])
        flag.refresh_from_db()
        self.assertEqual(run.stats['awaiting_approval'], 1)
        self.assertEqual(self.pick_of(flag)['jev_existing_job'], live.id)
        # Approval closes on the completed row instead of raising
        # MultipleObjectsReturned.
        r, _ = self.approve(flag, process_now=True)
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual((r.data['processing_job_id'], r.data['job_created']), (live.id, False))
        self.assertEqual(flag.processing_job_id, live.id)
        self.assertEqual(DocumentProcessingJob.objects.count(), 2)
        self.assertEqual(DocumentProcessingJob.objects.get(id=failed.id).source_report_flags.count(), 0)

    def test_C2_manual_submit_survives_duplicate_rows_too(self):
        url = _urls('acme.com')['report']
        DocumentProcessingJob.objects.create(url=url, status='pending')
        live = DocumentProcessingJob.objects.create(url=url, status='processing')
        flag = self.make_flag(hunt_status='found')
        r, _ = self.submit(flag, url)
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(flag.processing_job_id, live.id)
        self.assertEqual(DocumentProcessingJob.objects.count(), 2)

    def test_E_2_two_approvals_of_one_url_give_the_second_the_job_conflict(self):
        a = self.held(name='Acme Gold', domain='acme.com')
        # Second flag of the same company on the same document.
        # Same shape of release as A's: a filing title lets the regex route
        # take the file, and this test needs both held on Jev's pick.
        nr = NewsRelease.objects.create(
            company=a.news_release.company, url=_urls('acme.com')['news'] + 'update/',
            release_date=RELEASE + timedelta(days=5), release_type='other',
            title='Acme Gold Announces Positive Preliminary Economic Assessment for the Rio Blanco Project')
        b = NewsReportFlag.objects.create(news_release=nr, detected_keywords=['pea'])
        self.hunt(_picks(REPORT_FILE, 0.93), flag_ids=[b.id])
        b.refresh_from_db()
        self.assertEqual(b.hunt_status, 'awaiting_approval')
        self.assertFalse(DocumentProcessingJob.objects.exists())

        with CaptureQueriesContext(connection) as queries:
            r, _ = self.approve(a, process_now=True)
        self.assertEqual(r.status_code, 201, r.content)
        sql = [q['sql'] for q in queries.captured_queries]
        self.assertTrue(any('pg_advisory_xact_lock' in s for s in sql), 'creation is serialised per URL')
        self.assertTrue(any('FOR UPDATE' in s and 'news_report_flags' in s for s in sql))

        r, _ = self.approve(b, process_now=True)
        self.assertEqual(r.status_code, 409, r.content)
        self.assertIn(f'already closed flag(s) {a.id}', r.data['error'])
        self.assertEqual((b.status, b.hunt_status), ('pending', 'awaiting_approval'))
        self.assertEqual(DocumentProcessingJob.objects.count(), 1)
        self.assertEqual(a.processing_job.source_report_flags.count(), 1)

    def test_E_2_the_hunt_queues_inside_a_transaction_with_the_url_locked(self):
        flag = self.make_flag()
        with CaptureQueriesContext(connection) as queries:
            run = self.hunt(_picks(PEA_FILE, 0.99), flag_ids=[flag.id], regex_pick=True)
        self.assertEqual(run.stats['auto_queued'], 1)
        sql = [q['sql'] for q in queries.captured_queries]
        lock = next(i for i, s in enumerate(sql) if 'pg_advisory_xact_lock' in s)
        insert = next(i for i, s in enumerate(sql) if s.startswith('INSERT INTO "document_processing_jobs"'))
        self.assertLess(lock, insert)


# ---------------------------------------------------------------------------
# A5: a cancelled job is a conflict; approve and cancel serialise
# ---------------------------------------------------------------------------

class A5CancelledJobTests(_Fixture, TestCase):

    def test_A5_cancelled_job_is_a_conflict(self):
        flag = self.held()
        job = DocumentProcessingJob.objects.create(url=_urls('acme.com')['report'], status='cancelled')
        outcome = report_queue.inspect_pick(flag, self.pick_of(flag), by_jev=True)
        self.assertEqual(outcome.job.id, job.id)
        self.assertEqual(outcome.conflict, f'existing job {job.id} for this URL is cancelled ()')
        # Through the hunt (the URL cancelled after the run's rejected set
        # was built): the flag is left 'found', not held on a dead job.
        other = self.make_flag(name='Bolt Gold', domain='bolt.com')
        original = rh.rank_candidates

        def cancel_then_rank(raw, target):
            # The run's rejected set is built before the crawl, so a job
            # cancelled during it is not a gate; inspect_pick must catch it.
            DocumentProcessingJob.objects.create(url=_urls('bolt.com')['report'], status='cancelled')
            return original(raw, target)
        run = self.hunt(_picks(REPORT_FILE, 0.93), flag_ids=[other.id],
                        patches=[mock.patch.object(rh, 'rank_candidates', side_effect=cancel_then_rank)])
        other.refresh_from_db()
        self.assertEqual(other.hunt_status, 'found')
        self.assertEqual((run.stats['awaiting_approval'], run.stats['awaiting_review']), (0, 1))
        self.assertIn('is cancelled', self.pick_of(other)['jev_verdict'])

    def test_A5_approve_locks_the_job_row_and_cancel_locks_it_too(self):
        held = self.held()
        job = DocumentProcessingJob.objects.create(url=_urls('acme.com')['report'], status='pending')
        with CaptureQueriesContext(connection) as queries:
            r, _ = self.approve(held, process_now=True)
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(held.processing_job_id, job.id)
        self.assertTrue(any('document_processing_jobs' in q['sql'] and 'FOR UPDATE' in q['sql']
                            for q in queries.captured_queries))

        client, _ = self.client_for()
        with CaptureQueriesContext(connection) as queries:
            r = client.post(f'/api/document-queue/{job.id}/cancel/', {'reason': 'wrong'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data['released_flag_ids'], [held.id])
        self.assertTrue(any('document_processing_jobs' in q['sql'] and 'FOR UPDATE' in q['sql']
                            for q in queries.captured_queries))
        held.refresh_from_db()
        self.assertEqual((held.status, held.hunt_status), ('pending', 'found'))
        self.assertEqual(DocumentProcessingJob.objects.get(id=job.id).status, 'cancelled')


# ---------------------------------------------------------------------------
# M2: submit / dismiss lock the flag and refuse a stale row
# ---------------------------------------------------------------------------

class M2ManualSubmitTests(_Fixture, TestCase):

    def _stale(self, flag):
        """The row as a page loaded it, before someone else resolved it."""
        stale = NewsReportFlag.objects.select_related('news_release__company').get(id=flag.id)
        _, user = self.client_for()
        NewsReportFlag.objects.filter(id=flag.id).update(status='reviewed_false_positive', reviewed_by=user)
        return stale

    def test_M2_submit_on_a_flag_resolved_meanwhile_is_a_409(self):
        flag = self.make_flag(hunt_status='found')
        stale = self._stale(flag)
        with mock.patch.object(NewsReportFlagViewSet, 'get_object', return_value=stale):
            r, _ = self.submit(flag, _urls('acme.com')['pea'])
        self.assertEqual(r.status_code, 409, r.content)
        self.assertEqual(r.data['error'], f'Flag {flag.id} was reviewed_false_positive by owner meanwhile; '
                                          f'reload the page')
        self.assertFalse(DocumentProcessingJob.objects.exists())
        self.assertEqual(flag.status, 'reviewed_false_positive')

    def test_M2_dismiss_on_a_flag_resolved_meanwhile_is_a_409(self):
        flag = self.make_flag(hunt_status='found')
        stale = self._stale(flag)
        with mock.patch.object(NewsReportFlagViewSet, 'get_object', return_value=stale):
            r, _ = self.dismiss(flag)
        self.assertEqual(r.status_code, 409, r.content)
        self.assertIn('meanwhile; reload the page', r.data['error'])

    def test_M2_submit_takes_the_row_lock(self):
        flag = self.make_flag(hunt_status='found')
        with CaptureQueriesContext(connection) as queries:
            r, _ = self.submit(flag, _urls('acme.com')['pea'])
        self.assertEqual(r.status_code, 201, r.content)
        self.assertTrue(any('news_report_flags' in q['sql'] and 'FOR UPDATE' in q['sql']
                            for q in queries.captured_queries))

    def test_M2_submitting_another_url_supersedes_the_held_pick(self):
        held = self.held()
        r, user = self.submit(held, _urls('acme.com')['pea'])
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual((held.status, held.report_url), ('reviewed_processed', _urls('acme.com')['pea']))
        self.assertEqual(self.pick_of(held)['jev_verdict'], 'superseded by manual submit')
        self.assertIsNone(report_queue.held_pick(held))
        # Submitting the pick's own URL is an approval by other means.
        held2 = self.held(name='Bolt Gold', domain='bolt.com')
        self.assertEqual(self.approve(held2)[0].status_code, 200)  # approved, not yet queued
        r, _ = self.submit(held2, _urls('bolt.com')['report'] + '?v=123')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(self.pick_of(held2)['jev_verdict'], 'queued')

    def test_M2_dismissing_a_held_flag_supersedes_the_pick(self):
        held = self.held()
        r, _ = self.dismiss(held)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(held.status, 'reviewed_false_positive')
        self.assertEqual(self.pick_of(held)['jev_verdict'], 'superseded by dismissal')


# ---------------------------------------------------------------------------
# M17: the hunt does not write over a flag a reviewer changed during the run
# ---------------------------------------------------------------------------

class M17ChangedUnderTheHuntTests(_Fixture, TestCase):

    def _resolve_during_ranking(self, flag, resolve):
        original = rh.rank_candidates

        def rank(raw, target):
            resolve()
            return original(raw, target)
        return mock.patch.object(rh, 'rank_candidates', side_effect=rank)

    def test_M17_a_hold_is_not_written_over_a_reviewer_submission(self):
        flag = self.make_flag()
        _, user = self.client_for()
        job = DocumentProcessingJob.objects.create(url=_urls('acme.com')['pea'], status='pending')

        def submit():
            NewsReportFlag.objects.filter(id=flag.id).update(
                status='reviewed_processed', reviewed_by=user, processing_job=job,
                report_url=_urls('acme.com')['pea'], report_type='pea', review_notes='by hand')
        run = self.hunt(_picks(REPORT_FILE, 0.93), flag_ids=[flag.id],
                        patches=[self._resolve_during_ranking(flag, submit)])
        flag.refresh_from_db()
        self.assertEqual((run.stats['skipped_changed'], run.stats['awaiting_approval']), (1, 0))
        self.assertEqual((flag.status, flag.hunt_status, flag.review_notes),
                         ('reviewed_processed', 'pending', 'by hand'))
        self.assertEqual((flag.report_url, flag.processing_job_id), (_urls('acme.com')['pea'], job.id))
        self.assertEqual(flag.candidates, [])
        self.assertEqual(DocumentProcessingJob.objects.count(), 1)

    def test_M17_a_queue_is_not_written_over_a_dismissal(self):
        flag = self.make_flag()
        _, user = self.client_for()

        def dismiss():
            NewsReportFlag.objects.filter(id=flag.id).update(
                status='reviewed_false_positive', reviewed_by=user, review_notes='dismissed by hand')
        run = self.hunt(None, flag_ids=[flag.id], regex_pick=True,
                        patches=[self._resolve_during_ranking(flag, dismiss)])
        flag.refresh_from_db()
        self.assertEqual((run.stats['skipped_changed'], run.stats['auto_queued']), (1, 0))
        self.assertEqual((flag.status, flag.hunt_status, flag.review_notes),
                         ('reviewed_false_positive', 'pending', 'dismissed by hand'))
        self.assertIsNone(flag.processing_job)
        self.assertFalse(DocumentProcessingJob.objects.exists())

    def test_M17_queue_report_pick_refuses_a_flag_no_longer_pending(self):
        flag = self.make_flag(status='reviewed_false_positive', hunt_status='found')
        target = SimpleNamespace(report_type='pea')
        outcome = report_queue.queue_report_pick(
            flag, target, {'url': _urls('acme.com')['pea']}, company_name='Acme', by_jev=False, notes='x')
        self.assertTrue(outcome.flag_changed)
        self.assertEqual(outcome.conflict, f'flag {flag.id} is no longer pending (reviewed_false_positive)')
        self.assertFalse(DocumentProcessingJob.objects.exists())


# ---------------------------------------------------------------------------
# E-5: a rejection covers every URL form of the file
# ---------------------------------------------------------------------------

class E5RejectionKeyTests(SimpleTestCase):

    def test_E_5_rejection_key_folds_host_scheme_case_and_slash_not_the_query(self):
        key = report_queue.rejection_key('https://www.Acme.com/Docs/Report.PDF?v=1#p2')
        self.assertEqual(key, 'acme.com/docs/report.pdf')
        for twin in ('http://acme.com/docs/report.pdf', 'https://acme.com/docs/report.pdf/',
                     'HTTPS://WWW.ACME.COM/docs/report.pdf?ts=1733179390'):
            self.assertEqual(report_queue.rejection_key(twin), key, twin)
        self.assertNotEqual(report_queue.rejection_key('https://acme.com/docs/other.pdf'), key)
        self.assertEqual(report_queue.rejection_key(''), '')
        # A download handler's query is the document: rejecting ?file=old.pdf
        # must not reject ?file=real-pea.pdf, only the cache-busters fold.
        old = report_queue.rejection_key('https://www.acme.com/download?file=old.pdf&v=2')
        self.assertEqual(old, 'acme.com/download?file=old.pdf')
        self.assertEqual(report_queue.rejection_key('http://acme.com/download?file=old.pdf'), old)
        self.assertNotEqual(report_queue.rejection_key('https://acme.com/download?file=real-pea.pdf'), old)
        rejections = report_queue.approval_rejections([
            {'url': 'https://www.acme.com/download?file=old.pdf', 'approval_rejected': True}])
        self.assertTrue(report_queue.is_rejected({'url': 'http://acme.com/download?file=old.pdf'}, rejections))
        self.assertFalse(report_queue.is_rejected({'url': 'https://acme.com/download?file=real-pea.pdf'}, rejections))
        rejections = report_queue.approval_rejections([
            {'url': 'https://www.acme.com/f.pdf', 'approval_rejected': True, 'jev_pick': True},
            {'url': 'https://acme.com/g.pdf'}])
        self.assertEqual(list(rejections), ['acme.com/f.pdf'])
        self.assertNotIn('jev_pick', rejections['acme.com/f.pdf'])
        self.assertTrue(report_queue.is_rejected({'url': 'http://acme.com/F.PDF'}, rejections))
        self.assertFalse(report_queue.is_rejected({'url': 'https://acme.com/g.pdf'}, rejections))


class E5RejectionSurvivesTwinsTests(_Fixture, TestCase):

    def test_E_5_rejection_survives_www_and_https_variants(self):
        flag = self.held(domain='www.acme.com')
        report = _urls('www.acme.com')['report']
        r, _ = self.reject(flag, reason='older report')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data['rejected_url'], report)
        # The next crawl finds the file under its bare-host, http and
        # upper-case twins as well as the rejected form.
        twins = [
            {'url': _urls('www.acme.com')['deck'], 'text': 'Corporate presentation', 'is_pdf': True,
             'source_page': _urls('www.acme.com')['news']},
            {'url': report, 'text': 'Technical Report', 'is_pdf': True, 'source_page': _urls('www.acme.com')['project']},
            {'url': _urls('acme.com')['report'], 'text': 'Technical Report', 'is_pdf': True,
             'source_page': _urls('acme.com')['project']},
            {'url': report.replace('https://', 'http://'), 'text': 'Technical Report', 'is_pdf': True,
             'source_page': _urls('www.acme.com')['project']},
            {'url': report.upper().replace('HTTPS://WWW.ACME.COM', 'https://www.acme.com'),
             'text': 'Technical Report', 'is_pdf': True, 'source_page': _urls('www.acme.com')['project']},
        ]
        offered = []
        run = self.hunt(_offers(offered), raw=twins)
        flag.refresh_from_db()
        self.assertEqual(run.ask.call_count, 1)
        self.assertEqual(offered, [_urls('www.acme.com')['deck']])
        self.assertEqual(flag.hunt_status, 'found')
        self.assertFalse(DocumentProcessingJob.objects.exists())
        self.assertEqual([c['url'] for c in flag.candidates if c.get('approval_rejected')], [report])


# ---------------------------------------------------------------------------
# S3: a failure in the queue step
# ---------------------------------------------------------------------------

class S3QueueFailureTests(_Fixture, TestCase):

    def test_S3_a_failure_after_the_pick_was_marked_queued_rewrites_the_verdict(self):
        flag = self.make_flag()
        run = self.hunt(_picks(REPORT_FILE, 0.93), flag_ids=[flag.id], REPORT_PICK_REQUIRE_APPROVAL=False,
                        patches=[mock.patch.object(report_queue, 'queue_report_pick',
                                                   side_effect=RuntimeError('two rows'))])
        flag.refresh_from_db()
        self.assertEqual((flag.status, flag.hunt_status), ('pending', 'found'))
        self.assertEqual(run.stats['awaiting_review'], 1)
        self.assertEqual(self.pick_of(flag)['jev_verdict'], 'not queued: RuntimeError: two rows')
        # And the hold path.
        flag2 = self.make_flag(name='Bolt Gold', domain='bolt.com')
        self.hunt(_picks(REPORT_FILE, 0.93), flag_ids=[flag2.id],
                  patches=[mock.patch.object(report_queue, 'inspect_pick', side_effect=ValueError('boom'))])
        flag2.refresh_from_db()
        self.assertEqual(flag2.hunt_status, 'found')
        self.assertEqual(self.pick_of(flag2)['jev_verdict'], 'not queued: ValueError: boom')

    def test_S3_the_soft_time_limit_is_never_swallowed_there(self):
        from celery.exceptions import SoftTimeLimitExceeded
        flag = self.make_flag()
        with self.assertRaises(SoftTimeLimitExceeded):
            self.hunt(_picks(PEA_FILE, 0.99), flag_ids=[flag.id], regex_pick=True,
                      patches=[mock.patch.object(report_queue, 'queue_report_pick',
                                                 side_effect=SoftTimeLimitExceeded())])


# ---------------------------------------------------------------------------
# D7: rejection re-crawls, the digest nags, a hold expires
# ---------------------------------------------------------------------------

@override_settings(ADMIN_EMAIL='ops@jmi.test')
class D7HoldLifecycleTests(_Fixture, TestCase):

    def test_D7_reject_resets_attempts_and_the_triage_crawls_it(self):
        # Held at attempt 3 of a release whose filing window closed long ago.
        flag = self.held(release=date(2026, 3, 1))
        NewsReportFlag.objects.filter(id=flag.id).update(hunt_attempts=3)
        r, _ = self.reject(flag, reason='wrong report')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((flag.hunt_status, flag.hunt_attempts, flag.next_hunt_at), ('found', 0, None))
        offered = []
        run = self.hunt(_offers(offered))
        flag.refresh_from_db()
        run.crawl.assert_called_once()
        self.assertEqual((run.stats['considered'], run.stats['exhausted'], run.stats['flags_hunted']), (1, 0, 1))
        self.assertEqual((flag.hunt_status, flag.hunt_attempts), ('found', 1))
        self.assertEqual(offered, [_urls('acme.com')['deck']])
        # The one fresh attempt is all it gets past the window.
        NewsReportFlag.objects.filter(id=flag.id).update(next_hunt_at=timezone.now() - timedelta(days=1))
        run = self.hunt(_offers(offered))
        flag.refresh_from_db()
        self.assertEqual((run.stats['exhausted'], flag.hunt_status), (1, 'exhausted'))

    def test_D7_the_digest_lists_every_flag_still_awaiting_approval(self):
        held = self.held()
        NewsReportFlag.objects.filter(id=held.id).update(last_hunt_at=timezone.now() - timedelta(days=5))
        approved = self.held(name='Bolt Gold', domain='bolt.com')
        self.assertEqual(self.approve(approved)[0].status_code, 200)
        # Bounced back tonight: it is listed as still waiting, not as held tonight.
        DocumentProcessingJob.objects.create(url=_urls('bolt.com')['report'], status='failed')
        # A third flag is held tonight.
        fresh = self.make_flag(name='Cox Gold', domain='cox.com')
        run = self.hunt(_picks(REPORT_FILE, 0.93))
        run.deliver.assert_called_once()
        subject, text = run.deliver.call_args.args[:2]
        self.assertEqual(subject, f'[JMI] Report hunt {timezone.localdate():%Y-%m-%d}: '
                                  f'1 awaiting your approval, 2 still waiting')
        self.assertIn('STILL AWAITING YOUR APPROVAL (2)', text)
        self.assertIn(f'#{held.id} Acme Gold', text)
        self.assertIn(f'#{approved.id} Bolt Gold', text)
        self.assertIn(f'#{fresh.id} Cox Gold', text)
        since = timezone.localtime(timezone.now() - timedelta(days=5)).date()
        self.assertIn(f'held 5 days (since {since}), no decision yet.', text)
        self.assertIn(f'Document: {REPORT_FILE} (14.2 MB); Jev confidence 0.93', text)
        self.assertIn('A hold with no decision in 21 days goes back to the hunt.', text)
        self.assertEqual(text.count('Approve or reject: '), 3)
        # A night with nothing new still mails the reminder.
        run = self.hunt(_picks(REPORT_FILE, 0.93))
        run.deliver.assert_called_once()
        subject, text = run.deliver.call_args.args[:2]
        self.assertIn('3 still waiting', subject)
        self.assertNotIn('AWAITING YOUR APPROVAL (1)', text.replace('STILL AWAITING', ''))
        # A targeted run mails nothing.
        run = self.hunt(_picks(REPORT_FILE, 0.93), flag_ids=[fresh.id])
        run.deliver.assert_not_called()

    def test_D7_a_hold_older_than_21_days_is_released_and_crawled(self):
        self.assertEqual(report_queue.APPROVAL_HOLD_DAYS, 21)
        held = self.held()
        NewsReportFlag.objects.filter(id=held.id).update(last_hunt_at=timezone.now() - timedelta(days=22),
                                                         hunt_attempts=4)
        recent = self.held(name='Bolt Gold', domain='bolt.com')
        NewsReportFlag.objects.filter(id=recent.id).update(last_hunt_at=timezone.now() - timedelta(days=20))
        report = _urls('acme.com')['report']

        released = report_queue.expire_stale_holds()
        self.assertEqual([(x.flag.id, x.url, x.days) for x in released], [(held.id, report, 22)])
        held.refresh_from_db()
        self.assertEqual((held.status, held.hunt_status, held.hunt_attempts, held.next_hunt_at),
                         ('pending', 'found', 0, None))
        self.assertEqual((held.report_url, held.report_type), ('', ''))
        self.assertEqual(self.pick_of(held)['jev_verdict'], 'expired: no decision in 21 days')
        self.assertIsNone(report_queue.held_pick(held))
        self.assertIn(f"Jev's pick {report} was held 22 days with no decision; released to the hunt",
                      held.review_notes)
        recent.refresh_from_db()
        self.assertEqual(recent.hunt_status, 'awaiting_approval')
        self.assertEqual(report_queue.expire_stale_holds(), [])

        # Through the hunt: released at its start, crawled the same run, and
        # in the digest.
        NewsReportFlag.objects.filter(id=recent.id).update(last_hunt_at=timezone.now() - timedelta(days=30))
        run = self.hunt(_picks(REPORT_FILE, 0.93))
        recent.refresh_from_db()
        self.assertEqual(run.stats['expired_holds'], 1)
        # Both released holds are crawled: 'held' above by hand, 'recent' by
        # this run.
        self.assertEqual(run.stats['flags_hunted'], 2)
        self.assertEqual(recent.hunt_status, 'awaiting_approval')  # held again by this crawl
        self.assertEqual(recent.hunt_attempts, 1)
        subject, text = run.deliver.call_args.args[:2]
        self.assertIn('1 released after 21 days', subject)
        self.assertIn('RELEASED AFTER 21 DAYS WITHOUT A DECISION (1)', text)
        self.assertIn(f'{REPORT_FILE} was held 30 days', text)
        self.assertIn('expired_holds 1', text)

    def test_D7_a_targeted_run_neither_expires_nor_queues(self):
        held = self.held()
        NewsReportFlag.objects.filter(id=held.id).update(last_hunt_at=timezone.now() - timedelta(days=40))
        approved = self.held(name='Bolt Gold', domain='bolt.com')
        self.assertEqual(self.approve(approved)[0].status_code, 200)
        other = self.make_flag(name='Cox Gold', domain='cox.com')
        run = self.hunt(_picks(REPORT_FILE, 0.93), flag_ids=[other.id])
        held.refresh_from_db()
        approved.refresh_from_db()
        self.assertEqual((held.hunt_status, approved.hunt_status), ('awaiting_approval', 'approved'))
        self.assertEqual((run.stats['expired_holds'], run.stats['approved_queued']), (0, 0))

    def test_D7_a_pick_the_hunt_sent_back_is_held_21_days_from_the_bounce(self):
        held = self.held()
        self.assertEqual(self.approve(held)[0].status_code, 200)
        # The job for its URL has failed, so the nightly hunt sends the
        # approval back and asks for a new decision.
        DocumentProcessingJob.objects.create(url=_urls('acme.com')['report'], status='failed')
        [outcome] = report_queue.queue_approved_picks()
        self.assertTrue(outcome.reason)
        held.refresh_from_db()
        self.assertEqual(held.hunt_status, 'awaiting_approval')
        bounced = report_queue.bounced_at(self.pick_of(held))
        self.assertIsNotNone(bounced)

        # The hold itself is 20 days old: by last_hunt_at alone it would be
        # released in two days, with the new decision barely asked for.
        NewsReportFlag.objects.filter(id=held.id).update(last_hunt_at=bounced - timedelta(days=20))
        self.assertEqual(report_queue.expire_stale_holds(now=bounced + timedelta(days=2)), [])
        self.assertEqual(report_queue.expire_stale_holds(now=bounced + timedelta(days=20, hours=23)), [])
        held.refresh_from_db()
        self.assertEqual(held.hunt_status, 'awaiting_approval')

        released = report_queue.expire_stale_holds(now=bounced + timedelta(days=21, minutes=1))
        self.assertEqual([(x.flag.id, x.days) for x in released], [(held.id, 41)])
        held.refresh_from_db()
        self.assertEqual(held.hunt_status, 'found')
        self.assertIn(f'approved, sent back by the nightly hunt on {bounced.date()}, and no decision since',
                      held.review_notes)


# ---------------------------------------------------------------------------
# M4 / B3: the backlog command
# ---------------------------------------------------------------------------

class BacklogCommandTests(_Fixture, TestCase):

    def _backlog(self, *args):
        out = io.StringIO()
        call_command('report_hunt_backlog', *args, stdout=out)
        return out.getvalue()

    def test_M4_backlog_skips_an_approved_pick(self):
        approved = self.held()
        self.assertEqual(self.approve(approved, process_now=True)[0].status_code, 201)
        self.assertEqual((approved.status, approved.hunt_status), ('reviewed_processed', 'auto_queued'))
        self.assertIsNotNone(approved.reviewed_by)
        # The same state with nobody's approval is still re-judged.
        auto = self.make_flag(name='Bolt Gold', domain='bolt.com')
        self.hunt(_picks(REPORT_FILE, 0.93), flag_ids=[auto.id], REPORT_PICK_REQUIRE_APPROVAL=False)
        auto.refresh_from_db()
        self.assertEqual((auto.status, auto.hunt_status, auto.reviewed_by), ('reviewed_processed', 'auto_queued', None))

        out = self._backlog()
        self.assertIn('1. Auto-queued against a document the current gates refuse: 1', out)
        self.assertIn(f'#{auto.id}', out)
        self.assertNotIn(f'#{approved.id}', out)
        out = self._backlog('--apply')
        approved.refresh_from_db()
        auto.refresh_from_db()
        self.assertEqual((approved.status, approved.hunt_status), ('reviewed_processed', 'auto_queued'))
        self.assertEqual(auto.status, 'pending')
        self.assertIn(f'Flag ids: [{auto.id}]', out)

    def test_M4_backlog_skips_held_flags(self):
        held = self.held()
        approved = self.held(name='Bolt Gold', domain='bolt.com')
        self.assertEqual(self.approve(approved)[0].status_code, 200)
        out = self._backlog('--apply')
        self.assertIn('Nothing to reopen.', out)
        self.assertNotIn(f'#{held.id}', out)
        self.assertNotIn(f'#{approved.id}', out)
        held.refresh_from_db()
        approved.refresh_from_db()
        self.assertEqual((held.hunt_status, approved.hunt_status), ('awaiting_approval', 'approved'))

    def test_B3_backlog_drops_rejected_candidates(self):
        u = _urls('acme.com')
        # The PEA file passes every regex gate; stored under a twin URL form
        # (http, bare host) of the one the site links, as the crawl leaves it.
        rejected = {'url': u['pea'].replace('https://', 'http://'),
                    'text': 'Rio Blanco PEA', 'is_pdf': True, 'size_mb': 14.2,
                    'source_page': u['project'], 'approval_rejected': True, 'rejected_by': 'owner'}
        # Dismissed with the rejected report (and nothing else report-shaped)
        # in the shortlist: not section 2, not section 4, not the estimate.
        dismissed = self.make_flag(status='reviewed_false_positive', hunt_status='found', hunt_attempts=2,
                                   candidates=[
                                       {'url': u['deck'], 'text': 'Corporate presentation', 'is_pdf': True,
                                        'size_mb': 6.0, 'source_page': u['news']},
                                       rejected])
        # Exhausted, with the rejected file passing every regex gate.
        exhausted = self.make_flag(name='Bolt Gold', domain='bolt.com', hunt_status='exhausted',
                                   hunt_attempts=6, candidates=[
                                       {'url': _urls('bolt.com')['pea'], 'text': 'Rio Blanco PEA', 'is_pdf': True,
                                        'size_mb': 14.0, 'source_page': _urls('bolt.com')['news'],
                                        'approval_rejected': True, 'rejected_by': 'owner'}])
        out = self._backlog()
        self.assertIn('2. Dismissed, with a report-shaped document in the shortlist: 0', out)
        self.assertIn('3. Pending flags the hunt no longer visits, now worth one more try: 0', out)
        self.assertIn('4. The hunt would auto-queue these after reopening (stored sizes): 0', out)
        self.assertIn('GPU estimate, confirmed: 0 new document(s)', out)
        self.assertNotIn(f'#{dismissed.id}', out)
        self.assertNotIn(f'#{exhausted.id}', out)
        self._backlog('--apply')
        dismissed.refresh_from_db()
        exhausted.refresh_from_db()
        self.assertEqual((dismissed.status, exhausted.hunt_status), ('reviewed_false_positive', 'exhausted'))
        # Without the mark the same shortlist reopens both.
        for flag in (dismissed, exhausted):
            for c in flag.candidates:
                c.pop('approval_rejected', None)
            flag.save(update_fields=['candidates'])
        out = self._backlog()
        self.assertIn('2. Dismissed, with a report-shaped document in the shortlist: 1', out)
        self.assertIn('3. Pending flags the hunt no longer visits, now worth one more try: 1', out)


# ---------------------------------------------------------------------------
# R2: the replay's existing-job lookup
# ---------------------------------------------------------------------------

class R2ReplayTests(_Fixture, TestCase):

    def _dismissed(self):
        u = _urls('acme.com')
        return self.make_flag(
            status='reviewed_false_positive', hunt_status='found', hunt_attempts=2, candidates=[
                {'url': u['deck'], 'text': 'Corporate presentation', 'is_pdf': True, 'size_mb': 6.0,
                 'source_page': u['news']},
                {'url': u['report'], 'text': 'Technical Report', 'is_pdf': True, 'size_mb': 14.2,
                 'source_page': u['project']},
            ])

    def _replay(self, *args, **jev_overrides):
        out = io.StringIO()
        with _jev(**jev_overrides), mock.patch('core.jev.ask', side_effect=_picks(REPORT_FILE, 0.94)), \
                mock.patch.object(rh, 'head_size_mb') as head:
            call_command('jev_report_pick_replay', *args, stdout=out)
        head.assert_not_called()
        return out.getvalue()

    def test_R2_replay_closes_on_an_existing_variant_job(self):
        flag = self._dismissed()
        job = DocumentProcessingJob.objects.create(url=_urls('acme.com')['report'] + '?v=090508',
                                                   status='completed')
        data = json.loads(self._replay('--json'))
        row = data['rows'][0]
        self.assertEqual(row['flag_id'], flag.id)
        self.assertEqual(row['outcome'], f'jev: would await approval, closes on job {job.id} (completed)')
        self.assertEqual((row['existing_job'], row['variant_job']), (f'{job.id} (completed)',) * 2)
        s = data['summary']
        self.assertEqual((s['would_queue_flags'], s['new_documents'], s['on_file_flags'], s['gpu_hours']),
                         (1, 0, 1, 0))
        self.assertNotIn('reingest_documents', s)
        self.assertEqual(data['new_documents'], [])
        text = self._replay()
        self.assertIn('== jev: would await approval: 1', text)
        self.assertIn(f'job {job.id} (completed) holds this document under a cache-buster URL; '
                      f'the flag closes on it with no GPU run', text)
        self.assertIn('approving them all would queue 0 document(s) not on file and close 1 flag(s) '
                      'on a job already on file (no GPU run): ~0 x 190s = 0.00 GPU-hours', text)
        self.assertEqual(DocumentProcessingJob.objects.count(), 1)

    def test_R2_replay_runs_the_hunts_checks_on_the_variant_job(self):
        self._dismissed()
        job = DocumentProcessingJob.objects.create(url=_urls('acme.com')['report'] + '?v=1', status='failed')
        row = json.loads(self._replay('--json'))['rows'][0]
        self.assertEqual(row['outcome'], f'jev: not queued, existing job {job.id} for this URL is failed ()')
        DocumentProcessingJob.objects.filter(id=job.id).update(
            status='completed', created_at=timezone.now() - timedelta(days=400))
        row = json.loads(self._replay('--json'))['rows'][0]
        self.assertTrue(row['outcome'].startswith(f'jev: not queued, existing job {job.id} was created'))

    def test_R2_replay_with_an_exact_job_and_with_none(self):
        self._dismissed()
        data = json.loads(self._replay('--json'))
        self.assertEqual(data['rows'][0]['outcome'], 'jev: would await approval')
        self.assertEqual((data['summary']['new_documents'], data['summary']['on_file_flags']), (1, 0))
        job = DocumentProcessingJob.objects.create(url=_urls('acme.com')['report'], status='pending')
        data = json.loads(self._replay('--json', REPORT_PICK_REQUIRE_APPROVAL=False))
        self.assertEqual(data['rows'][0]['outcome'], f'jev: would queue, closes on job {job.id} (pending)')
        self.assertNotIn('variant_job', data['rows'][0])
        self.assertEqual(data['summary']['outcomes'], {'jev: would queue': 1})
        self.assertIn('Would queue 1 flag(s), 0 document(s) not on file and close 1 flag(s)', self._replay(
            REPORT_PICK_REQUIRE_APPROVAL=False))


class DigestFormatTests(SimpleTestCase):

    def test_format_digest_sections_for_still_approved_and_expired(self):
        base = {
            'flag_id': 7, 'company': 'Acme Gold', 'title': 'Acme Files PEA', 'release_date': '2026-08-10',
            'project': 'rio blanco', 'report_type': 'pea', 'url': 'https://acme.com/r.pdf', 'size_mb': 14.2,
            'score': 95, 'score_reasons': [], 'job_id': 3, 'job_created': True, 'job_status': 'pending',
            'job_url': '', 'by_jev': True, 'confidence': 0.9, 'rank': 1, 'options': 2,
            'gates_passed': ['confidence 0.90 >= 0.70'], 'approved_by': 'owner',
        }
        still = {'flag_id': 8, 'company': 'Bolt Gold', 'title': 'T', 'release_date': '', 'still': True,
                 'hunt_status': 'approved', 'url': 'https://bolt.com/r.pdf', 'size_mb': None, 'confidence': None,
                 'approved_by': 'owner', 'held_since': '2026-09-20', 'days_held': 10}
        expired = {'flag_id': 9, 'company': 'Cox Gold', 'title': 'T', 'release_date': '', 'expired': True,
                   'url': 'https://cox.com/r.pdf', 'days_held': 22}
        subject, text, _ = report_hunt_digest.format_digest([base, still, expired], day=date(2026, 9, 30))
        self.assertEqual(subject, 'Report hunt 2026-09-30: 1 still waiting, 1 approved and queued, '
                                  '1 released after 21 days')
        self.assertLess(text.index('STILL AWAITING YOUR APPROVAL (1)'), text.index('APPROVED PICKS QUEUED TONIGHT (1)'))
        self.assertIn('held 10 days (since 2026-09-20); approved by owner, queued with the next hunt.', text)
        self.assertIn('Approved by owner. Job 3: new, pending for the GPU.', text)
        self.assertIn('RELEASED AFTER 21 DAYS WITHOUT A DECISION (1)', text)
        self.assertIn('r.pdf was held 22 days: https://cox.com/r.pdf', text)
        self.assertNotIn('AUTO-QUEUED', text)
