"""
Group F1 (2026-09-28): financial statement sections and the finalize audit.

b16  CAS auditor sub-headings read as MD&A; published going-concern flag wrong
b17  'Off-Balance Sheet Arrangements' read as a balance sheet
b45  English-only finalize audit deleted real filings
b46  audit passed non-filings and wrong kinds with no flag
b47  the auditor's sentence naming the MD&A read as the MD&A title
b48  running MD&A page header reopened mda_overview
b49  balance sheets lost under another statement's title or an auditor '(continued)'
b50  relabelling re-embedded every chunk
b111 cross-reference lines in a statement table read as MD&A
b112 bare 'plan' filed as outlook
b113 risk headings filed under liquidity / exploration / other

The chunk texts are cut down from the production filings named in each test.

    DB_NAME=goldventure_fix_f1 ./venv/Scripts/python.exe manage.py test core.tests_fix_f1 --noinput
"""

import json
import tempfile
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from core.financial_sections import (
    audit_document,
    classify_chunks,
    classify_heading,
    document_looks_financial,
    is_mda_title,
    section_map,
    statement_from_table,
)
from core.models import (
    Company,
    Document,
    DocumentChunk,
    DocumentProcessingJob,
    FinancialDocument,
    FinancialDocumentSection,
)
from core.tasks_financials import _upsert_chunks, finalize_one, pipeline_config

FILLER = ('The Company is an exploration stage company engaged in the acquisition and exploration '
          'of mineral properties in British Columbia and the Yukon. ') * 6

# CAS 570's boilerplate, present in every audited filing's 'Auditor's
# Responsibilities' section. It names both phrases the weekly report looks for.
CAS_BOILERPLATE = (
    "- Conclude on the appropriateness of management's use of the going concern basis of "
    "accounting and, based on the audit evidence obtained, whether a material uncertainty exists "
    "related to events or conditions that may cast significant doubt on the Company's ability to "
    "continue as a going concern.")

BALANCE_TABLE = (
    '|                          | As at December 31, 2025 | As at December 31, 2024 |\n'
    '|--------------------------|-------------------------|-------------------------|\n'
    '| Assets                   |                         |                         |\n'
    '| Current assets:          |                         |                         |\n'
    '| Cash                     | $ 3,895,840             | $ 171,294               |\n'
    '| Amounts receivable       | 10,368                  | 31,562                  |\n'
    '| Total assets             | $ 5,852,583             | $ 1,959,001             |\n'
    '| Current liabilities:     |                         |                         |\n'
    '| Accounts payable         | $ 899,385               | $ 955,829               |\n'
    '| Total liabilities        | $ 2,026,100             | $ 1,456,022             |\n'
    "| Total shareholders' equity | 3,826,483             | 502,979                 |\n")
INCOME_TABLE = (
    '|                          | Year ended 2025 | Year ended 2024 |\n'
    '| Exploration expenditures | 1,200,000       | 900,000         |\n'
    '| Net loss                 | (3,100,000)     | (2,000,000)     |\n'
    '| Comprehensive loss       | (3,100,000)     | (2,000,000)     |\n'
    '| Loss per share           | (0.02)          | (0.01)          |\n'
    '| Weighted average number of shares | 150,000,000 | 140,000,000 |\n')


def tier_one_like(with_going_concern=True):
    """Tier One 5896: the CAS sub-headings come before the report's own title."""
    chunks = [
        (0, 'TIER ONE SILVER', '## TIER ONE SILVER\nConsolidated Financial Statements\nDecember 31, 2025'),
        (1, 'Opinion', "## Opinion\nWe have audited the accompanying consolidated financial statements of "
                       "Tier One Silver Inc. In our opinion, the accompanying statements present fairly."),
        (2, 'Basis for Opinion', '## Basis for Opinion\nWe conducted our audit in accordance with Canadian '
                                 'generally accepted auditing standards.'),
    ]
    if with_going_concern:
        chunks.append((3, 'Material Uncertainty Related to Going Concern',
                       '## Material Uncertainty Related to Going Concern\nWe draw attention to Note 1, which '
                       'indicates that the Company incurred a net loss. These conditions indicate that a '
                       "material uncertainty exists that may cast significant doubt on the Company's "
                       'ability to continue as a going concern.'))
    else:
        chunks.append((3, 'Key Audit Matters', '## Key Audit Matters\nKey audit matters are those matters '
                                               'that were of most significance in our audit.'))
    chunks += [
        (4, 'Key Audit Matters', '## Key Audit Matters\nAssessment of impairment indicators.'),
        (5, "INDEPENDENT AUDITOR'S REPORT", "## INDEPENDENT AUDITOR'S REPORT"),
        (6, 'Other Information', "## Other Information\nManagement is responsible for the other information. "
                                 "The other information comprises Management's Discussion and Analysis.\n"
                                 "The other information comprises Management's Discussion and Analysis"),
        (7, 'Responsibilities of Management and Those Charged with Governance for the Consolidated '
            'Financial Statements',
         '## Responsibilities of Management and Those Charged with Governance for the Consolidated '
         'Financial Statements\nManagement is responsible for the preparation of the statements.'),
        (8, "Auditor's Responsibilities for the Audit of the Consolidated Financial Statements",
         "## Auditor's Responsibilities for the Audit of the Consolidated Financial Statements\n"
         + CAS_BOILERPLATE),
        # b49: the next page's title hangs over the balance-sheet table.
        (9, 'Tier One Silver Inc.', '## Tier One Silver Inc.\nConsolidated Statements of Loss and '
                                    'Comprehensive Loss\n(Expressed in Canadian dollars)\n' + BALANCE_TABLE),
        (10, 'Tier One Silver Inc.', '## Tier One Silver Inc.\n(Expressed in Canadian dollars)\n' + INCOME_TABLE),
        (11, 'Consolidated Statements of Cash Flows',
         '## Consolidated Statements of Cash Flows\n| Operating activities | |\n| Net loss | (3,100,000) |\n'
         '| Financing activities | 5,000,000 |\n| Net increase in cash | 3,700,000 |'),
        (12, '1. Nature of Operations and Going Concern',
         '## 1. Nature of Operations and Going Concern\nTier One Silver Inc. explores in Peru.'),
    ]
    return chunks


class AuditorReportSectionTests(TestCase):
    """b16: CAS sub-headings belong to the auditor's report."""

    def test_sub_headings_before_the_title_are_auditor_report(self):
        ranges = classify_chunks(tier_one_like(), 'annual_fs')
        m = section_map(ranges)
        self.assertEqual([m[i] for i in range(1, 9)], ['auditor_report'] * 8)
        self.assertFalse({t for t in m.values() if t.startswith('mda_')})
        going_concern = [r for r in ranges if r['heading'] == 'Material Uncertainty Related to Going Concern']
        self.assertEqual(len(going_concern), 1)
        self.assertEqual(going_concern[0]['first_chunk_index'], 3)

    def test_other_sub_headings_do_not_open_ranges(self):
        # 'Auditor's Responsibilities' opening its own range would put CAS
        # 570's boilerplate in front of the report's going-concern check.
        ranges = classify_chunks(tier_one_like(with_going_concern=False), 'annual_fs')
        auditor = [r for r in ranges if r['section_type'] == 'auditor_report']
        self.assertEqual([(r['heading'], r['first_chunk_index'], r['last_chunk_index']) for r in auditor],
                         [('Opinion', 1, 8)])

    def test_going_concern_heading_inside_an_mda_stays_mda(self):
        # Opened as auditor_report there, it would hold the rest of the MD&A
        # in the statements regime and turn '1.9 ...' into a note.
        chunks = [
            (0, '', "## MANAGEMENT'S DISCUSSION AND ANALYSIS\nFor the year ended June 30, 2026"),
            (1, 'Liquidity', '## Liquidity\nWorking capital of $1.2 million.'),
            (2, 'Material Uncertainty Related to Going Concern',
             '## Material Uncertainty Related to Going Concern\nThe Company needs financing.'),
            (3, '1.9 Transactions with Related Parties', '## 1.9 Transactions with Related Parties\nFees.'),
        ]
        m = section_map(classify_chunks(chunks, 'annual_mda'))
        self.assertEqual([m[1], m[2], m[3]], ['mda_liquidity', 'mda_liquidity', 'mda_related_party'])

    def test_list_items_naming_statements_are_not_titles(self):
        # Axo 2319: 'What we have audited' lists every statement.
        self.assertIsNone(classify_heading(
            '-  the consolidated statements of cash flows for each of the years ended June 30, 2024'))
        chunks = [
            (0, "Independent auditor's report", "## Independent auditor's report"),
            (1, 'What we have audited', '## What we have audited\nThe financial statements comprise:\n'
                                        '-  the consolidated statements of financial position as at June 30;\n'
                                        '-  the consolidated statements of cash flows for the years then ended;'),
            (2, 'Material uncertainty related to going concern',
             '## Material uncertainty related to going concern\nWe draw attention to Note 1.'),
        ]
        self.assertEqual(set(section_map(classify_chunks(chunks, 'interim_fs')).values()), {'auditor_report'})

    def test_footer_naming_the_notes_is_not_a_heading(self):
        self.assertIsNone(classify_heading('See accompanying notes to the consolidated financial statements'))
        self.assertIsNone(classify_heading('The accompanying notes are an integral part of these statements'))
        self.assertEqual(classify_heading('Notes to the Consolidated Financial Statements')[0], 'notes')


class OffBalanceSheetTests(TestCase):
    """b17"""

    def test_off_balance_sheet_is_mda(self):
        self.assertEqual(classify_heading('Off-Balance Sheet Arrangements')[0], 'mda_other')
        self.assertEqual(classify_heading('1.8 OFF-BALANCE SHEET ARRANGEMENTS')[0], 'mda_other')
        self.assertEqual(classify_heading('Off Balance Sheet Arrangements')[0], 'mda_other')
        self.assertEqual(classify_heading('Balance Sheet')[0], 'balance_sheet')

    def test_mda_after_off_balance_sheet_stays_mda(self):
        # Quartz Mountain 1423: 1.8 put the MD&A in the statements regime and
        # 1.9 then read as a note.
        chunks = [
            (0, '', "## MANAGEMENT'S DISCUSSION AND ANALYSIS\nFor the three months ended June 30, 2026"),
            (1, '1.7 CAPITAL RESOURCES', '## 1.7 CAPITAL RESOURCES\nThe Company has no debt.'),
            (2, '1.8 OFF-BALANCE SHEET ARRANGEMENTS', '## 1.8 OFF-BALANCE SHEET ARRANGEMENTS\nNone.'),
            (3, '1.9 TRANSACTIONS WITH RELATED PARTIES', '## 1.9 TRANSACTIONS WITH RELATED PARTIES\nFees.'),
        ]
        types = [section_map(classify_chunks(chunks, 'interim_mda'))[i] for i in range(4)]
        self.assertEqual(types, ['mda_overview', 'mda_liquidity', 'mda_other', 'mda_related_party'])


class MdaTitleTests(TestCase):
    """b47 / b48"""

    def test_auditor_sentence_is_not_the_title(self):
        for line in ("Management is responsible for the other information. The other information "
                     "comprises Management's Discussion and Analysis",
                     "The other information comprises Management's Discussion and Analysis",
                     "The other information comprises Management's Discussion and Analysis."):
            self.assertFalse(is_mda_title(line), line)
            self.assertIsNone(classify_heading(line, in_statements=True), line)

    def test_title_shapes(self):
        for line in ("## MANAGEMENT'S DISCUSSION AND ANALYSIS",
                     "## ALDEBARAN RESOURCES INC. MANAGEMENT'S DISCUSSION AND ANALYSIS",
                     "Aldebaran Resources Inc. (the 'Company') Management's Discussion and Analysis",
                     'Management Discussion and Analysis For the Year Ended September 30, 2025',
                     "Management's Discussion &amp; Analysis",
                     '## FORM 51-102F1 MANAGEMENT\'S DISCUSSION AND ANALYSIS FOR FREEGOLD VENTURES LIMITED',
                     '## RAPPORT DE GESTION'):
            self.assertTrue(is_mda_title(line), line)

    def test_pure_statements_stay_pure(self):
        m = section_map(classify_chunks(tier_one_like(), 'annual_fs'))
        self.assertNotIn('mda_overview', m.values())

    def test_running_header_does_not_reopen_overview(self):
        chunks = [
            (0, '', "## MANAGEMENT'S DISCUSSION AND ANALYSIS\nFor the three months ended June 30, 2026"),
            (1, 'Overview', '## Overview\nAcme explores.'),
            (2, 'Results of Operations', '## Results of Operations\nNet loss for the quarter was $1.'),
            (3, "MANAGEMENT'S DISCUSSION AND ANALYSIS",
             "## MANAGEMENT'S DISCUSSION AND ANALYSIS\nExploration expenditures rose on drilling."),
            (4, '', "## ACME GOLD CORP. MANAGEMENT'S DISCUSSION AND ANALYSIS\nGeneral and administrative costs."),
            (5, 'Liquidity', '## Liquidity\nWorking capital of $1.2 million.'),
        ]
        ranges = classify_chunks(chunks, 'interim_mda')
        m = section_map(ranges)
        self.assertEqual([m[i] for i in range(6)], ['mda_overview', 'mda_overview', 'mda_results',
                                                     'mda_results', 'mda_results', 'mda_liquidity'])

    def test_title_after_the_notes_still_opens_the_mda(self):
        chunks = [
            (0, '12. Subsequent events', '## 12. Subsequent events\nNone.'),
            (1, '', "## MANAGEMENT DISCUSSION AND ANALYSIS FOR NEW AGE METALS INC.\nOverview."),
        ]
        m = section_map(classify_chunks([(0, '', '## Notes to the Financial Statements')] +
                                        [(i + 1, t, x) for i, t, x in chunks], 'interim_fs'))
        self.assertEqual(m[2], 'mda_overview')


class StatementTableTests(TestCase):
    """b49 / b111"""

    def test_rows_overrule_another_statements_title(self):
        m = section_map(classify_chunks(tier_one_like(), 'annual_fs'))
        self.assertEqual([m[9], m[10], m[11]], ['balance_sheet', 'income_statement', 'cash_flow'])

    def test_close_call_keeps_the_heading(self):
        text = '## Statements of Changes in Equity\n' + (
            '| Balance, beginning of year | 100 | 900 |\n| Shares issued for cash | 10 | 90 |\n'
            '| Net loss and comprehensive loss | | (50) |\n| Comprehensive loss | | (50) |\n'
            '| Balance, end of year | 110 | 940 |')
        self.assertEqual(classify_chunks([(0, '', text)], 'annual_fs')[0]['section_type'], 'equity_changes')

    def test_balance_sheet_under_auditor_continued(self):
        # North Arrow 4674: 'ASSETS' / 'LIABILITIES' captions, no totals.
        rows = ('| | 2026 | 2025 |\n| ASSETS | | |\n| Current | | |\n| Cash and cash equivalents | 2,520,358 | 1,549,144 |\n'
                '| Receivables | 44,810 | 12,392 |\n| LIABILITIES | | |\n| Accounts payable | 570,158 | 289,703 |\n'
                "| SHAREHOLDERS' EQUITY | | |\n| Share-based payment reserve | 6,745,704 | 6,465,620 |\n"
                '| Deficit | (47,919,340) | (31,063,316) |')
        chunks = [
            (0, "INDEPENDENT AUDITOR'S REPORT", "## INDEPENDENT AUDITOR'S REPORT\nTo the Shareholders."),
            (1, "Auditor's Responsibilities for the Audit of the Financial Statements",
             "## Auditor's Responsibilities for the Audit of the Financial Statements\n" + CAS_BOILERPLATE),
            (2, "Auditor's Responsibilities for the Audit of the Financial Statements",
             "## Auditor's Responsibilities for the Audit of the Financial Statements (continued)\n"
             'The engagement partner is Stephen.\n<!-- image -->\nChartered Professional Accountants\n' + rows),
            (3, "Auditor's Responsibilities for the Audit of the Financial Statements",
             "## Auditor's Responsibilities for the Audit of the Financial Statements (continued)\n"
             '| | Deficit | (47,919,340) |\nThe accompanying notes are an integral part of these statements'),
            (4, 'STATEMENTS OF LOSS AND COMPREHENSIVE LOSS', '## STATEMENTS OF LOSS AND COMPREHENSIVE LOSS\n'
                                                            + INCOME_TABLE),
        ]
        self.assertEqual(statement_from_table(rows), 'balance_sheet')
        m = section_map(classify_chunks(chunks, 'annual_fs'))
        self.assertEqual([m[2], m[3], m[4]], ['balance_sheet', 'balance_sheet', 'income_statement'])

    def test_cross_reference_in_a_statement_is_not_mda(self):
        # Heliostar 1206: 'Subsequent events - Note 21' under the balance sheet.
        chunks = [
            (0, '', '## HELIOSTAR METALS LTD. CONDENSED CONSOLIDATED INTERIM FINANCIAL STATEMENTS'),
            (1, '(Unaudited)', '## (Unaudited)\n' + BALANCE_TABLE + '\n' + 'Commitments and contingencies - Note 20\n'
                               + FILLER + '\nSubsequent events - Note 21\nApproved by the Board'),
            (2, '(Unaudited)', '## (Unaudited) (continued)\n' + INCOME_TABLE),
            (3, 'HELIOSTAR', '## HELIOSTAR\n' + INCOME_TABLE
             + '\nSee notes to the condensed consolidated interim financial statements'),
            (4, '', '## HELIOSTAR METALS LTD.\n<!-- image -->\n| Operating activities | |\n| Net loss | (1) |\n'
                    '| Investing activities | |\n| Financing activities | |\n| Net increase in cash | 1 |'),
        ]
        m = section_map(classify_chunks(chunks, 'interim_fs'))
        self.assertEqual([m[1], m[2], m[4]], ['balance_sheet', 'income_statement', 'cash_flow'])
        self.assertNotIn('mda_outlook', m.values())


class HeadingVocabularyTests(TestCase):
    """b112 / b113"""

    def test_plans(self):
        for line, want in (('Stock Option Plan', 'mda_share_data'), ('Shareholder Rights Plan', 'mda_share_data'),
                           ('v. Restricted Share Unit Plan', 'mda_share_data'),
                           ('Omnibus Equity Incentive Plan', 'mda_share_data'),
                           ('Plan View', None), ('Plan of Arrangement', None),
                           ('Future Plans', 'mda_outlook'), ('Plans and Outlook', 'mda_outlook'),
                           ('Outlook', 'mda_outlook')):
            got = classify_heading(line)
            self.assertEqual(got and got[0], want, line)

    def test_risks(self):
        for line in ('Exploration and Mining Risks', 'Liquidity Risk', '[b] Liquidity risk', 'Credit risk',
                     'Risk Factors', 'Financial Instruments and related risks', 'Uninsurable Risks'):
            self.assertEqual(classify_heading(line)[0], 'mda_risks', line)
        self.assertEqual(classify_heading('Liquidity and Capital Resources')[0], 'mda_liquidity')
        self.assertEqual(classify_heading('Exploration Activities')[0], 'mda_exploration')
        # Inside the notes a risk sub-heading is still part of the note.
        self.assertIsNone(classify_heading('Credit risk', in_statements=True))


class FrenchFilingTests(TestCase):
    """b45: Wallbridge's French statements."""

    CHUNKS = [
        (0, '', '## Mines Wallbridge Limitée\nÉtats financiers consolidés intermédiaires résumés\n'
                'Pour les trois mois terminés le 31 mars 2026 ' + FILLER),
        (1, '', '## États consolidés intermédiaires résumés de la situation financière\n'
                '| | 31 mars 2026 | 31 décembre 2025 |\n| Trésorerie | 1 | 2 |\n| Total de l\'actif | 3 | 4 |'),
        (2, '', '## États consolidés intermédiaires résumés du résultat global\n| Perte nette | (1) | (2) |'),
        (3, '', '## Tableaux consolidés intermédiaires résumés des flux de trésorerie\n| Activités | 1 | 2 |'),
        (4, '', '## Notes complémentaires aux états financiers consolidés intermédiaires résumés\nNote 1.'),
    ]

    def test_french_titles(self):
        types = [r['section_type'] for r in classify_chunks(self.CHUNKS, 'interim_fs')]
        self.assertEqual(types, ['front_matter', 'balance_sheet', 'income_statement', 'cash_flow', 'notes'])
        ok, _ = document_looks_financial('interim_fs', [c[2] for c in self.CHUNKS],
                                         classify_chunks(self.CHUNKS, 'interim_fs'))
        self.assertTrue(ok)

    def test_french_prose_is_not_a_title(self):
        # Wallbridge 6182's own MD&A.
        self.assertIsNone(classify_heading(
            "Suit une comparaison des principaux éléments financiers de l'état de la situation financière"))
        self.assertIsNone(classify_heading('le présent rapport de gestion'))


class ContentAuditTests(TestCase):
    """b46: evidence is headings and statement tables, never a phrase in prose."""

    def _audit(self, kind, chunks):
        return audit_document(kind, [c[2] for c in chunks], classify_chunks(chunks, kind))

    def test_transcript_mentioning_the_balance_sheet_fails(self):
        transcript = [(0, '', 'Equinox Gold Q4 2025 Conference Call Transcript\nOperator: Good morning. ' + FILLER),
                      (1, '', 'CFO: Our balance sheet remains strong and the statements of cash flows show '
                              'record operating cash flow this quarter. ' + FILLER)]
        ok, reason, mismatch = self._audit('interim_fs', transcript)
        self.assertFalse(ok)
        self.assertIn('no balance sheet', reason)

    def test_release_with_two_mda_looking_headings_fails_the_mda_check(self):
        release = [(0, '', 'QZM Announces Drill Results\nVANCOUVER - ' + FILLER),
                   (1, 'Qualified Person', '## Qualified Person\nJohn Smith, P.Geo., approved this release.'),
                   (2, 'Exploration Update', '## Exploration Update\nDrilling continues. ' + FILLER)]
        ok, _, _ = self._audit('interim_mda', release)
        self.assertFalse(ok)

    def test_statements_catalogued_as_mda_are_kept_and_flagged(self):
        # Aston Bay 10: the 'Download MD&A' link serves the annual statements.
        ok, _, mismatch = self._audit('annual_mda', tier_one_like())
        self.assertTrue(ok)
        self.assertIn('financial statements', mismatch)

    def test_mda_catalogued_as_statements_is_kept_and_flagged(self):
        # Tinka 6037 / Nuvau 1407: an MD&A whose only 'statement' was
        # 'Off-Balance Sheet Arrangements'.
        mda = [(0, '', "## MANAGEMENT'S DISCUSSION AND ANALYSIS FOR THE YEAR ENDED SEPTEMBER 30, 2025\n" + FILLER),
               (1, 'Results of Operations', '## Results of Operations\n' + FILLER),
               (2, 'Off-Balance Sheet Arrangements', '## Off-Balance Sheet Arrangements\nNone.')]
        ok, _, mismatch = self._audit('interim_fs', mda)
        self.assertTrue(ok)
        self.assertIn('MD&A', mismatch)

    def test_mda_without_its_title_passes_on_core_sections(self):
        mda = [(0, '', FILLER),
               (1, 'Results of Operations', '## Results of Operations\n' + FILLER),
               (2, 'Liquidity and Capital Resources', '## Liquidity and Capital Resources\n' + FILLER)]
        self.assertEqual(self._audit('annual_mda', mda)[:1], (True,))


class FakeCollection:
    """Records Chroma calls; holds the ids it is told it has."""

    def __init__(self, present=()):
        self.present = set(present)
        self.updated, self.upserted = [], []

    def get(self, ids, include):
        return {'ids': [i for i in ids if i in self.present]}

    def update(self, ids, metadatas):
        self.updated.append((list(ids), list(metadatas)))

    def upsert(self, ids, documents, metadatas):
        self.upserted.append((list(ids), list(documents), list(metadatas)))
        self.present.update(ids)

    def delete(self, ids):
        raise AssertionError('finalize must not delete vectors')


class FinalizeTests(TestCase):
    """b45 / b46 / b50 through finalize_one."""

    def setUp(self):
        self.company = Company.objects.create(name='Tier One Silver Inc.', status='public',
                                              website='https://tieronesilver.com', is_active=True)

    def make(self, chunks, kind='annual_fs', url='https://tieronesilver.com/fs-2025.pdf'):
        doc = Document.objects.create(company=self.company, title='upload', document_type='financial_stmt',
                                      file_url=url)
        DocumentChunk.objects.bulk_create([
            DocumentChunk(document=doc, chunk_index=i, section_title=t, text=x, token_count=100,
                          chroma_id=f'doc{doc.id}-{i}')
            for i, t, x in chunks
        ])
        job = DocumentProcessingJob.objects.create(url=url, status='completed', document=doc,
                                                   document_type='financial_statement')
        fd = FinancialDocument.objects.create(company=self.company, document=doc, processing_job=job,
                                              doc_kind=kind, source_url=url, canonical_url=url,
                                              status='queued', fiscal_year=2025, fiscal_quarter=4)
        return fd, doc, job

    def test_failed_audit_holds_and_keeps_everything(self):
        release = [(0, '', 'Acme Announces Results\nVANCOUVER - ' + FILLER),
                   (1, '', 'Our balance sheet is strong. ' + FILLER)]
        fd, doc, job = self.make(release, kind='interim_fs')
        collection = FakeCollection(present=[f'doc{doc.id}-0', f'doc{doc.id}-1'])
        self.assertEqual(finalize_one(fd, collection, pipeline_config()), 'held')
        fd.refresh_from_db()
        job.refresh_from_db()
        self.assertEqual(fd.status, 'rejected')
        self.assertEqual(fd.document_id, doc.id)
        self.assertIn('content_audit_failed', fd.review_flags)
        self.assertTrue(fd.needs_review)
        self.assertTrue(fd.error_message.startswith('held by the content audit'))
        self.assertTrue(Document.objects.filter(id=doc.id).exists())
        self.assertEqual(DocumentChunk.objects.filter(document=doc).count(), 2)
        self.assertEqual(job.status, 'completed')

    def test_release_runs_finalize_without_the_audit(self):
        release = [(0, '', 'Acme Announces Results\nVANCOUVER - ' + FILLER)]
        fd, doc, _ = self.make(release, kind='interim_fs')
        collection = FakeCollection(present=[f'doc{doc.id}-0'])
        finalize_one(fd, collection, pipeline_config())
        fd.refresh_from_db()
        with patch('core.tasks_financials._chroma_collection', return_value=collection):
            out = StringIO()
            call_command('release_held_financial_documents', stdout=out)
            self.assertIn(f'#{fd.id}', out.getvalue())
            with self.assertRaises(CommandError):
                call_command('release_held_financial_documents', '--apply', stdout=StringIO())
            with tempfile.TemporaryDirectory() as tmp, override_settings(BASE_DIR=tmp):
                call_command('release_held_financial_documents', '--ids', str(fd.id), '--apply',
                             stdout=StringIO())
                self.assertEqual(len(list((Path(tmp) / 'data_backups').glob('*.json'))), 1)
        fd.refresh_from_db()
        self.assertEqual(fd.status, 'processed')
        self.assertNotIn('content_audit_failed', fd.review_flags)

    def test_statements_finalize_with_going_concern_and_metadata_only_update(self):
        from core.reports.financial_filings import extract_statement_metrics

        fd, doc, _ = self.make(tier_one_like())
        ids = [f'doc{doc.id}-{i}' for i in range(13)]
        collection = FakeCollection(present=ids[:-1])
        self.assertEqual(finalize_one(fd, collection, pipeline_config()), 'finalized')
        fd.refresh_from_db()
        self.assertEqual(fd.status, 'processed')
        self.assertIn('balance_sheet', fd.sections_indexed)
        self.assertTrue(extract_statement_metrics(fd)['material_uncertainty'])
        # b50: held chunks get metadata only; only the missing one is embedded.
        updated_ids = [i for batch, _ in collection.updated for i in batch]
        self.assertEqual(updated_ids, ids[:-1])
        self.assertEqual([batch for batch, _, _ in collection.upserted], [[ids[-1]]])
        metas = {i: m for batch, ms in collection.updated for i, m in zip(batch, ms)}
        self.assertEqual(metas[ids[3]]['section_type'], 'auditor_report')
        self.assertEqual(metas[ids[9]]['section_type'], 'balance_sheet')

    def test_boilerplate_alone_is_no_material_uncertainty(self):
        # Apollo Silver 1338: flagged only by CAS 570's boilerplate.
        from core.reports.financial_filings import extract_statement_metrics

        chunks = [(i, t, x.replace('Going Concern', 'Operations').replace('going concern', 'operations'))
                  if i == 12 else (i, t, x) for i, t, x in tier_one_like(with_going_concern=False)]
        fd, _, _ = self.make(chunks)
        finalize_one(fd, FakeCollection(), pipeline_config())
        fd.refresh_from_db()
        self.assertFalse(extract_statement_metrics(fd)['material_uncertainty'])

    def test_mda_catalogued_as_statements_is_flagged_not_rejected(self):
        mda = [(0, '', "## MANAGEMENT'S DISCUSSION AND ANALYSIS FOR THE YEAR ENDED SEPTEMBER 30, 2025\n" + FILLER),
               (1, 'Results of Operations', '## Results of Operations\n' + FILLER),
               (2, 'Off-Balance Sheet Arrangements', '## Off-Balance Sheet Arrangements\nNone.')]
        fd, _, _ = self.make(mda, kind='interim_fs', url='https://tinka.com/TKMDASep30-2025.pdf')
        self.assertEqual(finalize_one(fd, FakeCollection(), pipeline_config()), 'finalized')
        fd.refresh_from_db()
        self.assertEqual(fd.status, 'processed')
        self.assertIn('content_kind_mismatch', fd.review_flags)
        self.assertTrue(fd.needs_review)
        self.assertNotIn('balance_sheet', fd.sections_indexed)

    def test_upsert_without_embedding_missing(self):
        fd, doc, _ = self.make(tier_one_like()[:3])
        collection = FakeCollection(present=[f'doc{doc.id}-0'])
        n = _upsert_chunks(collection, fd, doc, classify_chunks(tier_one_like()[:3], 'annual_fs'), 100,
                           embed_missing=False)
        self.assertEqual(n, 1)
        self.assertEqual(collection.upserted, [])


class RelabelCommandTests(TestCase):
    """The data run for b16/b17/b47/b48/b49/b111/b112/b113."""

    def setUp(self):
        self.company = Company.objects.create(name='Tier One Silver Inc.', status='public',
                                              website='https://tieronesilver.com', is_active=True)
        url = 'https://tieronesilver.com/fs-2025.pdf'
        self.doc = Document.objects.create(company=self.company, title='FY2025', document_type='financial_stmt',
                                           file_url=url)
        DocumentChunk.objects.bulk_create([
            DocumentChunk(document=self.doc, chunk_index=i, section_title=t, text=x, token_count=100,
                          chroma_id=f'r{i}')
            for i, t, x in tier_one_like()
        ])
        self.fd = FinancialDocument.objects.create(
            company=self.company, document=self.doc, doc_kind='annual_fs', source_url=url, canonical_url=url,
            status='processed', fiscal_year=2025, fiscal_quarter=4, sections_indexed=['mda_liquidity'],
            review_flags=['duplicate_period'])
        # What the old classifier stored: the going-concern paragraph as MD&A.
        for order, (t, h, a, b) in enumerate([('front_matter', '', 0, 2),
                                              ('mda_liquidity', 'Material Uncertainty Related to Going Concern', 3, 4),
                                              ('auditor_report', "INDEPENDENT AUDITOR'S REPORT", 5, 8),
                                              ('income_statement', 'Statements of Loss', 9, 10),
                                              ('cash_flow', 'Statements of Cash Flows', 11, 11),
                                              ('notes', '1. Nature of Operations', 12, 12)]):
            FinancialDocumentSection.objects.create(financial_document=self.fd, section_type=t, heading=h,
                                                    first_chunk_index=a, last_chunk_index=b, order=order)

    def test_dry_run_writes_nothing(self):
        out = StringIO()
        call_command('relabel_financial_sections', stdout=out)
        self.assertIn('going-concern auditor range gained: 1', out.getvalue())
        self.assertIn('balance-sheet range gained: 1', out.getvalue())
        self.assertEqual(self.fd.sections.get(first_chunk_index=3).section_type, 'mda_liquidity')

    def test_apply_backs_up_and_relabels_with_metadata_only(self):
        from core.reports.financial_filings import extract_statement_metrics

        self.assertFalse(extract_statement_metrics(self.fd)['material_uncertainty'])
        collection = FakeCollection(present=[f'r{i}' for i in range(12)])
        with tempfile.TemporaryDirectory() as tmp, override_settings(BASE_DIR=tmp), \
                patch('core.tasks_financials._chroma_collection', return_value=collection):
            call_command('relabel_financial_sections', '--apply', stdout=StringIO())
            backups = list((Path(tmp) / 'data_backups').glob('relabel_financial_sections-*.json'))
            self.assertEqual(len(backups), 1)
            saved = json.loads(backups[0].read_text(encoding='utf-8'))['rows'][0]
            self.assertEqual(saved['sections'][1]['section_type'], 'mda_liquidity')
        self.fd.refresh_from_db()
        self.assertTrue(extract_statement_metrics(self.fd)['material_uncertainty'])
        self.assertIn('balance_sheet', self.fd.sections_indexed)
        self.assertIn('duplicate_period', self.fd.review_flags)
        self.assertEqual(self.fd.status, 'processed')
        self.assertEqual(collection.upserted, [])          # nothing embedded
        self.assertEqual(sorted(i for b, _ in collection.updated for i in b),
                         sorted(f'r{i}' for i in range(12)))

    def test_second_run_finds_nothing(self):
        with tempfile.TemporaryDirectory() as tmp, override_settings(BASE_DIR=tmp):
            call_command('relabel_financial_sections', '--apply', '--no-chroma', stdout=StringIO())
        out = StringIO()
        call_command('relabel_financial_sections', stdout=out)
        self.assertIn('0 would change', out.getvalue())


class RequeueRevertedCommandTests(TestCase):
    """b45: rows the old audit deleted."""

    def setUp(self):
        company = Company.objects.create(name='Altius Minerals', status='public',
                                         website='https://altiusminerals.com', is_active=True)
        url = 'https://altiusminerals.com/_resources/financials/AMC-FS-2025-Q1.pdf'
        self.job = DocumentProcessingJob.objects.create(
            url=url, status='cancelled', document_type='financial_statement',
            error_message='Reverted by the financial pipeline: the document no balance sheet, income '
                          'statement or cash-flow statement found.')
        self.fd = FinancialDocument.objects.create(
            company=company, processing_job=self.job, doc_kind='interim_fs', source_url=url, canonical_url=url,
            status='rejected', error_message='no balance sheet, income statement or cash-flow statement found')
        rejected_url = 'https://altiusminerals.com/deck.pdf'
        FinancialDocument.objects.create(
            company=company, doc_kind='interim_fs', source_url=rejected_url, canonical_url=rejected_url,
            status='rejected', processing_job=DocumentProcessingJob.objects.create(
                url=rejected_url, status='cancelled', document_type='financial_statement',
                error_message='Reverted by the financial pipeline: the document was rejected by adam: deck.'))

    def test_lists_only_audit_reverts_and_queues_by_id(self):
        out = StringIO()
        call_command('requeue_audit_reverted_financials', stdout=out)
        self.assertIn('1 row(s) reverted by the content audit', out.getvalue())
        with self.assertRaises(CommandError):
            call_command('requeue_audit_reverted_financials', '--apply', stdout=StringIO())
        self.fd.refresh_from_db()
        self.assertEqual(self.fd.status, 'rejected')
        with tempfile.TemporaryDirectory() as tmp, override_settings(BASE_DIR=tmp):
            call_command('requeue_audit_reverted_financials', '--ids', str(self.fd.id), '--apply',
                         stdout=StringIO())
        self.fd.refresh_from_db()
        self.job.refresh_from_db()
        self.assertEqual((self.fd.status, self.job.status), ('queued', 'pending'))


class FailingCollection(FakeCollection):
    """A Chroma that is up at the start of a release and fails the write."""

    def get(self, ids, include):
        raise RuntimeError('chroma write failed')


class ContentFlagsSurviveTests(TestCase):
    """
    Review fix F1-R1: the content-audit flags are hard flags, survive a
    catalogue replay, and a held row stays findable without its flag.
    """

    def setUp(self):
        self.company = Company.objects.create(name='Tier One Silver Inc.', status='public',
                                              website='https://tieronesilver.com', is_active=True)

    def held(self):
        release = [(0, '', 'Acme Announces Results\nVANCOUVER - ' + FILLER)]
        fd, doc, _ = FinalizeTests.make(self, release, kind='interim_fs')
        self.assertEqual(finalize_one(fd, FakeCollection(present=[f'doc{doc.id}-0']), pipeline_config()),
                         'held')
        fd.refresh_from_db()
        return fd

    def test_content_flags_are_hard(self):
        from core.financial_quirks import HARD_FLAGS, needs_review
        from core.tasks_financials import CONTENT_REVIEW_FLAGS, _needs_review

        for flag in CONTENT_REVIEW_FLAGS:
            self.assertIn(flag, HARD_FLAGS)
            self.assertTrue(needs_review([flag]))
            self.assertTrue(_needs_review([flag]))
        self.assertFalse(_needs_review(None))

    def test_held_row_is_listed_after_losing_its_flag(self):
        from core.management.commands.release_held_financial_documents import held_rows

        fd = self.held()
        FinancialDocument.objects.filter(id=fd.id).update(review_flags=[], needs_review=False)
        self.assertEqual([r.id for r in held_rows()], [fd.id])
        out = StringIO()
        call_command('release_held_financial_documents', stdout=out)
        self.assertIn(f'#{fd.id}', out.getvalue())

    def test_catalogue_replay_keeps_the_hold(self):
        from core.management.commands.release_held_financial_documents import held_rows

        fd = self.held()
        with tempfile.TemporaryDirectory() as tmp, override_settings(BASE_DIR=tmp):
            call_command('reclassify_financial_documents', '--company-id', str(self.company.id), '--all',
                         '--apply', stdout=StringIO())
        fd.refresh_from_db()
        self.assertEqual(fd.status, 'rejected')
        self.assertIn('content_audit_failed', fd.review_flags)
        self.assertTrue(fd.needs_review)
        self.assertEqual([r.id for r in held_rows()], [fd.id])

    def test_unfinished_release_is_held_again(self):
        from core.management.commands.release_held_financial_documents import held_rows

        fd = self.held()
        with patch('core.tasks_financials._chroma_collection', return_value=FailingCollection()), \
                tempfile.TemporaryDirectory() as tmp, override_settings(BASE_DIR=tmp):
            call_command('release_held_financial_documents', '--ids', str(fd.id), '--apply', stdout=StringIO())
        fd.refresh_from_db()
        self.assertEqual(fd.status, 'rejected')
        self.assertIn('content_audit_failed', fd.review_flags)
        self.assertTrue(fd.error_message.startswith('held by the content audit: release did not finish'))
        self.assertEqual([r.id for r in held_rows()], [fd.id])


class ReviewFollowUpClassifierTests(TestCase):
    """Review minors on b16, b17 and b48."""

    def test_typeset_dashes_in_off_balance_sheet(self):
        for line in ('Off–Balance Sheet Arrangements', 'Off‑Balance Sheet Arrangements',
                     '1.8 OFF—BALANCE SHEET ARRANGEMENTS'):
            self.assertEqual(classify_heading(line)[0], 'mda_other', line)

    def test_cas_sub_headings_inside_the_notes_stay_notes(self):
        chunks = [
            (0, 'Notes to the Consolidated Financial Statements',
             '## Notes to the Consolidated Financial Statements'),
            (1, '1. Nature of Operations and Going Concern',
             '## 1. Nature of Operations and Going Concern\nAcme explores in Peru.'),
            (2, 'Material uncertainty related to going concern',
             '## Material uncertainty related to going concern\nThe Company needs financing.'),
            (3, 'Opinion', '## Opinion\nManagement is of the opinion that financing will be found.'),
            (4, "INDEPENDENT AUDITOR'S REPORT", "## INDEPENDENT AUDITOR'S REPORT\nTo the shareholders."),
        ]
        m = section_map(classify_chunks(chunks, 'annual_fs'))
        self.assertEqual([m[i] for i in range(5)], ['notes'] * 4 + ['auditor_report'])

    def test_title_after_forward_looking_statements_opens_the_overview(self):
        chunks = [
            (0, 'Forward-Looking Statements', '## Forward-Looking Statements\nThis MD&A contains estimates.'),
            (1, '', "## MANAGEMENT'S DISCUSSION AND ANALYSIS\nAcme explores in Nevada."),
            (2, 'Results of Operations', '## Results of Operations\nNet loss for the quarter was $1.'),
            (3, '', "## MANAGEMENT'S DISCUSSION AND ANALYSIS\nGeneral and administrative costs."),
        ]
        m = section_map(classify_chunks(chunks, 'interim_mda'))
        self.assertEqual([m[i] for i in range(4)], ['mda_other', 'mda_overview', 'mda_results', 'mda_results'])
