"""
Jev-only report picks wait for approval (owner decision, 2026-09-29).

An auto-queued job runs within minutes of the 04:00 hunt, so the morning
digest arrived too late to stop a wrong Jev pick. With
JEV['REPORT_PICK_REQUIRE_APPROVAL'] on, the hunt records such a pick as
'awaiting_approval' and creates no job; a superuser approves it (through the
same queue path an automatic queue takes, core/report_queue.py) or rejects it
(the URL is never offered for that flag again). Regex picks are unchanged.

core.jev.ask, the crawl, HEAD requests, DNS and mail delivery are mocked
throughout; no test needs a TYPESAFE_API_KEY or the network.
"""
import io
from datetime import date, timedelta
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core import jev, notifications, report_hunt_digest
from core.models import Company, DocumentProcessingJob, NewsRelease, NewsReportFlag, Project, User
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


# A PEA results release whose report file says "Technical Report", not "PEA":
# the regex type gate refuses it, so only Jev can pick it (the c06 shape).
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

    def make_flag(self, name='Acme Gold', domain='acme.com', **kw):
        company = Company.objects.create(name=name, status='public', ticker_symbol=name[:3].upper(),
                                         exchange='TSXV', website=f'https://{domain}', is_active=True)
        Project.objects.create(company=company, name='Rio Blanco Project', country='Chile',
                               primary_commodity='gold')
        nr = NewsRelease.objects.create(
            company=company, url=_urls(domain)['news'], release_date=RELEASE, release_type='other',
            title=f'{name} Announces Positive Preliminary Economic Assessment for the Rio Blanco Project')
        return NewsReportFlag.objects.create(news_release=nr, detected_keywords=['pea'], **kw)

    def hunt(self, response=None, flag_ids=None, regex_pick=False, deliver=None, **jev_overrides):
        """One hunt with the crawl, HEAD, DNS, Jev and mail mocked."""
        async def gather(website, targets):
            domain = website.split('//', 1)[-1]
            return {t.flag_id: [dict(c) for c in _raw(domain, regex_pick)] for t in targets}

        ask_kw = {'side_effect': response} if callable(response) else {'return_value': response}
        deliver = deliver or mock.Mock(return_value=True)
        from core.tasks import hunt_technical_reports_task
        # The fixtures are dated from RELEASE; the hunt's calendar must be
        # too, or from 2026-10-25 the closed filing window marked every
        # re-hunted flag exhausted before it crawled (test run 2026-10-31).
        with _jev(**jev_overrides), \
                mock.patch('core.tasks.today_et', return_value=RELEASE + timedelta(days=30)), \
                mock.patch.object(rh, 'gather_company_candidates', mock.AsyncMock(side_effect=gather)) as crawl, \
                mock.patch.object(rh, 'is_safe_candidate_url', return_value=True), \
                mock.patch.object(rh, 'head_size_mb', side_effect=_size), \
                mock.patch('core.security_utils.is_safe_url', return_value=(True, '')), \
                mock.patch('core.jev.ask', **ask_kw) as ask, \
                mock.patch.object(notifications, '_deliver', deliver):
            stats = hunt_technical_reports_task(flag_ids=flag_ids)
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

    def client_for(self, superuser=True):
        name = 'owner' if superuser else 'reader'
        user = User.objects.filter(username=name).first() or User.objects.create_user(
            username=name, email=f'{name}@jmi.test', password='x' * 16,
            is_superuser=superuser, is_staff=superuser)
        client = APIClient()
        client.force_authenticate(user)
        return client, user

    def approve(self, flag, superuser=True, process_now=True):
        # process_now: a plain approve now only marks the pick 'approved' for
        # the nightly hunt (tests_review3_approval covers that); these tests
        # are about the queue step itself, so they run it at once.
        client, user = self.client_for(superuser)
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


class HuntHoldsJevPicksTests(_Fixture, TestCase):

    def test_jev_pick_is_recorded_for_approval_and_no_job_is_made(self):
        flag = self.make_flag()
        run = self.hunt(_picks(REPORT_FILE, 0.93), flag_ids=[flag.id])
        flag.refresh_from_db()
        self.assertEqual(run.ask.call_count, 1)
        self.assertFalse(DocumentProcessingJob.objects.exists())
        self.assertEqual((flag.status, flag.hunt_status), ('pending', 'awaiting_approval'))
        self.assertIsNone(flag.processing_job)
        self.assertEqual((flag.report_url, flag.report_type), (_urls('acme.com')['report'], 'pea'))
        self.assertEqual((run.stats['awaiting_approval'], run.stats['auto_queued'], run.stats['jev_queued']),
                         (1, 0, 0))
        pick = self.pick_of(flag)
        self.assertEqual(pick['url'], _urls('acme.com')['report'])
        self.assertEqual(pick['jev_verdict'], 'awaiting approval')
        self.assertEqual(pick['jev_confidence'], 0.93)
        self.assertEqual((pick['jev_rank'], pick['jev_options']), (flag.candidates.index(pick) + 1, 2))
        self.assertIn('confidence 0.93 >= 0.70', pick['jev_gates_passed'])
        self.assertIn('size 14.2MB >= 2.5MB', pick['jev_gates_passed'])
        self.assertIn('Awaiting approval: Jev\'s pick (confidence 0.93', flag.review_notes)
        self.assertIn('Approving creates a new GPU job.', flag.review_notes)
        self.assertIsNotNone(flag.next_hunt_at)

    def test_regex_pick_still_queues_on_its_own(self):
        flag = self.make_flag()
        run = self.hunt(_picks(PEA_FILE, 0.99), flag_ids=[flag.id], regex_pick=True)
        flag.refresh_from_db()
        run.ask.assert_not_called()
        self.assertEqual((run.stats['auto_queued'], run.stats['awaiting_approval']), (1, 0))
        self.assertEqual((flag.status, flag.hunt_status), ('reviewed_processed', 'auto_queued'))
        self.assertEqual(flag.processing_job.url, _urls('acme.com')['pea'])
        self.assertEqual(flag.processing_job.status, 'pending')
        self.assertIsNone(flag.reviewed_by)
        self.assertTrue(flag.review_notes.startswith('Auto-queued by report hunter (score'))

    def test_a_held_flag_is_never_rehunted(self):
        flag = self.held()
        before = NewsReportFlag.objects.filter(id=flag.id).values().get()
        NewsReportFlag.objects.filter(id=flag.id).update(next_hunt_at=timezone.now() - timedelta(days=1))
        for flag_ids in (None, [flag.id]):
            run = self.hunt(_picks(REPORT_FILE, 0.99), flag_ids=flag_ids)
            run.crawl.assert_not_called()
            run.ask.assert_not_called()
            self.assertEqual(run.stats['considered'], 0)
        after = NewsReportFlag.objects.filter(id=flag.id).values().get()
        self.assertEqual({k: v for k, v in after.items() if k != 'next_hunt_at'},
                         {k: v for k, v in before.items() if k != 'next_hunt_at'})

    def test_existing_job_that_would_close_the_flag_is_held_too(self):
        # Closing a flag on a job spends no GPU, but it is still Jev deciding
        # which document the release filed: held like a new job.
        flag = self.make_flag()
        job = DocumentProcessingJob.objects.create(url=_urls('acme.com')['report'], status='completed')
        run = self.hunt(_picks(REPORT_FILE, 0.93), flag_ids=[flag.id])
        flag.refresh_from_db()
        self.assertEqual(run.stats['awaiting_approval'], 1)
        self.assertEqual(flag.hunt_status, 'awaiting_approval')
        self.assertIsNone(flag.processing_job)
        self.assertEqual(self.pick_of(flag)['jev_existing_job'], job.id)
        self.assertIn(f'Job {job.id} (completed) already holds it', flag.review_notes)
        self.assertEqual(DocumentProcessingJob.objects.count(), 1)

    def test_a_conflicting_existing_job_leaves_the_flag_found_as_before(self):
        flag = self.make_flag()
        job = DocumentProcessingJob.objects.create(url=_urls('acme.com')['report'], status='completed')
        DocumentProcessingJob.objects.filter(id=job.id).update(created_at=timezone.now() - timedelta(days=400))
        run = self.hunt(_picks(REPORT_FILE, 0.93), flag_ids=[flag.id])
        flag.refresh_from_db()
        self.assertEqual((flag.status, flag.hunt_status), ('pending', 'found'))
        self.assertEqual((run.stats['awaiting_approval'], run.stats['awaiting_review']), (0, 1))
        self.assertEqual(flag.report_url, '')
        self.assertTrue(self.pick_of(flag)['jev_verdict'].startswith('passed the gates, not queued: existing job'))

    def test_setting_off_restores_automatic_queueing(self):
        flag = self.make_flag()
        run = self.hunt(_picks(REPORT_FILE, 0.93), flag_ids=[flag.id], REPORT_PICK_REQUIRE_APPROVAL=False)
        flag.refresh_from_db()
        self.assertEqual((run.stats['auto_queued'], run.stats['jev_queued'], run.stats['awaiting_approval']),
                         (1, 1, 0))
        self.assertEqual((flag.status, flag.hunt_status), ('reviewed_processed', 'auto_queued'))
        self.assertEqual(flag.processing_job.status, 'pending')
        self.assertEqual(self.pick_of(flag)['jev_verdict'], 'queued')


class ApprovePickTests(_Fixture, TestCase):

    def test_approval_ends_exactly_where_an_automatic_queue_does(self):
        auto = self.make_flag('Acme Gold', 'acme.com')
        self.hunt(_picks(REPORT_FILE, 0.93), flag_ids=[auto.id], REPORT_PICK_REQUIRE_APPROVAL=False)
        auto.refresh_from_db()
        held = self.held(name='Bolt Gold', domain='bolt.com')

        r, user = self.approve(held)
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.data['processing_job_id'], held.processing_job_id)
        self.assertTrue(r.data['job_created'])

        for field in ('status', 'hunt_status', 'next_hunt_at', 'report_type'):
            self.assertEqual(getattr(held, field), getattr(auto, field), field)
        self.assertEqual(held.report_url, _urls('bolt.com')['report'])
        self.assertEqual(held.review_notes, f'{auto.review_notes} Approved by {user.username}.')
        self.assertEqual(held.reviewed_by, user)
        self.assertIsNone(auto.reviewed_by)
        a_job, h_job = auto.processing_job, held.processing_job
        for field in ('status', 'document_type', 'created_by_id'):
            self.assertEqual(getattr(h_job, field), getattr(a_job, field), field)
        self.assertEqual((h_job.url, h_job.company_name), (_urls('bolt.com')['report'], 'Bolt Gold'))
        pick = self.pick_of(held)
        self.assertEqual((pick['jev_verdict'], pick['approved_by']), ('queued', user.username))
        self.assertEqual(self.pick_of(auto)['jev_verdict'], 'queued')

    def test_approval_closes_on_the_job_already_holding_the_document(self):
        held = self.held()
        job = DocumentProcessingJob.objects.create(url=_urls('acme.com')['report'], status='processing')
        r, _ = self.approve(held)
        self.assertEqual(r.status_code, 201, r.content)
        self.assertFalse(r.data['job_created'])
        self.assertEqual(held.processing_job_id, job.id)
        self.assertEqual(DocumentProcessingJob.objects.count(), 1)

    def test_a_job_conflict_found_at_approval_keeps_the_flag_waiting(self):
        held = self.held()
        DocumentProcessingJob.objects.create(url=_urls('acme.com')['report'], status='failed',
                                             error_message='docling crashed')
        r, user = self.approve(held)
        self.assertEqual(r.status_code, 409)
        self.assertIn('is failed', r.data['error'])
        self.assertEqual((held.status, held.hunt_status), ('pending', 'awaiting_approval'))
        self.assertIsNone(held.processing_job)
        self.assertIn(f'Approval by {user.username} did not queue the pick: existing job', held.review_notes)
        self.assertEqual(DocumentProcessingJob.objects.count(), 1)

    def test_approval_rechecks_the_gates(self):
        # A job for this URL cancelled since the hunt: the hunt itself would
        # now refuse the pick, and so does approval.
        held = self.held()
        other = DocumentProcessingJob.objects.create(url=_urls('acme.com')['report'], status='cancelled')
        r, _ = self.approve(held)
        self.assertEqual(r.status_code, 409)
        self.assertIn('a reviewer cancelled this URL before', r.data['error'])
        self.assertEqual(held.hunt_status, 'awaiting_approval')
        self.assertEqual(list(DocumentProcessingJob.objects.values_list('id', 'status')), [(other.id, 'cancelled')])

    def test_refuses_flags_not_awaiting_approval(self):
        flag = self.make_flag(hunt_status='found')
        r, _ = self.approve(flag)
        self.assertEqual(r.status_code, 400)
        self.assertIn('not awaiting approval', r.data['error'])
        self.assertFalse(DocumentProcessingJob.objects.exists())
        # And a second approval of one already queued.
        held = self.held(name='Bolt Gold', domain='bolt.com')
        self.assertEqual(self.approve(held)[0].status_code, 201)
        self.assertEqual(self.approve(held)[0].status_code, 400)
        self.assertEqual(DocumentProcessingJob.objects.count(), 1)

    def test_refuses_non_superusers(self):
        held = self.held()
        r, _ = self.approve(held, superuser=False)
        self.assertEqual(r.status_code, 403)
        self.assertEqual((held.status, held.hunt_status), ('pending', 'awaiting_approval'))
        self.assertFalse(DocumentProcessingJob.objects.exists())
        self.assertEqual(self.reject(held, superuser=False)[0].status_code, 403)
        self.assertEqual(held.hunt_status, 'awaiting_approval')


class RejectPickTests(_Fixture, TestCase):

    def test_rejected_url_is_never_proposed_again_for_the_flag(self):
        flag = self.held()
        report = _urls('acme.com')['report']
        r, user = self.reject(flag, reason='older report of the project')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data['rejected_url'], report)
        self.assertEqual((flag.status, flag.hunt_status), ('pending', 'found'))
        self.assertEqual((flag.report_url, flag.report_type), ('', ''))
        pick = self.pick_of(flag)
        self.assertTrue(pick['approval_rejected'])
        self.assertEqual(pick['rejected_by'], user.username)
        self.assertIn(f"Jev's pick {report} rejected by {user.username}: older report of the project",
                      flag.review_notes)
        # Refused once it is no longer awaiting approval.
        self.assertEqual(self.reject(flag)[0].status_code, 400)

        # The next hunt: Jev is shown only what is left, and nothing is held.
        offered = []

        def ask(state, questions, purpose=''):
            offered.extend(v['url'] for v in state['candidates'].values())
            return _response('none', 0.9)

        NewsReportFlag.objects.filter(id=flag.id).update(next_hunt_at=timezone.now() - timedelta(days=1))
        run = self.hunt(ask)
        flag.refresh_from_db()
        self.assertEqual(run.ask.call_count, 1)
        self.assertEqual(offered, [_urls('acme.com')['deck']])
        self.assertEqual(flag.hunt_status, 'found')
        self.assertFalse(DocumentProcessingJob.objects.exists())
        carried = [c for c in flag.candidates if c['url'] == report]
        self.assertEqual(len(carried), 1)
        self.assertTrue(carried[0]['approval_rejected'])
        self.assertNotIn('jev_pick', carried[0])
        # ... and the one after that still remembers.
        NewsReportFlag.objects.filter(id=flag.id).update(next_hunt_at=timezone.now() - timedelta(days=1))
        self.hunt(ask)
        flag.refresh_from_db()
        self.assertEqual(offered, [_urls('acme.com')['deck']] * 2)
        self.assertTrue(next(c for c in flag.candidates if c['url'] == report)['approval_rejected'])

    def test_the_regex_route_does_not_take_a_rejected_url_either(self):
        flag = self.make_flag(hunt_status='found', candidates=[
            {'url': _urls('acme.com')['pea'], 'approval_rejected': True, 'rejected_by': 'owner'}])
        run = self.hunt(None, flag_ids=[flag.id], regex_pick=True)
        flag.refresh_from_db()
        self.assertEqual(run.stats['auto_queued'], 0)
        self.assertFalse(DocumentProcessingJob.objects.exists())
        self.assertEqual(flag.hunt_status, 'not_found')

    def test_refuses_flags_not_awaiting_approval(self):
        flag = self.make_flag(hunt_status='found')
        r, _ = self.reject(flag)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(flag.hunt_status, 'found')


@override_settings(ADMIN_EMAIL='ops@jmi.test')
class DigestTests(_Fixture, TestCase):

    def test_the_morning_digest_lists_picks_awaiting_approval(self):
        flag = self.make_flag()
        run = self.hunt(_picks(REPORT_FILE, 0.93))
        self.assertEqual(run.stats['awaiting_approval'], 1)
        run.deliver.assert_called_once()
        subject, text = run.deliver.call_args.args[:2]
        self.assertIn('1 awaiting your approval', subject)
        self.assertIn('AWAITING YOUR APPROVAL (1)', text)
        self.assertIn(f'#{flag.id} Acme Gold: {flag.news_release.title} (2026-08-10)', text)
        self.assertIn(f'Document: {REPORT_FILE} (14.2 MB)', text)
        self.assertIn('JEV PICK: confidence 0.93, candidate', text)
        self.assertIn('Gates passed: confidence 0.93 >= 0.70;', text)
        self.assertIn('Approving creates a new job for the GPU.', text)
        approve_line = next(line for line in text.splitlines() if 'Approve or reject: ' in line)
        self.assertTrue(approve_line.endswith('/admin/news-flags-reports'), approve_line)
        self.assertNotIn('before the GPU runs it', text)
        self.assertNotIn('AUTO-QUEUED', text)
        self.assertFalse(DocumentProcessingJob.objects.exists())

    def test_held_and_queued_are_listed_apart(self):
        e = {
            'flag_id': 7, 'company': 'Acme Gold', 'title': 'Acme Files PEA', 'release_date': '2026-08-10',
            'project': 'rio blanco', 'report_type': 'pea', 'url': _urls('acme.com')['pea'], 'size_mb': 14.2,
            'score': 95, 'score_reasons': ['project match'], 'job_id': 3, 'job_created': True,
            'job_status': 'pending', 'job_url': '', 'by_jev': False, 'confidence': None, 'rank': None,
            'options': None, 'gates_passed': [],
        }
        held = dict(e, flag_id=8, by_jev=True, confidence=0.97, rank=2, options=3, awaiting=True,
                    job_id=None, job_created=False, job_status='',
                    gates_passed=['confidence 0.97 >= 0.70', 'size 20.7MB >= 2.5MB'])
        subject, text, _ = report_hunt_digest.format_digest([e, held], {'awaiting_approval': 1},
                                                            day=date(2026, 9, 30))
        self.assertEqual(subject, 'Report hunt 2026-09-30: 1 awaiting your approval, 1 auto-queued')
        self.assertLess(text.index('AWAITING YOUR APPROVAL (1)'), text.index('#8 Acme Gold'))
        self.assertLess(text.index('#8 Acme Gold'), text.index('AUTO-QUEUED (1)'))
        self.assertLess(text.index('AUTO-QUEUED (1)'), text.index('#7 Acme Gold'))
        self.assertIn('usually been processed before this email arrives', text)
        self.assertIn('Hunt: awaiting_approval 1', text)


class DigestJobWordingTests(SimpleTestCase):
    """'No GPU run' only for a job that has run; pending and processing say so."""

    BASE = {
        'flag_id': 7, 'company': 'Acme Gold', 'title': 'T', 'release_date': '', 'project': '',
        'report_type': '', 'url': 'https://acme.com/r.pdf', 'size_mb': 14.2, 'score': 95,
        'score_reasons': [], 'job_id': 3, 'job_created': False, 'job_url': '', 'by_jev': False,
        'confidence': None, 'rank': None, 'options': None, 'gates_passed': [],
    }

    def _text(self, **kw):
        return report_hunt_digest.format_digest([dict(self.BASE, **kw)])[1]

    def test_existing_job_states(self):
        self.assertIn('already on file (pending); the flag closed on it; the job is still waiting for the GPU.',
                      self._text(job_status='pending'))
        self.assertIn('already on file (processing); the flag closed on it; the job is running on the GPU now.',
                      self._text(job_status='processing'))
        self.assertNotIn('no GPU run', self._text(job_status='pending'))
        self.assertIn('already on file (completed); the flag closed on it with no GPU run.',
                      self._text(job_status='completed'))
        held = self._text(job_status='pending', awaiting=True)
        self.assertIn('Job 3 already holds this document (pending); approving closes the flag on it, '
                      'and the job is still waiting for the GPU.', held)


class ReplayTests(_Fixture, TestCase):

    def _dismissed(self):
        u = _urls('acme.com')
        return self.make_flag(
            status='reviewed_false_positive', hunt_status='found', hunt_attempts=2, candidates=[
                {'url': u['deck'], 'text': 'Corporate presentation', 'is_pdf': True, 'size_mb': 6.0,
                 'source_page': u['news']},
                {'url': u['report'], 'text': 'Technical Report', 'is_pdf': True, 'size_mb': 14.2,
                 'source_page': u['project']},
            ])

    def _call(self, **jev_overrides):
        out = io.StringIO()
        with _jev(**jev_overrides), mock.patch('core.jev.ask', side_effect=_picks(REPORT_FILE, 0.94)), \
                mock.patch.object(rh, 'head_size_mb') as head:
            call_command('jev_report_pick_replay', stdout=out)
        head.assert_not_called()
        return out.getvalue()

    def test_replay_says_the_pick_would_await_approval(self):
        self._dismissed()
        out = self._call()
        self.assertIn('== jev: would await approval: 1', out)
        self.assertIn('Would hold 1 flag(s) for approval; approving them all would queue 1 document(s)', out)
        self.assertNotIn('jev: would queue', out)
        self.assertFalse(DocumentProcessingJob.objects.exists())
        out = self._call(REPORT_PICK_REQUIRE_APPROVAL=False)
        self.assertIn('== jev: would queue: 1', out)


class ReportsDueTests(_Fixture, TestCase):

    def test_a_held_flag_stays_on_the_public_list_as_identified(self):
        flag = self.make_flag(hunt_status='awaiting_approval', expected_filing_by=date(2026, 10, 20))
        from core.reports.weekly_industry import get_reports_due
        rows = {r['flag_id']: r for r in get_reports_due(date(2026, 9, 25))}
        self.assertEqual(rows[flag.id]['hunt_status'], 'found')
