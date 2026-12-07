"""
report_hunter.candidate_doubt: the hunt's own doubt about a shortlist row, as
the Technical Reports page labels it (2026-12-07). The cases are the rows of
that morning: two press releases and an older report queued from first rows
that looked like any other.
"""
from datetime import date

from django.test import SimpleTestCase

from mcp_servers import report_hunter as rh


def row(url, text='', **fields):
    base = {'url': url, 'text': text, 'is_pdf': True, 'is_negative': False,
            'vintage_blocked': False, 'newest_date': ''}
    return dict(base, **fields)


class CandidateDoubtTests(SimpleTestCase):
    def test_a_report_named_as_one_is_left_as_a_choice(self):
        self.assertEqual(rh.candidate_doubt(row(
            'https://acme.com/reports/ACME-Lithium-Clayton-Valley-43-101-3.13.2023-FINAL-.pdf',
            'TECHNICAL REPORT - CLAYTON VALLEY LITHIUM BRINE PROPERTY', size_mb=None)), '')
        self.assertEqual(rh.candidate_doubt(row(
            'https://acme.com/f/report.pdf', 'Preliminary Economic Assessment', size_mb=16.8)), '')

    def test_an_earlier_report_is_older(self):
        # Cabral's 2022 report behind a November 2026 release.
        self.assertEqual(rh.candidate_doubt(row(
            'https://cabral.com/SLR-Cabral-Gold-Cuiu-Cuiu-Project-NI-43-101-Revised-FINAL-14-October-2022-2.pdf',
            'SLR Technical ReportJuly 31, 2022', vintage_blocked=True, newest_date='2025-12-31',
            size_mb=11.1)), 'older')
        # Undated behind a release that files nothing: blocked, but not known
        # to be older, so not labelled so.
        self.assertEqual(rh.candidate_doubt(row(
            'https://x.com/NI-43-101-Technical-Report.pdf', vintage_blocked=True, newest_date='')), '')

    def test_a_release_or_deck_is_news_whatever_its_score(self):
        # ACME's release as a PDF scored 90 and stood first on its card.
        self.assertEqual(rh.candidate_doubt(row(
            'https://acme.com/NR-ACME-Jun-19-2023-ACME-Lithium-Files-NI-43-101-Technical-Report-FINAL.pdf',
            'PRESS RELEASE ON PDF', is_negative=True, score=90)), 'news')

    def test_a_file_under_the_floor_is_too_small(self):
        # Nevada Sunrise's release, named after the report it announces.
        self.assertEqual(rh.candidate_doubt(row(
            'https://nevadasunrise.ca/nevada_sunrise_files_gemini_ni-43-101_technical_report.pdf',
            'View PDF', size_mb=0.3)), 'small')
        self.assertEqual(rh.candidate_doubt(row('https://x.com/ni-43-101.pdf', size_mb=rh.TOO_SMALL_MB)), '')
        # A size that could not be read says nothing.
        self.assertEqual(rh.candidate_doubt(row('https://x.com/ni-43-101.pdf', size_mb=None)), '')

    def test_a_file_nothing_calls_a_report_is_unnamed(self):
        for url, text in (
            ('https://www.pmet.ca/wp-content/uploads/2026/06/PMET-Annual-Information-Form-2026.pdf',
             'Annual Information Form – 2026'),
            ('https://www.pmet.ca/wp-content/uploads/2026/11/2026-10-01-Newsletter-1.pdf',
             'Shaakichiuwaanaan Community Newsletter – October 2026'),
            ('https://www.pmet.ca/wp-content/uploads/2026/05/2026-Technical-Committee-Charter.pdf',
             'Technical Committee Charter'),
        ):
            self.assertEqual(rh.candidate_doubt(row(url, text, size_mb=2.7)), 'unnamed', url)
        # Named in the address alone, with hyphens for spaces.
        self.assertEqual(rh.candidate_doubt(row('https://x.com/files/Pre-Feasibility-Study.pdf', 'here')), '')

    def test_the_first_doubt_that_applies_is_the_one_named(self):
        every = row('https://x.com/deck.pdf', 'Corporate Presentation', vintage_blocked=True,
                    newest_date='2021-06-30', is_negative=True, size_mb=0.1)
        self.assertEqual(rh.candidate_doubt(every), 'older')
        self.assertEqual(rh.candidate_doubt(dict(every, vintage_blocked=False)), 'news')
        self.assertEqual(rh.candidate_doubt(dict(every, vintage_blocked=False, is_negative=False)), 'small')
        self.assertEqual(rh.candidate_doubt(dict(every, vintage_blocked=False, is_negative=False,
                                                 size_mb=3.0)), 'unnamed')

    def test_the_labels_agree_with_the_score_that_was_stored(self):
        # candidate_doubt reads what score_candidate wrote: a row it calls
        # small or news carries the matching reason, and no other row does.
        target = rh.HuntTarget(flag_id=1, title='Acme Files NI 43-101 Technical Report', news_url='',
                               release_date=date(2026, 9, 1), category=rh.CATEGORY_FILED,
                               report_type='ni43101', project='', company_name='Acme',
                               company_website='https://acme.com')
        cases = [
            ({'url': 'https://acme.com/ni-43-101-technical-report.pdf', 'text': 'Technical Report',
              'is_pdf': True, 'size_mb': 0.39}, 'small', 'too small for a technical report'),
            ({'url': 'https://acme.com/ni-43-101-technical-report.pdf', 'text': 'Technical Report',
              'is_pdf': True, 'size_mb': 0.4}, '', None),
            ({'url': 'https://acme.com/news-release-ni-43-101-technical-report.pdf', 'text': 'News Release',
              'is_pdf': True, 'size_mb': 3.0}, 'news', 'reads as a presentation/financial/news document'),
            ({'url': 'https://acme.com/annual-information-form.pdf', 'text': 'Annual Information Form',
              'is_pdf': True, 'size_mb': 3.0}, 'unnamed', None),
        ]
        for raw, doubt, reason in cases:
            scored = rh.score_candidate(raw, target)
            self.assertEqual(rh.candidate_doubt(scored), doubt, raw)
            said = '; '.join(scored['score_reasons'])
            if reason:
                self.assertIn(reason, said, raw)
            self.assertEqual('reads as a technical document' in said, doubt != 'unnamed', raw)
