"""
Group E1: technical-report hunt and auto-queue (b09 b34 b35 b36 b37 b38 b39
b40 b102 b103 b104, and the backlog command for b19/b41/b105).

Titles and URLs are the production ones that exposed each defect. Network,
DNS and the GPU queue are mocked throughout.
"""
import io
import json
import shutil
import tempfile
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from core.models import (
    Company, DismissedNewsURL, DocumentProcessingJob, NewsRelease, NewsReportFlag, Project,
)
from mcp_servers import report_hunter as rh


def _target(title, release, category=None, report_type=None, project=None, news_url=''):
    return rh.HuntTarget(
        flag_id=1, title=title, news_url=news_url, release_date=release,
        category=category or rh.classify_release(title),
        report_type=rh.detect_report_type(title) if report_type is None else report_type,
        project=project or '', company_name='', company_website='',
    )


class ClassifyReleaseTests(SimpleTestCase):
    """b35: results before drill, events and progress are not documents."""

    def test_resource_results_with_grades_are_results(self):
        for title in [
            'Minaurum Announces Initial Resource Estimate at Alamos Silver Project of 55 '
            'Million Ounces AgEq Grading 320 g/t AgEq',
            'With Step-Out Drilling Continuing, Radisson Demonstrates Meaningful Resource '
            'Growth at O’Brien with an Updated Mineral Resource Estimate',
            'West Red Lake Gold Significantly Increases Rowan MRE Including a 70% Increase in '
            'Indicated Resources to 755k Tonnes Containing 335k oz at 13 g/t Au',
            'TREASURE OAKES RESOURCES INC. Announces Completion of NI 43-101 Report and '
            'Drilling Permit for its Flagship Ferris Lake Property, Ontario',
            'Lode Gold’s New Mineral Resource Estimate: 1.11 MoZ of Gold – 18.8 mt at 1.84 g/t au',
            'Amended Announcement Copalquin Project Target 1 Deposit MRE',
        ]:
            self.assertEqual(rh.classify_release(title), rh.CATEGORY_RESULTS, title)

    def test_drill_releases_toward_an_estimate_stay_forward(self):
        for title in [
            'Gold Terra Announces Start of Drilling on the Campbell Shear Northern Zone 103N '
            'Extension to Expand 2026 MRE of Inferred 595,000 Ounces',
            'Awalé Hits Multiple High-Grade Intervals Outside Current MRE at Charger 2, '
            'Including 18.0 g/t over 7 Metres',
            'Fitzroy Minerals Continues with 2-Rig Definition Drilling, Intercepting 92.5 m at '
            '0.53% Cu from 3.5 m, as it Moves Toward a Maiden Mineral Resource',
            'PRINCE SILVER BUILDS MOMENTUM TOWARD MAIDEN MINERAL RESOURCE ESTIMATE AFTER '
            'COMPLETING MORE THAN 10,000 M OF DRILLING',
            'Koryx Copper Completes PFS Drill Program, Announces Further Positive Infill Drill '
            'Results at the Haib Copper Project in Southern Namibia',
            'Klondike Gold Announces 2026 Diamond Drilling Program Underway to Update and '
            'Expand Gold Mineral Resources',
        ]:
            self.assertEqual(rh.classify_release(title), rh.CATEGORY_FORWARD, title)

    def test_progress_events_and_intent_are_not_hunted(self):
        for title in [
            'Heliostar Provides Progress Update on Ana Paula Feasibility Study',
            'Copper Fox Provides PEA and Operational Update on Van Dyke ISCR Project',
            'Mont Sorcier Optimization Studies Delay Bankable Feasibility Study, Key ESIA '
            'Filing Remains on Schedule',
            'HONEY BADGER SILVER TO SHOWCASE THE PC SILVER MINE PRELIMINARY ECONOMIC '
            'ASSESSMENT RESULTS AT LEADING U.S. INVESTOR CONFERENCES',
            '1911 Gold Issues Clarification of February 2026 PEA Disclosure',
            'Newcore Gold Commissions Pre-Feasibility Study for its Enchi Gold Project, Ghana',
            'Tudor Gold Launches Preliminary Economic Assessment on Treaty Creek Project',
            'P2 Gold Gabbs Project Update: Feasibility Study on Track',
            'LaFleur Minerals Bolsters Executive Team and Announces Webinar to Present Positive '
            'PEA for Beacon Gold Mill Restart',
        ]:
            self.assertNotIn(rh.classify_release(title), rh.HUNTABLE_CATEGORIES, title)

    def test_genuine_filings_still_win(self):
        for title in [
            'Abasca Files NI 43-101 Technical Report, Commences Summer Exploration Program at '
            'Loki and Elects to File Semi-annual Interim Financial Statements',
            'White Gold Announces Filing of Management Information Circular and Technical '
            'Report for Spin-Out of W2 Critical Minerals',
            'Silvercorp Announces Filing of Updated Technical Reports',
            'Grande Portage Resources Announces SEDAR+ Filing of Preliminary Economic '
            'Assessment (PEA) Study for the New Amalga Gold Project in SE Alaska',
        ]:
            self.assertEqual(rh.classify_release(title), rh.CATEGORY_FILED, title)

    def test_results_without_provides(self):
        self.assertEqual(
            rh.classify_release('Liberty Gold Announces Updated Mineral Resource Estimate for '
                                'the Black Pine Oxide Gold Project, Idaho'),
            rh.CATEGORY_RESULTS)

    def test_a_stated_result_outweighs_a_progress_clause(self):
        self.assertEqual(rh.classify_release(
            'Alkane Significantly Increases Storheden Mineral Resource and Provides '
            'Exploration Update'), rh.CATEGORY_RESULTS)
        self.assertEqual(rh.classify_release(
            'Aldebaran and Centauri File Mineral Resource Update on the Rio Grande Gold-Copper '
            'Project on SEDAR+'), rh.CATEGORY_FILED)

    def test_provides_a_resource_update_is_the_estimate(self):
        # Review E1-R1: the provides-update clause read these as progress notes.
        for title in [
            'Calibre Provides Mineral Resource Update for Valentine Gold Mine',
            'Acme Mining Provides Mineral Reserve and Resource Update',
        ]:
            self.assertEqual(rh.classify_release(title), rh.CATEGORY_RESULTS, title)
        # The noun after 'update' is still a progress note.
        self.assertEqual(rh.classify_release(
            'Acme Mining Provides Update on the Mineral Resource Estimate'), rh.CATEGORY_FORWARD)

    def test_filing_as_a_noun_after_the_report(self):
        self.assertEqual(rh.classify_release(
            'Acme Announces NI 43-101 Technical Report Filing for Big Project'), rh.CATEGORY_FILED)

    def test_a_positive_study_outweighs_an_event_clause(self):
        for title in [
            'Acme Announces Positive PEA Results; Feasibility Study Due in 2027',
            'Acme Announces Positive PEA for Big Project, Presents at Investor Conferences',
        ]:
            self.assertEqual(rh.classify_release(title), rh.CATEGORY_RESULTS, title)


class ReportTypeTests(SimpleTestCase):
    """b102: no silent ni43101 fallback; resource wording is mre."""

    def test_no_type_named_is_unset(self):
        self.assertEqual(rh.detect_report_type(
            'Capacitor Metals Corp. Engages SRK Consulting for Scoping Study on the Upper Fir '
            'Tantalum & Niobium Deposit'), '')

    def test_resource_wording_is_mre(self):
        for title in ['Lahontan Announces 22% Increase in Mineral Resources at Santa Fe',
                      'MITHRIL DERISKS TARGET 1 WITH 75% INDICATED RESOURCE',
                      'Gold Terra Adds 595,000 Inferred Ounces within 5.1 Million Tonnes']:
            self.assertEqual(rh.detect_report_type(title), 'mre', title)

    def test_specific_types_unchanged(self):
        self.assertEqual(rh.detect_report_type('Heliostar Files Prefeasibility Study'), 'pfs')
        self.assertEqual(rh.detect_report_type('Files Pre Economic Assessment'), 'pea')
        self.assertEqual(rh.detect_report_type('Files NI 43-101 Technical Report'), 'ni43101')


class ReportKeywordTests(SimpleTestCase):
    """b34: plurals and resource headlines reach the flag queue."""

    def test_plural_and_resource_titles_flag(self):
        from core.tasks import _detect_report_keywords
        for title in [
            'Silvercorp Announces Filing of Updated Technical Reports',
            'StrikePoint Gold Files Updated Technical Reports for its Hercules and Cuprite Projects',
            'Silver X Increases Measured and Indicated Resources 173% to 10.4 Mt',
            'Lahontan Announces 22% Increase in Mineral Resources at Santa Fe',
            'Canada Nickel Announces Initial Mineral Resource at Nesbitt',
            'MITHRIL DERISKS TARGET 1 WITH 75% INDICATED RESOURCE',
            'Positive Feasibility Studies Completed',
        ]:
            self.assertTrue(_detect_report_keywords(title.lower()), title)

    def test_short_acronyms_still_bounded(self):
        from core.tasks import _detect_report_keywords
        self.assertEqual(_detect_report_keywords('peak gold reports more drilling before year end'), [])


class ProjectMatchTests(SimpleTestCase):
    """b38: accents, descriptor suffixes, short names and place names."""

    def test_accent_folded_on_both_sides(self):
        project = rh.match_project('GoldMining Files PEA Technical Report for its São Jorge '
                                   'Project, Brazil', ['Cachoeira Project', 'São Jorge Project'])
        self.assertEqual(project, 'são jorge')
        scored = rh.score_candidate(
            {'url': 'https://www.goldmining.com/_resources/reports/Sao-Jorge-Technical-Report-2026.pdf',
             'text': 'Technical Report', 'is_pdf': True},
            _target('GoldMining Files PEA Technical Report for its São Jorge Project, Brazil',
                    date(2026, 7, 22), project=project))
        self.assertTrue(scored['project_matched'])

    def test_descriptor_runs_and_qualifiers_are_stripped(self):
        self.assertEqual(rh.normalize_project_name('Deloro Nickel-Cobalt Sulphide Project'), 'deloro')
        self.assertEqual(rh.normalize_project_name('Hammerdown GoldProject'), 'hammerdown')
        self.assertEqual(rh.normalize_project_name('Gabbs Project, Nevada'), 'gabbs')
        self.assertEqual(rh.normalize_project_name('Sherridon (Manitoba)'), 'sherridon')
        self.assertEqual(rh.normalize_project_name('Jasmine'), 'jasmine')

    def test_short_names_need_a_project_noun(self):
        names = ['Bolt Deposit', 'PAK Deposit', 'Spark Deposit']
        self.assertEqual(rh.match_project('FEASIBILITY STUDY UPDATE FOR THE PAK LITHIUM PROJECT',
                                          names), 'pak')
        self.assertEqual(rh.match_project('Frontier expands its pak of claims', names), '')

    def test_place_names_are_not_projects(self):
        self.assertEqual(rh.match_project(
            'RUA GOLD Announces Positive PEA for the Auld Creek Gold-Antimony Project in '
            'Reefton, New Zealand', ['Hauraki Goldfield', 'Reefton Goldfield', 'Reefton Project']), '')
        self.assertEqual(rh.match_project(
            'Gold Terra Contracts SLR for PEA on the Con Mine Property and the Crestaurum '
            'Deposit, Yellowknife, NWT', ['Yellowknife Project', 'Sam Otto & Crestaurum']), '')
        self.assertEqual(rh.match_project(
            'Gold Terra Announces Filing of Technical Report on the Yellowknife Project, NWT',
            ['Yellowknife Project']), 'yellowknife')
        self.assertEqual(rh.match_project(
            'RUA GOLD Files 43-101 Technical Reports for the Reefton and Glamorgan Projects in '
            'New Zealand', ['Reefton Project']), 'reefton')


class TypeGateTests(SimpleTestCase):
    """b36: a filing's generic technical report satisfies a specific type."""

    WRLG = 'West Red Lake Gold Files NI 43-101 Technical Report for Updated Rowan Mineral Resource Estimate'

    def _score(self, title, url, text='Download', project='rowan', release=date(2026, 7, 22)):
        return rh.score_candidate({'url': url, 'text': text, 'is_pdf': True, 'size_mb': 10.1},
                                  _target(title, release, project=project))

    def test_filed_mre_accepts_generic_technical_report(self):
        c = self._score(self.WRLG, 'https://westredlakegold.com/wp-content/uploads/2026/07/'
                                   'WRLG-Rowan-Technical-Report-July-2026.pdf')
        self.assertTrue(c['type_matched'])
        self.assertTrue(rh.is_auto_queueable(c))

    def test_other_named_type_still_refused(self):
        c = self._score('Kootenay Silver Files NI 43-101 Technical Report Supporting Positive '
                        'PEA for the La Cigarra Silver Project',
                        'https://kootenaysilver.com/assets/docs/La-Cigarra-2026-MRE-Technical-Report.pdf',
                        project='la cigarra')
        self.assertFalse(c['type_matched'])

    def test_undated_generic_report_needs_event_evidence(self):
        # Review E1-R2: on filing day the site may hold only the project's
        # previous generic report. Undated and not linked from the release, it
        # must go to review; linked from the release, it is the filing's.
        title = 'Acme Files NI 43-101 Technical Report for Positive PEA on Big Project'
        url = 'https://acme.com/files/Big-Project-Technical-Report.pdf'
        news = 'https://acme.com/news/big-pea-filed'
        target = _target(title, date(2026, 10, 20), project='big', news_url=news)
        self.assertEqual((target.category, target.report_type), (rh.CATEGORY_FILED, 'pea'))
        loose = rh.score_candidate({'url': url, 'text': '', 'is_pdf': True, 'size_mb': 12.0}, target)
        self.assertFalse(loose['type_matched'])
        self.assertFalse(rh.is_auto_queueable(loose))
        linked = rh.score_candidate({'url': url, 'text': '', 'is_pdf': True, 'size_mb': 12.0,
                                     'source_page': news}, target)
        self.assertTrue(linked['type_matched'])
        self.assertTrue(rh.is_auto_queueable(linked))

    def test_results_release_gets_no_relaxation(self):
        c = self._score('West Red Lake Gold Significantly Increases Rowan MRE',
                        'https://westredlakegold.com/wp-content/uploads/2026/07/'
                        'WRLG-Rowan-Technical-Report-July-2026.pdf')
        self.assertFalse(c['type_matched'])

    def test_pre_economic_assessment_is_a_pea(self):
        c = self._score('Kootenay Silver Files NI 43-101 Technical Report Supporting Positive '
                        'PEA for the La Cigarra Silver Project',
                        'https://kootenaysilver.com/assets/docs/NI_43-101_-_La_Cigarra_Project_-'
                        '_FINAL_REPORT_July_21,_2026.pdf',
                        text='Pre Economic Assessment 43-101 Technical Report, July 21, 2026',
                        project='la cigarra', release=date(2026, 8, 7))
        self.assertIn('report type pea matches (+25)', c['score_reasons'])


class VintageTests(SimpleTestCase):
    """b104 dates, and the vintage gate that closes b39's wrong picks."""

    def test_dates_read(self):
        self.assertEqual(rh.years_in('van-dyke-ni-43-101-20210226-final-file.pdf'), [2021])
        self.assertEqual(rh.years_in('Heliostar-Cerro-del-Gallo-Report-23Jan-26-v1-Signed.pdf'), [2026])
        self.assertEqual(rh.years_in('mar-24-26-stampede-gap-43-101-report-final.pdf'), [2026])
        self.assertIn(2026, rh.years_in('slr_20260312_gold_terra_con_mine_ni_43-101_final.pdf'))
        # An M3 project number is not a date.
        self.assertEqual(rh.years_in('M3PN-230328-Black-Pine-Project-FS-Rev-rfs.pdf'), [])
        # Bounded as before.
        self.assertEqual(rh.years_in('72080004-0-estrades-pea.pdf'), [])

    def test_older_dated_report_never_auto_queues(self):
        title = 'Laramide Resources Files NI 43-101 Technical Report for the Westmoreland Uranium Project'
        c = rh.score_candidate(
            {'url': 'https://wp-laramide-2023.s3.ca-central-1.amazonaws.com/media/2023/03/'
                    'NI-43-101-MRE-Update-Westmoreland-2025-F2.pdf',
             'text': '', 'is_pdf': True, 'size_mb': 27.1},
            _target(title, date(2026, 9, 3), project='westmoreland'))
        self.assertTrue(c['vintage_blocked'])
        self.assertFalse(rh.is_auto_queueable(c))

    def test_yyyymmdd_2021_report_blocked(self):
        c = rh.score_candidate(
            {'url': 'https://x.supabase.co/storage/v1/object/public/files/'
                    '5844335f-van-dyke-ni-43-101-20210226-final-file.pdf',
             'text': '', 'is_pdf': True, 'size_mb': 12.6},
            _target('Copper Fox Announces Positive PEA on Van Dyke ISCR Project',
                    date(2026, 4, 21), project='van dyke'))
        self.assertTrue(c['vintage_blocked'])
        self.assertEqual(c['newest_date'], '2021-02-26')

    def test_host_year_is_not_a_document_date(self):
        c = rh.score_candidate(
            {'url': 'https://wp-orosur-2026.s3.eu-west-2.amazonaws.com/media/2021/09/'
                    'TECHNICAL-REPORT_ANZA-FINAL-24_01_2019.pdf',
             'text': '', 'is_pdf': True, 'size_mb': 13.7},
            _target('Orosur Mining Inc - 43-101 technical report for its Anza Project',
                    date(2026, 3, 26), project='anza'))
        self.assertTrue(c['vintage_blocked'])

    def test_undated_blocked_only_before_a_filing(self):
        url = 'https://outcropsilver.com/site/assets/files/6003/0723022_santa_ana_mre.pdf'
        results = rh.score_candidate(
            {'url': url, 'text': '', 'is_pdf': True, 'size_mb': 5.1},
            _target('Outcrop Silver Announces Updated Mineral Resource Estimate for Santa Ana',
                    date(2026, 9, 14), project='santa ana'))
        filed = rh.score_candidate(
            {'url': url, 'text': '', 'is_pdf': True, 'size_mb': 5.1},
            _target('Outcrop Silver Files NI 43-101 Technical Report for the Santa Ana MRE',
                    date(2026, 9, 14), project='santa ana'))
        self.assertTrue(results['vintage_blocked'])
        self.assertFalse(filed['vintage_blocked'])

    def test_release_day_file_is_the_announcement(self):
        c = rh.score_candidate(
            {'url': 'https://q2metals.com/wp-content/uploads/2026/05/2026-04-20-Cisco-MRE-vFINAL-1.pdf',
             'text': '', 'is_pdf': True, 'size_mb': 4.64,
             'source_page': 'https://www.q2metals.com/news/x/'},
            _target('Q2 Metals Announces Inferred Mineral Resource Estimate on the Cisco Lithium Project',
                    date(2026, 4, 20), project='cisco', news_url='https://www.q2metals.com/news/x/'))
        self.assertTrue(c['is_negative'])
        self.assertFalse(rh.is_auto_queueable(c))


class PickAndRankTests(SimpleTestCase):
    """b37 first qualifying candidate; b103 sizes beyond the top three."""

    TITLE = 'New Pacific Metals Announces Filing of Preliminary Economic Assessment for the Carangas Project'

    def _cand(self, url, size):
        return {'url': url, 'text': '', 'is_pdf': True, 'size_mb': size}

    def test_second_candidate_queues_behind_an_announcement(self):
        target = _target(self.TITLE, date(2026, 8, 14), project='carangas')
        ranked = sorted([
            rh.score_candidate(self._cand('https://www.newpacificmetals.com/wp-content/uploads/2026/08/'
                                          '2026-Carangas-Updated-PEA-FILED.pdf', 0.2), target),
            rh.score_candidate(self._cand('https://www.newpacificmetals.com/wp-content/uploads/2026/08/'
                                          'Carangas_PEA_FINAL_3.pdf', 15.6), target),
        ], key=lambda c: c['score'], reverse=True)
        ranked[0]['score'] = 999  # the announcement leads, as it did
        pick = rh.pick_auto_queue_candidate(ranked)
        self.assertEqual(pick['url'].rsplit('/', 1)[1], 'Carangas_PEA_FINAL_3.pdf')

    def test_walk_stops_at_a_report_like_leader_of_unknown_size(self):
        target = _target(self.TITLE, date(2026, 8, 14), project='carangas')
        leader = rh.score_candidate(self._cand('https://n.com/2026/08/Carangas-PEA-Report-2026.pdf', None), target)
        second = rh.score_candidate(self._cand('https://n.com/2026/07/Carangas_PEA_2026_v2.pdf', 15.0), target)
        leader['score'] = 999
        self.assertIsNone(rh.pick_auto_queue_candidate([leader, second]))

    def test_rejected_url_is_passed_over(self):
        target = _target(self.TITLE, date(2026, 8, 14), project='carangas')
        a = rh.score_candidate(self._cand('https://n.com/2026/08/Carangas_PEA_A_2026.pdf', 15.0), target)
        b = rh.score_candidate(self._cand('https://n.com/2026/08/Carangas_PEA_B_2026.pdf', 14.0), target)
        pick = rh.pick_auto_queue_candidate([a, b], {rh.canonical_document_url(a['url'])})
        self.assertEqual(pick['url'], b['url'])

    def test_gate_ready_candidates_below_top_three_get_a_size(self):
        news = 'https://n.com/news/carangas-pea-filed'
        target = _target(self.TITLE, date(2026, 8, 14), project='carangas', news_url=news)
        # Four presentations linked from the release outrank the undated report.
        raw = [{'url': f'https://n.com/2026/08/Carangas-PEA-{i}.pdf', 'text': 'corporate presentation',
                'is_pdf': True, 'source_page': news} for i in range(4)]
        report_url = 'https://n.com/files/Carangas_PEA_Report.pdf'
        raw.append({'url': report_url, 'text': '', 'is_pdf': True, 'source_page': ''})
        with mock.patch.object(rh, 'is_safe_candidate_url', return_value=True), \
                mock.patch.object(rh, 'head_size_mb', return_value=15.6) as head:
            ranked = rh.rank_candidates(raw, target)
        self.assertIn(report_url, [c[0][0] for c in head.call_args_list])
        report = next(c for c in ranked if c['url'] == report_url)
        self.assertEqual(report['size_mb'], 15.6)
        self.assertTrue(rh.is_auto_queueable(report))


def _resp(status, headers=None):
    r = mock.MagicMock()
    r.status_code = status
    r.headers = headers or {}
    return r


class HeadSizeTests(SimpleTestCase):
    """b40: redirects followed hop by hop; zero or refused sizes fall back."""

    def test_redirect_is_followed_and_each_hop_checked(self):
        heads = [_resp(302, {'Location': '/static/Nisk-MRE-2026.pdf'}),
                 _resp(200, {'Content-Length': str(12 * 1024 * 1024)})]
        with mock.patch.object(rh, 'is_safe_candidate_url', return_value=True) as safe, \
                mock.patch.object(rh.requests, 'head', side_effect=heads):
            size = rh.head_size_mb('https://www.example.com/s/Nisk-MRE.pdf')
        self.assertAlmostEqual(size, 12.0)
        self.assertEqual([c[0][0] for c in safe.call_args_list],
                         ['https://www.example.com/s/Nisk-MRE.pdf',
                          'https://www.example.com/static/Nisk-MRE-2026.pdf'])

    def test_unsafe_redirect_target_is_not_dialled(self):
        with mock.patch.object(rh, 'is_safe_candidate_url', side_effect=[True, False]), \
                mock.patch.object(rh.requests, 'head',
                                  return_value=_resp(302, {'Location': 'http://169.254.169.254/'})) as head:
            self.assertIsNone(rh.head_size_mb('https://example.com/r.pdf'))
        self.assertEqual(head.call_count, 1)

    def test_zero_length_falls_back_to_ranged_get(self):
        ranged = _resp(206, {'Content-Range': f'bytes 0-0/{20 * 1024 * 1024}'})
        with mock.patch.object(rh, 'is_safe_candidate_url', return_value=True), \
                mock.patch.object(rh.requests, 'head', return_value=_resp(200, {'Content-Length': '0'})), \
                mock.patch.object(rh.requests, 'get') as get:
            get.return_value.__enter__.return_value = ranged
            self.assertAlmostEqual(rh.head_size_mb('https://libertygold.ca/x.pdf'), 20.0)
        self.assertEqual(get.call_args.kwargs['headers']['Range'], 'bytes=0-0')
        self.assertFalse(get.call_args.kwargs['allow_redirects'])

    def test_refused_head_falls_back(self):
        with mock.patch.object(rh, 'is_safe_candidate_url', return_value=True), \
                mock.patch.object(rh.requests, 'head', return_value=_resp(405)), \
                mock.patch.object(rh.requests, 'get') as get:
            get.return_value.__enter__.return_value = _resp(200, {'Content-Length': str(3 * 1024 * 1024)})
            self.assertAlmostEqual(rh.head_size_mb('https://example.com/r.pdf'), 3.0)

    def test_redirect_loop_gives_up(self):
        with mock.patch.object(rh, 'is_safe_candidate_url', return_value=True), \
                mock.patch.object(rh.requests, 'head', return_value=_resp(301, {'Location': '/loop'})):
            self.assertIsNone(rh.head_size_mb('https://example.com/loop'))


class _FlagFixture:
    def make_flag(self, title, release, project_names=(), url='https://co.com/news/1', **flag_kw):
        company = Company.objects.create(name=flag_kw.pop('company_name', 'New Pacific Metals'),
                                         status='public', ticker_symbol='NUAG', exchange='TSX',
                                         website='https://co.com', is_active=True)
        for name in project_names:
            Project.objects.create(company=company, name=name, country='Bolivia',
                                   primary_commodity='silver')
        nr = NewsRelease.objects.create(company=company, title=title, url=url,
                                        release_date=release, release_type='other')
        return NewsReportFlag.objects.create(news_release=nr, detected_keywords=['pea'], **flag_kw)


class HuntTaskAutoQueueTests(_FlagFixture, TestCase):
    """b37 and b39 through the task itself."""

    TITLE = PickAndRankTests.TITLE
    REPORT = 'https://www.newpacificmetals.com/wp-content/uploads/2026/08/Carangas_PEA_FINAL_3.pdf'
    NOTICE = 'https://www.newpacificmetals.com/wp-content/uploads/2026/08/2026-Carangas-Updated-PEA-FILED.pdf'

    def _run(self, flag, sizes):
        # The release PDF, linked from the release, outranks the report found
        # on the project page — as Carangas #192's did.
        async def gather(website, targets):
            return {t.flag_id: [
                {'url': self.NOTICE, 'text': 'Download', 'is_pdf': True, 'source_page': t.news_url},
                {'url': self.REPORT, 'text': 'Carangas PEA', 'is_pdf': True,
                 'source_page': 'https://co.com/projects/carangas/'},
            ] for t in targets}

        from core.tasks import hunt_technical_reports_task
        with mock.patch.object(rh, 'gather_company_candidates', gather), \
                mock.patch.object(rh, 'is_safe_candidate_url', return_value=True), \
                mock.patch.object(rh, 'head_size_mb', side_effect=lambda u: sizes.get(u)), \
                mock.patch('core.security_utils.is_safe_url', return_value=(True, '')):
            return hunt_technical_reports_task(flag_ids=[flag.id])

    def test_first_qualifying_candidate_is_queued(self):
        flag = self.make_flag(self.TITLE, date(2026, 8, 14), ['Carangas Project'])
        stats = self._run(flag, {self.NOTICE: 1.8, self.REPORT: 15.6})
        flag.refresh_from_db()
        self.assertEqual(flag.candidates[0]['url'], self.NOTICE)  # the leader was not queueable
        self.assertEqual(stats['auto_queued'], 1)
        self.assertEqual(flag.processing_job.url, self.REPORT)
        self.assertEqual(flag.status, 'reviewed_processed')

    def test_existing_older_job_does_not_close_the_flag(self):
        flag = self.make_flag(self.TITLE, date(2026, 8, 14), ['Carangas Project'])
        job = DocumentProcessingJob.objects.create(url=self.REPORT, status='completed')
        DocumentProcessingJob.objects.filter(id=job.id).update(
            created_at=timezone.now() - timedelta(days=400))
        stats = self._run(flag, {self.NOTICE: 1.8, self.REPORT: 15.6})
        flag.refresh_from_db()
        self.assertEqual(stats['auto_queued'], 0)
        self.assertEqual(flag.status, 'pending')
        self.assertEqual(flag.hunt_status, 'found')
        self.assertIsNone(flag.processing_job)

    def test_existing_job_of_a_far_apart_release_does_not_close_the_flag(self):
        flag = self.make_flag(self.TITLE, date(2026, 8, 14), ['Carangas Project'])
        job = DocumentProcessingJob.objects.create(url=self.REPORT, status='completed')
        other_company = Company.objects.create(name='Other', status='public', is_active=True)
        old_nr = NewsRelease.objects.create(company=other_company, title='Old PEA', url='https://o.com/1',
                                            release_date=date(2026, 1, 5), release_type='other')
        NewsReportFlag.objects.create(news_release=old_nr, status='reviewed_processed', processing_job=job)
        self._run(flag, {self.NOTICE: 1.8, self.REPORT: 15.6})
        flag.refresh_from_db()
        self.assertEqual(flag.status, 'pending')

    def test_existing_job_of_the_same_event_still_links(self):
        # The announcement and its filing share one report (Getchell #194/#231).
        flag = self.make_flag(self.TITLE, date(2026, 8, 14), ['Carangas Project'])
        DocumentProcessingJob.objects.create(url=self.REPORT, status='completed')
        stats = self._run(flag, {self.NOTICE: 1.8, self.REPORT: 15.6})
        self.assertEqual(stats['auto_queued'], 1)


class ReportsDueTests(_FlagFixture, TestCase):
    """b09: dismissed flags are not reports due."""

    def test_status_filter(self):
        week = date(2026, 9, 25)
        due = date(2026, 10, 20)
        open_flag = self.make_flag('A Files PEA', date(2026, 8, 5), url='https://co.com/a',
                                   hunt_status='found', expected_filing_by=due)
        NewsReportFlag.objects.create(
            news_release=NewsRelease.objects.create(
                company=open_flag.news_release.company, title='B Announces PEA', url='https://co.com/b',
                release_date=date(2026, 8, 5), release_type='other'),
            status='reviewed_false_positive', hunt_status='found', expected_filing_by=due)
        processed = NewsReportFlag.objects.create(
            news_release=NewsRelease.objects.create(
                company=open_flag.news_release.company, title='C Files TR', url='https://co.com/c',
                release_date=date(2026, 8, 5), release_type='other'),
            status='reviewed_processed', hunt_status='not_found', expected_filing_by=due)

        from core.reports.weekly_industry import get_reports_due
        rows = {r['flag_id']: r for r in get_reports_due(week)}
        self.assertEqual(set(rows), {open_flag.id, processed.id})
        self.assertEqual(rows[processed.id]['hunt_status'], 'auto_queued')
        self.assertEqual(rows[open_flag.id]['hunt_status'], 'found')


class BacklogCommandTests(_FlagFixture, TestCase):
    """b41/b19/b39 remediation: dry run by default, backup, reopen, restore."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _dismissed_sao_jorge(self):
        flag = self.make_flag(
            'GoldMining Files PEA Technical Report for its São Jorge Project, Brazil', date(2026, 7, 22),
            ['Cachoeira Project', 'São Jorge Project'], company_name='GoldMining Inc',
            url='https://www.goldmining.com/news/index.php?content_id=723',
            status='reviewed_false_positive', hunt_status='found', hunt_attempts=3,
            review_notes='not a technical report',
            candidates=[{'url': 'https://www.goldmining.com/_resources/reports/'
                                'Sao-Jorge-Technical-Report-2026.pdf?v=091008',
                         'text': 'Technical Report', 'is_pdf': True, 'size_mb': 15.75,
                         'source_page': 'https://www.goldmining.com/projects/brazil/sao-jorge/'}])
        DismissedNewsURL.objects.create(url=flag.news_release.url, reason='report_false_positive',
                                        company=flag.news_release.company, title='x')
        return flag

    def test_dry_run_changes_nothing(self):
        flag = self._dismissed_sao_jorge()
        with override_settings(BASE_DIR=Path(self.tmp)):
            call_command('report_hunt_backlog', stdout=io.StringIO())
        flag.refresh_from_db()
        self.assertEqual(flag.status, 'reviewed_false_positive')
        self.assertEqual(DismissedNewsURL.objects.count(), 1)
        self.assertFalse((Path(self.tmp) / 'data_backups').exists())
        self.assertFalse(DocumentProcessingJob.objects.exists())

    def test_apply_reopens_backs_up_and_restores(self):
        flag = self._dismissed_sao_jorge()
        out = Path(self.tmp) / 'out.txt'
        with override_settings(BASE_DIR=Path(self.tmp)):
            with open(out, 'w', encoding='utf-8') as fh:
                call_command('report_hunt_backlog', apply=True, stdout=fh)
        flag.refresh_from_db()
        self.assertEqual(flag.status, 'pending')
        self.assertEqual(flag.hunt_status, 'found')
        self.assertEqual(flag.hunt_attempts, 0)
        self.assertIsNone(flag.next_hunt_at)
        self.assertEqual(DismissedNewsURL.objects.count(), 0)
        self.assertFalse(DocumentProcessingJob.objects.exists())  # never queues
        backups = list((Path(self.tmp) / 'data_backups').glob('report_hunt_backlog-*.json'))
        self.assertEqual(len(backups), 1)
        saved = json.loads(backups[0].read_text(encoding='utf-8'))
        self.assertEqual(saved['flags'][0]['status'], 'reviewed_false_positive')
        self.assertEqual(len(saved['dismissed_news_urls']), 1)

        with open(out, 'w', encoding='utf-8') as fh:
            call_command('report_hunt_backlog', restore=str(backups[0]), apply=True, stdout=fh)
        flag.refresh_from_db()
        self.assertEqual(flag.status, 'reviewed_false_positive')
        self.assertEqual(flag.hunt_attempts, 3)
        self.assertEqual(DismissedNewsURL.objects.count(), 1)

    def test_restore_leaves_a_flag_the_hunt_has_since_closed(self):
        flag = self._dismissed_sao_jorge()
        with override_settings(BASE_DIR=Path(self.tmp)):
            call_command('report_hunt_backlog', apply=True, stdout=io.StringIO())
        backup = next((Path(self.tmp) / 'data_backups').glob('report_hunt_backlog-*.json'))
        # The nightly hunt queues the report and closes the reopened flag.
        job = DocumentProcessingJob.objects.create(url=flag.candidates[0]['url'], status='pending')
        NewsReportFlag.objects.filter(id=flag.id).update(
            status='reviewed_processed', hunt_status='auto_queued', processing_job=job)
        out = io.StringIO()
        call_command('report_hunt_backlog', restore=str(backup), apply=True, stdout=out)
        flag.refresh_from_db()
        self.assertEqual((flag.status, flag.processing_job_id), ('reviewed_processed', job.id))
        self.assertEqual(DismissedNewsURL.objects.count(), 0)  # its dismissal stays gone
        self.assertIn(f'skip #{flag.id}', out.getvalue())

    def test_exhausted_flag_with_a_passing_report_gets_one_more_try(self):
        flag = self.make_flag(
            'New Found Gold Announces Preliminary Economic Assessment and Updated Mineral Resource '
            'Estimate for the Hammerdown Gold Project', date(2026, 2, 26), ['Hammerdown GoldProject'],
            company_name='New Found Gold Corp', hunt_status='exhausted', hunt_attempts=6,
            candidates=[{'url': 'https://wp-nfg.s3.ca-central-1.amazonaws.com/media/2026/03/'
                                'CA0063999.7786_Hammerdown-Gold-Project-PEA-Report_R0-2-compressed.pdf',
                         'text': '', 'is_pdf': True, 'size_mb': 16.12, 'source_page': ''}])
        with override_settings(BASE_DIR=Path(self.tmp)):
            call_command('report_hunt_backlog', apply=True, stdout=io.StringIO())
        flag.refresh_from_db()
        self.assertEqual((flag.status, flag.hunt_status, flag.hunt_attempts), ('pending', 'found', 0))

    def test_wrong_auto_queue_is_reopened_without_touching_the_job(self):
        job = DocumentProcessingJob.objects.create(
            url='https://wp-laramide-2023.s3.ca-central-1.amazonaws.com/media/2023/03/'
                'NI-43-101-MRE-Update-Westmoreland-2025-F2.pdf', status='completed')
        flag = self.make_flag(
            'Laramide Resources Files NI 43-101 Technical Report for the Westmoreland Uranium Project',
            date(2026, 9, 3), ['Westmoreland Uranium Project'], company_name='Laramide Resources Ltd.',
            status='reviewed_processed', hunt_status='auto_queued', processing_job=job,
            report_url=job.url,
            candidates=[{'url': job.url, 'text': '', 'is_pdf': True, 'size_mb': 27.09, 'source_page': ''}])
        with override_settings(BASE_DIR=Path(self.tmp)):
            with open(Path(self.tmp) / 'out.txt', 'w', encoding='utf-8') as fh:
                call_command('report_hunt_backlog', apply=True, stdout=fh)
        flag.refresh_from_db()
        job.refresh_from_db()
        self.assertEqual(flag.status, 'pending')
        self.assertIsNone(flag.processing_job)
        self.assertEqual(job.status, 'completed')
