"""
k2: report-hunter follow-ups to c06.

1. The hunt finds a job stored under a cache-buster variant of the pick's URL
   (report_hunter.find_variant_job) instead of ingesting the document again.
2. The morning digest of every flag the scheduled hunt auto-queued
   (core/report_hunt_digest.py, notifications.send_report_hunt_digest).
3. The gates a queued Jev pick passed (report_decisions.gates_passed).

core.jev.ask, the crawl, HEAD requests, DNS and mail delivery are mocked
throughout; no test needs a TYPESAFE_API_KEY or the network.
"""
from datetime import date, timedelta
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from core import jev, notifications, report_decisions as rd, report_hunt_digest
from core.models import Company, DocumentProcessingJob, NewsRelease, NewsReportFlag, Project
from mcp_servers import report_hunter as rh


def _jev(**overrides):
    conf = dict(settings.JEV)
    # These tests cover automatic queueing of a Jev pick; holding it for
    # approval (the default since 2026-09-29) is in tests_jev_approval.
    conf.update({'ENABLED': True, 'REPORT_PICK_ENABLED': True, 'REPORT_PICK_MIN_CONFIDENCE': 0.70,
                 'REPORT_PICK_REQUIRE_APPROVAL': False})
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
TITLE = 'Acme Gold Announces Positive Preliminary Economic Assessment for the Rio Blanco Project'
FILED_TITLE = ('Acme Gold Files NI 43-101 Technical Report for Updated Mineral Resource Estimate '
               'at Rio Blanco')
NEWS = 'https://acme.com/news/rio-blanco-pea/'
PROJECT_PAGE = 'https://acme.com/projects/rio-blanco/'
REPORT_FILE = 'Rio-Blanco-Technical-Report-2026.pdf'
REPORT = f'https://acme.com/wp-content/uploads/2026/08/{REPORT_FILE}'
# What the site renders tonight, and what an old job was stored under.
REPORT_TONIGHT = REPORT + '?v=092708'
REPORT_STORED = REPORT + '?v=090508'
DECK = 'https://acme.com/wp-content/uploads/2026/08/Acme-Corporate-Presentation.pdf'
PEA_FILE = 'Rio-Blanco-PEA-2026.pdf'
PEA = f'https://acme.com/wp-content/uploads/2026/08/{PEA_FILE}'
RELEASE = date(2026, 8, 10)


def _target(title=TITLE, release=RELEASE):
    return rh.HuntTarget(flag_id=1, title=title, news_url=NEWS, release_date=release,
                         category=rh.classify_release(title), report_type=rh.detect_report_type(title),
                         project='rio blanco', company_name='Acme Gold', company_website='https://acme.com')


def _scored(target, url, size, source=PROJECT_PAGE):
    return rh.score_candidate({'url': url, 'text': '', 'is_pdf': True, 'size_mb': size,
                               'source_page': source}, target)


def _pick(choice, confidence, options=2):
    return rd.ReportPick(choice=choice, confidence=confidence, probabilities={choice: confidence},
                         model='jev-test', input_tokens=10, options=options)


class FindVariantJobTests(TestCase):
    """report_hunter.find_variant_job: only the lookup, never the key."""

    def test_nothing_on_file(self):
        self.assertIsNone(rh.find_variant_job(REPORT))

    def test_job_under_a_cache_buster_url_is_found(self):
        # Goldstrike #119: on file only as job 4363 '...TechRpt_Rev0.pdf?v=090508'.
        job = DocumentProcessingJob.objects.create(url=REPORT_STORED, status='completed')
        self.assertEqual(rh.find_variant_job(REPORT), job)
        # The caller may pass tonight's variant as well as the canonical URL.
        self.assertEqual(rh.find_variant_job(REPORT_TONIGHT), job)

    def test_an_exact_job_leaves_the_lookup_to_get_or_create(self):
        DocumentProcessingJob.objects.create(url=REPORT_STORED, status='completed')
        DocumentProcessingJob.objects.create(url=REPORT, status='completed')
        self.assertIsNone(rh.find_variant_job(REPORT))

    def test_meaningful_params_still_tell_documents_apart(self):
        base = 'https://acme.com/download.php'
        job = DocumentProcessingJob.objects.create(url=f'{base}?file=a.pdf&v=3', status='completed')
        self.assertEqual(rh.find_variant_job(f'{base}?file=a.pdf'), job)
        self.assertIsNone(rh.find_variant_job(f'{base}?file=b.pdf'))

    def test_bare_token_query_matches_its_reencoded_form(self):
        # Six of the 97 production rows: '?100fyq' canonicalises to '?100fyq='.
        job = DocumentProcessingJob.objects.create(url=REPORT + '?100fyq', status='completed')
        self.assertEqual(rh.find_variant_job(rh.canonical_document_url(REPORT + '?100fyq')), job)

    def test_a_longer_path_with_the_same_prefix_is_not_the_document(self):
        DocumentProcessingJob.objects.create(url=REPORT + '.bak?v=1', status='completed')
        DocumentProcessingJob.objects.create(url=REPORT.replace('.pdf', '-appendix.pdf'), status='completed')
        self.assertIsNone(rh.find_variant_job(REPORT))

    def test_a_working_job_is_preferred_then_the_newest(self):
        failed = DocumentProcessingJob.objects.create(url=REPORT + '?v=3', status='failed')
        older = DocumentProcessingJob.objects.create(url=REPORT + '?v=1', status='completed')
        newer = DocumentProcessingJob.objects.create(url=REPORT + '?v=2', status='completed')
        self.assertEqual(rh.find_variant_job(REPORT), newer)
        newer.delete()
        self.assertEqual(rh.find_variant_job(REPORT), older)
        older.delete()
        self.assertEqual(rh.find_variant_job(REPORT), failed)


class GatesPassedTests(SimpleTestCase):
    """What the digest prints for a queued Jev pick."""

    def test_results_release_pick_lists_every_gate(self):
        target = _target()
        report, deck = _scored(target, REPORT, 14.2), _scored(target, DECK, 6.0)
        with _jev():
            d = rd.decide(_pick('c2', 0.93), [deck, report], target)
        self.assertTrue(d.queue)
        self.assertEqual(d.passed, [
            'confidence 0.93 >= 0.70',
            'not a URL a reviewer cancelled',
            'does not read as a news release, presentation or financial file',
            'vintage: dated 2026, not older than the release',
            'results rule: states 2026, not before 2026',
            'no other candidate held for its size',
            'size 14.2MB >= 2.5MB',
        ])

    def test_filed_release_linked_pick_and_a_hunt_head(self):
        target = _target(FILED_TITLE)
        report = _scored(target, REPORT, None, source=NEWS)
        with _jev():
            d = rd.decide(_pick('c1', 0.9, 1), [report], target, size_lookup=lambda url: 20.7)
        self.assertTrue(d.queue)
        self.assertIn('filed release: linked from the release', d.passed)
        self.assertEqual(d.passed[-1], 'size 20.7MB >= 2.5MB (sized by the hunt)')

    def test_filed_release_dated_pick_from_the_project_page(self):
        target = _target(FILED_TITLE)
        dated = _scored(target, 'https://acme.com/wp-content/uploads/2026/07/Rio-Blanco-TR-2026-07-15.pdf',
                        18.0)
        with _jev():
            d = rd.decide(_pick('c1', 0.9, 1), [dated], target)
        self.assertTrue(d.queue)
        self.assertIn('filed release: dated 2026-07, no earlier than 180 days before it', d.passed)

    def test_blocked_or_low_confidence_picks_pass_nothing(self):
        target = _target()
        report = _scored(target, REPORT, 14.2)
        with _jev():
            self.assertEqual(rd.decide(_pick('c1', 0.5, 1), [report], target).passed, [])
            small = _scored(target, REPORT, 0.8)
            self.assertEqual(rd.decide(_pick('c1', 0.95, 1), [small], target).passed, [])


class _HuntFixture:
    RAW = [
        {'url': DECK, 'text': 'Corporate presentation', 'is_pdf': True, 'source_page': NEWS},
        {'url': REPORT_TONIGHT, 'text': 'Technical Report', 'is_pdf': True, 'source_page': PROJECT_PAGE},
    ]
    SIZES = {DECK: 6.0, REPORT_TONIGHT: 14.2}

    def setUp(self):
        jev.reset_client()

    def make_flag(self, title=TITLE, release=RELEASE, url=NEWS, company=None, **kw):
        if company is None:
            company = Company.objects.create(name='Acme Gold', status='public', ticker_symbol='ACM',
                                             exchange='TSXV', website='https://acme.com', is_active=True)
            Project.objects.create(company=company, name='Rio Blanco Project', country='Chile',
                                   primary_commodity='gold')
        nr = NewsRelease.objects.create(company=company, title=title, url=url, release_date=release,
                                        release_type='other')
        return NewsReportFlag.objects.create(news_release=nr, detected_keywords=['pea'], **kw)

    def run_hunt(self, response=None, raw=None, sizes=None, flag_ids=None, deliver=None):
        """One hunt with the crawl, HEAD, DNS, Jev and mail mocked; returns (stats, deliver mock)."""
        raw = raw or self.RAW
        sizes = self.SIZES if sizes is None else sizes

        async def gather(website, targets):
            return {t.flag_id: [dict(c) for c in raw] for t in targets}

        ask_kw = {'side_effect': response} if callable(response) else {'return_value': response}
        deliver = deliver or mock.Mock(return_value=True)
        from core.tasks import hunt_technical_reports_task
        with _jev(), \
                mock.patch.object(rh, 'gather_company_candidates', gather), \
                mock.patch.object(rh, 'is_safe_candidate_url', return_value=True), \
                mock.patch.object(rh, 'head_size_mb', side_effect=sizes.get), \
                mock.patch('core.security_utils.is_safe_url', return_value=(True, '')), \
                mock.patch('core.jev.ask', **ask_kw), \
                mock.patch.object(notifications, '_deliver', deliver):
            stats = hunt_technical_reports_task(flag_ids=flag_ids)
        return stats, deliver


@override_settings(ADMIN_EMAIL='ops@jmi.test')
class VariantJobHuntTests(_HuntFixture, TestCase):
    """The hunt closes on a job stored under a cache-buster URL instead of re-ingesting."""

    def test_jev_pick_closes_on_the_variant_job(self):
        flag = self.make_flag()
        stored = DocumentProcessingJob.objects.create(url=REPORT_STORED, status='completed',
                                                      document_type='ni43101')
        stats, _ = self.run_hunt(_picks(REPORT_FILE, 0.95), flag_ids=[flag.id])
        flag.refresh_from_db()
        self.assertEqual((stats['auto_queued'], stats['jev_queued']), (1, 1))
        self.assertEqual((flag.status, flag.hunt_status), ('reviewed_processed', 'auto_queued'))
        self.assertEqual(flag.processing_job_id, stored.id)
        self.assertEqual(flag.report_url, REPORT)
        # No second job: before k2, get_or_create made one under REPORT and the
        # GPU ingested the same PDF again.
        self.assertEqual(DocumentProcessingJob.objects.count(), 1)

    def test_regex_pick_closes_on_the_variant_job(self):
        flag = self.make_flag()
        stored = DocumentProcessingJob.objects.create(url=PEA + '?v=090508', status='completed')
        raw = [{'url': PEA + '?v=092708', 'text': 'Rio Blanco PEA', 'is_pdf': True, 'source_page': NEWS}]
        stats, _ = self.run_hunt(None, raw=raw, sizes={PEA + '?v=092708': 14.0}, flag_ids=[flag.id])
        flag.refresh_from_db()
        self.assertEqual((stats['auto_queued'], stats['jev_asked']), (1, 0))
        self.assertEqual(flag.processing_job_id, stored.id)
        self.assertEqual(DocumentProcessingJob.objects.count(), 1)

    def test_variant_job_older_than_the_release_still_blocks(self):
        flag = self.make_flag()
        stored = DocumentProcessingJob.objects.create(url=REPORT_STORED, status='completed')
        DocumentProcessingJob.objects.filter(id=stored.id).update(
            created_at=timezone.now() - timedelta(days=400))
        stats, _ = self.run_hunt(_picks(REPORT_FILE, 0.95), flag_ids=[flag.id])
        flag.refresh_from_db()
        self.assertEqual((flag.status, flag.hunt_status), ('pending', 'found'))
        self.assertIsNone(flag.processing_job)
        self.assertEqual(DocumentProcessingJob.objects.count(), 1)
        picked = next(c for c in flag.candidates if c.get('jev_pick'))
        self.assertTrue(picked['jev_verdict'].startswith(
            f'passed the gates, not queued: existing job {stored.id} was created'))

    def test_failed_variant_job_leaves_the_flag_for_review(self):
        flag = self.make_flag()
        DocumentProcessingJob.objects.create(url=REPORT_STORED, status='failed', error_message='docling crashed')
        stats, _ = self.run_hunt(_picks(REPORT_FILE, 0.95), flag_ids=[flag.id])
        flag.refresh_from_db()
        self.assertEqual(flag.hunt_status, 'found')
        self.assertEqual(stats['awaiting_review'], 1)
        self.assertEqual(DocumentProcessingJob.objects.count(), 1)

    def test_variant_job_another_flag_holds_blocks_a_jev_pick(self):
        flag = self.make_flag()
        stored = DocumentProcessingJob.objects.create(url=REPORT_STORED, status='completed')
        other = self.make_flag(title='Acme Gold Files Rio Blanco Technical Report', url=NEWS + 'filed/',
                               release=date(2026, 8, 20), company=flag.news_release.company,
                               status='reviewed_processed', hunt_status='auto_queued', processing_job=stored)
        self.run_hunt(_picks(REPORT_FILE, 0.95), flag_ids=[flag.id])
        flag.refresh_from_db()
        self.assertEqual(flag.hunt_status, 'found')
        self.assertEqual(list(stored.source_report_flags.values_list('id', flat=True)), [other.id])

    def test_no_variant_creates_the_job_under_the_canonical_url(self):
        flag = self.make_flag()
        self.run_hunt(_picks(REPORT_FILE, 0.95), flag_ids=[flag.id])
        flag.refresh_from_db()
        self.assertEqual(flag.processing_job.url, REPORT)
        self.assertEqual(flag.processing_job.status, 'pending')


@override_settings(ADMIN_EMAIL='ops@jmi.test', NI43101_NOTIFICATION_EMAIL='reports@jmi.test')
class DigestHuntTests(_HuntFixture, TestCase):
    """The scheduled sweep mails what it queued; nothing queued, nothing sent."""

    def test_jev_auto_queue_is_mailed_with_confidence_and_gates(self):
        flag = self.make_flag()
        stats, deliver = self.run_hunt(_picks(REPORT_FILE, 0.93))
        self.assertEqual(stats['jev_queued'], 1)
        deliver.assert_called_once()
        subject, text, html, recipient = deliver.call_args.args
        self.assertEqual(recipient, 'ops@jmi.test')
        self.assertTrue(subject.startswith('[JMI] Report hunt '))
        self.assertIn("1 auto-queued, 1 on Jev's pick", subject)
        self.assertIn(f'#{flag.id} Acme Gold: {TITLE} (2026-08-10)', text)
        self.assertIn(f'Document: {REPORT_FILE} (14.2 MB)', text)
        self.assertIn('JEV PICK: confidence 0.93, candidate', text)
        self.assertIn('Gates passed: confidence 0.93 >= 0.70; not a URL a reviewer cancelled;', text)
        self.assertIn('size 14.2MB >= 2.5MB', text)
        self.assertIn('new, pending for the GPU', text)
        self.assertIn('<pre', html)

    def test_regex_auto_queue_is_mailed_without_jev_lines(self):
        self.make_flag()
        raw = [{'url': PEA, 'text': 'Rio Blanco PEA', 'is_pdf': True, 'source_page': NEWS}]
        _, deliver = self.run_hunt(None, raw=raw, sizes={PEA: 14.0})
        subject, text = deliver.call_args.args[:2]
        self.assertNotIn("Jev's pick", subject)
        self.assertIn('Regex pick, score', text)
        self.assertNotIn('JEV PICK', text)

    def test_variant_job_is_named_in_the_digest(self):
        self.make_flag()
        stored = DocumentProcessingJob.objects.create(url=REPORT_STORED, status='completed')
        _, deliver = self.run_hunt(_picks(REPORT_FILE, 0.95))
        text = deliver.call_args.args[1]
        self.assertIn(f'Job {stored.id}: already on file (completed); the flag closed on it with no GPU run.',
                      text)
        self.assertIn(f'cache-buster URL {REPORT_STORED}', text)

    def test_nothing_queued_sends_nothing(self):
        flag = self.make_flag()
        stats, deliver = self.run_hunt(_picks(REPORT_FILE, 0.4))
        flag.refresh_from_db()
        self.assertEqual((stats['auto_queued'], flag.hunt_status), (0, 'found'))
        deliver.assert_not_called()

    def test_a_targeted_rehunt_sends_nothing(self):
        flag = self.make_flag()
        stats, deliver = self.run_hunt(_picks(REPORT_FILE, 0.95), flag_ids=[flag.id])
        self.assertEqual(stats['auto_queued'], 1)
        deliver.assert_not_called()

    def test_a_mail_failure_does_not_fail_the_hunt(self):
        flag = self.make_flag()
        stats, deliver = self.run_hunt(_picks(REPORT_FILE, 0.95),
                                       deliver=mock.Mock(side_effect=RuntimeError('SendGrid 400')))
        flag.refresh_from_db()
        deliver.assert_called_once()
        self.assertEqual((stats['auto_queued'], flag.hunt_status), (1, 'auto_queued'))

    def test_a_digest_bug_never_reopens_a_queued_flag(self):
        flag = self.make_flag()
        with mock.patch.object(report_hunt_digest, 'entry', side_effect=RuntimeError('boom')):
            stats, deliver = self.run_hunt(_picks(REPORT_FILE, 0.95))
        flag.refresh_from_db()
        self.assertEqual((flag.status, flag.hunt_status), ('reviewed_processed', 'auto_queued'))
        self.assertEqual((stats['auto_queued'], stats['awaiting_review']), (1, 0))
        deliver.assert_not_called()

    def test_dry_run_sends_nothing(self):
        self.make_flag()
        deliver = mock.Mock()
        from core.tasks import hunt_technical_reports_task
        with mock.patch.object(notifications, '_deliver', deliver):
            hunt_technical_reports_task(dry_run=True)
        deliver.assert_not_called()


class DigestRecipientTests(SimpleTestCase):
    ENTRY = {
        'flag_id': 7, 'company': 'Acme Gold', 'title': TITLE, 'release_date': '2026-08-10',
        'project': 'rio blanco', 'report_type': 'pea', 'url': REPORT, 'size_mb': 14.2, 'score': 95,
        'score_reasons': ['project match'], 'job_id': 3, 'job_created': True, 'job_status': 'pending',
        'job_url': '', 'by_jev': False, 'confidence': None, 'rank': None, 'options': None,
        'gates_passed': [],
    }

    def _send(self, entries=None):
        deliver = mock.Mock(return_value=True)
        with mock.patch.object(notifications, '_deliver', deliver):
            sent = notifications.send_report_hunt_digest([self.ENTRY] if entries is None else entries)
        return sent, deliver

    @override_settings(ADMIN_EMAIL='ops@jmi.test', NI43101_NOTIFICATION_EMAIL='reports@jmi.test')
    def test_admin_email_first(self):
        sent, deliver = self._send()
        self.assertTrue(sent)
        self.assertEqual(deliver.call_args.args[3], 'ops@jmi.test')

    @override_settings(ADMIN_EMAIL='admin@example.com', NI43101_NOTIFICATION_EMAIL='reports@jmi.test')
    def test_the_settings_default_falls_back_to_the_report_mailbox(self):
        # Production on 2026-09-29: no ADMIN_EMAIL in .env.
        _, deliver = self._send()
        self.assertEqual(deliver.call_args.args[3], 'reports@jmi.test')

    @override_settings(ADMIN_EMAIL='admin@example.com', NI43101_NOTIFICATION_EMAIL='notifications@example.com')
    def test_no_real_recipient_sends_nothing(self):
        sent, deliver = self._send()
        self.assertFalse(sent)
        deliver.assert_not_called()

    @override_settings(ADMIN_EMAIL='ops@jmi.test')
    def test_no_entries_sends_nothing(self):
        sent, deliver = self._send([])
        self.assertFalse(sent)
        deliver.assert_not_called()

    def test_format_counts_and_footer(self):
        jev_entry = dict(self.ENTRY, flag_id=8, by_jev=True, confidence=0.97, rank=4, options=5,
                         gates_passed=['confidence 0.97 >= 0.70', 'size 20.7MB >= 2.5MB'])
        subject, text, _ = report_hunt_digest.format_digest(
            [self.ENTRY, jev_entry], {'flags_hunted': 12, 'auto_queued': 2, 'jev_queued': 1},
            day=date(2026, 9, 30))
        self.assertEqual(subject, "Report hunt 2026-09-30: 2 auto-queued, 1 on Jev's pick")
        self.assertIn('JEV PICK: confidence 0.97, candidate 4 of 5', text)
        self.assertIn('Gates passed: confidence 0.97 >= 0.70; size 20.7MB >= 2.5MB', text)
        self.assertIn('/admin/news-flags-reports?tab=queue', text)
        self.assertIn('Hunt: flags_hunted 12, auto_queued 2, jev_queued 1', text)
