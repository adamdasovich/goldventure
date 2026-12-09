"""
The financial review queue (2026-09-29): 786 rows marked needs_review, 518
of them archived or rejected. Parser fixes, duplicate detection, the review
queue and "Mark reviewed", the year-end lock, the cover reader and the
decisions command.

Every classification case is a real production row (FinancialDocument id in
the comment), replayed with the link text, URL and row context it was
catalogued from. Network, Chroma and Anthropic are never touched.

    cd backend && venv/Scripts/python.exe manage.py test core.tests_fin_review --keepdb
"""

import json
import tempfile
from collections import defaultdict
from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from types import SimpleNamespace as R
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from core.financial_quirks import (
    COVER_READ_MARK, HAND_FIXED_MARK, duplicate_period_flags, needs_review, same_document_ids,
    year_end_conflict_flags,
)
from mcp_servers.financial_hunter import classify_candidate, parse_period


def _v(text, url, context='', fye=(None, None)):
    return classify_candidate(text, url, context, fye[0], fye[1], on_financials_page=True)


def _got(v):
    return (v['kind'], v['fiscal_year'], v['fiscal_quarter'], v['period_end'])


class ParserFixTests(SimpleTestCase):

    def test_quarter_glued_to_the_name_and_the_year(self):
        # 4972 OceanaGold, 1376 Apollo (November year-end: its audited cover
        # reads 'Consolidated Financial Statements November 30, 2025').
        ctx = 'Quarterly Results | Q1 Q2 Q3 Q4'
        v = _v('Q4', 'https://oceanagold.com/documents/Reports/Quarterly-Results/2015/Q4/OceanaGoldQ42015MDA.pdf',
               ctx, (12, 31))
        self.assertEqual(_got(v), ('annual_mda', 2015, 4, date(2015, 12, 31)))
        v = _v('FS', 'https://apollosilver.com/wp-content/uploads/2022/11/APGOQ32022FinancialStatements.pdf',
               'FINANCIALS | FS', (11, 30))
        self.assertEqual(_got(v), ('interim_fs', 2022, 3, date(2022, 8, 31)))

    def test_two_digit_year_after_the_quarter_and_after_ye(self):
        # 666, 673, 680 K2 Gold.
        ctx = 'Financial Statements | Q1 Financial Statements & MD&A'
        v = _v('FS', 'https://k2.s3.ca-central-1.amazonaws.com/media/2023/09/q1-18-k2-fs-may29-18-1.pdf', ctx, (12, 31))
        self.assertEqual(_got(v), ('interim_fs', 2018, 1, date(2018, 3, 31)))
        v = _v('FS', 'https://k2.s3.ca-central-1.amazonaws.com/media/2023/09/ye-18-k2-fs-april5-19-1.pdf',
               'Financial Statements | Year End Financial Statements', (12, 31))
        self.assertEqual(_got(v), ('annual_fs', 2018, 4, date(2018, 12, 31)))
        v = _v('FS', 'https://k2.s3.ca-central-1.amazonaws.com/media/2023/09/q4-19-k2-fs-1.pdf',
               'Financial Statements | Year End Financial Statements', (12, 31))
        self.assertEqual(_got(v), ('annual_fs', 2019, 4, date(2019, 12, 31)))
        # A four-digit year still takes precedence over the two-digit form.
        self.assertEqual(parse_period('Q2-2026-FS.pdf', 12)['fiscal_year'], 2026)

    def test_ye_is_an_annual_filing(self):
        # 4064 Kenorland, 6118 / 6119 Troilus, 1339 Apollo.
        v = _v('FS', 'https://kenorlandminerals.com/_resources/financials/Kenorland-2023-YE-FS.pdf?v=092608',
               'Financial Statements | Financial Statements and MD&A for December 31')
        self.assertEqual(_got(v), ('annual_fs', 2023, 4, None))
        v = _v('MD&A', 'https://www.troilusmining.com/_resources/financials/MDA-YE-23-2023.pdf?v=092808',
               'Technical Reports | 4th Quarter Financials MD&A AIF', (7, 31))
        self.assertEqual(_got(v), ('annual_mda', 2023, 4, date(2023, 7, 31)))
        v = _v('MD&A', 'https://apollosilver.com/wp-content/uploads/2026/03/Apollo-Silver-MDA-YE-2025.pdf',
               'FINANCIALS | MD&A', (11, 30))
        self.assertEqual(_got(v), ('annual_mda', 2025, 4, date(2025, 11, 30)))

    def test_month_periods_ended(self):
        # 6527 Lahontan: 'For the Three and Nine Month Periods Ended September 30, 2025'.
        p = parse_period('MANAGEMENT’S DISCUSSION AND ANALYSIS For the Three and Nine Month Periods Ended '
                         'September 30, 2025 and 2024. Compare the year ended December 31, 2024.', 12)
        self.assertEqual((p['period_end'], p['fiscal_quarter']), (date(2025, 9, 30), 3))

    def test_ordinal_quarter_headings(self):
        # 6486 and 6427 Honey Badger.
        v = _v('Download FS (PDF)', 'https://honeybadgersilver.com/wp-content/uploads/2026/04/Honey_Badger_FS.pdf',
               '3rd Quarter 2025 | Download FS (PDF)', (12, 31))
        self.assertEqual(_got(v), ('interim_fs', 2025, 3, date(2025, 9, 30)))
        v = _v('Download FS (PDF)', 'https://honeybadgersilver.com/wp-content/uploads/2026/05/'
               'TUF-2026-05-04-audited-annual-financial-statements-english-555e.pdf.pdf',
               '4th Quarter 2025 | Download FS (PDF)', (12, 31))
        self.assertEqual(_got(v), ('annual_fs', 2025, 4, date(2025, 12, 31)))

    def test_an_annual_filing_named_by_its_posting_date_is_the_year_before(self):
        # 6427 without its row heading: posted May 4, 2026 -> the December 2025 year.
        p = parse_period('Download FS TUF-2026-05-04-audited-annual-financial-statements.pdf', 12, annual=True)
        self.assertEqual((p['period_end'], p['fiscal_quarter'], p['fiscal_year']), (date(2025, 12, 31), 4, 2025))
        # The interim reading of the same date is still the quarter before it.
        p = parse_period('FS-05302026.pdf', 12)
        self.assertEqual((p['period_end'], p['fiscal_quarter']), (date(2026, 3, 31), 1))

    def test_month_day_without_a_year_takes_the_upload_folder(self):
        # 6039, 6040, 6041 Tinka (September year-end): the same file name in two years.
        v = _v('', 'https://tinkaresources.com/wp-content/uploads/2026/08/TKMDAJun30.pdf', 'FS |', (9, 30))
        self.assertEqual(_got(v), ('interim_mda', 2026, 3, date(2026, 6, 30)))
        self.assertTrue(v['period_end_inferred'])
        v = _v('', 'https://tinkaresources.com/wp-content/uploads/2026/05/TKMDAMar31.pdf', 'FS |', (9, 30))
        self.assertEqual(_got(v), ('interim_mda', 2026, 2, date(2026, 3, 31)))
        v = _v('', 'https://tinkaresources.com/wp-content/uploads/2025/05/TKMDAMar31.pdf', 'FS |', (9, 30))
        self.assertEqual(_got(v), ('interim_mda', 2025, 2, date(2025, 3, 31)))
        # A day that is not a month-end is a posting day, not a period.
        v = _v('Financial Statements (FS)', 'https://revival-gold.com/wp-content/uploads/2025/03/FS-Mar17.pdf',
               'Q1 | Financial Statements (FS)', (6, 30))
        self.assertIsNone(v['fiscal_year'])

    def test_filename_month_forms(self):
        # 5441, 5439 Silver Tiger; 1034, 1039 Blackrock (October year-end);
        # 1272 Freegold; 1209 Heliostar.
        v = _v('FS', 'https://silvertigermetals.com/files/Silver_Tiger_FS_Dec-31-23_-_Final.pdf', '2023 | FS')
        self.assertEqual(v['period_end'], date(2023, 12, 31))
        v = _v('FS', 'https://silvertigermetals.com/files/Silver_Tiger_Metals_Inc._-_Con_%28Mar_2024%29_-_SEDAR_.pdf',
               '2024 | FS', (12, 31))
        self.assertEqual(_got(v), ('interim_fs', 2024, 1, date(2024, 3, 31)))
        v = _v('Financial Statement', 'https://cdn.x.com/69f399842908b216f26c7e94_FINANCIALSJAN312019.pdf',
               'Financials | Q1 Financial Statement Q2 Financial Statement', (10, 31))
        self.assertEqual(_got(v), ('interim_fs', 2019, 1, date(2019, 1, 31)))
        v = _v('Management Discussion & Analysis', 'https://cdn.x.com/69f39a0a1cd26c24c2239e85_MDAAPRIL302017.pdf',
               'Financials | Q1 Financial Statement Q2 Financial Statement', (10, 31))
        self.assertEqual(_got(v), ('interim_mda', 2017, 2, date(2017, 4, 30)))
        v = _v('Open 1st Quarter', 'https://x.digitaloceanspaces.com/media/2026/07/27155328/fvlmarch_31_2026mdafinal.pdf',
               'Financial Reports | Mar 31, 2026 1st Quarter', (12, 31))
        self.assertEqual(_got(v), ('interim_mda', 2026, 1, date(2026, 3, 31)))
        v = _v('', 'https://www.heliostarmetals.com/_resources/financials/2025/FS_Dec_2025.pdf?v=092308',
               'Financial Reports | Dec 31, 2025 Year End Financial Statements', (12, 31))
        self.assertEqual(_got(v), ('annual_fs', 2025, 4, date(2025, 12, 31)))
        # A company name starting with a month is not a date.
        self.assertIsNone(_v('FS', 'https://x.com/Augusta-Gold-FS.pdf')['period_end'])

    def test_a_quarter_end_posting_date_after_the_labelled_period(self):
        # 5832 Talisker: the 2025 annual statements, posted March 31, 2026.
        v = _v('', 'https://taliskerresources.com/site/assets/files/10085/tsk-q4-2025-fs-final-mar31-26.pdf',
               'Financial Reports | Fourth Quarter MD&A Financial AIF', (12, 31))
        self.assertEqual(_got(v), ('annual_fs', 2025, 4, date(2025, 12, 31)))

    def test_an_aif_is_dated_after_its_year_end(self):
        # 5833 Talisker.
        v = _v('', 'https://taliskerresources.com/site/assets/files/10085/tsk-annual-information-form-mar31-26-final.pdf',
               'Financial Reports | Fourth Quarter MD&A Financial AIF', (12, 31))
        self.assertEqual((v['kind'], v['fiscal_year'], v['period_end']), ('aif', 2025, date(2025, 12, 31)))

    def test_a_labelled_period_cannot_end_after_the_posting_date(self):
        # 1202 New Found: 'FY2022' AIF posted March 30, 2022.
        v = _v('AIF', 'https://nfg.s3.amazonaws.com/media/2025/07/20220330_NFG_FY2022_AIF_SEDAR-Filed.pdf',
               'Annual Filings | AIF', (12, 31))
        self.assertEqual((v['kind'], v['fiscal_year'], v['period_end']), ('aif', 2021, date(2021, 12, 31)))

    def test_six_digit_dates_in_filenames(self):
        # 7505, 7514, 7523 Strike Point; 7222 South Pacific (2026-09-30 crawl).
        v = _v('FS', 'https://x.com/wp-content/uploads/2023/08/SKP_FS_211231_Q4_Final_SEDAR.pdf', 'Dec | FS')
        self.assertEqual(_got(v), ('annual_fs', 2021, 4, date(2021, 12, 31)))
        self.assertEqual(_v('FS', 'https://x.com/uploads/2019/03/financials-180930.pdf', 'Sept | FS')['period_end'],
                         date(2018, 9, 30))
        self.assertEqual(_v('MDA', 'https://x.com/uploads/2018/01/MDA-170331.pdf', 'Mar | MDA')['period_end'],
                         date(2017, 3, 31))
        v = _v('Condensed Interim Consolidated', 'https://x.com/Financial/2025/24.06.30_South-Pacific-Metals_FS_final.pdf',
               'Q2 | Q2 Condensed Interim')
        self.assertEqual(_got(v), ('interim_fs', 2024, 2, date(2024, 6, 30)))
        # Six digits that are not a month-end are an id, not a date.
        self.assertIsNone(_v('FS', 'https://x.com/files/doc-492080.pdf', 'FS')['period_end'])

    def test_a_row_heading_for_the_year_does_not_make_every_file_annual(self):
        # 7079, 7073, 7065, 7075 Silver X: quarterly files under 'For the year ended December 31, 2024'.
        ctx = 'For the year ended December 31, 2024 | Financial Statement'
        v = _v('Financial Statement', 'https://x.com/uploads/2024/08/2024_06_30_Silver-X-Mining-Corporation-FS.pdf', ctx, (12, 31))
        self.assertEqual(_got(v), ('interim_fs', 2024, 2, date(2024, 6, 30)))
        v = _v('Financial Statement', 'https://x.com/uploads/2024/11/SILVERX20240515FSQ1-1.pdf', ctx, (12, 31))
        self.assertEqual(_got(v), ('interim_fs', 2024, 1, date(2024, 3, 31)))
        v = _v('Financial Statement', 'https://x.com/uploads/2025/05/AGX-FS-1Q25.pdf',
               'For the year ended December 31, 2025 | Financial Statement', (12, 31))
        self.assertEqual(_got(v), ('interim_fs', 2025, 1, date(2025, 3, 31)))
        # The file with nothing of its own is the year's annual statements.
        v = _v('Financial Statement', 'https://x.com/uploads/2025/04/FS.pdf', ctx, (12, 31))
        self.assertEqual(_got(v), ('annual_fs', 2024, 4, date(2024, 12, 31)))

    def test_a_ye_row_beats_a_quarter_page_heading(self):
        # 7215 South Pacific: the annual MD&A in a 'YE' row under a 'Q2' heading.
        v = _v('Management’s Discussion and Analysis', 'https://x.com/Financial/2026/25.09.30_SMPC_MDA_final.pdf',
               'Q2 | YE Consolidated Financial Statements Management’s Discussion and Analysis')
        self.assertEqual(_got(v), ('annual_mda', 2025, 4, date(2025, 9, 30)))

    def test_the_filename_and_row_name_the_kind_when_the_anchor_is_generic(self):
        # 7586 Targa: every anchor reads 'Financials'.
        v = _v('Financials', 'https://x.amazonaws.com/media/2026/07/Targa-2026-MDA_FINAL.pdf',
               'Financial Statements | Management’s Discussion and Analysis for the year ended March 31, 2026', (3, 31))
        self.assertEqual(v['kind'], 'annual_mda')
        v = _v('Financials', 'https://x.amazonaws.com/media/2026/07/Targa-2026-FS-FINAL.pdf',
               'Financial Statements | Consolidated Financial Statements for the year ended March 31, 2026', (3, 31))
        self.assertEqual(v['kind'], 'annual_fs')

    def test_us_10q_and_10k_are_statements_with_mda(self):
        # 5313 Perpetua; its glossy annual report (5311) stays an annual report.
        v = _v('', 'https://x.com/wp-content/uploads/2026/08/Perpetua-2026-Q2-10Q_FINAL.pdf',
               '2026 Q2 Report | Latest Reports', (12, 31))
        self.assertEqual((v['kind'], v['fiscal_quarter'], v['includes_mda']), ('interim_fs', 2, True))
        v = _v('Form 10-K', 'https://x.com/perpetua-10k-2025.pdf', 'Filings |', (12, 31))
        self.assertEqual((v['kind'], v['includes_mda']), ('annual_fs', True))
        v = _v('', 'https://x.com/Perpetua-Resources-Annual-Report-to-Security-Holders.pdf',
               '2025 Annual Report to Security Holders | Latest Reports', (12, 31))
        self.assertEqual(v['kind'], 'annual_report')

    def test_year_then_month_in_a_filename_is_not_a_date(self):
        # ATEX's '2025DecMDA.pdf' is December 2024 of its fiscal 2025; Revival's
        # '2026-Dec' is December 2025. A replay reading them as dates moved 90
        # rows a year (2026-09-30), so the year is a label and the month nothing.
        v = _v('Q1 MD&A', 'https://atexresources.com/_resources/financials/2025DecMDA.pdf', '| Q1 MD&A', (9, 30))
        self.assertNotEqual(v['period_end'], date(2025, 12, 31))

    def test_a_word_ending_in_a_month_is_not_a_date(self):
        # 'Delmar2024', 'Trojan2024' name a project and a year, not March or January.
        self.assertIsNone(_v('FS', 'https://x.com/files/Delmar2024-FS.pdf', 'FS', (12, 31))['period_end'])
        self.assertEqual(_v('FS', 'https://x.com/files/Trojan2024-FS.pdf', 'FS', (12, 31))['fiscal_year'], 2024)
        # The glued forms that are dates still read.
        self.assertEqual(_v('FS', 'https://x.com/fvlmarch_31_2026fsfinal.pdf', 'FS', (12, 31))['period_end'],
                         date(2026, 3, 31))
        self.assertEqual(_v('', 'https://tinkaresources.com/wp-content/uploads/2026/01/TKMDASep30-2025.pdf',
                            'FS |', (9, 30))['period_end'], date(2025, 9, 30))

    def test_dotted_digit_dates(self):
        # 8224 Aurania 'year-ended-31.12.19'; 8225 'FS-Q1-V8-5.28.2018' (a posting date).
        v = _v('', 'https://aurania.com/uploads/2020/04/ARU-Annual-FS-year-ended-31.12.19-1.pdf', 'MD&A | F.S.', (12, 31))
        self.assertEqual(_got(v), ('annual_fs', 2019, 4, date(2019, 12, 31)))
        v = _v('', 'https://aurania.com/uploads/2018/05/Clean-Aurania-FS-Q1-V8-5.28.2018-Final.pdf', 'MD&A | F.S.', (12, 31))
        self.assertEqual(_got(v), ('interim_fs', 2018, 1, date(2018, 3, 31)))
        # Version numbers are not dates.
        self.assertIsNone(_v('FS', 'https://x.com/fs-v2.1.3.pdf', 'FS', (12, 31))['period_end'])
        self.assertEqual(_got(_v('', 'https://x.com/FS-Q2-v1.2.10-Final.pdf', 'FS', (12, 31))),
                         ('interim_fs', None, 2, None))
        # Either order fits: not guessed, so the label's quarter is not rewritten.
        self.assertEqual(_got(_v('', 'https://x.com/Q3-FS-2.10.21-Final.pdf', 'FS', (12, 31))),
                         ('interim_fs', None, 3, None))
        self.assertEqual(_got(_v('', 'https://x.com/FS-Q3-1.12.2019-Final.pdf', 'FS', (12, 31))),
                         ('interim_fs', None, 3, None))
        # A date right before the extension still reads.
        v = _v('', 'https://aurania.com/uploads/2018/05/Clean-Aurania-FS-Q1-5.28.2018.pdf', 'MD&A | F.S.', (12, 31))
        self.assertEqual(_got(v), ('interim_fs', 2018, 1, date(2018, 3, 31)))
        v = _v('', 'https://aurania.com/uploads/2020/04/ARU-Annual-FS-year-ended-31.12.19.pdf', 'MD&A | F.S.', (12, 31))
        self.assertEqual(_got(v), ('annual_fs', 2019, 4, date(2019, 12, 31)))
        # A two-digit month after the quarter label is the posting date's, not a year.
        self.assertEqual(_got(_v('', 'https://x.com/FS-Q1-11.29.2018-Final.pdf', 'FS', (6, 30))),
                         ('interim_fs', 2019, 1, date(2018, 9, 30)))
        self.assertEqual(_got(_v('', 'https://x.com/FS-Q4-10.25.2018-Final.pdf', 'FS', (6, 30))),
                         ('annual_fs', 2018, 4, date(2018, 6, 30)))

    def test_dated_is_a_signing_date_not_the_period(self):
        # 5089 Orosur (May 31 year-end).
        p = parse_period('Orosur-FS-YE-2024-final-dated-Sep-30-2024.pdf', 5, annual=True)
        self.assertEqual((p['period_end'], p['fiscal_year']), (date(2024, 5, 31), 2024))
        cover = ('This MD&A is dated April 30, 2026 and should be read with the statements for the three '
                 'months ended February 28, 2026.')
        self.assertEqual(parse_period(cover, 11)['period_end'], date(2026, 2, 28))

    def test_request_forms_and_annual_reviews_are_not_filings(self):
        # 2377 Blue Lagoon, 6604 Latin Metals, 2302-2304 Avino.
        v = _v('Financial Statements Request Form',
               'https://bluelagoonresources.com/wp-content/uploads/2024/12/Financial-Statements-Request-Form.pdf',
               'AGM Materials | Information Circular Notice of Meeting Proxy Form')
        self.assertTrue(v['is_negative'])
        v = _v('AR Arrow Right', 'https://cdn.x.com/68c48f0f81a6fa882a2b8168_avino_annual_review_2023.pdf')
        self.assertTrue(v['is_negative'])


class SectionHeadingTests(SimpleTestCase):

    def test_a_heading_over_the_limit_keeps_its_title(self):
        # 4211 Luca: the qualifier made the line too long to be a heading.
        from core.financial_sections import classify_chunks
        long = ('## Condensed consolidated interim statements of (loss) earnings and comprehensive (loss) earnings '
                '(Unaudited - Expressed in thousands of US dollars, except share and per share amounts)\n| Revenue | 1 |')
        chunks = [(1, 'x', '## Condensed consolidated interim statements of financial position\n| Cash | 1 |'),
                  (3, long.split('\n')[0][3:], long)]
        self.assertEqual([r['section_type'] for r in classify_chunks(chunks, 'interim_fs')],
                         ['balance_sheet', 'income_statement'])

    def test_a_statement_title_on_the_line_under_the_company_heading(self):
        # 869 Pacifica: 161 characters with its qualifier.
        from core.financial_sections import classify_chunks
        line = ('(An Exploration Stage Company) Condensed Interim Statements of Cash Flows Nine Months Ended '
                'December 31, 2024 and 2023 (Expressed in Canadian Dollars, Unaudited)')
        self.assertGreater(len(line), 160)
        chunks = [(4, 'Roberto Resources Inc.', '## Roberto Resources Inc.\n(An Exploration Stage Company) Condensed '
                   'Interim Statements of Financial Position (Expressed in Canadian Dollars, Unaudited)\n| Cash | 1 |'),
                  (7, 'Roberto Resources Inc.', f'## Roberto Resources Inc.\n{line}\n| Operating activities | 1 |')]
        self.assertEqual([r['section_type'] for r in classify_chunks(chunks, 'interim_fs')],
                         ['balance_sheet', 'cash_flow'])

    def test_contents_in_prose_does_not_hide_a_statement(self):
        # The guard is for a 'CONTENTS' line, not the word inside a note.
        from core.financial_sections import statement_from_table
        lines = ['## Statement of Financial Position', 'The contents of the escrow account are restricted.',
                 '| Total assets | 1 | 2 |', '| Total liabilities | 1 | 2 |', '| Total current assets | 1 | 2 |',
                 '| Liabilities and equity | 1 | 2 |']
        self.assertEqual(statement_from_table(chr(10).join(lines)), 'balance_sheet')
        contents = ['## Condensed Consolidated Interim Financial Statements CONTENTS',
                    '| Statements of Income and Comprehensive Income | 3 |', '| Statements of Cash Flows | 5 |',
                    '| Notes | 6 |']
        self.assertIsNone(statement_from_table(chr(10).join(contents)))

    def test_bracketed_row_labels_make_an_income_statement(self):
        # 2912 Emerita: an untitled income statement under the company name.
        from core.financial_sections import statement_from_table
        rows = ['| Expenses | | |', '| Project evaluation expenses | 8 | 2,301,488 |',
                '| (Loss) for the period before other items | | |', '| Interest income | | |',
                '| (Loss) and comprehensive (loss) for the period | | |', '| (Loss) per share | | |',
                '| Weighted average number of | | |']
        self.assertEqual(statement_from_table('## Emerita Resources Corp.\n' + '\n'.join(rows)), 'income_statement')

    def test_a_note_titled_note_n_is_a_note_and_a_contents_page_is_not_a_statement(self):
        # Fury 3406 'Note 11: (Income) loss per share'; Equinox 3128's contents table;
        # Tier One 5898 'Statements of Change in Equity'.
        from core.financial_sections import classify_heading, statement_from_table
        self.assertEqual(classify_heading('## Note 11: (Income) loss per share', in_statements=True)[0], 'notes')
        contents = ('## Condensed Consolidated Interim Financial Statements CONTENTS\n'
                    '| Condensed Consolidated Interim Statements of Income and Comprehensive Income | 3 |\n'
                    '| Condensed Consolidated Interim Statements of Cash Flows | 5 |\n| Notes | 6 |')
        self.assertIsNone(statement_from_table(contents))
        self.assertEqual(classify_heading('## Condensed Consolidated Interim Statements of Change in Equity')[0],
                         'equity_changes')

    def test_bracketed_loss_is_an_income_statement(self):
        # 5511 Silvercorp, 1507 Scottie, 4211 Luca.
        from core.financial_sections import classify_heading
        for h in ('Condensed Consolidated Interim Statements of (Loss) Income',
                  'Condensed Interim Statements of (Loss) Gain and Comprehensive (Loss) Gain',
                  'Condensed consolidated interim statements of (loss) earnings and comprehensive (loss) earnings'):
            self.assertEqual(classify_heading(h)[0], 'income_statement', h)


class FiscalCalendarTests(SimpleTestCase):
    """A company that changed its year-end: Tudor, March 31 -> December 31 after 2025-03-31."""

    TUDOR = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from mcp_servers.financial_hunter import FiscalCalendar
        cls.TUDOR = FiscalCalendar(12, 31, 3, 31, date(2025, 3, 31))

    def _t(self, text, url, ctx):
        return classify_candidate(text, url, ctx, 12, 31, on_financials_page=True, calendar=self.TUDOR)

    def test_a_stated_date_before_the_change_reads_on_the_old_calendar(self):
        # 6170 Tudor: 'Annual-FS-03.31.2025' is FY2025 Q4 on the March calendar.
        v = self._t('FS', 'https://x.amazonaws.com/media/2025/06/Tudor-Gold-Annual-FS-03.31.2025.pdf', 'Annual | FS')
        self.assertEqual(_got(v), ('annual_fs', 2025, 4, date(2025, 3, 31)))
        v = self._t('FS', 'https://x.amazonaws.com/media/2025/12/Tudor-Gold-Interim-FS-09-30-2025-FINAL.pdf', 'Reports | FS')
        self.assertEqual((v['fiscal_year'], v['period_end']), (2025, date(2025, 9, 30)))

    def test_a_label_before_the_change_reads_on_the_old_calendar(self):
        # 6157 Tudor 'TUD-Q3-2023-FS.pdf', uploaded in 2025: December 31, 2022 on the March calendar.
        v = self._t('FS', 'https://x.amazonaws.com/media/2025/12/TUD-Q3-2023-FS.pdf', 'Third Quarter Report | FS')
        self.assertEqual(_got(v), ('interim_fs', 2023, 3, date(2022, 12, 31)))
        v = self._t('FS', 'https://x.amazonaws.com/media/2026/08/Q2-2026-FS.pdf', 'Second Quarter Report | FS')
        self.assertEqual(_got(v), ('interim_fs', 2026, 2, date(2026, 6, 30)))

    def test_covers_learning_and_conflicts_follow_the_calendar(self):
        from mcp_servers.financial_hunter import parse_period_era
        p = parse_period_era('Consolidated financial statements for the year ended March 31, 2025', self.TUDOR)
        self.assertEqual((p['fiscal_year'], p['fiscal_quarter']), (2025, 4))
        p = parse_period_era('for the three and six months ended June 30, 2026', self.TUDOR)
        self.assertEqual((p['fiscal_year'], p['fiscal_quarter']), (2026, 2))
        self.assertEqual(self.TUDOR.learnable([date(2024, 3, 31), date(2025, 3, 31), date(2025, 12, 31)]),
                         [date(2025, 12, 31)])
        rows = [R(id=i, doc_kind='annual_fs', fiscal_quarter=4, status='processed', period_end=pe,
                  period_end_inferred=False)
                for i, pe in ((1, date(2024, 3, 31)), (2, date(2025, 3, 31)), (3, date(2025, 12, 31)),
                              (4, date(2026, 3, 31)))]
        self.assertEqual(set(year_end_conflict_flags(rows, 12, calendar=self.TUDOR)), {4})


class DuplicateAndReviewTests(SimpleTestCase):

    @staticmethod
    def _row(i, **kw):
        base = dict(id=i, doc_kind='interim_fs', fiscal_year=2025, fiscal_quarter=1, period_end=date(2025, 3, 31),
                    period_end_inferred=False, status='discovered', error_message='',
                    canonical_url=f'https://x.com/{i}.pdf')
        base.update(kw)
        return R(**base)

    def test_archived_non_filings_and_twins_are_not_duplicates(self):
        # 6198 / 6200 Wallbridge (French twin), 3160 / 3213 Equinox (transcript).
        english = self._row(6198)
        twin = self._row(6200, status='archived',
                         error_message='French twin of an English filing already catalogued')
        transcript = self._row(3213, status='archived',
                               error_message="the parser reads it as a non-filing: 'Transcript'")
        self.assertEqual(duplicate_period_flags([english, twin, transcript]), {})
        old = self._row(1, status='archived', error_message='period ended before the 3-year backfill window')
        self.assertEqual(set(duplicate_period_flags([english, old])), {6198, 1})

    def test_same_document_at_two_addresses(self):
        # 4482 / 4484 New Pacific ('www.' and not), 6554 / 6558 Latin Metals (two folders).
        a = self._row(4484, canonical_url='https://newpacificmetals.com/wp-content/uploads/2023/11/FINAL-FY2024-Q1-FS.pdf')
        b = self._row(4482, canonical_url='https://www.newpacificmetals.com/wp-content/uploads/2023/11/FINAL-FY2024-Q1-FS.pdf')
        self.assertEqual(same_document_ids([a, b]), {4484: 4482})
        processed = self._row(9000, status='processed', canonical_url='https://x.com/2024/lms-fs_q1_2025_final.pdf')
        found = self._row(10, canonical_url='https://x.com/lms-fs_q1_2025_final.pdf')
        self.assertEqual(same_document_ids([processed, found]), {10: 9000})
        # Tinka posts 'TKMDAMar31.pdf' every year: same name, different periods.
        y1 = self._row(6041, period_end=date(2025, 3, 31), canonical_url='https://t.com/2025/05/TKMDAMar31.pdf')
        y2 = self._row(6040, fiscal_year=2026, period_end=date(2026, 3, 31),
                       canonical_url='https://t.com/2026/05/TKMDAMar31.pdf')
        self.assertEqual(same_document_ids([y1, y2]), {})

    def test_a_discovered_copy_is_kept_over_a_failed_one(self):
        # The discovered row queues on the next visit; the failed one only by hand.
        failed = self._row(1, status='failed', canonical_url='https://www.x.com/f.pdf')
        found = self._row(2, canonical_url='https://x.com/f.pdf')
        self.assertEqual(same_document_ids([failed, found]), {1: 2})

    def test_reviewed_flags_no_longer_ask(self):
        self.assertTrue(needs_review(['year_end_conflict', 'period_end_inferred']))
        self.assertFalse(needs_review(['year_end_conflict', 'period_end_inferred'], ['year_end_conflict']))
        self.assertTrue(needs_review(['year_end_conflict', 'duplicate_period'], ['year_end_conflict']))

    def test_locked_year_end_forgives_the_annuals_before_the_change(self):
        # Heliostar: March year-ends until the December 2025 stub.
        rows = [self._row(i, doc_kind='annual_fs', fiscal_quarter=4, period_end=pe)
                for i, pe in ((1224, date(2024, 3, 31)), (1215, date(2025, 3, 31)), (1209, date(2025, 12, 31)))]
        self.assertEqual(set(year_end_conflict_flags(rows, 12)), {1224, 1215})
        self.assertEqual(year_end_conflict_flags(rows, 12, locked=True), {})
        # A March annual after the first December one is still a conflict.
        rows.append(self._row(7, doc_kind='annual_fs', fiscal_quarter=4, period_end=date(2026, 3, 31)))
        self.assertEqual(set(year_end_conflict_flags(rows, 12, locked=True)), {7})


def _company(name):
    from core.models import Company
    return Company.objects.create(name=name, status='public', is_active=True, website='https://x.com')


def _fd(company, url, text='FS', ctx='Financials |', **kw):
    from core.models import FinancialDocument
    defaults = dict(doc_kind='interim_fs', status='discovered', classification_score=85,
                    classification_reasons=['on a financials page'])
    defaults.update(kw)
    return FinancialDocument.objects.create(company=company, source_url=url, canonical_url=url,
                                            link_text=text, context_text=ctx, **defaults)


class _BackupDir(TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = patch('core.management.commands.reclassify_financial_documents.backup_dir',
                  return_value=Path(self.tmp.name))
        p.start()
        self.addCleanup(p.stop)

    def replay(self, *args):
        out = StringIO()
        call_command('reclassify_financial_documents', '--all', '--apply', *args, stdout=out)
        return out.getvalue()


class ReviewQueueTests(_BackupDir):

    def setUp(self):
        super().setUp()
        from core.models import FinancialHuntState
        self.company = _company('Wallbridge Mining Company Limited')
        FinancialHuntState.objects.create(company=self.company, fiscal_year_end_month=12, fiscal_year_end_day=31)

    def test_queue_leaves_out_archived_and_rejected_rows(self):
        from core.models import FinancialDocument
        live = _fd(self.company, 'https://x.com/a.pdf', needs_review=True, review_flags=['period_unknown'])
        _fd(self.company, 'https://x.com/b.pdf', status='archived', needs_review=True, review_flags=['period_unknown'])
        _fd(self.company, 'https://x.com/c.pdf', status='rejected', needs_review=True, review_flags=['period_unknown'])
        self.assertEqual(list(FinancialDocument.review_queue()), [live])

    def test_admin_list_and_mark_reviewed(self):
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient
        fd = _fd(self.company, 'https://x.com/a.pdf', 'Audited Financial Statements for the year ended '
                 'September 30, 2025', doc_kind='annual_fs', fiscal_year=2025, fiscal_quarter=4,
                 period_end=date(2025, 9, 30), needs_review=True, review_flags=['year_end_conflict'])
        _fd(self.company, 'https://x.com/b.pdf', status='archived', needs_review=True, review_flags=['period_unknown'])
        for y in (2023, 2024):
            _fd(self.company, f'https://x.com/fs-{y}.pdf', f'Audited Financial Statements December 31, {y}',
                doc_kind='annual_fs', status='archived', error_message='manual')
        admin = get_user_model().objects.create_superuser('fin-admin', 'a@x.com', 'a-long-password-123')
        client = APIClient()
        client.force_authenticate(admin)
        with self.settings(ALLOWED_HOSTS=['testserver']):
            rows = client.get('/api/admin/financial-pipeline/documents/?needs_review=1').json()
            self.assertEqual([r['id'] for r in rows], [fd.id])
            res = client.post(f'/api/admin/financial-pipeline/{fd.id}/mark-reviewed/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()['cleared'], ['year_end_conflict'])
        fd.refresh_from_db()
        self.assertEqual((fd.needs_review, fd.reviewed_flags), (False, ['year_end_conflict']))
        # A replay recomputes the flag and keeps it cleared.
        self.replay()
        fd.refresh_from_db()
        self.assertIn('year_end_conflict', fd.review_flags)
        self.assertFalse(fd.needs_review)

    def test_replay_archives_a_second_address_and_clears_twin_duplicates(self):
        # Last year's periods: inside the three-year backfill window whatever today is.
        y = date.today().year - 1
        kept = _fd(self.company, f'https://www.newpacific.com/uploads/{y}/11/FINAL-FY{y + 1}-Q1-NUAG-IFRS-FS.pdf',
                   f'Sept 30, {y} First Quarter Consolidated Interim Financial Statements', f'{y + 1} Fiscal Year |',
                   fiscal_year=y + 1, fiscal_quarter=1, period_end=date(y, 9, 30))
        second = _fd(self.company, f'https://newpacific.com/uploads/{y}/11/FINAL-FY{y + 1}-Q1-NUAG-IFRS-FS.pdf',
                     f'Sept 30, {y} First Quarter Consolidated Interim Financial Statements', f'{y + 1} Fiscal Year |',
                     fiscal_year=y + 1, fiscal_quarter=1, period_end=date(y, 9, 30))
        english = _fd(self.company, f'https://wallbridgemining.com/_resources/financials/wmcl_{y}-q1_fs.pdf',
                      '', f'Français | Mar 31, {y} 1st Quarter Financial Statements',
                      fiscal_year=y, fiscal_quarter=1, period_end=date(y, 3, 31),
                      review_flags=['duplicate_period'], needs_review=True)
        _fd(self.company, f'https://wallbridgemining.com/_resources/financials/fr/FS_{y}0331.pdf', '',
            f'Français | 31 mars {y} États financiers', fiscal_year=y, fiscal_quarter=1,
            period_end=date(y, 3, 31), status='archived',
            error_message='French twin of an English filing already catalogued')
        self.replay()
        kept.refresh_from_db()
        second.refresh_from_db()
        english.refresh_from_db()
        self.assertEqual(kept.status, 'discovered')
        self.assertEqual((second.status, second.error_message),
                         ('archived', f'same document as #{kept.id} at another address'))
        self.assertNotIn('duplicate_period', kept.review_flags)
        self.assertEqual((english.review_flags, english.needs_review), ([], False))


class YearEndTests(_BackupDir):

    def test_apollo_posting_dates_no_longer_teach_february(self):
        # 1354 / 1346 Apollo: stored as February period ends from posting dates.
        from core.models import FinancialHuntState
        company = _company('Apollo Silver')
        state = FinancialHuntState.objects.create(company=company, fiscal_year_end_month=11, fiscal_year_end_day=30)
        a = _fd(company, 'https://apollosilver.com/wp-content/uploads/2024/02/'
                'APGO-FS-Q4-2023-Final-for-SEDAR-02.29.2024.pdf', 'FS', 'FINANCIALS | FS',
                doc_kind='annual_fs', fiscal_year=2024, fiscal_quarter=4, period_end=date(2024, 2, 29))
        b = _fd(company, 'https://apollosilver.com/wp-content/uploads/2025/03/'
                'APGO-FS-Q4-2024-Final-with-Audit-Report-3.13.2025-1pm.pdf', 'FS', 'FINANCIALS | FS',
                doc_kind='annual_fs', fiscal_year=2024, fiscal_quarter=4, period_end=date(2024, 2, 29),
                period_end_inferred=True)
        self.replay()
        state.refresh_from_db()
        a.refresh_from_db()
        b.refresh_from_db()
        self.assertEqual((state.fiscal_year_end_month, state.fiscal_year_end_day), (11, 30))
        self.assertEqual((a.fiscal_year, a.period_end), (2023, date(2023, 11, 30)))
        self.assertEqual((b.fiscal_year, b.period_end), (2024, date(2024, 11, 30)))

    def test_a_locked_year_end_is_not_relearned(self):
        from core.models import FinancialHuntState
        company = _company('Heliostar Metals')
        state = FinancialHuntState.objects.create(company=company, fiscal_year_end_month=12, fiscal_year_end_day=31,
                                                  fiscal_year_end_locked=True)
        for y in (2023, 2024, 2025):
            _fd(company, f'https://x.com/0331{y}_FS_YrEnd.pdf', f'Audited Financial Statements March 31, {y}',
                'Financial Reports |', doc_kind='annual_fs', status='archived', error_message='manual')
        self.replay()
        state.refresh_from_db()
        self.assertEqual((state.fiscal_year_end_month, state.fiscal_year_end_day), (12, 31))


class HuntFlagTests(TestCase):

    def test_a_visit_clears_a_duplicate_whose_twin_was_rejected(self):
        # 6180 Wallbridge: its French twin 6182 was rejected, the flag stayed.
        from core.models import FinancialHuntState, FinancialPipelineRun
        from core.tasks_financials import _hunt_company, backfill_cutoff_for, pipeline_config
        from mcp_servers import financial_hunter
        company = _company('Wallbridge Mining Company Limited')
        FinancialHuntState.objects.create(company=company, fiscal_year_end_month=12, fiscal_year_end_day=31)
        english = _fd(company, 'https://x.com/WMCL-2026-Q2-MDA.pdf', doc_kind='interim_mda', fiscal_year=2026,
                      fiscal_quarter=2, period_end=date(2026, 6, 30), status='processed',
                      review_flags=['duplicate_period'], needs_review=True)
        _fd(company, 'https://x.com/fr/WMCL-2026-Q2-MDA.pdf', doc_kind='interim_mda', fiscal_year=2026,
            fiscal_quarter=2, period_end=date(2026, 6, 30), status='rejected')

        async def no_candidates(*a, **k):
            return financial_hunter.CrawlResult(reached_site=True)

        run = FinancialPipelineRun.objects.create()
        today = timezone.localdate()
        cfg = pipeline_config()
        with patch.object(financial_hunter, 'gather_financial_candidates', no_candidates):
            _hunt_company(company, run, cfg, defaultdict(int), timezone.now(), today,
                          backfill_cutoff_for(today, cfg), queue=False)
        english.refresh_from_db()
        self.assertEqual((english.review_flags, english.needs_review), ([], False))


class CoverReaderTests(_BackupDir):

    def test_period_and_kind_from_the_cover(self):
        # 6506 Kirkland Lake: a hashed Wix file linked as 'MD&A'; 6511 linked as 'FS'.
        from core.models import FinancialHuntState
        company = _company('Kirkland Lake Discoveries Corp.')
        state = FinancialHuntState.objects.create(company=company)
        mda = _fd(company, 'https://kld.com/_files/ugd/a84855_48e918bb60184ccc9801391c552e1f9b.pdf', 'MD&A',
                  'FINANCIAL STATEMENTS & MD&A | First Quarter Report FS MD&A', doc_kind='interim_mda',
                  fiscal_quarter=1, review_flags=['period_unknown'], needs_review=True)
        fs = _fd(company, 'https://kld.com/_files/ugd/a84855_82918d2be5694623b4fecdeb04e0fcbd.pdf', 'FS',
                 'FINANCIAL STATEMENTS & MD&A | Year End Report FS MD&A', doc_kind='annual_fs',
                 fiscal_quarter=4, review_flags=['period_unknown'], needs_review=True)
        this_year = timezone.localdate().year
        covers = {
            mda.canonical_url: (f"Kirkland Lake Discoveries Corp. Management's Discussion and Analysis "
                                f'For the three months ended March 31, {this_year}'),
            fs.canonical_url: (f'Kirkland Lake Discoveries Corp. Consolidated Financial Statements For the '
                               f'years ended December 31, {this_year - 1} and {this_year - 2}'),
        }
        with patch('core.management.commands.read_financial_covers.fetch_pdf',
                   side_effect=lambda url, timeout=30: (url.encode(), '')), \
                patch('core.management.commands.read_financial_covers.cover_text',
                      side_effect=lambda data: covers[data.decode()]), \
                patch('core.management.commands.read_financial_covers.DELAY_S', 0), \
                patch('core.management.commands.read_financial_covers.write_backup',
                      return_value=Path(self.tmp.name) / 'b.json'):
            call_command('read_financial_covers', '--apply', stdout=StringIO())
        mda.refresh_from_db()
        fs.refresh_from_db()
        state.refresh_from_db()
        self.assertEqual((state.fiscal_year_end_month, state.fiscal_year_end_day), (12, 31))
        self.assertEqual((mda.doc_kind, mda.fiscal_year, mda.fiscal_quarter, mda.period_end),
                         ('interim_mda', this_year, 1, date(this_year, 3, 31)))
        self.assertEqual((fs.doc_kind, fs.fiscal_year, fs.period_end),
                         ('annual_fs', this_year - 1, date(this_year - 1, 12, 31)))
        self.assertTrue(any(str(r).startswith(COVER_READ_MARK) for r in mda.classification_reasons))
        self.assertNotIn('period_unknown', mda.review_flags)
        self.assertFalse(mda.needs_review)
        # A later replay keeps what the cover said.
        self.replay()
        mda.refresh_from_db()
        self.assertEqual(mda.period_end, date(this_year, 3, 31))

    def test_the_cover_title_decides_statements_or_mda(self):
        from core.management.commands.read_financial_covers import read_cover
        from mcp_servers.financial_hunter import FiscalCalendar
        dec = FiscalCalendar(12, 31)
        row = R(doc_kind='interim_fs', includes_mda=False)
        got = read_cover("Management's Discussion and Analysis for the three and six months ended June 30, 2026. "
                         'Read with the condensed interim financial statements.', row, dec)
        self.assertEqual((got['doc_kind'], got['fiscal_quarter']), ('interim_mda', 2))
        # A combined file keeps its kind; no stated period end, no reading.
        combined = R(doc_kind='interim_fs', includes_mda=True)
        self.assertEqual(read_cover("Management's Discussion and Analysis for the three months ended "
                                    'March 31, 2026', combined, dec)['doc_kind'], 'interim_fs')
        self.assertIsNone(read_cover('Condensed Interim Financial Statements Q2 2026', row, dec))


class CoverReaderTargetTests(TestCase):

    def test_ids_never_read_a_processed_or_queued_row(self):
        # finalize reads those covers; a relabel there must also rebuild sections and Chroma.
        company = _company('Kirkland Lake Discoveries Corp.')
        done = _fd(company, 'https://kld.com/a.pdf', status='processed', review_flags=['period_unknown'])
        pending = _fd(company, 'https://kld.com/b.pdf', status='queued', review_flags=['period_unknown'])
        fresh = _fd(company, 'https://kld.com/c.pdf', review_flags=['period_unknown'])
        from core.management.commands.read_financial_covers import Command
        cmd = Command(); cmd.stdout = StringIO()
        rows = cmd._targets({'ids': [done.id, pending.id, fresh.id], 'include_archived': False, 'limit': None})
        self.assertEqual([r.id for r in rows], [fresh.id])
        self.assertIn('apply_financial_decisions', cmd.stdout.getvalue())


class DecisionsCommandTests(_BackupDir):

    def test_relabel_reject_mark_and_lock(self):
        from core.models import FinancialHuntState
        tudor = _company('Tudor Gold')
        state = FinancialHuntState.objects.create(company=tudor, fiscal_year_end_month=3, fiscal_year_end_day=31)
        stub = _fd(tudor, 'https://tudor.com/TUD-FS-2025-12-31.pdf', doc_kind='interim_fs', fiscal_year=2026,
                   fiscal_quarter=3, period_end=date(2025, 12, 31))
        junk = _fd(tudor, 'https://tudor.com/ESTMA.pdf', doc_kind='annual_fs', status='failed')
        amended = _fd(tudor, 'https://tudor.com/TUD-FS-2023-12-31.pdf', review_flags=['duplicate_period'],
                      needs_review=True)
        decisions = {
            'year_ends': [{'company_id': tudor.id, 'company': 'Tudor', 'month': 12, 'day': 31, 'lock': True,
                           'why': 'changed from March 31 to December 31 in 2025'}],
            'rows': [
                {'id': stub.id, 'company': 'Tudor', 'action': 'relabel',
                 'fields': {'doc_kind': 'annual_fs', 'fiscal_year': 2025, 'fiscal_quarter': 4,
                            'period_end': '2025-12-31', 'period_end_inferred': False},
                 'why': 'audited statements for the nine-month stub to December 31, 2025'},
                {'id': junk.id, 'company': 'Tudor', 'action': 'reject', 'why': 'ESTMA report'},
                {'id': amended.id, 'company': 'Tudor', 'action': 'mark_reviewed', 'reviewed': ['duplicate_period'],
                 'why': 'the amended Q3 FY2023 statements'},
                {'id': amended.id, 'company': 'Somebody Else', 'action': 'reject', 'why': 'wrong company'},
            ]}
        path = Path(self.tmp.name) / 'decisions.json'
        path.write_text(json.dumps(decisions), encoding='utf-8')
        out = StringIO()
        call_command('apply_financial_decisions', str(path), stdout=out)
        stub.refresh_from_db()
        self.assertEqual(stub.doc_kind, 'interim_fs')  # dry run
        self.assertIn('no Somebody Else row; skipped', out.getvalue())
        call_command('apply_financial_decisions', str(path), '--apply', stdout=StringIO())
        stub.refresh_from_db()
        junk.refresh_from_db()
        amended.refresh_from_db()
        state.refresh_from_db()
        self.assertEqual((stub.doc_kind, stub.fiscal_year, stub.period_end), ('annual_fs', 2025, date(2025, 12, 31)))
        self.assertTrue(any(str(r).startswith(HAND_FIXED_MARK) for r in stub.classification_reasons))
        self.assertEqual(junk.status, 'rejected')
        self.assertEqual((amended.status, amended.needs_review, amended.reviewed_flags),
                         ('discovered', False, ['duplicate_period']))
        self.assertEqual((state.fiscal_year_end_month, state.fiscal_year_end_locked), (12, True))
        self.assertIn('locked', state.notes)
        # A later entry with no "lock" key corrects the date and leaves the lock alone.
        path.write_text(json.dumps({'year_ends': [{'company_id': tudor.id, 'company': 'Tudor', 'month': 12,
                                                    'day': 31, 'why': 'same'}], 'rows': []}), encoding='utf-8')
        call_command('apply_financial_decisions', str(path), '--apply', stdout=StringIO())
        state.refresh_from_db()
        self.assertTrue(state.fiscal_year_end_locked)
        # The replay keeps the relabel and the locked year-end.
        self.replay()
        stub.refresh_from_db()
        state.refresh_from_db()
        self.assertEqual((stub.doc_kind, stub.period_end), ('annual_fs', date(2025, 12, 31)))
        self.assertEqual(state.fiscal_year_end_month, 12)


LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'fin-queue-night'}}


@override_settings(CACHES=LOCMEM)
class QueueNightTests(TestCase):
    """The hunt creates GPU jobs on queue nights only (QUEUE_WEEKDAYS, the
    GPU batch days; 2026-12-09, the owner's choice): on Tuesday 2026-12-08 it
    queued 40, past the orchestrator's 10-pending rule, and a droplet started
    on a day with no batch. The queue night's backlog pass picks up what the
    nights between catalogued."""

    def setUp(self):
        from core.models import FinancialHuntState
        self.year = timezone.localdate().year
        self.company = _company('Acme Gold Corp.')
        FinancialHuntState.objects.create(company=self.company, fiscal_year_end_month=12, fiscal_year_end_day=31)
        self.row = _fd(self.company, 'https://x.com/acme-q3-fs.pdf', fiscal_year=self.year, fiscal_quarter=3)

    def hunt(self, queue_day, queue=None):
        from core.tasks_financials import hunt_financial_documents_task
        from mcp_servers import financial_hunter

        async def no_candidates(*a, **k):
            return financial_hunter.CrawlResult(reached_site=True)

        with (
            patch.object(financial_hunter, 'gather_financial_candidates', no_candidates),
            patch.object(financial_hunter, 'check_financial_candidate', return_value=(True, 0.5, 'ok')),
            patch('core.tasks_financials.is_queue_day', return_value=queue_day),
        ):
            return hunt_financial_documents_task(company_ids=[self.company.id], queue=queue)

    def test_an_off_night_catalogues_only(self):
        from core.models import DocumentProcessingJob
        stats = self.hunt(queue_day=False)
        self.row.refresh_from_db()
        self.assertEqual((stats['queue_day'], stats['queued'], self.row.status), (False, 0, 'discovered'))
        self.assertFalse(DocumentProcessingJob.objects.exists())

    def test_a_queue_night_queues(self):
        stats = self.hunt(queue_day=True)
        self.row.refresh_from_db()
        self.assertEqual((stats['queue_day'], stats['queued'], self.row.status), (True, 1, 'queued'))
        self.assertIsNotNone(self.row.processing_job_id)

    def test_queue_now_forces_and_no_queue_refuses(self):
        stats = self.hunt(queue_day=False, queue=True)
        self.assertEqual((stats['queue_day'], stats['queued']), (True, 1))
        self.row.refresh_from_db()
        self.assertEqual(self.row.status, 'queued')
        other = _fd(self.company, 'https://x.com/acme-q2-fs.pdf', fiscal_year=self.year, fiscal_quarter=2)
        stats = self.hunt(queue_day=True, queue=False)
        other.refresh_from_db()
        self.assertEqual((stats['queue_day'], other.status), (False, 'discovered'))

    def test_the_backlog_pass(self):
        from core.models import Company, FinancialHuntState, FinancialPipelineRun
        from core.tasks_financials import pipeline_config, queue_backlog
        from mcp_servers import financial_hunter

        busy = _company('Busy Silver Ltd.')
        older = _fd(busy, 'https://x.com/busy-q2-fs.pdf', fiscal_year=self.year, fiscal_quarter=2)
        newest = _fd(busy, 'https://x.com/busy-q3-mda.pdf', doc_kind='interim_mda', fiscal_year=self.year,
                     fiscal_quarter=3)
        gone = _company('Gone Copper Inc.')
        Company.objects.filter(pk=gone.pk).update(is_active=False)
        _fd(gone, 'https://x.com/gone-q3-fs.pdf', fiscal_year=self.year, fiscal_quarter=3)
        off = _company('Off Zinc Corp.')
        FinancialHuntState.objects.create(company=off, hunt_status='disabled')
        _fd(off, 'https://x.com/off-q3-fs.pdf', fiscal_year=self.year, fiscal_quarter=3)
        stale = _company('Stale Nickel Ltd.')
        stale_row = _fd(stale, 'https://x.com/stale-2015-fs.pdf', doc_kind='annual_fs', fiscal_year=2015,
                        period_end=date(2015, 12, 31))

        cfg = dict(pipeline_config(), MAX_QUEUE_PER_COMPANY=1)
        run = FinancialPipelineRun.objects.create()
        stats = defaultdict(int)
        with patch.object(financial_hunter, 'check_financial_candidate', return_value=(True, 0.5, 'ok')):
            created = queue_backlog(run, cfg, stats, timezone.localdate(), skip_company_ids=[self.company.id])
        for fd in (self.row, older, newest, stale_row):
            fd.refresh_from_db()
        # One job a company: Busy's newest period (Q3, its MD&A) first; the
        # visited company, the inactive one, the disabled one and the row
        # older than the backfill window are left.
        self.assertEqual(created, 1)
        self.assertEqual((newest.status, older.status), ('queued', 'discovered'))
        self.assertEqual((self.row.status, stale_row.status), ('discovered', 'discovered'))
        self.assertEqual(stats['backlog_outside_rules'], 1)
        # The run's cap counts the visits' jobs.
        cfg['MAX_QUEUE_PER_RUN'] = run.documents_queued
        with patch.object(financial_hunter, 'check_financial_candidate', return_value=(True, 0.5, 'ok')):
            self.assertEqual(queue_backlog(run, cfg, defaultdict(int), timezone.localdate()), 0)
