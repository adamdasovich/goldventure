"""
Unit tests for the financial-document pipeline's pure functions.

Covers the hunter's classification and calendar (mcp_servers/financial_hunter.py),
the section classifier and content audit (core/financial_sections.py), and the
resource guard's threshold logic (core/resource_guard.py). Nothing here needs a
database; everything is SimpleTestCase.

Run on the server (the local venv is broken as of 2026-09-16):
    cd /var/www/goldventure/backend && source venv/bin/activate
    python manage.py test core.tests_financials
"""

from datetime import date
from unittest.mock import patch

from django.test import SimpleTestCase

from core.financial_sections import (
    classify_chunks,
    classify_heading,
    document_looks_financial,
    section_map,
)
from core.resource_guard import check_headroom
from mcp_servers.financial_hunter import (
    CATALOGUE_THRESHOLD,
    classify_candidate,
    extract_financial_candidates,
    fiscal_position,
    learn_fiscal_year_end,
    parse_period,
    parse_period_end,
    rank_financial_candidates,
    schedule_next_visit,
)


class PeriodParsingTests(SimpleTestCase):

    def test_month_day_year(self):
        self.assertEqual(parse_period_end('for the six months ended June 30, 2026'), date(2026, 6, 30))

    def test_day_month_year_and_iso(self):
        self.assertEqual(parse_period_end('30 September 2025'), date(2025, 9, 30))
        self.assertEqual(parse_period_end('acme-fs-2025-12-31.pdf'), date(2025, 12, 31))

    def test_filename_underscore_form(self):
        self.assertEqual(parse_period_end('MDA_Mar_31_2026.pdf'), date(2026, 3, 31))

    def test_implausible_year_ignored(self):
        self.assertIsNone(parse_period_end('report 1850-06-30'))

    def test_months_ended_gives_quarter(self):
        p = parse_period('Condensed interim statements for the nine months ended September 30, 2026')
        self.assertEqual((p['period_end'], p['fiscal_quarter']), (date(2026, 9, 30), 3))

    def test_quarter_label_with_year_end_infers_period_end(self):
        p = parse_period('Q2 2026 Financial Statements', fye_month=12)
        self.assertEqual(p['period_end'], date(2026, 6, 30))
        self.assertTrue(p['inferred'])
        self.assertEqual(p['fiscal_year'], 2026)

    def test_quarter_label_with_june_year_end(self):
        p = parse_period('Q1 FY2026', fye_month=6)
        self.assertEqual(p['period_end'], date(2025, 9, 30))

    def test_company_name_that_looks_like_a_year_is_skipped(self):
        p = parse_period('Financial Statements Q1 1911-FS-Q1-2021-SEDAR.pdf')
        self.assertEqual((p['fiscal_year'], p['fiscal_quarter']), (2021, 1))
        p = parse_period('Financial Statements Year End 1911-FS-YE-2019-(SEDAR).pdf')
        self.assertEqual(p['fiscal_year'], 2019)
        self.assertIsNone(parse_period('1911 corporate deck')['fiscal_year'])
        p = parse_period('Financial Statements Q1 1911-FS-Q1-31Mar26.pdf')
        self.assertEqual((p['period_end'], p['fiscal_quarter']), (date(2026, 3, 31), 1))
        p = parse_period('Financial Statements Year End 1911-FS-YE-2025.pdf')
        self.assertEqual((p['fiscal_year'], p['fiscal_quarter']), (2025, 4))

    def test_three_and_six_months_is_q2(self):
        p = parse_period('Condensed Interim Consolidated Financial Statements for the three and six '
                         'months ended June 30, 2026', fye_month=12)
        self.assertEqual((p['period_end'], p['fiscal_quarter']), (date(2026, 6, 30), 2))
        p = parse_period('three and nine months ended September 30, 2026')
        self.assertEqual(p['fiscal_quarter'], 3)

    def test_bare_quarter_label_with_year_elsewhere(self):
        v = classify_candidate('Financial Statements Q2', 'https://x.com/files/FS.pdf',
                               context='2025 | Financial Statements Q2', fye_month=12)
        self.assertEqual((v['fiscal_quarter'], v['fiscal_year'], v['period_end']),
                         (2, 2025, date(2025, 6, 30)))

    def test_mid_month_date_is_not_a_period_end(self):
        self.assertIsNone(parse_period_end('posted May 29, 2026'))
        self.assertEqual(parse_period_end('May 29, 2026 | for the period ended March 31, 2026'),
                         date(2026, 3, 31))
        p = parse_period('Financial Statements May 29, 2026')
        self.assertEqual((p['period_end'], p['fiscal_year']), (None, 2026))

    def test_quarter_glued_to_letters_and_fiscal_short_label(self):
        p = parse_period('Interim Consolidated Financial Statement 2015_Q3ammifs.pdf', fye_month=12)
        self.assertEqual((p['fiscal_year'], p['fiscal_quarter']), (2015, 3))
        p = parse_period('Financial Statement F24Q2-Final.pdf', fye_month=2)
        self.assertEqual((p['fiscal_year'], p['fiscal_quarter'], p['period_end']),
                         (2024, 2, date(2023, 8, 31)))

    def test_posting_date_infers_the_period(self):
        p = parse_period('Management Discussion & Analysis mda20190928.pdf', fye_month=2)
        self.assertEqual((p['period_end'], p['fiscal_quarter'], p['fiscal_year'], p['inferred']),
                         (date(2019, 8, 31), 2, 2020, True))
        # Without a year-end nothing is inferred.
        self.assertIsNone(parse_period('mda20190928.pdf')['period_end'])

    def test_listing_context_quarters_are_ignored(self):
        v = classify_candidate('Financial Statement',
                               'https://cdn.example.com/69f39950_Mar272020Financials.pdf',
                               context='Financials | Q1 Financial Statement MD&A Q2 Financial Statement MD&A Q3',
                               fye_month=2, fye_day=28)
        self.assertEqual((v['period_end'], v['fiscal_quarter'], v['fiscal_year']),
                         (date(2020, 2, 29), 4, 2020))
        v = classify_candidate('Financial Statement', 'https://cdn.example.com/09292021blackrock-fs.pdf',
                               context='Financials | Q1 Financial Statement MD&A Q2 Financial Statement',
                               fye_month=2)
        self.assertEqual((v['period_end'], v['fiscal_quarter']), (date(2021, 8, 31), 2))

    def test_comparative_year_ended_is_not_the_period(self):
        cover = ("This MD&A should be read with the interim financial statements for the financial "
                 "period ended March 31, 2026, compared with the year ended December 31, 2025.")
        p = parse_period(cover, fye_month=12)
        self.assertEqual((p['period_end'], p['fiscal_quarter']), (date(2026, 3, 31), 1))

    def test_posting_date_respects_the_filing_lag(self):
        # Posted five days after Q1 closed: this is the annual MD&A for Dec 31.
        p = parse_period('MDA-04052026.pdf', fye_month=12)
        self.assertEqual((p['period_end'], p['fiscal_quarter']), (date(2025, 12, 31), 4))
        p = parse_period('FS-05302026.pdf', fye_month=12)
        self.assertEqual((p['period_end'], p['fiscal_quarter']), (date(2026, 3, 31), 1))

    def test_later_months_ended_phrase_wins_over_a_comparative(self):
        cover = ('Condensed Interim Financial Statements June 30, 2026, compared with the three months '
                 'ended March 31, 2026, for the three and six months ended June 30, 2026')
        p = parse_period(cover)
        self.assertEqual((p['period_end'], p['fiscal_quarter']), (date(2026, 6, 30), 2))

    def test_fs_with_periods_is_statements(self):
        v = classify_candidate('Q2 F.S.', 'https://x.com/2025MarFS.pdf', context='| Q2 MD&A Q2 F.S.', fye_month=9)
        self.assertEqual(v['kind'], 'interim_fs')

    def test_fiscal_position_named_for_year_end_calendar_year(self):
        self.assertEqual(fiscal_position(date(2025, 12, 31), 9), (2026, 1))
        self.assertEqual(fiscal_position(date(2026, 9, 30), 9), (2026, 4))
        self.assertEqual(fiscal_position(date(2026, 3, 31), 12), (2026, 1))


class RecordedCaseTests(SimpleTestCase):
    """
    Cases recorded from real sites in core/test_data/financial_hunter_cases.json.
    `manage.py financial_quirks --export-cases` appends new ones with the
    parser's current answer as the expectation; a human corrects it and sets
    verified=true, and from then on this test holds the parser to it.
    """

    def test_verified_cases(self):
        import json
        import os
        path = os.path.join(os.path.dirname(__file__), 'test_data', 'financial_hunter_cases.json')
        with open(path, encoding='utf-8') as fh:
            cases = json.load(fh)
        checked = 0
        for case in cases:
            if not case.get('verified'):
                continue
            v = classify_candidate(case['text'], case['url'], case.get('context', ''),
                                   case.get('fye_month'), case.get('fye_day'),
                                   on_financials_page=case.get('on_financials_page', False))
            got = {
                'kind': v['kind'], 'fiscal_year': v['fiscal_year'],
                'fiscal_quarter': v['fiscal_quarter'],
                'period_end': v['period_end'].isoformat() if v['period_end'] else None,
            }
            if 'is_negative' in case['expected']:
                # A non-filing (an ESTMA report) is dropped by the hunt and
                # archived by reclassify on this bit, whatever kind the row
                # beside it named.
                got['is_negative'] = v['is_negative']
            self.assertEqual(got, case['expected'], f"{case.get('company')}: {case['text']!r} {case['url']}")
            checked += 1
        self.assertGreater(checked, 0)


class QuirkDetectionTests(SimpleTestCase):

    def test_candidate_flags(self):
        from core.financial_quirks import candidate_flags, needs_review
        v = classify_candidate('Financial Statements', 'https://x.com/fs.pdf')
        flags = candidate_flags(v, today=date(2026, 9, 22))
        self.assertIn('period_unknown', flags)
        self.assertIn('quarter_unknown', flags)
        self.assertTrue(needs_review(flags))
        v = classify_candidate('Q2 2026 Financial Statements', 'https://x.com/fs.pdf', fye_month=12)
        flags = candidate_flags(v, today=date(2026, 9, 22))
        self.assertEqual([f for f in flags if f not in ('period_end_inferred',)], [])
        self.assertFalse(needs_review(flags))
        v = classify_candidate('Financial Statements for the year ended December 31, 2027',
                               'https://x.com/fs.pdf')
        self.assertIn('future_period', candidate_flags(v, today=date(2026, 9, 22)))
        # Beyond next year the parser refuses the year outright.
        v = classify_candidate('Q3 2031 Financial Statements', 'https://x.com/fs.pdf')
        self.assertIn('period_unknown', candidate_flags(v, today=date(2026, 9, 22)))

    def test_duplicate_and_year_end_flags(self):
        from types import SimpleNamespace as R
        from core.financial_quirks import duplicate_period_flags, year_end_conflict_flags
        rows = [
            R(id=1, doc_kind='interim_fs', fiscal_year=2026, fiscal_quarter=1, status='queued',
              period_end=date(2026, 3, 31), period_end_inferred=False),
            R(id=2, doc_kind='interim_fs', fiscal_year=2026, fiscal_quarter=1, status='discovered',
              period_end=None, period_end_inferred=False),
            R(id=3, doc_kind='annual_fs', fiscal_year=2025, fiscal_quarter=4, status='processed',
              period_end=date(2025, 6, 30), period_end_inferred=False),
            R(id=4, doc_kind='annual_fs', fiscal_year=2024, fiscal_quarter=4, status='rejected',
              period_end=None, period_end_inferred=False),
        ]
        self.assertEqual(set(duplicate_period_flags(rows)), {1, 2})
        self.assertEqual(set(year_end_conflict_flags(rows, 12)), {3})
        self.assertEqual(year_end_conflict_flags(rows, None), {})

    def test_section_flags(self):
        from core.financial_quirks import section_flags
        full = [{'section_type': t, 'first_chunk_index': i, 'last_chunk_index': i}
                for i, t in enumerate(['front_matter', 'balance_sheet', 'income_statement', 'cash_flow', 'notes'])]
        self.assertEqual(section_flags('interim_fs', full, 5), [])
        partial = full[:2]
        self.assertIn('sections_incomplete', section_flags('interim_fs', partial, 2))
        blank = [{'section_type': 'front_matter', 'first_chunk_index': 0, 'last_chunk_index': 9}]
        self.assertIn('mostly_unclassified', section_flags('annual_mda', blank, 10))


class CandidateClassificationTests(SimpleTestCase):

    def test_interim_statements_from_link_and_context(self):
        v = classify_candidate('Financial Statements', 'https://x.com/files/fs.pdf',
                               context='2026 | Q2 2026 Financial Statements MD&A', fye_month=12)
        self.assertEqual(v['kind'], 'interim_fs')
        self.assertEqual(v['period_end'], date(2026, 6, 30))
        self.assertGreaterEqual(v['score'], 60)

    def test_annual_audited_statements(self):
        v = classify_candidate('Audited Financial Statements for the year ended December 31, 2025',
                               'https://x.com/dl?id=55')
        self.assertEqual(v['kind'], 'annual_fs')
        self.assertTrue(v['is_annual'])
        self.assertEqual(v['fiscal_quarter'], 4)

    def test_combined_statements_and_mda(self):
        v = classify_candidate('Interim Financial Statements and MD&A - three months ended March 31, 2026',
                               'https://x.com/a.pdf')
        self.assertEqual(v['kind'], 'interim_fs')
        self.assertTrue(v['includes_mda'])

    def test_mda_alone(self):
        v = classify_candidate('MD&A', 'https://x.com/files/mda_sept_30_2025.pdf', fye_month=6)
        self.assertEqual(v['kind'], 'interim_mda')
        self.assertEqual(v['fiscal_year'], 2026)
        self.assertEqual(v['fiscal_quarter'], 1)

    def test_technical_report_is_negative(self):
        v = classify_candidate('NI 43-101 Technical Report', 'https://x.com/tr.pdf',
                               context='Financial Statements')
        self.assertTrue(v['is_negative'])
        self.assertLess(v['score'], 0)

    def test_estma_report_is_negative_wherever_the_word_stands(self):
        # NevGold's FY2023 ESTMA report was catalogued as annual_report and
        # queued to the GPU (2026-10-31): the filename and the row were not
        # read for it, and 'Annual Report' beside it named a kind.
        cases = [
            ('ESTMA Report 2023', 'https://x.com/docs/ESTMA-Report-2023.pdf', ''),
            ('Extractive Sector Transparency Measures Act Report', 'https://x.com/d?id=9', ''),
            ('ESTMA Annual Report for the year ended December 31, 2023', 'https://x.com/ar-2023.pdf',
             'Annual Reports | 2023 Annual Report'),
            ('Download', 'https://x.com/wp-content/uploads/2024/05/2023%20ESTMA%20Report.pdf',
             'Annual Reports | 2023 | Annual Report'),                      # filename
            ('Annual Report', 'https://x.com/files/NevGold-ESTMA-2023.pdf', ''),  # filename
            ('ESTMA', 'https://x.com/files/report-2023.pdf', 'Reports | 2023 Annual Report'),
            ('2023', 'https://x.com/files/report-2023.pdf', 'Reports | ESTMA Annual Report 2023'),  # row
            ('2023', 'https://x.com/files/report-2023.pdf', 'ESTMA Annual Reports | 2023'),  # heading
        ]
        for text, url, context in cases:
            v = classify_candidate(text, url, context=context, fye_month=12, on_financials_page=True)
            self.assertTrue(v['is_negative'], (text, url, context, v['score_reasons']))
            self.assertLess(v['score'], CATALOGUE_THRESHOLD, (text, url, context))
            self.assertIn('ESTMA report (payments to governments), not a financial filing', v['score_reasons'])
        # A row listing the annual report beside the ESTMA report keeps the
        # annual report: the link's own words name the kind, so the row is
        # not read for it.
        v = classify_candidate('Annual Report 2023', 'https://x.com/files/annual-report-2023.pdf',
                               context='Reports | 2023 | Annual Report 2023 | ESTMA Report 2023', fye_month=12)
        self.assertEqual((v['kind'], v['is_negative']), ('annual_report', False))
        # The hunt drops a negative candidate before the catalogue.
        ranked = rank_financial_candidates([
            {'text': 'ESTMA Annual Report 2023', 'url': 'https://x.com/files/estma-2023.pdf',
             'context': 'Annual Reports | 2023', 'on_financials_page': True},
            {'text': 'Annual Report 2023', 'url': 'https://x.com/files/annual-report-2023.pdf',
             'context': 'Annual Reports | 2023', 'on_financials_page': True},
        ], fye_month=12)
        self.assertEqual([c['url'] for c in ranked], ['https://x.com/files/annual-report-2023.pdf'])

    def test_presentation_is_not_a_filing(self):
        v = classify_candidate('Corporate Presentation', 'https://x.com/deck.pdf')
        self.assertIsNone(v['kind'])

    def test_annual_report_and_aif(self):
        self.assertEqual(classify_candidate('Annual Report 2025', 'https://x.com/ar.pdf')['kind'], 'annual_report')
        self.assertEqual(classify_candidate('Annual Information Form', 'https://x.com/aif.pdf')['kind'], 'aif')

    def test_learn_fiscal_year_end_takes_the_mode(self):
        self.assertEqual(learn_fiscal_year_end([date(2025, 12, 31), date(2024, 12, 31), date(2023, 6, 30)]),
                         (12, 31))
        self.assertEqual(learn_fiscal_year_end([]), (None, None))


class CandidateExtractionTests(SimpleTestCase):
    HTML = '''
    <html><body>
      <h2>2026</h2>
      <ul>
        <li><strong>Q2 2026</strong>
            <a href="/files/fs-q2.pdf">Financial Statements</a> |
            <a href="/files/mda-q2.pdf">MD&amp;A</a></li>
      </ul>
      <h2>2025</h2>
      <table><tr>
        <td>Year ended December 31, 2025</td>
        <td><a href="/files/annual-fs.pdf">Audited Financial Statements</a></td>
        <td><a href="https://www.sedarplus.ca/csa-party/x">View on SEDAR+</a></td>
      </tr></table>
      <a href="/files/deck.pdf">Corporate Presentation</a>
      <a href="#top">Top</a>
    </body></html>'''

    def test_context_carries_row_and_heading(self):
        ex = extract_financial_candidates(self.HTML, 'https://x.com/investors/financials/')
        by_text = {c['text']: c for c in ex['candidates']}
        self.assertIn('Q2 2026', by_text['Financial Statements']['context'])
        self.assertIn('2026', by_text['MD&A']['context'])
        self.assertIn('Year ended December 31, 2025', by_text['Audited Financial Statements']['context'])

    def test_sedar_links_counted_not_returned(self):
        ex = extract_financial_candidates(self.HTML, 'https://x.com/investors/financials/')
        self.assertEqual(ex['external_filing_links'], 1)
        self.assertFalse(any('sedarplus' in c['url'] for c in ex['candidates']))

    def test_ranking_drops_the_presentation(self):
        from mcp_servers import financial_hunter
        ex = extract_financial_candidates(self.HTML, 'https://x.com/investors/financials/')
        with patch.object(financial_hunter, 'is_safe_candidate_url', return_value=True):
            ranked = financial_hunter.rank_financial_candidates(ex['candidates'], fye_month=12)
        kinds = sorted(c['kind'] for c in ranked)
        self.assertEqual(kinds, ['annual_fs', 'interim_fs', 'interim_mda'])
        q2 = next(c for c in ranked if c['kind'] == 'interim_fs')
        self.assertEqual(q2['period_end'], date(2026, 6, 30))


class ScheduleTests(SimpleTestCase):

    def test_next_visit_is_the_next_deadline(self):
        nxt, awaiting, deadline, misses, exhausted = schedule_next_visit(
            date(2026, 9, 22), date(2026, 6, 30), 12, found_new=True, misses=0)
        self.assertEqual(awaiting, date(2026, 9, 30))
        self.assertEqual(deadline, date(2026, 12, 9))   # 60 + 10 grace days
        self.assertEqual(nxt, deadline)
        self.assertFalse(exhausted)

    def test_annual_deadline_is_longer(self):
        _, awaiting, deadline, _, _ = schedule_next_visit(
            date(2026, 10, 15), date(2026, 9, 30), 12, found_new=True, misses=0)
        self.assertEqual(awaiting, date(2026, 12, 31))
        self.assertEqual(deadline, date(2027, 5, 10))   # 120 + 10 grace days

    def test_backoff_after_missed_deadline(self):
        nxt, _, _, misses, exhausted = schedule_next_visit(
            date(2026, 9, 22), date(2026, 3, 31), 12, found_new=False, misses=0)
        self.assertEqual(misses, 1)
        self.assertEqual(nxt, date(2026, 9, 25))
        self.assertFalse(exhausted)

    def test_last_backoff_step_is_used_before_exhausting(self):
        # Entering with misses=5 (four steps already spent: 3,7,14,21) must
        # still get the 30- and 45-day steps before giving up, not exhaust
        # immediately on this visit.
        nxt, _, _, misses, exhausted = schedule_next_visit(
            date(2026, 9, 22), date(2026, 3, 31), 12, found_new=False, misses=4)
        self.assertFalse(exhausted)
        self.assertEqual(misses, 5)
        self.assertEqual(nxt, date(2026, 10, 22))  # 30-day step

        nxt, _, _, misses, exhausted = schedule_next_visit(
            date(2026, 9, 22), date(2026, 3, 31), 12, found_new=False, misses=5)
        self.assertFalse(exhausted)
        self.assertEqual(misses, 6)
        self.assertEqual(nxt, date(2026, 11, 6))  # 45-day step, was skipped before the fix

    def test_exhausts_after_max_misses_and_rolls_forward(self):
        nxt, awaiting, _, misses, exhausted = schedule_next_visit(
            date(2026, 9, 22), date(2026, 3, 31), 12, found_new=False, misses=6)
        self.assertTrue(exhausted)
        self.assertEqual(misses, 0)
        self.assertEqual(awaiting, date(2026, 9, 30))

    def test_tsx_issuer_files_sooner(self):
        _, awaiting, deadline, _, _ = schedule_next_visit(
            date(2026, 9, 22), date(2026, 6, 30), 12, found_new=True, misses=0, venture=False)
        self.assertEqual(awaiting, date(2026, 9, 30))
        self.assertEqual(deadline, date(2026, 11, 24))   # 45 + 10 grace days
        from mcp_servers.financial_hunter import is_venture_issuer
        self.assertFalse(is_venture_issuer('tsx'))
        self.assertTrue(is_venture_issuer('tsxv'))
        self.assertTrue(is_venture_issuer('cse'))
        self.assertTrue(is_venture_issuer(''))

    def test_never_later_than_routine_recrawl(self):
        nxt, *_ = schedule_next_visit(date(2026, 9, 22), None, None, found_new=False, misses=0)
        self.assertEqual(nxt, date(2026, 12, 21))


class SectionClassifierTests(SimpleTestCase):
    FS_CHUNKS = [
        (0, '', 'ACME GOLD CORP.\n## Condensed Interim Consolidated Financial Statements\n'
                'For the six months ended June 30, 2026'),
        (1, 'Statements of Financial Position', '## Condensed Interim Consolidated Statements of Financial Position\n'
                                                '| | June 30, 2026 | December 31, 2025 |\n'
                                                '| Cash and cash equivalents | 1,234,567 | 2,345,678 |'),
        (2, 'Statements of Loss', '## Condensed Interim Consolidated Statements of Loss and Comprehensive Loss\n'
                                  'Net loss and comprehensive loss for the period\n| Net loss | (900,000) | (700,000) |'),
        (3, 'Statements of Cash Flows', '## Condensed Interim Consolidated Statements of Cash Flows\n| Operating | |'),
        (4, 'Notes', '## Notes to the Condensed Interim Consolidated Financial Statements\n'
                     '## 1. Nature of Operations and Going Concern\nAcme was incorporated...'),
        (5, '', 'continuing note text about liquidity risk.\n## 5. Exploration and Evaluation Assets\n| Property | Balance |'),
        (6, '12. Related Party Transactions', '## 12. Related Party Transactions\nKey management compensation...'),
    ]

    def test_statements_and_notes(self):
        ranges = classify_chunks(self.FS_CHUNKS, 'interim_fs')
        types = [r['section_type'] for r in ranges]
        self.assertEqual(types, ['front_matter', 'balance_sheet', 'income_statement', 'cash_flow',
                                 'notes', 'notes', 'notes'])
        # A note titled "Exploration and Evaluation Assets" stays a note.
        self.assertEqual(ranges[5]['heading'], '5. Exploration and Evaluation Assets')

    def test_line_items_do_not_change_section(self):
        # 'Net loss ...' inside the income statement must not read as MD&A results.
        m = section_map(classify_chunks(self.FS_CHUNKS, 'interim_fs'))
        self.assertEqual(m[2], 'income_statement')
        self.assertIsNone(classify_heading('Cash and cash equivalents', in_statements=True))

    def test_mda_sections(self):
        chunks = [
            (0, '', "ACME GOLD CORP.\n## MANAGEMENT'S DISCUSSION AND ANALYSIS\nFor the three months ended March 31, 2026"),
            (1, 'Overview', '## Overview\nAcme is a junior exploration company...'),
            (2, 'Results of Operations', '## Results of Operations\nNet loss for the quarter was...'),
            (3, 'Liquidity and Capital Resources', '## Liquidity and Capital Resources\nWorking capital of $1.2 million...'),
            (4, '', 'The Company will need additional financing.\n## Related Party Transactions\nDirectors fees...'),
            (5, 'Risks', '## Risks and Uncertainties\nExploration risk...'),
        ]
        types = [r['section_type'] for r in classify_chunks(chunks, 'interim_mda')]
        self.assertEqual(types, ['mda_overview', 'mda_overview', 'mda_results', 'mda_liquidity',
                                 'mda_related_party', 'mda_risks'])

    def test_legacy_inline_headings(self):
        legacy = [(0, '', 'Acme ## Consolidated Statements of Financial Position | Cash | 1 | '
                          '## Consolidated Statements of Cash Flows | Operating | 2 |')]
        ranges = classify_chunks(legacy, 'annual_fs')
        self.assertEqual(ranges[0]['section_type'], 'balance_sheet')
        self.assertEqual(ranges[0]['heading'], 'Consolidated Statements of Financial Position')

    def test_statement_title_lost_to_an_image(self):
        from core.financial_sections import statement_from_table
        chunks = [
            (0, '', 'ACME\n## Condensed Interim Statements of Financial Position\n| Assets | |\n'
                    '| Total assets | 5,000 |\n| Total liabilities | 1,000 |\n| Total equity | 4,000 |'),
            (1, '', '## ACME Gold Corporation\n<!-- image -->\n| | Note | 2026 | 2025 |\n'
                    '| Operating activities | | | |\n| Net loss | | (900) | (700) |\n'
                    '| Cash flows from investing activities | | | |\n| Financing activities | | | |\n'
                    '| Net increase in cash | | 10 | 20 |'),
            (2, '', '## ACME Gold Corporation\n| | Number of common shares | Share capital | Deficit |\n'
                    '| Balance, beginning of period | 100 | 900 | (50) |\n| Shares issued for cash | 10 | 90 | |\n'
                    '| Balance, end of period | 110 | 990 | (60) |'),
            (3, '', '## 1. Nature of Operations\nACME explores.\n| Total assets by segment | 5,000 |\n'
                    '| Total liabilities | 1,000 |\n| Operating activities | |\n| Financing activities | |'),
        ]
        types = [r['section_type'] for r in classify_chunks(chunks, 'interim_fs')]
        self.assertEqual(types, ['balance_sheet', 'cash_flow', 'equity_changes', 'notes'])
        self.assertIsNone(statement_from_table('| one row |'))

    def test_statement_table_under_the_auditor_notice(self):
        chunks = [
            (0, '', '## NOTICE OF NO AUDITOR REVIEW OF INTERIM FINANCIAL STATEMENTS\nUnder NI 51-102...\n'
                    '| | Note | June 30, 2026 | December 31, 2025 |\n| Total current assets | | 5,000 | 6,000 |\n'
                    '| Total assets | | 71,392 | 60,379 |\n| Total liabilities | | 35,649 | 14,695 |'),
            (1, '', "## NOTICE OF NO AUDITOR REVIEW OF INTERIM FINANCIAL STATEMENTS (continued)\n"
                    "| Deficit | | (184,065) | (167,162) | | Total shareholders' equity | | 35,743 | 45,684 |\n"
                    "On behalf of the Board:"),
            (2, '', '## Condensed Interim Statements of Loss and Comprehensive Loss\n| Net loss | (900) |'),
        ]
        m = section_map(classify_chunks(chunks, 'interim_fs'))
        self.assertEqual([m[0], m[1], m[2]], ['balance_sheet', 'balance_sheet', 'income_statement'])

    def test_cash_flow_table_under_a_continued_income_heading(self):
        chunks = [
            (0, '', '## Statements of Loss and Comprehensive Loss\n| Net loss | (900) |\n| Comprehensive loss | (900) |\n| Loss per share | (0.01) |'),
            (1, '', '## Statements of Loss and Comprehensive Loss (continued)\n| Cash (used in) provided by: | |\n| Operating activities | (500) |\n| Investing activities | (100) |\n| Financing activities | 700 |\n| Net increase in cash | 100 |'),
        ]
        m = section_map(classify_chunks(chunks, 'interim_fs'))
        self.assertEqual([m[0], m[1]], ['income_statement', 'cash_flow'])

    def test_results_table_inside_mda_stays_mda(self):
        chunks = [
            (0, '', "## MANAGEMENT'S DISCUSSION AND ANALYSIS\nFor the three months ended March 31, 2026"),
            (1, 'Results of Operations', '## Results of Operations\nThe quarter compared with last year:'),
            (2, '', '| Net loss | (900) | (700) |\n| Comprehensive loss | (900) | (700) |\n'
                    '| Loss per share | (0.01) | (0.01) |\n| Total expenses | 900 | 700 |'),
            (3, 'Liquidity and Capital Resources', '## Liquidity and Capital Resources\nWorking capital...'),
        ]
        m = section_map(classify_chunks(chunks, 'interim_fs'))
        self.assertEqual([m[1], m[2], m[3]], ['mda_results', 'mda_results', 'mda_liquidity'])

    def test_heading_after_a_notice_table_still_counts(self):
        chunks = [
            (0, '', '## NOTICE OF NO AUDITOR REVIEW OF INTERIM FINANCIAL STATEMENTS\n'
                    '| Total assets | 5,000 |\n| Total liabilities | 1,000 |\n| Total equity | 4,000 |\n'
                    '## Condensed Interim Statements of Loss and Comprehensive Loss\n| Revenue | 0 |'),
            (1, '', '| Net loss | (900) |\n| Comprehensive loss | (900) |'),
        ]
        m = section_map(classify_chunks(chunks, 'interim_fs'))
        self.assertEqual([m[0], m[1]], ['balance_sheet', 'income_statement'])

    def test_long_company_prefix_in_section_title(self):
        chunks = [(0, 'Canadian Gold Mining Corporation Limited - Condensed Interim Consolidated '
                      'Statements of Financial Position', '| Total assets | 1 | | Total liabilities | 1 |')]
        self.assertEqual(classify_chunks(chunks, 'interim_fs')[0]['section_type'], 'balance_sheet')

    def test_prose_naming_a_statement_is_not_a_heading(self):
        self.assertIsNone(classify_heading(
            'In connection with the financing, deferred share issuance costs of $133 were '
            'recognized on the Statement of Financial Position.'))
        self.assertEqual(classify_heading('## 7.0 New and amended accounting policies', in_statements=True)[0],
                         'notes')

    def test_period_qualified_headings(self):
        self.assertEqual(classify_heading('Results of Operations – Three Months Ended June 30, 2026')[0],
                         'mda_results')
        self.assertEqual(classify_heading('Outstanding Share Data as at August 28, 2026')[0],
                         'mda_share_data')
        self.assertEqual(classify_heading('Selected Quarterly Information (Q2 2026)')[0], 'mda_results')
        self.assertIsNone(classify_heading('Net loss of $900,000 for the period'))

    def test_heading_rules(self):
        self.assertEqual(classify_heading('4. Liquidity')[0], 'mda_liquidity')
        self.assertIsNone(classify_heading('Liquidity risk is the risk that the Company will not.'))
        self.assertIsNone(classify_heading('Cash of $1,234,567 at June 30'))
        self.assertEqual(classify_heading('Notice of No Auditor Review')[0], 'auditor_report')

    def test_audit_accepts_statements_and_rejects_announcements(self):
        ranges = classify_chunks(self.FS_CHUNKS, 'interim_fs')
        ok, _ = document_looks_financial('interim_fs', [c[2] for c in self.FS_CHUNKS], ranges)
        self.assertTrue(ok)
        release = ['Acme Gold Announces Q2 Results\nVANCOUVER, BC - Acme Gold Corp. (TSXV: ACM) is pleased to '
                   'announce its results for the second quarter. ' * 8]
        ok, reason = document_looks_financial('interim_fs', release, classify_chunks([(0, '', release[0])]))
        self.assertFalse(ok)
        self.assertIn('no balance sheet', reason)

    def test_audit_rejects_image_only(self):
        ok, reason = document_looks_financial('annual_mda', ['<!-- image -->\n<!-- image -->'], [])
        self.assertFalse(ok)
        self.assertIn('no searchable text', reason)


class ResourceGuardTests(SimpleTestCase):

    def _snap(self, **over):
        base = {'available': True, 'mem_total_mb': 16000, 'mem_available_mb': 9000, 'swap_used_mb': 0,
                'load1': 2.0, 'load5': 2.0, 'cpu_count': 8, 'memory_psi_some_avg60': 1.0}
        base.update(over)
        return base

    def test_ok_with_headroom(self):
        ok, _ = check_headroom(self._snap())
        self.assertTrue(ok)

    def test_low_memory_refuses(self):
        ok, reason = check_headroom(self._snap(mem_available_mb=1200))
        self.assertFalse(ok)
        self.assertIn('MB available', reason)

    def test_high_load_refuses(self):
        ok, reason = check_headroom(self._snap(load1=7.9))
        self.assertFalse(ok)
        self.assertIn('load1', reason)

    def test_memory_pressure_refuses(self):
        ok, reason = check_headroom(self._snap(memory_psi_some_avg60=35.0))
        self.assertFalse(ok)
        self.assertIn('pressure', reason)

    def test_unavailable_readings_do_not_block(self):
        ok, _ = check_headroom({'available': False})
        self.assertTrue(ok)
