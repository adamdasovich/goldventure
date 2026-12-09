"""The further per-release Jev questions (core/release_signals.py, 2026-12-08):
parsing, the report flag and triage, the financing step for unread flags,
the consolidation hold, the review lists and the history backfill.

core.jev.ask is always mocked: no test reaches Jev or the network.
"""
from datetime import date, timedelta
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from core import jev, release_signals as rs
from core.models import Company, NewsRelease, NewsReportFlag

JEV = {'ENABLED': True, 'FINANCING_FLAG_THRESHOLD': 0.60, 'FINANCING_SUPPRESS_THRESHOLD': 0.20,
       'RELEASE_TYPE_MIN_CONFIDENCE': 0.75, 'REPORTS_RESULT_THRESHOLD': 0.50,
       'REPORT_STATUS_MIN_CONFIDENCE': 0.75, 'REPORT_JEV_ONLY_CONFIDENCE': 0.90,
       'FINANCING_STEP_MIN_CONFIDENCE': 0.80, 'ITEM_KIND_MIN_CONFIDENCE': 0.75,
       'IDENTITY_MIN': 0.85, 'CONSOLIDATION_MIN': 0.85}


def choice(c, conf=0.95):
    return SimpleNamespace(choice=c, confidence=conf, probabilities={c: conf})


def signals(**kw):
    """A stored jev_signals dict: choices as (option, confidence), nouls as floats."""
    out = {'v': rs.VERSION}
    for k, v in kw.items():
        out[k] = {'choice': v[0], 'confidence': v[1], 'p': {v[0]: v[1]}} if isinstance(v, tuple) else v
    return out


def full_response(item='press_release', status='none', kind='none', step='none', **nouls):
    answers = {
        'is_financing': SimpleNamespace(noul=0.02),
        'financing_type': SimpleNamespace(choice='none', confidence=0.9),
        'stage': SimpleNamespace(choice='none', confidence=0.9),
        'release_type': SimpleNamespace(choice='corporate', confidence=0.9, probabilities={'corporate': 0.9}),
        'reports_result': SimpleNamespace(noul=0.1),
        'management_change': SimpleNamespace(noul=0.05),
        'item_kind': choice(item), 'report_status': choice(status), 'report_kind': choice(kind),
        'financing_step': choice(step),
    }
    for name in rs.IDENTITY_QUESTIONS:
        answers[name] = SimpleNamespace(noul=nouls.get(name, 0.02))
    return SimpleNamespace(answers=answers, model='typesafe/jev-test', usage=SimpleNamespace(input_tokens=2000))


class ParseTests(SimpleTestCase):
    def test_choices_and_nouls_come_out_plain(self):
        out = rs.parse(full_response(item='presentation_or_fact_sheet', status='results', kind='pea',
                                     step='final_closing', share_consolidation=0.91))
        self.assertEqual(out['v'], rs.VERSION)
        self.assertEqual(out['item_kind']['choice'], 'presentation_or_fact_sheet')
        self.assertEqual(out['report_status'], {'choice': 'results', 'confidence': 0.95, 'p': {'results': 0.95}})
        self.assertEqual(out['share_consolidation'], 0.91)
        self.assertEqual(rs.choice_of(out, 'financing_step', 0.8), 'final_closing')
        self.assertEqual(rs.choice_of(out, 'financing_step', 0.99), '')

    def test_a_missing_or_unknown_answer_is_left_out_on_its_own(self):
        r = full_response()
        del r.answers['report_kind']
        r.answers['item_kind'] = choice('something_new')
        out = rs.parse(r)
        self.assertNotIn('report_kind', out)
        self.assertNotIn('item_kind', out)
        self.assertIn('report_status', out)
        self.assertIsNone(rs.parse(SimpleNamespace(answers={})))


@override_settings(JEV=JEV)
class ReportDecisionTests(SimpleTestCase):
    def test_keywords_alone_without_an_answer(self):
        self.assertEqual(rs.report_flag_decision(['pea'], None)[0], True)
        self.assertEqual(rs.report_flag_decision([], None)[0], False)

    def test_a_keyword_hit_jev_reads_as_no_report_event_is_not_flagged(self):
        for status in ('mention', 'about_existing', 'none'):
            self.assertFalse(rs.report_flag_decision(['mineral resource'], signals(report_status=(status, 0.9)))[0])
        # Below the gate the keyword stands.
        self.assertTrue(rs.report_flag_decision(['mineral resource'], signals(report_status=('mention', 0.6)))[0])
        # A study commissioned keeps its flag; the triage files it.
        self.assertTrue(rs.report_flag_decision(['pfs'], signals(report_status=('in_progress', 0.99)))[0])

    def test_without_a_keyword_only_a_sure_filed_or_results(self):
        self.assertEqual(rs.report_flag_decision([], signals(report_status=('results', 0.95))),
                         (True, 'Jev results with no keyword'))
        self.assertFalse(rs.report_flag_decision([], signals(report_status=('results', 0.85)))[0])
        self.assertFalse(rs.report_flag_decision([], signals(report_status=('in_progress', 0.99)))[0])

    def test_category_and_type(self):
        self.assertEqual(rs.report_category(signals(report_status=('filed', 0.9))), 'filed')
        self.assertEqual(rs.report_category(signals(report_status=('in_progress', 0.9))), 'forward')
        self.assertEqual(rs.report_category(signals(report_status=('results', 0.5))), '')
        self.assertEqual(rs.report_category(None), '')
        self.assertEqual(rs.report_type(signals(report_kind=('fs', 0.9))), 'dfs')
        self.assertEqual(rs.report_type(signals(report_kind=('scoping', 0.9))), '')

    def test_the_hunt_reads_jev_before_the_patterns(self):
        from mcp_servers.report_hunter import _category, _jev_report_type
        news = SimpleNamespace(jev_signals=signals(report_status=('in_progress', 0.98), report_kind=('mre', 0.9)))
        title = 'Inventus Selects SRK Consulting to Complete Maiden Mineral Resource Estimate at Pardo'
        self.assertEqual(_category(news, title), 'forward')
        self.assertEqual(_category(SimpleNamespace(jev_signals=None), title), 'results')
        self.assertEqual(_jev_report_type(news), 'mre')


@override_settings(JEV=JEV)
class FinancingStepTests(SimpleTestCase):
    def _flag(self, title, sig):
        return SimpleNamespace(news_release=SimpleNamespace(title=title, jev_signals=sig))

    def test_supersede_reads_the_step_before_the_closing_words(self):
        from core.management.commands.supersede_recorded_flags import unread_reads_as_closing
        title = 'Completes Drill Program and Announces Private Placement'
        self.assertTrue(unread_reads_as_closing(self._flag(title, None)))
        self.assertFalse(unread_reads_as_closing(self._flag(title, signals(financing_step=('announcement', 0.95)))))
        self.assertTrue(unread_reads_as_closing(self._flag('Closes First Tranche',
                                                           signals(financing_step=('tranche_closing', 0.9)))))
        # Below the gate the words decide.
        self.assertTrue(unread_reads_as_closing(self._flag(title, signals(financing_step=('announcement', 0.6)))))

    def test_closing_backfill_reads_only_closings(self):
        from core.management.commands.backfill_closing_flags import reads_as_closing
        r = lambda t, s=None: SimpleNamespace(title=t, jev_signals=s)  # noqa: E731
        self.assertFalse(reads_as_closing(r('Closes Private Placement to Fund Drill Program')))
        self.assertTrue(reads_as_closing(r('Closes Private Placement to Fund Drill Program',
                                           signals(financing_step=('final_closing', 0.97)))))
        self.assertFalse(reads_as_closing(r('Private Placement Fully Subscribed, to Close Next Week',
                                            signals(financing_step=('announcement', 0.9)))))
        self.assertFalse(reads_as_closing(r('Completes Warrant Exercise Incentive Program',
                                            signals(financing_step=('proceeds', 0.9)))))


@override_settings(JEV=JEV)
class ConsolidationTests(SimpleTestCase):
    def test_jev_is_a_second_net_beside_the_pattern(self):
        from core.share_terms import consolidation_headlines, names_consolidation
        self.assertTrue(names_consolidation('Announces Share Consolidation'))
        self.assertFalse(names_consolidation('RIO SILVER TO COMPLETE 5:1 CONSOLIDATION'))
        self.assertTrue(names_consolidation('RIO SILVER TO COMPLETE 5:1 CONSOLIDATION', {'share_consolidation': 0.98}))
        self.assertFalse(names_consolidation('Consolidates the Tarquin Claims', {'share_consolidation': 0.6}))
        rows = [(1, date(2025, 6, 27), 'RIO SILVER TO COMPLETE 5:1 CONSOLIDATION', {'share_consolidation': 0.98}),
                (2, date(2025, 7, 2), 'Drills 12 m of 4 g/t', {'share_consolidation': 0.01}),
                (3, date(2025, 8, 1), 'Announces Share Consolidation')]
        self.assertEqual([r[0] for r in consolidation_headlines(rows)], [1, 3])


class CompanyLabelTests(SimpleTestCase):
    def test_the_name_and_its_former_names(self):
        self.assertEqual(jev.label_of('Auro Metals Inc.', []), 'Auro Metals Inc.')
        self.assertEqual(jev.label_of('Auro Metals Inc.', ['Tincorp Metals Inc.']),
                         'Auro Metals Inc. (formerly Tincorp Metals Inc.)')
        self.assertEqual(jev.label_of('Auro Metals Inc.', 'Tincorp Metals Inc.\n\nWhitehorse Gold Corp.\n'),
                         'Auro Metals Inc. (formerly Tincorp Metals Inc.; earlier Whitehorse Gold Corp.)')
        self.assertEqual(jev.label_of('Auro Metals Inc.', ['auro metals inc.', ' ']), 'Auro Metals Inc.')
        self.assertEqual(jev.label_of('', ['Tincorp Metals Inc.']), '')
        self.assertEqual(jev.company_label(None), '')
        self.assertEqual(jev.company_label(SimpleNamespace(name='Xali Gold Corp.',
                                                           former_names_list=['Candente Gold Corp.'])),
                         'Xali Gold Corp. (formerly Candente Gold Corp.)')


@override_settings(TYPESAFE_API_KEY='k', JEV=JEV)
class StoredOnTheReleaseTests(TestCase):
    def setUp(self):
        jev.reset_client()
        self.addCleanup(jev.reset_client)
        self.company = Company.objects.create(name='Northern Bluff Resources Inc.', is_active=True, status='public',
                                              former_names='Bluffco Gold Corp.')
        self.today = timezone.localtime().date()

    def _release(self, title, sig=None, **kw):
        return NewsRelease.objects.create(company=self.company, title=title, url=f'https://x.com/{abs(hash(title))}',
                                          release_date=kw.pop('release_date', self.today), jev_signals=sig, **kw)

    def test_the_one_call_stores_the_answers(self):
        from core.release_type_decisions import classify_created_release
        r = self._release('Northern Bluff Announces Positive PEA')
        with patch('core.jev.ask', return_value=full_response(status='results', kind='pea')):
            classify_created_release(r, self.company.name, 'other')
        r.refresh_from_db()
        self.assertEqual(rs.choice_of(r.jev_signals, 'report_status'), 'results')
        self.assertEqual(r.jev_signals['v'], rs.VERSION)

    def test_the_report_flagger_reads_the_answer(self):
        from core.tasks import _maybe_flag_report
        quiet = self._release('Northern Bluff Drills 40 m Outside the Mineral Resource',
                              signals(report_status=('mention', 0.95)))
        _maybe_flag_report(quiet, self.company, quiet.title, quiet.url, quiet.release_date, False)
        self.assertFalse(NewsReportFlag.objects.filter(news_release=quiet).exists())
        typo = self._release('Northern Bluff Announces Positive Preliminary Economics Assessment',
                             signals(report_status=('results', 0.99)))
        _maybe_flag_report(typo, self.company, typo.title, typo.url, typo.release_date, False)
        self.assertEqual(NewsReportFlag.objects.get(news_release=typo).detected_keywords, ['jev: results'])

    def test_not_a_release_takes_back_a_former_name(self):
        old = self._release('Bluffco Gold Closes Private Placement', signals(item_kind=('unrelated', 0.9)))
        other = self._release('Somebody Else Mining Closes Private Placement', signals(item_kind=('unrelated', 0.9)))
        talk = self._release('What Is Antimony and Why Does It Matter?', signals(item_kind=('media_or_commentary', 0.95)))
        self.assertEqual(rs.not_a_release_kind(old), '')
        self.assertEqual(rs.not_a_release_kind(other), 'unrelated')
        self.assertEqual(rs.not_a_release_kind(talk), 'media_or_commentary')

    def test_admin_filters_and_mail(self):
        from django.contrib.admin.sites import site
        from core.admin import JevIdentityFilter, JevItemKindFilter
        talk = self._release('What Is Antimony and Why Does It Matter?', signals(item_kind=('media_or_commentary', 0.95)))
        self._release('Northern Bluff Drills 40 m', signals(item_kind=('press_release', 0.99)))
        merger = self._release('Northern Bluff to Be Acquired by Big Gold', signals(taken_over=0.95))
        admin = site._registry[NewsRelease]
        f = JevItemKindFilter(None, {'jev_kind': ['any']}, NewsRelease, admin)
        self.assertEqual(list(f.queryset(None, NewsRelease.objects.all())), [talk])
        f = JevIdentityFilter(None, {'jev_identity': ['taken_over']}, NewsRelease, admin)
        self.assertEqual(list(f.queryset(None, NewsRelease.objects.all())), [merger])
        self.assertEqual(admin.jev_reading(merger), 'taken over or merged')
        text = '\n'.join(rs.mail_lines(7))
        self.assertIn(f'R{merger.id}', text)
        self.assertIn(f'R{talk.id}', text)

    LABEL = 'Northern Bluff Resources Inc. (formerly Bluffco Gold Corp.)'

    def test_every_release_state_names_the_former_names(self):
        """The creation call, the financing flagger's own call, the type
        backfill (the nightly catch-up) and the weak-text question all name
        the company with its former names (2026-12-08 replay: a headline
        under a former name read as another company's news)."""
        import tempfile
        from core.news_bodies import jev_weak_text_kind
        from core.tasks import _maybe_flag_financing
        r = self._release('Bluffco Gold Closes Private Placement')
        with patch('core.jev.ask', return_value=full_response()) as ask:
            from core.release_type_decisions import classify_created_release
            classify_created_release(r, jev.company_label(self.company), 'other')
            self.assertEqual(ask.call_args[0][0]['company'], self.LABEL)
            jev_weak_text_kind(r, 'Investor Webinar Forward Looking Statements ...')
            self.assertEqual(ask.call_args[0][0]['company'], self.LABEL)
        with patch('core.financing_decisions.assess', return_value=None) as assess:
            _maybe_flag_financing(r, self.company, r.title, r.url, r.release_date, False)
        self.assertEqual(assess.call_args.kwargs['company_name'], self.LABEL)
        with patch('core.release_type_decisions.assess', return_value=None) as assess:
            call_command('jev_release_type_backfill', ids=str(r.id), no_cache=True,
                         backup_dir=tempfile.mkdtemp(), stdout=StringIO())
        self.assertEqual(assess.call_args[0][1], self.LABEL)

    def test_the_history_backfill_writes_only_empty_answers(self):
        due = self._release('Northern Bluff Files NI 43-101 Technical Report')
        done = self._release('Northern Bluff Drills 40 m', signals(item_kind=('press_release', 0.99)))
        out = StringIO()
        with patch('core.jev.ask', return_value=full_response(status='filed', kind='technical_report')) as ask, \
                patch('core.management.commands.jev_signals_backfill.default_backup_dir') as bdir:
            import tempfile
            from pathlib import Path
            bdir.return_value = Path(tempfile.mkdtemp())
            call_command('jev_signals_backfill', stdout=out)            # dry run
            self.assertEqual(ask.call_count, 0)
            call_command('jev_signals_backfill', apply=True, threads=1, stdout=out)
        self.assertEqual(ask.call_count, 1)
        self.assertEqual(ask.call_args[0][0]['company'], self.LABEL)
        due.refresh_from_db()
        done.refresh_from_db()
        self.assertEqual(rs.choice_of(due.jev_signals, 'report_status'), 'filed')
        self.assertEqual(rs.choice_of(done.jev_signals, 'report_status'), '')


@override_settings(TYPESAFE_API_KEY='k', JEV={'ENABLED': True, 'BODY_TEXT_REFUSE': 0.85})
class WeakTextTests(TestCase):
    """A text that does not read like a release is not kept when Jev reads
    it as a deck, a listing, a template, an article or an error page."""

    def setUp(self):
        jev.reset_client()
        self.addCleanup(jev.reset_client)
        company = Company.objects.create(name='Eastplats Ltd.', is_active=True, status='public')
        self.release = NewsRelease.objects.create(company=company, title='Advancing PGM Projects in South Africa',
                                                  url='https://x.com/deck', release_date=date(2023, 11, 22))

    def _kind(self, kind, conf):
        from core.news_bodies import jev_weak_text_kind
        r = SimpleNamespace(answers={'text_kind': SimpleNamespace(choice=kind, confidence=conf)})
        with patch('core.jev.ask', return_value=r):
            return jev_weak_text_kind(self.release, 'Investor Webinar Forward Looking Statements ...')

    def test_refused_kinds_at_the_gate_only(self):
        self.assertEqual(self._kind('presentation_or_fact_sheet', 0.96), 'presentation_or_fact_sheet')
        self.assertEqual(self._kind('presentation_or_fact_sheet', 0.7), '')
        self.assertEqual(self._kind('filing_or_report', 0.99), '')
        self.assertEqual(self._kind('release', 0.99), '')

    def test_no_answer_and_no_key_refuse_nothing(self):
        from core.news_bodies import jev_weak_text_kind
        with patch('core.jev.ask', return_value=None):
            self.assertEqual(jev_weak_text_kind(self.release, 'text'), '')
        with override_settings(TYPESAFE_API_KEY=''), patch('core.jev.ask') as ask:
            self.assertEqual(jev_weak_text_kind(self.release, 'text'), '')
            self.assertEqual(ask.call_count, 0)
