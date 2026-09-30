"""
c06: Jev picks the technical report from the hunter's ranked shortlist when
the regex gates block every candidate (core/report_decisions.py), and the
read-only replay command.

core.jev.ask is mocked throughout; the network, DNS and the GPU queue too.
"""
import io
import json
from datetime import date, timedelta
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from core import jev, report_decisions as rd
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


def _response(choice, confidence, probabilities=None):
    probabilities = probabilities or {choice: confidence, 'none': round(1 - confidence, 2)}
    return SimpleNamespace(
        answers={'pick': SimpleNamespace(choice=choice, confidence=confidence, probabilities=probabilities)},
        model='typesafe/jev-1.13-test', usage=SimpleNamespace(input_tokens=2100))


def _picks(filename, confidence):
    """A mocked jev.ask that picks the option whose file is `filename`, wherever it ranks."""
    def ask(state, questions, purpose=''):
        key = next(k for k, v in state['candidates'].items() if v['file'] == filename)
        return _response(key, confidence)
    return ask


def _ask_kw(response):
    return {'side_effect': response} if callable(response) else {'return_value': response}


# A PEA results release whose report file says "Technical Report", not "PEA":
# the regex type gate refuses it (DLP/Kootenay shape), Jev can read it.
TITLE = 'Acme Gold Announces Positive Preliminary Economic Assessment for the Rio Blanco Project'
NEWS = 'https://acme.com/news/rio-blanco-pea/'
REPORT_FILE = 'Rio-Blanco-Technical-Report-2026.pdf'
REPORT = f'https://acme.com/wp-content/uploads/2026/08/{REPORT_FILE}'
DECK = 'https://acme.com/wp-content/uploads/2026/08/Acme-Corporate-Presentation.pdf'


def _target(title=TITLE, release=date(2026, 8, 10), project='rio blanco', news_url=NEWS):
    return rh.HuntTarget(flag_id=1, title=title, news_url=news_url, release_date=release,
                         category=rh.classify_release(title), report_type=rh.detect_report_type(title),
                         project=project, company_name='Acme Gold', company_website='https://acme.com')


def _scored(target, url, size, text='', source=''):
    return rh.score_candidate({'url': url, 'text': text, 'is_pdf': True, 'size_mb': size,
                               'source_page': source or 'https://acme.com/projects/rio-blanco/'}, target)


def _pick(choice, confidence, options=2):
    return rd.ReportPick(choice=choice, confidence=confidence, probabilities={choice: confidence},
                         model='jev-test', input_tokens=10, options=options)


class DecideTests(SimpleTestCase):
    """The code gates hold whatever Jev says."""

    def setUp(self):
        self.target = _target()
        self.report = _scored(self.target, REPORT, 14.2)
        self.deck = _scored(self.target, DECK, 6.0)
        self.cands = [self.deck, self.report]

    def test_regex_gates_block_the_report(self):
        # The premise: without Jev this flag waits for a person.
        self.assertFalse(self.report['type_matched'])
        self.assertIsNone(rh.pick_auto_queue_candidate(sorted(self.cands, key=lambda c: -c['score'])))

    def test_confident_pick_that_clears_the_gates_queues(self):
        with _jev():
            d = rd.decide(_pick('c2', 0.93), self.cands, self.target)
        self.assertTrue(d.queue)
        self.assertIs(d.candidate, self.report)

    def test_none_and_unknown_choice_never_queue(self):
        with _jev():
            self.assertEqual(rd.decide(_pick('none', 0.99), self.cands, self.target).verdict, 'none')
            self.assertEqual(rd.decide(_pick('c9', 0.99), self.cands, self.target).verdict, 'none')
            self.assertEqual(rd.decide(None, self.cands, self.target).verdict, 'no answer')

    def test_threshold_from_settings_with_a_floor(self):
        with _jev(REPORT_PICK_MIN_CONFIDENCE=0.8):
            self.assertEqual(rd.decide(_pick('c2', 0.79), self.cands, self.target).verdict, 'low confidence')
        # Q2 Metals' announcement PDF came back at 0.47: never below 0.5.
        with _jev(REPORT_PICK_MIN_CONFIDENCE=0.3):
            self.assertEqual(rd.min_confidence(), 0.5)
            self.assertFalse(rd.decide(_pick('c2', 0.47), self.cands, self.target).queue)

    def test_size_floor_is_hard(self):
        small = _scored(self.target, 'https://acme.com/wp-content/uploads/2026/08/Rio-Blanco-TR-2026.pdf', 1.9)
        with _jev():
            d = rd.decide(_pick('c1', 0.99, 1), [small], self.target)
        self.assertFalse(d.queue)
        self.assertIn('below the 2.5MB report floor', d.reasons[0])

    def test_unknown_size_gets_one_head_after_the_free_gates(self):
        unsized = _scored(self.target, REPORT, None)
        lookup = mock.Mock(return_value=15.6)
        with _jev():
            d = rd.decide(_pick('c1', 0.95, 1), [unsized], self.target, size_lookup=lookup)
        lookup.assert_called_once_with(REPORT)
        self.assertTrue(d.queue)
        self.assertEqual(unsized['size_mb'], 15.6)
        # A pick a free gate refuses costs no request.
        old = _scored(self.target, 'https://acme.com/wp-content/uploads/2024/03/Rio-Blanco-PEA-2024.pdf', None)
        lookup.reset_mock()
        with _jev():
            d = rd.decide(_pick('c1', 0.95, 1), [old], self.target, size_lookup=lookup)
        lookup.assert_not_called()
        self.assertEqual(d.verdict, 'blocked')

    def test_unsized_without_lookup_is_blocked(self):
        with _jev():
            d = rd.decide(_pick('c1', 0.95, 1), [_scored(self.target, REPORT, None)], self.target)
        self.assertEqual(d.reasons, ['size unconfirmed'])

    def test_older_report_of_the_project_is_blocked(self):
        # Omai #220: the 2024 Wenot PEA against a 2026 PEA announcement.
        old = _scored(self.target, 'https://acme.com/files/rio_blanco_pea_final_may_21_2024.pdf', 57.0)
        with _jev():
            d = rd.decide(_pick('c1', 0.99, 1), [old], self.target)
        self.assertFalse(d.queue)
        self.assertIn('older than a report for this release', d.reasons[0])

    def test_undated_pick_for_a_results_release_is_blocked(self):
        # Outcrop #239: Jev took the undated 2023 Santa Ana MRE at 0.92.
        title = 'Outcrop Silver Announces Updated Mineral Resource Estimate for the Santa Ana Project'
        target = _target(title, date(2026, 9, 14), 'santa ana', 'https://outcropsilver.com/news/x/')
        c = _scored(target, 'https://outcropsilver.com/site/assets/files/6003/'
                            '0723022_santa_ana_mineral_resource_estimate_ni_43-101_s.pdf', 5.1)
        with _jev():
            d = rd.decide(_pick('c1', 0.92, 1), [c], target)
        self.assertFalse(d.queue)
        self.assertIn('undated', d.reasons[0])

    def test_results_release_needs_the_link_or_the_year(self):
        # Dated inside the vintage slack but in the year before the release,
        # found on a project page: not trusted for a results release.
        target = _target(release=date(2026, 2, 10))
        prior_year = 'https://acme.com/wp-content/uploads/2025/11/Rio-Blanco-Technical-Report.pdf'
        c = _scored(target, prior_year, 12.0)
        self.assertFalse(c['vintage_blocked'])
        with _jev():
            d = rd.decide(_pick('c1', 0.95, 1), [c], target)
            self.assertIn('not linked from the release', d.reasons[0])
            linked = _scored(target, prior_year, 12.0, source=NEWS)
            self.assertTrue(rd.decide(_pick('c1', 0.95, 1), [linked], target).queue)

    FILED = ('Acme Gold Files NI 43-101 Technical Report for Updated Mineral Resource Estimate '
             'at Rio Blanco')

    def test_filed_release_blocks_an_undated_unlinked_report(self):
        # b39: on filing day the project page may still hold only the
        # previous undated 'Technical Report'. The regex route refuses it
        # (type not confirmed without a link or a date); a Jev pick must too.
        target = _target(self.FILED)
        self.assertEqual(target.category, rh.CATEGORY_FILED)
        c = _scored(target, 'https://acme.com/files/Rio-Blanco-Technical-Report.pdf', 20.0)
        self.assertFalse(c['vintage_blocked'])
        self.assertFalse(rh.is_auto_queueable(c))
        with _jev():
            d = rd.decide(_pick('c1', 0.95, 1), [c], target)
        self.assertEqual(d.verdict, 'blocked')
        self.assertIn('undated and not linked from the filing release', d.reasons[0])

    def test_filed_release_accepts_a_linked_or_recently_dated_report(self):
        target = _target(self.FILED)
        linked = _scored(target, 'https://acme.com/files/Rio-Blanco-Technical-Report.pdf', 20.0,
                         source=NEWS)
        dated = _scored(target, 'https://acme.com/wp-content/uploads/2026/07/Rio-Blanco-Technical-Report.pdf',
                        20.0)
        self.assertEqual(dated['newest_date'][:7], '2026-07')
        with _jev():
            self.assertTrue(rd.decide(_pick('c1', 0.95, 1), [linked], target).queue)
            self.assertTrue(rd.decide(_pick('c1', 0.95, 1), [dated], target).queue)

    def test_pick_other_than_a_candidate_held_for_its_size_is_blocked(self):
        # The regex walk stopped at an unsized candidate that passes every
        # other gate, so a person decides; Jev preferring another file does
        # not settle that.
        held = _scored(self.target, 'https://acme.com/wp-content/uploads/2026/08/Rio-Blanco-PEA-2026.pdf', None)
        cands = [held, self.report]
        self.assertIsNone(rh.pick_auto_queue_candidate(cands))
        self.assertIs(rh.held_for_size(cands), held)
        with _jev():
            d = rd.decide(_pick('c2', 0.95), cands, self.target)
            self.assertEqual(d.verdict, 'blocked')
            self.assertIn('c1 passes every regex gate but size', d.reasons[-1])
            # Jev may confirm the held candidate itself, once a HEAD sizes it.
            d = rd.decide(_pick('c1', 0.95), cands, self.target, size_lookup=lambda url: 15.0)
        self.assertTrue(d.queue)
        self.assertIs(d.candidate, held)
        # A held candidate a reviewer cancelled no longer holds the walk.
        self.assertIsNone(rh.held_for_size(cands, {rh.canonical_document_url(held['url'])}))

    def test_news_release_and_rejected_url_are_blocked(self):
        nr = _scored(self.target, 'https://acme.com/wp-content/uploads/2026/08/acme_nr_rio_blanco_pea.pdf', 4.6)
        with _jev():
            self.assertIn('news release', rd.decide(_pick('c1', 0.99, 1), [nr], self.target).reasons[0])
            d = rd.decide(_pick('c2', 0.99), self.cands, self.target,
                          rejected_urls={rh.canonical_document_url(REPORT)})
        self.assertIn('cancelled', d.reasons[0])

    def test_annotate_records_the_pick_on_the_shortlist(self):
        pick = rd.ReportPick(choice='c2', confidence=0.93, probabilities={'c1': 0.03, 'c2': 0.95, 'none': 0.02},
                             model='jev-test', input_tokens=10, options=2)
        with _jev():
            d = rd.decide(pick, self.cands, self.target)
        rd.annotate(self.cands, d)
        self.assertEqual(self.deck['jev_probability'], 0.03)
        self.assertNotIn('jev_pick', self.deck)
        self.assertTrue(self.report['jev_pick'])
        self.assertEqual(self.report['jev_confidence'], 0.93)
        self.assertEqual(self.report['jev_verdict'], 'queued')
        json.dumps(self.cands)  # still JSONField-safe


class AssessTests(SimpleTestCase):

    def setUp(self):
        jev.reset_client()
        self.target = _target()
        self.cands = [_scored(self.target, DECK, 6.0), _scored(self.target, REPORT, 14.2)]

    def test_state_and_options(self):
        state = rd.build_state(self.target, self.cands)
        self.assertEqual(state['headline'], TITLE)
        self.assertEqual(state['project'], 'rio blanco')
        self.assertEqual(state['report_type'], 'preliminary economic assessment (PEA)')
        self.assertEqual(state['release_date'], '2026-08-10')
        self.assertEqual(state['candidates']['c2']['file'], REPORT_FILE)
        self.assertEqual(state['candidates']['c2']['size'], '14.2 MB')
        self.assertEqual(state['candidates']['c1']['found_on'], 'a page on the company website')
        qs = rd.questions(state)
        self.assertEqual(set(qs['pick'].criteria), {'c1', 'c2', 'none'})

    def test_answer_is_read(self):
        with _jev(), mock.patch('core.jev.ask', return_value=_response('c2', 0.93)) as ask:
            pick = rd.assess(self.target, self.cands)
        self.assertEqual((pick.choice, pick.index, pick.options), ('c2', 1, 2))
        self.assertEqual(ask.call_args.kwargs['purpose'], 'report-pick')

    def test_failure_disabled_and_switched_off_are_no_opinion(self):
        with _jev(), mock.patch('core.jev.ask', return_value=None):
            self.assertIsNone(rd.assess(self.target, self.cands))
        with _jev(REPORT_PICK_ENABLED=False), mock.patch('core.jev.ask') as ask:
            self.assertIsNone(rd.assess(self.target, self.cands))
        ask.assert_not_called()
        with _jev(ENABLED=False), mock.patch('core.jev.ask') as ask:
            self.assertIsNone(rd.assess(self.target, self.cands))
        ask.assert_not_called()
        with _jev(), mock.patch('core.jev.ask', return_value=SimpleNamespace(answers={})):
            self.assertIsNone(rd.assess(self.target, self.cands))


class _Fixture:
    def make_flag(self, title=TITLE, release=date(2026, 8, 10), url=NEWS, company=None, **kw):
        if company is None:
            company = Company.objects.create(name='Acme Gold', status='public', ticker_symbol='ACM',
                                             exchange='TSXV', website='https://acme.com', is_active=True)
            Project.objects.create(company=company, name='Rio Blanco Project', country='Chile',
                                   primary_commodity='gold')
        nr = NewsRelease.objects.create(company=company, title=title, url=url, release_date=release,
                                        release_type='other')
        return NewsReportFlag.objects.create(news_release=nr, detected_keywords=['pea'], **kw)


class HuntTaskTests(_Fixture, TestCase):
    """Through hunt_technical_reports_task, the same queue path as a regex pick."""

    RAW = [
        {'url': DECK, 'text': 'Corporate presentation', 'is_pdf': True, 'source_page': NEWS},
        {'url': REPORT, 'text': 'Technical Report', 'is_pdf': True,
         'source_page': 'https://acme.com/projects/rio-blanco/'},
    ]

    def setUp(self):
        jev.reset_client()

    def _run(self, flag, response=None, sizes=None, raw=None, **jev_overrides):
        sizes = {DECK: 6.0, REPORT: 14.2} if sizes is None else sizes
        size_fn = sizes if callable(sizes) else sizes.get
        raw = raw or self.RAW

        async def gather(website, targets):
            return {t.flag_id: [dict(c) for c in raw] for t in targets}

        from core.tasks import hunt_technical_reports_task
        with _jev(**jev_overrides), \
                mock.patch.object(rh, 'gather_company_candidates', gather), \
                mock.patch.object(rh, 'is_safe_candidate_url', return_value=True), \
                mock.patch.object(rh, 'head_size_mb', side_effect=size_fn) as head, \
                mock.patch('core.security_utils.is_safe_url', return_value=(True, '')), \
                mock.patch('core.jev.ask', **_ask_kw(response)) as ask:
            stats = hunt_technical_reports_task(flag_ids=[flag.id])
        flag.refresh_from_db()
        return stats, ask, head

    @staticmethod
    def _report(flag):
        return next(c for c in flag.candidates if c['url'] == REPORT)

    def test_jev_pick_is_queued_and_marked(self):
        flag = self.make_flag()
        stats, ask, _ = self._run(flag, _picks(REPORT_FILE, 0.93))
        rank = flag.candidates.index(self._report(flag)) + 1
        self.assertEqual(ask.call_count, 1)
        self.assertEqual((stats['auto_queued'], stats['jev_queued'], stats['jev_asked']), (1, 1, 1))
        self.assertEqual(flag.status, 'reviewed_processed')
        self.assertEqual(flag.hunt_status, 'auto_queued')
        self.assertEqual(flag.processing_job.url, REPORT)
        self.assertEqual(flag.processing_job.document_type, 'pea')
        self.assertEqual(flag.report_type, 'pea')
        self.assertIn(f"Jev's pick (confidence 0.93, candidate {rank} of 2", flag.review_notes)
        self.assertTrue(self._report(flag)['jev_pick'])
        self.assertEqual(self._report(flag)['jev_verdict'], 'queued')

    def test_regex_pick_never_asks_jev(self):
        # A file that names the PEA passes the regex route on its own.
        pea = 'https://acme.com/wp-content/uploads/2026/08/Rio-Blanco-PEA-2026.pdf'
        flag = self.make_flag()
        stats, ask, _ = self._run(flag, _picks('Rio-Blanco-PEA-2026.pdf', 0.99), sizes={pea: 14.0},
                                  raw=[{'url': pea, 'text': 'Rio Blanco PEA', 'is_pdf': True,
                                        'source_page': NEWS}])
        ask.assert_not_called()
        self.assertEqual((stats['auto_queued'], stats['jev_queued'], stats['jev_asked']), (1, 0, 0))
        self.assertIn('Auto-queued by report hunter (score', flag.review_notes)
        self.assertNotIn('jev_probability', flag.candidates[0])

    def test_jev_down_leaves_the_flag_for_review(self):
        flag = self.make_flag()
        stats, ask, _ = self._run(flag, None)
        self.assertEqual(ask.call_count, 1)
        self.assertEqual((flag.status, flag.hunt_status), ('pending', 'found'))
        self.assertFalse(DocumentProcessingJob.objects.exists())
        self.assertFalse(any('jev_probability' in c for c in flag.candidates))
        self.assertEqual(stats['jev_queued'], 0)

    def test_switch_off_skips_the_call(self):
        flag = self.make_flag()
        stats, ask, _ = self._run(flag, _picks(REPORT_FILE, 0.99), REPORT_PICK_ENABLED=False)
        ask.assert_not_called()
        self.assertEqual(flag.hunt_status, 'found')
        self.assertEqual(stats['jev_asked'], 0)

    def test_low_confidence_is_recorded_not_queued(self):
        flag = self.make_flag()
        self._run(flag, _picks(REPORT_FILE, 0.55))
        self.assertEqual(flag.hunt_status, 'found')
        self.assertFalse(DocumentProcessingJob.objects.exists())
        picked = self._report(flag)
        self.assertTrue(picked['jev_pick'])
        self.assertTrue(picked['jev_verdict'].startswith('low confidence: confidence 0.55 < 0.70'))

    def test_small_pick_is_not_queued(self):
        flag = self.make_flag()
        self._run(flag, _picks(REPORT_FILE, 0.95), sizes={DECK: 6.0, REPORT: 0.8})
        self.assertEqual(flag.hunt_status, 'found')
        self.assertIn('below the 2.5MB report floor', self._report(flag)['jev_verdict'])

    def test_unsized_pick_is_sized_by_the_hunt(self):
        # The ranking's HEAD on the report fails; only the Jev step's own
        # HEAD confirms it (a pick at rank 4-5 has had none at all).
        flag = self.make_flag()
        calls = {'n': 0}

        def size(url):
            if url == REPORT:
                calls['n'] += 1
                return None if calls['n'] == 1 else 14.2
            return 6.0

        stats, _, _ = self._run(flag, _picks(REPORT_FILE, 0.95), sizes=size)
        self.assertEqual(calls['n'], 2)
        self.assertEqual(stats['jev_queued'], 1)
        self.assertEqual(self._report(flag)['size_mb'], 14.2)

    def test_existing_older_job_still_blocks_a_jev_pick(self):
        flag = self.make_flag()
        job = DocumentProcessingJob.objects.create(url=REPORT, status='completed')
        DocumentProcessingJob.objects.filter(id=job.id).update(created_at=timezone.now() - timedelta(days=400))
        stats, _, _ = self._run(flag, _picks(REPORT_FILE, 0.95))
        self.assertEqual((flag.status, flag.hunt_status), ('pending', 'found'))
        self.assertIsNone(flag.processing_job)
        self.assertEqual(stats['jev_queued'], 0)
        self.assertTrue(self._report(flag)['jev_verdict'].startswith(
            'passed the gates, not queued: existing job'))

    def _job_held_by_another_flag(self, flag, url):
        # Created after this release and tied to a flag 10 days from it, so
        # _report_job_conflict alone lets it through.
        job = DocumentProcessingJob.objects.create(url=url, status='completed')
        other = self.make_flag(title='Acme Gold Files Rio Blanco Technical Report', url=NEWS + 'filed/',
                               release=date(2026, 8, 20), company=flag.news_release.company,
                               status='reviewed_processed', hunt_status='auto_queued', processing_job=job)
        return job, other

    def test_job_another_flag_holds_blocks_a_jev_pick(self):
        # The survey's caveat: a wrong pick of an already-ingested document
        # closes the flag with no GPU spend and nothing for the audit to see.
        flag = self.make_flag()
        job, other = self._job_held_by_another_flag(flag, REPORT)
        from core.tasks import _report_job_conflict
        self.assertEqual(_report_job_conflict(job, flag), '')
        stats, ask, _ = self._run(flag, _picks(REPORT_FILE, 0.95))
        self.assertEqual(ask.call_count, 1)
        self.assertEqual((flag.status, flag.hunt_status), ('pending', 'found'))
        self.assertIsNone(flag.processing_job)
        self.assertEqual((stats['auto_queued'], stats['jev_queued'], stats['awaiting_review']), (0, 0, 1))
        self.assertEqual(list(job.source_report_flags.values_list('id', flat=True)), [other.id])
        self.assertEqual(self._report(flag)['jev_verdict'],
                         f'passed the gates, not queued: existing job {job.id} already closed '
                         f"flag(s) {other.id}: a Jev pick never takes over another flag's document")

    def test_regex_pick_may_still_share_another_flags_job(self):
        # An announcement and the later filing of one report share a job on
        # the regex route's project and type match, as before c06.
        pea = 'https://acme.com/wp-content/uploads/2026/08/Rio-Blanco-PEA-2026.pdf'
        flag = self.make_flag()
        job, _other = self._job_held_by_another_flag(flag, pea)
        stats, ask, _ = self._run(flag, _picks('Rio-Blanco-PEA-2026.pdf', 0.99), sizes={pea: 14.0},
                                  raw=[{'url': pea, 'text': 'Rio Blanco PEA', 'is_pdf': True,
                                        'source_page': NEWS}])
        ask.assert_not_called()
        self.assertEqual(stats['auto_queued'], 1)
        self.assertEqual(flag.processing_job_id, job.id)

    def test_a_bug_in_the_jev_step_does_not_stop_the_hunt(self):
        flag = self.make_flag()
        with mock.patch.object(rd, 'decide', side_effect=RuntimeError('boom')):
            stats, _, _ = self._run(flag, _picks(REPORT_FILE, 0.95))
        self.assertEqual(flag.hunt_status, 'found')
        self.assertEqual(stats['awaiting_review'], 1)


class ReplayCommandTests(_Fixture, TestCase):
    """Read-only: prints what it would queue, never writes or queues."""

    def setUp(self):
        jev.reset_client()

    def _dismissed(self):
        return self.make_flag(
            status='reviewed_false_positive', hunt_status='found', hunt_attempts=2,
            review_notes='not a technical report',
            candidates=[
                {'url': DECK, 'text': 'Corporate presentation', 'is_pdf': True, 'size_mb': 6.0,
                 'source_page': NEWS},
                {'url': REPORT, 'text': 'Technical Report', 'is_pdf': True, 'size_mb': 14.2,
                 'source_page': 'https://acme.com/projects/rio-blanco/'},
            ])

    def _call(self, *args, response=None):
        out = io.StringIO()
        with _jev(), mock.patch('core.jev.ask', **_ask_kw(response)) as ask, \
                mock.patch.object(rh, 'head_size_mb') as head:
            call_command('jev_report_pick_replay', *args, stdout=out)
        return out.getvalue(), ask, head

    def test_lists_the_pick_and_changes_nothing(self):
        flag = self._dismissed()
        before = NewsReportFlag.objects.filter(id=flag.id).values().get()
        out, ask, head = self._call(response=_picks(REPORT_FILE, 0.94))
        self.assertIn('== jev: would queue: 1', out)
        self.assertIn(REPORT_FILE, out)
        self.assertIn('1 document(s) not on file', out)
        self.assertEqual(ask.call_count, 1)
        head.assert_not_called()
        self.assertFalse(DocumentProcessingJob.objects.exists())
        self.assertEqual(NewsReportFlag.objects.filter(id=flag.id).values().get(), before)

    def test_dry_run_calls_nothing(self):
        self._dismissed()
        out, ask, _ = self._call('--dry-run', response=_picks(REPORT_FILE, 0.94))
        ask.assert_not_called()
        self.assertIn('== not asked: 1', out)

    def test_json_and_scope(self):
        flag = self._dismissed()
        pending = self.make_flag(title=TITLE + ' (repost)', url=NEWS + 'b/', hunt_status='found',
                                 candidates=flag.candidates, company=flag.news_release.company)
        out, _, _ = self._call('--json', response=_picks(REPORT_FILE, 0.94))
        data = json.loads(out)
        self.assertEqual([r['flag_id'] for r in data['rows']], [flag.id])
        self.assertEqual(data['rows'][0]['verdict'], 'queue')
        self.assertEqual(data['summary']['new_documents'], 1)
        out, _, _ = self._call('--json', '--include-found', response=_picks(REPORT_FILE, 0.94))
        self.assertEqual({r['flag_id'] for r in json.loads(out)['rows']}, {flag.id, pending.id})

    def test_existing_older_job_is_reported_not_queued(self):
        flag = self._dismissed()
        job = DocumentProcessingJob.objects.create(url=REPORT, status='completed')
        DocumentProcessingJob.objects.filter(id=job.id).update(created_at=timezone.now() - timedelta(days=400))
        out, _, _ = self._call(response=_picks(REPORT_FILE, 0.94))
        self.assertIn('jev: not queued', out)
        self.assertIn(f'existing job {job.id}', out)
        self.assertEqual(NewsReportFlag.objects.get(id=flag.id).status, 'reviewed_false_positive')

    def test_job_another_flag_holds_is_reported_not_queued(self):
        flag = self._dismissed()
        job = DocumentProcessingJob.objects.create(url=REPORT, status='completed')
        other = self.make_flag(title='Acme Gold Files Rio Blanco Technical Report', url=NEWS + 'filed/',
                               release=date(2026, 8, 20), company=flag.news_release.company,
                               status='reviewed_processed', processing_job=job)
        out, _, _ = self._call('--json', response=_picks(REPORT_FILE, 0.94))
        row = json.loads(out)['rows'][0]
        self.assertEqual(row['flag_id'], flag.id)
        self.assertEqual(row['outcome'], f'jev: not queued, existing job {job.id} already closed '
                                         f"flag(s) {other.id}: a Jev pick never takes over another "
                                         f"flag's document")
        self.assertEqual(DocumentProcessingJob.objects.count(), 1)

    def test_job_under_a_cache_buster_url_is_reported_as_a_reingest(self):
        # Goldstrike #119: job 4363 holds the report under '?v=090508'; the
        # hunt's canonical get_or_create would not find it.
        self._dismissed()
        job = DocumentProcessingJob.objects.create(url=REPORT + '?v=090508', status='completed')
        out, _, _ = self._call('--json', response=_picks(REPORT_FILE, 0.94))
        data = json.loads(out)
        # The flag closes on the job the hunt would find; no GPU run.
        self.assertEqual(data['rows'][0]['outcome'], f'jev: would queue, closes on job {job.id} (completed)')
        self.assertEqual(data['rows'][0]['variant_job'], f'{job.id} (completed)')
        self.assertEqual((data['summary']['new_documents'], data['summary']['on_file_flags']), (0, 1))
        self.assertEqual(DocumentProcessingJob.objects.count(), 1)

    def test_always_ask_sends_no_head_for_a_regex_row(self):
        pea = 'https://acme.com/wp-content/uploads/2026/08/Rio-Blanco-PEA-2026.pdf'
        self.make_flag(status='reviewed_false_positive', hunt_status='found', candidates=[
            {'url': pea, 'text': 'Rio Blanco PEA', 'is_pdf': True, 'size_mb': 14.0, 'source_page': NEWS},
            {'url': REPORT, 'text': 'Technical Report', 'is_pdf': True, 'size_mb': None,
             'source_page': 'https://acme.com/projects/rio-blanco/'}])
        out, ask, head = self._call('--always-ask', '--head', response=_picks(REPORT_FILE, 0.94))
        self.assertEqual(ask.call_count, 1)
        head.assert_not_called()
        self.assertIn('== regex route picks it: 1', out)
