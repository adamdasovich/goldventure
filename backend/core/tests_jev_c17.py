"""
c17: the morning technical-document audit asks Jev what each overnight
ingestion is (core/tech_doc_decisions.py, verify_overnight_technical_ingestions_task,
manage.py jev_tech_doc_sweep).

Jev is never called: core.jev.ask is patched with answers shaped like the
2026-09-28 production calibration (e.g. Cascadia's figure PDF 3506:
map_or_figure 1.0; Wallbridge's ESG report 3411: esg_or_sustainability 1.0;
Dakota's 8-K-wrapped S-K 1300 report 3369: financial_filing 0.67 /
technical_report 0.32). Openings are the E2 fixtures, real first chunks.
"""
from io import StringIO
from types import SimpleNamespace
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings

from core import jev
from core import tech_doc_decisions as tdd
from core.models import (
    Company, Document, DocumentChunk, DocumentProcessingJob, NewsRelease, NewsReportFlag,
)
from core.tasks import verify_overnight_technical_ingestions_task
from core.tests_fix_e2 import (
    CASCADIA_FIGURE_3506, FILLER, LAHONTAN_1004, RC_GOLD_3402, WALLBRIDGE_ESG_3411,
)

JEV_LOG_ONLY = {'ENABLED': True, 'MODEL': 'jev-latest', 'TIMEOUT': 10.0,
                'TECH_DOC_KEEP': 0.80, 'TECH_DOC_REVERT': 0.20, 'TECH_DOC_AUTO_REVERT': False}
JEV_AUTO = dict(JEV_LOG_ONLY, TECH_DOC_AUTO_REVERT=True)

# A genuine report's opening that trips none of the E2 review regexes.
REPORT_OPENING = RC_GOLD_3402
REPORT_BODY = ('Mineral resources were estimated by ordinary kriging within wireframes; the qualified '
               'person verified drill data. ') * 4
# A short release whose opening the regex audit does not recognise (no ticker,
# no dateline): only Jev can name it.
PLAIN_RELEASE = ('## Test Gold Corp. Reports Drilling Progress at Clear Creek. Test Gold Corp. is pleased '
                 'to report that drilling at Clear Creek continues on schedule; results are pending. '
                 'The mineral resource estimate remains as stated in the technical report. ') * 2


def answer(kind, probabilities, confidence=None):
    """A SystemOneResponse-shaped object for the document_kind Choice."""
    choice = SimpleNamespace(choice=kind, probabilities=probabilities,
                             confidence=probabilities[kind] if confidence is None else confidence)
    return SimpleNamespace(answers={'document_kind': choice}, model='typesafe/jev-1.13-test',
                           usage=SimpleNamespace(input_tokens=2400))


REPORT = answer('technical_report', {'technical_report': 1.0})
FIGURE = answer('map_or_figure', {'map_or_figure': 0.98, 'news_release': 0.02})
RELEASE = answer('news_release', {'news_release': 0.93, 'technical_report': 0.07})
ESG = answer('esg_or_sustainability', {'esg_or_sustainability': 1.0})
DAKOTA = answer('financial_filing', {'financial_filing': 0.67, 'technical_report': 0.32, 'news_release': 0.01},
                confidence=0.63)
ASSESSMENT = answer('assessment_or_historic_report',
                    {'assessment_or_historic_report': 0.9, 'technical_report': 0.1})
OTHER = answer('other', {'other': 0.9, 'technical_report': 0.1})


def by_filename(mapping, default=REPORT):
    """side_effect for jev.ask: answer by the state's filename."""
    def ask(state, questions, purpose=''):
        assert set(questions) == {'document_kind'} and purpose == 'tech_doc_kind'
        return mapping.get(state['filename'], default)
    return ask


def assessment_of(response):
    c = response.answers['document_kind']
    return tdd.TechDocAssessment(kind=c.choice, confidence=c.confidence,
                                 p_report=c.probabilities.get('technical_report', 0.0),
                                 probabilities=dict(c.probabilities))


class DecideTests(SimpleTestCase):
    """The thresholds and conditions live in code, not in Jev."""

    def decide(self, response, count=10, **kwargs):
        return tdd.decide(assessment_of(response) if response else None, count, **kwargs)

    @override_settings(JEV=JEV_LOG_ONLY)
    def test_log_only_period(self):
        self.assertEqual(self.decide(None).action, 'none')
        self.assertEqual(self.decide(REPORT).action, 'keep')
        v = self.decide(FIGURE, count=1)
        self.assertEqual((v.action, v.would_revert), ('review', True))
        self.assertIn('log-only', v.reason)

    @override_settings(JEV=JEV_AUTO)
    def test_revert_needs_every_condition(self):
        v = self.decide(FIGURE, count=1)
        self.assertEqual((v.action, v.would_revert), ('revert', True))
        self.assertEqual(self.decide(RELEASE, count=50).action, 'revert')
        # Too long, whatever the class.
        self.assertEqual(self.decide(RELEASE, count=51).action, 'review')
        # Listed classes, never reverted, even short.
        for response in (ESG, ASSESSMENT, answer('financial_filing', {'financial_filing': 1.0}),
                         answer('government_or_academic', {'government_or_academic': 1.0})):
            v = self.decide(response, count=3)
            self.assertEqual((v.action, v.would_revert), ('review', False), response)
        self.assertIn('policy class', self.decide(ASSESSMENT, count=3).reason)
        # Report structure on the first page vetoes.
        v = self.decide(RELEASE, count=3, report_structure=True)
        self.assertEqual((v.action, v.would_revert), ('review', False))

    @override_settings(JEV=JEV_AUTO)
    def test_review_band_and_other(self):
        # Dakota: an 8-K cover over a genuine S-K 1300 report is a review, never a revert.
        v = self.decide(DAKOTA, count=3)
        self.assertEqual(v.action, 'review')
        self.assertIn('unsure', v.reason)
        self.assertEqual(self.decide(OTHER, count=3).action, 'review')
        self.assertEqual(self.decide(answer('technical_report', {'technical_report': 0.79,
                                                                 'news_release': 0.21}), 3).action,
                         'review')
        self.assertEqual(self.decide(answer('technical_report', {'technical_report': 0.8,
                                                                 'news_release': 0.2}), 3).action,
                         'keep')

    @override_settings(JEV=JEV_AUTO)
    def test_spread_out_report_answer_is_a_review_with_its_own_reason(self):
        # Top answer technical_report but p <= TECH_DOC_REVERT: mass spread thin.
        spread = answer('technical_report', {'technical_report': 0.18, 'news_release': 0.17,
                                             'presentation_or_factsheet': 0.17, 'map_or_figure': 0.16,
                                             'other': 0.32}, confidence=0.1)
        v = self.decide(spread, count=3)
        self.assertEqual((v.action, v.would_revert), ('review', False))
        self.assertIn('spread across classes', v.reason)
        self.assertNotIn('never reverted', v.reason)

    @override_settings(JEV=dict(JEV_AUTO, TECH_DOC_REVERT=0.05))
    def test_revert_threshold_from_settings(self):
        self.assertEqual(self.decide(RELEASE, count=3).action, 'review')   # p=0.07 > 0.05
        self.assertEqual(self.decide(FIGURE, count=3).action, 'revert')    # p=0.00


class StateTests(SimpleTestCase):

    def test_state_is_cleaned_and_capped(self):
        state = tdd.build_state(
            'Test Gold Corp',
            'https://testgold.com/files/2026.09.01-Figure-1%20Drill%20Plan.pdf?v=3',
            1, '<!-- image -->  CONTENTS ........................ 12\n\n' + 'x' * 5000, '')
        self.assertEqual(state['filename'], '2026.09.01-Figure-1 Drill Plan.pdf')
        self.assertEqual(state['chunk_count'], 1)
        self.assertTrue(state['first_chunk'].startswith('[image] CONTENTS ... 12 x'))
        self.assertEqual(len(state['first_chunk']), tdd.MAX_CHUNK_CHARS)
        self.assertEqual(state['second_chunk'], '')
        self.assertEqual(tdd.build_state('', 'https://x.com/a.pdf', 2, 'a')['company'], 'the company')

    def test_every_class_named_in_the_spec_is_offered(self):
        self.assertEqual(set(tdd.DOCUMENT_KINDS), {
            'technical_report', 'news_release', 'presentation_or_factsheet', 'map_or_figure',
            'esg_or_sustainability', 'financial_filing', 'government_or_academic',
            'assessment_or_historic_report', 'other'})
        self.assertLessEqual(tdd.REVERTIBLE_KINDS | tdd.POLICY_KINDS, set(tdd.DOCUMENT_KINDS))


@override_settings(TYPESAFE_API_KEY='test-key', JEV=JEV_LOG_ONLY)
class AssessTests(SimpleTestCase):

    def setUp(self):
        jev.reset_client()

    def test_reads_the_choice(self):
        with mock.patch('core.jev.ask', return_value=DAKOTA) as ask:
            a = tdd.assess('Dakota Gold', 'https://x.com/s-k-1300.pdf', 170, 'FORM 8-K', 'second')
        self.assertEqual((a.kind, a.confidence, a.p_report, a.input_tokens),
                         ('financial_filing', 0.63, 0.32, 2400))
        state = ask.call_args[0][0]
        self.assertEqual((state['company'], state['filename'], state['chunk_count'],
                          state['first_chunk'], state['second_chunk']),
                         ('Dakota Gold', 's-k-1300.pdf', 170, 'FORM 8-K', 'second'))
        self.assertIn('p(technical_report)=0.32', a.describe())
        self.assertEqual(a.as_dict()['probabilities'],
                         {'financial_filing': 0.67, 'technical_report': 0.32, 'news_release': 0.01})

    def test_none_on_failure_or_unreadable_answer(self):
        with mock.patch('core.jev.ask', return_value=None):
            self.assertIsNone(tdd.assess('X', 'https://x.com/a.pdf', 3, 'a'))
        with mock.patch('core.jev.ask', return_value=SimpleNamespace(answers={}, model='m', usage=None)):
            self.assertIsNone(tdd.assess('X', 'https://x.com/a.pdf', 3, 'a'))

    @override_settings(TYPESAFE_API_KEY='')
    def test_none_when_jev_not_configured(self):
        with mock.patch('core.jev.ask') as ask:
            self.assertIsNone(tdd.assess('X', 'https://x.com/a.pdf', 3, 'a'))
        ask.assert_not_called()


@override_settings(TYPESAFE_API_KEY='test-key', JEV=JEV_LOG_ONLY)
class MorningAuditJevTests(TestCase):

    def setUp(self):
        jev.reset_client()
        self.company = Company.objects.create(name='Test Gold Corp', status='public',
                                              website='https://testgold.com', is_active=True)

    def make_doc(self, name, first, n, rest=FILLER):
        doc = Document.objects.create(company=self.company, title=name[-40:], document_type='ni43101',
                                      file_url=f'https://testgold.com/reports/{name}')
        DocumentChunk.objects.bulk_create([
            DocumentChunk(document=doc, chunk_index=i, text=first if i == 0 else rest, token_count=100)
            for i in range(n)])
        return doc

    def run_audit(self, mapping, **kwargs):
        with mock.patch('core.jev.ask', side_effect=by_filename(mapping)) as ask:
            result = verify_overnight_technical_ingestions_task(hours=26, **kwargs)
        return result, ask

    def review_of(self, result, doc):
        return next((r for r in result['review'] if r['document'] == doc.id), None)

    def test_jev_unavailable_leaves_the_regex_audit_exactly_as_before(self):
        release = self.make_doc('PR-File-Technical-Report-PEA.pdf', LAHONTAN_1004, 2)
        figure = self.make_doc('2026.09.01-Figure-1-Drill-Plan-Map.pdf', CASCADIA_FIGURE_3506, 1)
        report = self.make_doc('Clear-Creek-43-101.pdf', REPORT_OPENING, 40, REPORT_BODY)
        with mock.patch('core.jev.ask', return_value=None) as ask:
            result = verify_overnight_technical_ingestions_task(hours=26)
        self.assertEqual(ask.call_count, 3)
        self.assertEqual(result['reverted'], [release.id])
        self.assertEqual([r['document'] for r in result['review']], [figure.id])
        self.assertNotIn('jev', result['review'][0])
        self.assertTrue(Document.objects.filter(id=report.id).exists())
        self.assertEqual({v['action'] for v in result['jev']}, {'none'})

    @override_settings(JEV=JEV_AUTO)
    def test_unexpected_error_in_the_jev_path_leaves_the_regex_audit_running(self):
        # An error assess() does not expect (an SDK upgrade rejecting the
        # question, say) must not abort the audit and its regex reverts.
        release = self.make_doc('PR-File-Technical-Report-PEA.pdf', LAHONTAN_1004, 2)
        figure = self.make_doc('2026.09.01-Figure-1-Drill-Plan-Map.pdf', CASCADIA_FIGURE_3506, 1)
        report = self.make_doc('Clear-Creek-43-101.pdf', REPORT_OPENING, 40, REPORT_BODY)
        with mock.patch('core.tech_doc_decisions.questions', side_effect=ValueError('criteria rejected')), \
                mock.patch('core.jev.ask') as ask, \
                self.assertLogs('core.tasks', level='WARNING') as logs:
            result = verify_overnight_technical_ingestions_task(hours=26)
        ask.assert_not_called()
        self.assertEqual(result['reverted'], [release.id])
        self.assertEqual([r['document'] for r in result['review']], [figure.id])
        self.assertTrue(Document.objects.filter(id=report.id).exists())
        self.assertEqual({v['action'] for v in result['jev']}, {'none'})
        self.assertTrue(any('Jev path raised ValueError' in line for line in logs.output), logs.output)

    def test_soft_time_limit_still_stops_the_audit(self):
        from celery.exceptions import SoftTimeLimitExceeded
        self.make_doc('Clear-Creek-43-101.pdf', REPORT_OPENING, 40, REPORT_BODY)
        with mock.patch('core.jev.ask', side_effect=SoftTimeLimitExceeded()), \
                self.assertRaises(SoftTimeLimitExceeded):
            verify_overnight_technical_ingestions_task(hours=26)

    def test_log_only_lists_what_it_would_revert_and_changes_nothing(self):
        figure = self.make_doc('2026.09.01-Figure-1-Drill-Plan-Map.pdf', CASCADIA_FIGURE_3506, 1)
        release = self.make_doc('drilling-update.pdf', PLAIN_RELEASE, 3)
        report = self.make_doc('Clear-Creek-43-101.pdf', REPORT_OPENING, 40, REPORT_BODY)
        result, ask = self.run_audit({'2026.09.01-Figure-1-Drill-Plan-Map.pdf': FIGURE,
                                      'drilling-update.pdf': RELEASE})
        self.assertEqual(ask.call_count, 3)
        self.assertEqual(result['reverted'], [])
        self.assertEqual(Document.objects.count(), 3)
        entry = self.review_of(result, release)
        self.assertIsNotNone(entry, result['review'])
        self.assertIn('would revert (log-only period)', ' '.join(entry['reasons']))
        self.assertTrue(entry['jev']['would_revert'])
        self.assertEqual(entry['jev']['kind'], 'news_release')
        self.assertTrue(self.review_of(result, figure)['jev']['would_revert'])
        self.assertIsNone(self.review_of(result, report))
        self.assertEqual({v['document']: v['action'] for v in result['jev']},
                         {figure.id: 'review', release.id: 'review', report.id: 'keep'})

    @override_settings(JEV=JEV_AUTO)
    def test_auto_revert_removes_a_short_release_the_regex_misses(self):
        release = self.make_doc('drilling-update.pdf', PLAIN_RELEASE, 3)
        job = DocumentProcessingJob.objects.create(url=release.file_url, status='completed',
                                                   document=release)
        news = NewsRelease.objects.create(company=self.company, title='Drilling update',
                                          url='https://testgold.com/news/2', release_date='2026-09-20')
        flag = NewsReportFlag.objects.create(news_release=news, status='reviewed_processed',
                                             hunt_status='auto_queued', processing_job=job,
                                             candidates=[{'url': release.file_url}])
        report = self.make_doc('Clear-Creek-43-101.pdf', REPORT_OPENING, 40, REPORT_BODY)

        dry, _ = self.run_audit({'drilling-update.pdf': RELEASE}, dry_run=True)
        self.assertEqual(dry['reverted'], [release.id])
        self.assertTrue(Document.objects.filter(id=release.id).exists())

        result, _ = self.run_audit({'drilling-update.pdf': RELEASE})
        self.assertEqual(result['reverted'], [release.id])
        self.assertFalse(Document.objects.filter(id=release.id).exists())
        self.assertTrue(Document.objects.filter(id=report.id).exists())
        job.refresh_from_db()
        self.assertEqual(job.status, 'cancelled')
        self.assertIn('named news_release by Jev (p(technical_report)=0.07)', job.error_message)
        flag.refresh_from_db()
        self.assertEqual((flag.status, flag.hunt_status), ('pending', 'found'))

    @override_settings(JEV=JEV_AUTO)
    def test_auto_revert_never_touches_long_listed_or_structured_documents(self):
        esg = self.make_doc('WM_2025_ESG Report_FINAL.pdf', WALLBRIDGE_ESG_3411, 56)
        long_release = self.make_doc('release-appendix.pdf', PLAIN_RELEASE, 60)
        assessment = self.make_doc('scot_assessment_report.pdf', REPORT_OPENING, 12, REPORT_BODY)
        structured = self.make_doc('deck-with-contents.pdf',
                                   'Table of Contents 1 Summary 2 Geology ' + PLAIN_RELEASE, 5)
        dakota = self.make_doc('s-k-1300-initial-assessment.pdf', 'FORM 8-K CURRENT REPORT', 3)
        result, _ = self.run_audit({'WM_2025_ESG Report_FINAL.pdf': ESG,
                                    'release-appendix.pdf': RELEASE,
                                    'scot_assessment_report.pdf': ASSESSMENT,
                                    'deck-with-contents.pdf': RELEASE,
                                    's-k-1300-initial-assessment.pdf': DAKOTA})
        self.assertEqual(result['reverted'], [])
        self.assertEqual(Document.objects.count(), 5)
        reasons = {r['document']: ' '.join(r['reasons']) for r in result['review']}
        self.assertIn('this class is listed, never reverted', reasons[esg.id])
        self.assertIn('60 chunks, too long to revert', reasons[long_release.id])
        self.assertIn('policy class', reasons[assessment.id])
        self.assertIn('report structure', reasons[structured.id])
        self.assertIn('unsure', reasons[dakota.id])

    @override_settings(JEV=JEV_AUTO)
    def test_jev_keep_does_not_override_a_regex_revert(self):
        # The regex audit is unchanged: Jev disagreeing only shows in the log.
        release = self.make_doc('PR-File-Technical-Report-PEA.pdf', LAHONTAN_1004, 2)
        with self.assertLogs('core.tasks', level='WARNING') as logs:
            result, _ = self.run_audit({'PR-File-Technical-Report-PEA.pdf': REPORT})
        self.assertEqual(result['reverted'], [release.id])
        self.assertTrue(any('Jev disagrees' in line for line in logs.output), logs.output)

    def test_every_verdict_is_logged_with_probabilities(self):
        self.make_doc('2026.09.01-Figure-1-Drill-Plan-Map.pdf', CASCADIA_FIGURE_3506, 1)
        self.make_doc('Clear-Creek-43-101.pdf', REPORT_OPENING, 40, REPORT_BODY)
        with self.assertLogs('core.tasks', level='INFO') as logs:
            self.run_audit({'2026.09.01-Figure-1-Drill-Plan-Map.pdf': FIGURE})
        jev_lines = [line for line in logs.output if '[AUDIT-JEV]' in line]
        self.assertEqual(len(jev_lines), 2)
        self.assertTrue(any('map_or_figure 0.98, news_release 0.02' in line for line in jev_lines))
        self.assertTrue(any('technical_report 1.00' in line and '-> keep' in line for line in jev_lines))


@override_settings(TYPESAFE_API_KEY='test-key', JEV=JEV_LOG_ONLY)
class SweepCommandTests(TestCase):

    def setUp(self):
        jev.reset_client()
        company = Company.objects.create(name='Test Gold Corp', status='public',
                                         website='https://testgold.com', is_active=True)
        self.docs = {}
        for name, first, n in (('Clear-Creek-43-101.pdf', REPORT_OPENING, 40),
                               ('2026.09.01-Figure-1-Drill-Plan-Map.pdf', CASCADIA_FIGURE_3506, 1),
                               ('s-k-1300-initial-assessment.pdf', 'FORM 8-K', 170)):
            doc = Document.objects.create(company=company, title=name, document_type='ni43101',
                                          file_url=f'https://testgold.com/reports/{name}')
            DocumentChunk.objects.bulk_create([
                DocumentChunk(document=doc, chunk_index=i, text=first if i == 0 else FILLER,
                              token_count=100) for i in range(n)])
            self.docs[name] = doc

    def test_lists_all_sorted_by_p_and_changes_nothing(self):
        out = StringIO()
        with mock.patch('core.jev.ask', side_effect=by_filename({
                '2026.09.01-Figure-1-Drill-Plan-Map.pdf': FIGURE,
                's-k-1300-initial-assessment.pdf': DAKOTA})) as ask:
            call_command('jev_tech_doc_sweep', stdout=out)
        text = out.getvalue()
        self.assertEqual(ask.call_count, 3)
        lines = [line for line in text.splitlines() if 'conf=' in line]
        self.assertEqual(len(lines), 3)
        self.assertIn('map_or_figure', lines[0])
        self.assertIn('WOULD REVERT', lines[0])
        self.assertIn('financial_filing', lines[1])
        self.assertIn('technical_report', lines[2])
        self.assertIn('Nothing was changed', text)
        self.assertEqual(Document.objects.count(), 3)
        self.assertEqual(DocumentChunk.objects.count(), 211)

    def test_ids_and_limit(self):
        out = StringIO()
        with mock.patch('core.jev.ask', return_value=REPORT) as ask:
            call_command('jev_tech_doc_sweep', '--ids', str(self.docs['Clear-Creek-43-101.pdf'].id),
                         stdout=out)
        self.assertEqual(ask.call_count, 1)
        with mock.patch('core.jev.ask', return_value=REPORT) as ask:
            call_command('jev_tech_doc_sweep', '--limit', '2', stdout=StringIO())
        self.assertEqual(ask.call_count, 2)

    def test_unanswered_documents_are_named(self):
        out = StringIO()
        with mock.patch('core.jev.ask', return_value=None):
            call_command('jev_tech_doc_sweep', stdout=out)
        self.assertIn('No answer from Jev for', out.getvalue())

    @override_settings(TYPESAFE_API_KEY='')
    def test_refuses_without_jev(self):
        with self.assertRaises(CommandError):
            call_command('jev_tech_doc_sweep', stdout=StringIO())
