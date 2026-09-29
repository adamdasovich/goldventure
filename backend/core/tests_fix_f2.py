"""
Group F2 fixes (2026-09-28): the financial-document hunter and catalogue.

Every classification case below is a real row from the production catalogue
(its FinancialDocument id in the comment), replayed through
classify_candidate with the link text, URL and row/heading context it was
catalogued from. Network, Chroma and Anthropic are never touched.

    cd backend && DB_NAME=goldventure_fix_f2 python manage.py test core.tests_fix_f2
"""

import json
import tempfile
from datetime import date
from io import StringIO
from pathlib import Path
from types import SimpleNamespace as R
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from core.financial_quirks import (
    HAND_FIXED_MARK, content_includes_mda, duplicate_period_flags, is_hand_fixed,
)
from mcp_servers import financial_hunter
from mcp_servers.financial_hunter import (
    _discover_financial_pages, classify_candidate, learn_fiscal_year_end, parse_period,
    parse_period_end, rank_financial_candidates,
)


def _v(text, url, context='', fye=(None, None), page=True):
    return classify_candidate(text, url, context, fye[0], fye[1], on_financials_page=page)


class NonFilingTests(SimpleTestCase):
    """b42: documents on a financials page that are not filings."""

    CASES = [
        # (id, link text, url, context)
        (3205, 'Transcript', 'https://www.equinoxgold.com/wp-content/uploads/2026/08/20260507-Q1Results.pdf',
         'Q1 | 2026 Q1 Financial Statements Management’s Discussion & Analysis Transcript'),
        (3405, 'Earnings Call Transcript (148 KB)', 'https://fortunamining.com/wp-content/uploads/2026/08/Fortuna_54329.pdf',
         'Why invest? | June 30, 2026 Q2 Financials (1 MB) MD&A (1 MB)'),
        (4097, 'ESTMA', 'https://kenorland.com/_resources/financials/Kenorland-2024-ESTMA-Report.pdf',
         'Financial Statements | ESTMA Report for December 31 ESTMA'),
        (4986, '2022 ESTMA Report', 'https://oceanagold.com/Annual-Information/2022/2022ESTMAReport.pdf',
         'Annual Filings | December 31 , 2022 — Annual Information Form'),
        (3477, 'PFIC', 'https://furygoldmines.com/media/2024/12/11081739/2024-PFIC-Statement.pdf',
         '2024 | Q4 report for the period ending Dec 31, 2024 FS MD&A'),
        (2010, 'XBRL', 'https://amarcresources.com/site/assets/files/5597/axref-20200331.zip',
         'Financials | March 31, 2020 FY20 Annual Financial Report'),
        (2455, '', 'https://caminocorp.com/wp-content/uploads/2025/09/2025_Camino_Return-Card_Final.pdf',
         '2023 | ANNUAL GENERAL MEETINGS 2025 2024 2023'),
        (6175, 'View PDF', 'https://tudor.s3.amazonaws.com/media/2025/10/Tudor-NI-Card-2026.pdf',
         'AGM MATERIALS – May 26, 2026 | Financial Statements Request Form'),
        (4430, 'Notice and Access – Annual Meeting of Shareholders',
         'https://midland.com/wp-content/uploads/2026/01/MID_Beneficial-Notice_FINAL.pdf',
         'Financial Statements | Notice and Access – Annual Meeting of Shareholders'),
        (3014, 'Offering Document 2023', 'https://emerita.com/_resources/financials/2023/230602-EMO-Offering.pdf',
         'Offering Document | Financial Statements YE 2023'),
        (1072, 'Company Overview', 'https://prismometals.com/2025/09/Company-Overview-Prismo-Metals-Sep-2025.pdf',
         'Investors | Home / Investors / Financial Statements'),
        (3204, 'Tailings Management Overview',
         'https://www.equinoxgold.com/wp-content/uploads/2023/01/Tailings-Management-Overview-2023.pdf',
         '2023 Filings | 2023 Filings ESG Report English Annual Information Form'),
        (5312, '', 'https://perpetuaresources.com/wp-content/uploads/2026/08/Perpetua-Resources-8k-08172026.pdf',
         'August 2026 8-K Filing | Latest Filings Form 10-K Annual Report'),
        (5134, '', 'https://orosur.s3.amazonaws.com/media/2024/10/Orosur-Mining-Inc.-Full-Year-2024-Results.pdf',
         'Financial Reports | 30 September 2024 Annual Financial Statements'),
        (5135, '', 'https://orosur.com/media/2019-09-03-FY-2019-PR-FINAL_190904_035507.pdf',
         'Financial Reports | 03 Sep 2019 Annual Financial Statements'),
        (1426, 'Download PDF', 'https://qzm.cdn.digitaloceanspaces.com/news-releases/2026-06-23/'
         '2026-06-23%20QZM%20Adopts%20Semi%20Annual%20Reporting.pdf',
         'Published on June 23, 2026 | Download PDF'),
    ]

    def test_non_filings_are_negative_and_never_ranked(self):
        for fid, text, url, ctx in self.CASES:
            v = _v(text, url, ctx)
            self.assertTrue(v['is_negative'] or v['kind'] is None, f'#{fid} {text!r} {url}')
        raw = [{'url': u, 'text': t, 'context': c, 'on_financials_page': True} for _, t, u, c in self.CASES]
        with patch.object(financial_hunter, 'is_safe_candidate_url', return_value=True):
            self.assertEqual(rank_financial_candidates(raw, fye_month=12), [])

    def test_results_beside_a_filing_word_is_still_a_filing(self):
        v = _v('Q2 2026 Results - Financial Statements', 'https://x.com/q2-2026-results-fs.pdf')
        self.assertFalse(v['is_negative'])
        self.assertEqual(v['kind'], 'interim_fs')

    def test_semi_annual_reporting_is_not_an_annual_report(self):
        self.assertIsNone(_v('Adopts Semi Annual Reporting', 'https://x.com/a.pdf', page=False)['kind'])
        self.assertEqual(_v('2025 Annual Report', 'https://x.com/ar.pdf')['kind'], 'annual_report')


class StatementsOrMdaTests(SimpleTestCase):
    """b42/b107: which document a link is when statements and MD&A are both named."""

    def test_anchor_naming_only_the_mda_wins_over_the_filename(self):
        # 1407 Nuvau: the filename names both.
        v = _v('Q3 – MD&A', 'https://nuvauminerals.com/wp-content/uploads/2026/05/Nuvau-Minerals-Inc-FS-MDA-2025-Q3.pdf',
               'Reports and Filings | Q3 – Financials Q3 – MD&A', (12, 31))
        self.assertEqual((v['kind'], v['includes_mda']), ('interim_mda', False))

    def test_last_segment_of_an_anchor_that_repeats_the_row_title(self):
        # 2757 and 2758 Corcel.
        v = _v('Q3 Financial Statements & MD&A – March 31, 2026 – Download MD&A',
               'https://corcel.s3.amazonaws.com/media/2026/05/Corcel-MDA-March-31-2026.pdf', 'Financials | x', (6, 30))
        self.assertEqual((v['kind'], v['includes_mda'], v['period_end']), ('interim_mda', False, date(2026, 3, 31)))
        v = _v('Q2 Financial Statements & MD&A – December 31, 2025 – Download FS',
               'https://corcel.s3.amazonaws.com/media/2026/03/Corcel-Exploration-Inc.-Q2-Financials-Dec.-31-2025-_final.pdf',
               'Financials | x', (6, 30))
        self.assertEqual((v['kind'], v['includes_mda']), ('interim_fs', False))

    def test_a_combined_document_stays_combined(self):
        # 2463 CanAlaska: the anchor names both, the filename only 'FS'.
        v = _v('Third Quarter Report - MD&A and Financial Statements',
               'https://canalaska.com/wp-content/uploads/2025/11/2501-CVV-and-FS.pdf', '2026 | x', (4, 30))
        self.assertEqual((v['kind'], v['includes_mda']), ('interim_fs', True))
        # 3232 Erdene: 'FSMDA.pdf' under an 'Annual Report' heading.
        v = _v('', 'https://erdene.s3.amazonaws.com/media/2026/03/FSMDA.pdf',
               'Annual Report 2025 | 2026-03-25 Annual Report 2025')
        self.assertEqual((v['kind'], v['includes_mda']), ('annual_fs', True))

    def test_curly_apostrophe_and_underscored_md_a(self):
        # 1070 Prismo, 1501 Scottie (filename only), 6037 Tinka, 1272 Freegold.
        v = _v('2023 Q2 Management’s Discussion and Analysis',
               'https://prismometals.com/wp-content/uploads/2023/08/sedardoc5450021.pdf',
               'Financial Statements | 2023 Q2 Management’s Discussion and Analysis →', (12, 31))
        self.assertEqual(v['kind'], 'interim_mda')
        self.assertEqual(_v('', 'https://scottie.com/files/4430/interim_md_a_-_february_28-_2026.pdf',
                            '2026 | 2nd Quarter Report - Feb 28, 2026 FS MDA', (8, 31))['kind'], 'interim_mda')
        self.assertTrue(_v('', 'https://tinka.com/wp-content/uploads/2026/01/TKMDASep30-2025.pdf',
                           'FS |', (9, 30))['kind'].endswith('_mda'))
        self.assertEqual(_v('Open 1st Quarter', 'https://freegold.cdn.com/media/2026/07/fvlmarch_31_2026mdafinal.pdf',
                            'Financial Reports | Mar 31, 2026 1st Quarter Open 1st Quarter FS Open 1st Quarter MDA'
                            )['kind'], 'interim_mda')

    def test_row_outranks_the_page_heading(self):
        # 6421 Grande Portage: heading 'Financial Statements', row names the MD&A.
        v = _v('View', 'https://grandeportage.com/site/assets/files/4259/gpg2022yemda.pdf',
               'Financial Statements | October 31, 2022 Management Discussion & Analysis', (10, 31))
        self.assertEqual((v['kind'], v['includes_mda']), ('annual_mda', False))


class UsFormTests(SimpleTestCase):
    """b108: 20-F and 40-F are catalogued, never queued."""

    def test_us_annual_forms_are_other_financial(self):
        for text, url in (('Form 20-F', 'https://www.almadenminerals.com/s/ALMADEN-2025-20F.pdf'),
                          ('40-F', 'https://fury.s3.amazonaws.com/media/2026/04/01055729/2025-40F.pdf'),
                          ('40F', 'https://nfg.s3.amazonaws.com/media/2025/07/22-19353-1_New-Found-Gold-Corp._40-F_A-AsFiled.pdf')):
            v = _v(text, url, '2025 | Q4 report for the period ending Dec 31, 2025 FS MD&A AIF 40-F', (12, 31))
            self.assertEqual((v['kind'], v['is_annual'], v['fiscal_quarter']), ('other_financial', True, 4), url)
            self.assertFalse(v['is_negative'])

    def test_other_financial_is_never_queued(self):
        from core.tasks_financials import archive_reason, pipeline_config
        cfg = pipeline_config()
        fd = R(source_url='https://x.com/2025-40F.pdf', doc_kind='other_financial', period_end=date(2025, 12, 31),
               fiscal_year=2025, classification_score=90)
        self.assertEqual(archive_reason(fd, cfg, date(2023, 9, 1)), 'kind is catalogued only')


class QueueThresholdTests(SimpleTestCase):
    """b109: the archive gate reads the hunter's threshold, not a copy."""

    def test_archive_reason_follows_queue_threshold(self):
        from core.tasks_financials import archive_reason, pipeline_config
        cfg = pipeline_config()
        fd = R(source_url='https://x.com/fs.pdf', doc_kind='interim_fs', period_end=date(2026, 3, 31),
               fiscal_year=2026, classification_score=65)
        self.assertIsNone(archive_reason(fd, cfg, date(2023, 9, 1)))
        with patch.object(financial_hunter, 'QUEUE_THRESHOLD', 70):
            self.assertEqual(archive_reason(fd, cfg, date(2023, 9, 1)),
                             'classification score below the queue threshold')


class FrenchTwinTests(SimpleTestCase):
    """b110: Wallbridge's French column."""

    def test_french_months(self):
        self.assertEqual(parse_period_end('Français | 31 mars 2026 Rapport de gestion'), date(2026, 3, 31))
        self.assertEqual(parse_period_end('31 décembre 2025'), date(2025, 12, 31))
        self.assertEqual(parse_period_end('30 septembre 2025'), date(2025, 9, 30))

    def test_the_language_switcher_heading_is_not_french(self):
        v = _v('', 'https://wallbridgemining.com/_resources/financials/wmcl-mda-q4-2025.pdf?v=092808',
               'Français | Dec 31, 2025 Year End Management Discussion & Analysis', (12, 31))
        self.assertFalse(v['is_french'])
        v = _v('', 'https://wallbridgemining.com/_resources/financials/fr/MDA_20251231.pdf?v=092808',
               'Français | 31 décembre 2025 Rapport de gestion', (12, 31))
        self.assertTrue(v['is_french'])
        self.assertEqual((v['kind'], v['period_end']), ('annual_mda', date(2025, 12, 31)))

    def test_rank_drops_a_french_twin_and_keeps_a_french_only_filing(self):
        base = 'https://wallbridgemining.com/_resources/financials/'
        raw = [
            {'url': base + 'wmcl-mda-q4-2025.pdf', 'text': '', 'on_financials_page': True,
             'context': 'Français | Dec 31, 2025 Year End Management Discussion & Analysis'},
            {'url': base + 'fr/MDA_20251231.pdf', 'text': '', 'on_financials_page': True,
             'context': 'Français | 31 décembre 2025 Rapport de gestion'},
            {'url': base + 'fr/FS_20251231.pdf', 'text': '', 'on_financials_page': True,
             'context': 'Français | 31 décembre 2025 États financiers'},
        ]
        with patch.object(financial_hunter, 'is_safe_candidate_url', return_value=True):
            ranked = rank_financial_candidates(raw, fye_month=12, fye_day=31)
        urls = sorted(c['url'].rsplit('/', 1)[-1] for c in ranked)
        self.assertEqual(urls, ['FS_20251231.pdf', 'wmcl-mda-q4-2025.pdf'])


class PeriodParsingTests(SimpleTestCase):
    """b51: posting dates, listing rows, filename forms, the year-end."""

    def test_period_ended_in_the_row_beats_a_posting_date_in_the_filename(self):
        # 4815 NorthIsle.
        v = _v('MD&A', 'https://northisle.ca/wp-content/uploads/2024/05/Northisle_MDA_04302025.pdf',
               'Fiscal Year 2024 | 4th Quarter Report for the period ended December 31, 2024 '
               'Financial Statements MD&A', (12, 31))
        self.assertEqual((v['kind'], v['period_end'], v['fiscal_year']), ('annual_mda', date(2024, 12, 31), 2024))

    def test_a_year_in_the_link_far_from_the_row_date_wins(self):
        # 3322 First Mining.
        v = _v('MD&A', 'https://www.firstmininggold.com/_resources/financials/2015yemda.pdf?v=092608',
               'Financial Reports | Annual Financial Reports for the year ended Dec 31, 2024 (Q4) '
               'Financial Statements MD&A', (12, 31))
        self.assertEqual((v['fiscal_year'], v['period_end']), (2015, date(2015, 12, 31)))

    def test_listing_row_dates_are_noise_and_q_dash_1_is_a_quarter(self):
        # 5384 Regulus (September year-end).
        ctx = ('Financial Statements | Fourth Quarter Report - Sep 30, 2015 FS MDA Third Quarter Report - '
               'Jun 30, 2015 FS MDA Second Quarter Report - Mar 31, 2015 FS MDA First Quarter Report - '
               'Dec 31, 2014 FS MDA')
        v = _v('FS', 'https://regulusresources.com/site/assets/files/3723/2016-q-1-financials.pdf', ctx, (9, 30))
        self.assertEqual((v['kind'], v['fiscal_year'], v['fiscal_quarter'], v['period_end']),
                         ('interim_fs', 2016, 1, date(2015, 12, 31)))

    def test_filename_date_forms(self):
        # %2C (Silver Tiger 5426), year-monthname-day (Blue Lagoon 2326),
        # dashed month-first (P2 Gold 5179).
        self.assertEqual(_v('MDA', 'https://x.com/Silver_Tiger_MDA_-_June_30%2C_2026_-_Final.pdf')['period_end'],
                         date(2026, 6, 30))
        self.assertEqual(parse_period('FS 2025-September-30-BLLG-_Financial-Statements.pdf')['period_end'],
                         date(2025, 9, 30))
        self.assertEqual(parse_period('MDA P2-Gold-Inc-Annua-MDA-12-31-2021.pdf')['period_end'], date(2021, 12, 31))
        # A label year before a date is not read as year-month-day.
        self.assertEqual(parse_period_end('2026 December 31, 2025'), date(2025, 12, 31))

    def test_a_month_end_posting_date_the_quarter_label_rules_out(self):
        # 1354 Apollo: posted February 29, 2024, a month-end.
        v = _v('FS', 'https://apollo.com/Apollo-Silver-FS-Q4-2023-Final-for-SEDAR-02.29.2024.pdf',
               'FINANCIALS | FS', (12, 31))
        self.assertEqual((v['fiscal_year'], v['fiscal_quarter'], v['period_end']), (2023, 4, date(2023, 12, 31)))
        # 987 Blackrock: fiscal years named by their first year, February
        # year-end. The date is its year-end, and stays.
        v = _v('Financial Statement', 'https://cdn.com/83c9f7047b16e5_2022-02-28-2021-Q4-FS-Blackrock.pdf',
               'Financials | Q4 Financial Statement', (2, 28))
        self.assertEqual(v['period_end'], date(2022, 2, 28))

    def test_year_end_is_learned_from_recent_filings(self):
        # Altius: twenty April 30 year-ends before the move to December 31.
        altius = [date(y, 4, 30) for y in range(2000, 2016)] + [
            date(2023, 12, 31), date(2024, 12, 31), date(2025, 12, 31)]
        self.assertEqual(learn_fiscal_year_end(altius), (12, 31))
        # One misread posting date is still outvoted.
        self.assertEqual(learn_fiscal_year_end([date(2024, 12, 31), date(2023, 12, 31), date(2025, 4, 30)]),
                         (12, 31))


class DuplicatePeriodTests(SimpleTestCase):
    """b52: rows with different period ends are not duplicates."""

    def test_midland_quarters_with_no_quarter_number(self):
        rows = [R(id=i, doc_kind='interim_mda', fiscal_year=2025, fiscal_quarter=None, status='discovered',
                  period_end=pe) for i, pe in ((4327, date(2025, 9, 30)), (4329, date(2025, 6, 30)),
                                               (4331, date(2025, 3, 31)))]
        self.assertEqual(duplicate_period_flags(rows), {})
        rows.append(R(id=1, doc_kind='interim_mda', fiscal_year=2025, fiscal_quarter=None,
                      status='discovered', period_end=date(2025, 6, 30)))
        self.assertEqual(set(duplicate_period_flags(rows)), {4329, 1})


class ContentIncludesMdaTests(SimpleTestCase):

    def test_combined_file_by_sections(self):
        amarc = ['balance_sheet', 'cash_flow', 'income_statement', 'mda_exploration', 'mda_highlights',
                 'mda_liquidity', 'mda_other', 'mda_outlook', 'mda_overview', 'mda_related_party', 'notes']
        self.assertTrue(content_includes_mda('interim_fs', amarc))
        plain = ['balance_sheet', 'cash_flow', 'income_statement', 'mda_liquidity', 'mda_other',
                 'mda_overview', 'notes']
        self.assertFalse(content_includes_mda('annual_fs', plain))
        self.assertFalse(content_includes_mda('interim_mda', amarc))


class PageDiscoveryTests(SimpleTestCase):
    """b159: an investor-relations subdomain is the company's own site."""

    def test_ir_subdomain_is_followed(self):
        html = ('<a href="https://investors.gmin.gold/financials/">Financial Reports</a>'
                '<a href="https://www.sedarplus.ca/x">Financial filings</a>'
                '<a href="https://evil.example.com/financials/">Financials</a>')
        with patch.object(financial_hunter, 'is_safe_candidate_url', return_value=True):
            strong, _ = _discover_financial_pages(html, 'https://gmin.gold/')
        self.assertEqual(strong, ['https://investors.gmin.gold/financials/'])

    def test_ir_host_on_another_domain_is_followed_only_if_safe(self):
        # G2 Goldfields: g2goldfields.com serves gmin.gold's page.
        html = ('<a href="https://investors.gmin.gold/English/financials/quarterly-results/default.aspx"'
                ' class="c-main-menu__item-link">Quarterly Results</a>'
                '<a href="https://gmin.gold/financials/">Financials</a>')
        with patch.object(financial_hunter, 'is_safe_candidate_url', return_value=True):
            strong, _ = _discover_financial_pages(html, 'https://g2goldfields.com/')
        self.assertEqual(strong, ['https://investors.gmin.gold/English/financials/quarterly-results/default.aspx'])
        with patch.object(financial_hunter, 'is_safe_candidate_url', return_value=False):
            strong, _ = _discover_financial_pages(html, 'https://g2goldfields.com/')
        self.assertEqual(strong, [])


def _company(name):
    from core.models import Company
    return Company.objects.create(name=name, status='public', is_active=True, website='https://x.com')


def _fd(company, url, text, ctx, **kw):
    from core.models import FinancialDocument
    defaults = dict(doc_kind='interim_fs', status='discovered', classification_score=85,
                    classification_reasons=['on a financials page'])
    defaults.update(kw)
    return FinancialDocument.objects.create(company=company, source_url=url, canonical_url=url,
                                            link_text=text, context_text=ctx, **defaults)


class ReclassifyCommandTests(TestCase):
    """b44: the replay command never re-kinds a non-filing or undoes a fix."""

    def setUp(self):
        from core.models import FinancialHuntState
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = patch('core.management.commands.reclassify_financial_documents.backup_dir',
                  return_value=Path(self.tmp.name))
        p.start()
        self.addCleanup(p.stop)
        self.company = _company('Equinox Gold')
        FinancialHuntState.objects.create(company=self.company, fiscal_year_end_month=12, fiscal_year_end_day=31)

    def _run(self, *args):
        out = StringIO()
        call_command('reclassify_financial_documents', '--all', *args, stdout=out)
        return out.getvalue()

    def test_negative_discovered_row_is_archived_not_rekinded(self):
        fd = _fd(self.company, 'https://www.equinoxgold.com/wp-content/uploads/2024/05/20240509-Q1Results.pdf',
                 'Transcript', 'Q1 | 2024 Q4 Financial Statements Management’s Discussion & Analysis Transcript',
                 fiscal_year=2024, fiscal_quarter=1)
        self._run()
        fd.refresh_from_db()
        self.assertEqual(fd.status, 'discovered')  # dry run
        self._run('--apply')
        fd.refresh_from_db()
        self.assertEqual((fd.status, fd.doc_kind), ('archived', 'interim_fs'))
        self.assertTrue(fd.error_message.startswith('the parser reads it as a non-filing'))
        # A second replay leaves it archived.
        self._run('--apply')
        fd.refresh_from_db()
        self.assertEqual(fd.status, 'archived')
        backups = list(Path(self.tmp.name).glob('reclassify_financial_documents-*.json'))
        self.assertTrue(backups)
        saved = json.loads(backups[0].read_text(encoding='utf-8'))
        self.assertEqual(saved['rows'][0]['status'], 'discovered')

    def test_hand_fixed_row_keeps_its_kind(self):
        # 1502 Scottie: the 'MDA' link serves the statements.
        fd = _fd(self.company, 'https://scottie.com/files/4430/interim_fs_-_february_28-_2026.pdf', 'MDA',
                 '2026 | 2nd Quarter Report - Feb 28, 2026 FS MDA', fiscal_year=2026, fiscal_quarter=1,
                 period_end=date(2026, 2, 28), status='archived', error_message='manual',
                 classification_reasons=['on a financials page', f'{HAND_FIXED_MARK}: swapped links'])
        self.assertTrue(is_hand_fixed(fd.classification_reasons))
        self._run('--apply')
        fd.refresh_from_db()
        self.assertEqual(fd.doc_kind, 'interim_fs')

    def test_processed_kind_change_rebuilds_sections(self):
        from core.models import Document, DocumentChunk, FinancialDocumentSection
        doc = Document.objects.create(company=self.company, title='old', document_type='financial_stmt',
                                      file_url='https://nuvau.com/Nuvau-Minerals-Inc-FS-MDA-2025-Q3.pdf')
        texts = ["Management's Discussion and Analysis for the three and nine months ended September 30, 2025",
                 '## Overview\nNuvau is exploring the Matagami property.',
                 '## Liquidity and Capital Resources\nCash of $2.1 million.']
        for i, t in enumerate(texts):
            DocumentChunk.objects.create(document=doc, chunk_index=i, text=t, token_count=10)
        fd = _fd(self.company, 'https://nuvau.com/Nuvau-Minerals-Inc-FS-MDA-2025-Q3.pdf', 'Q3 – MD&A',
                 'Reports and Filings | Q3 – Financials Q3 – MD&A', status='processed', document=doc,
                 includes_mda=True, fiscal_year=2025, fiscal_quarter=3, period_end=date(2025, 9, 30))
        FinancialDocumentSection.objects.create(financial_document=fd, section_type='front_matter',
                                                first_chunk_index=0, last_chunk_index=2)
        from unittest.mock import MagicMock
        collection = MagicMock()
        collection.get.return_value = {'ids': []}
        with patch('core.tasks_financials._chroma_collection', return_value=collection):
            self._run('--apply')
        fd.refresh_from_db()
        doc.refresh_from_db()
        self.assertEqual((fd.doc_kind, fd.includes_mda), ('interim_mda', False))
        self.assertEqual(doc.document_type, 'mda')
        types = set(fd.sections.values_list('section_type', flat=True))
        self.assertTrue(any(t.startswith('mda_') for t in types), types)
        self.assertEqual(sorted(types), fd.sections_indexed)

    def test_reindex_writes_the_rebuilt_sections_as_metadata_only(self):
        from unittest.mock import MagicMock
        from core.models import Document, DocumentChunk
        doc = Document.objects.create(company=self.company, title='old', document_type='financial_stmt',
                                      file_url='https://corcel.com/Corcel-MDA-March-31-2026.pdf')
        DocumentChunk.objects.create(document=doc, chunk_index=0, token_count=5, chroma_id='k-0',
                                     text="Management's Discussion and Analysis\n## Overview\nCorcel explores.")
        _fd(self.company, 'https://corcel.com/Corcel-MDA-March-31-2026.pdf',
            'Q3 Financial Statements & MD&A – March 31, 2026 – Download MD&A', 'Financials | x',
            status='processed', document=doc, includes_mda=True, fiscal_year=2026, fiscal_quarter=1,
            period_end=date(2026, 3, 31))
        collection = MagicMock()
        collection.get.return_value = {'ids': ['k-0']}
        with patch('core.tasks_financials._chroma_collection', return_value=collection):
            self._run('--apply', '--reindex')
        collection.upsert.assert_not_called()
        meta = collection.update.call_args.kwargs['metadatas'][0]
        self.assertEqual(meta['doc_kind'], 'interim_mda')

    def test_year_end_is_relearned_and_stored(self):
        from core.models import FinancialHuntState
        state = FinancialHuntState.objects.get(company=self.company)
        state.fiscal_year_end_month, state.fiscal_year_end_day = 4, 30
        state.save()
        for y in (2023, 2024, 2025):
            _fd(self.company, f'https://x.com/fs-{y}.pdf', f'Audited Financial Statements December 31, {y}',
                'Financials |', doc_kind='annual_fs', status='archived', error_message='manual')
        out = self._run('--apply')
        state.refresh_from_db()
        self.assertEqual((state.fiscal_year_end_month, state.fiscal_year_end_day), (12, 31), out)


class FixKindsCommandTests(TestCase):
    """b43/b110: the remediation command."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = patch('core.management.commands.reclassify_financial_documents.backup_dir',
                  return_value=Path(self.tmp.name))
        p.start()
        self.addCleanup(p.stop)

    def test_french_twin_archived_and_processed_non_filing_unlinked(self):
        from core.models import Document, FinancialDocument
        wallbridge = _company('Wallbridge Mining Company Limited')
        base = 'https://wallbridgemining.com/_resources/financials/'
        english = _fd(wallbridge, base + 'wmcl-mda-q3-2025.pdf', '',
                      'Français | Sep 30, 2025 3rd Quarter Management Discussion & Analysis',
                      doc_kind='interim_mda', fiscal_year=2025, fiscal_quarter=3, period_end=date(2025, 9, 30))
        french = _fd(wallbridge, base + 'fr/MDA_20250930.pdf', '', 'Français | 30 septembre 2025 Rapport de gestion',
                     doc_kind='interim_mda', fiscal_year=2025, fiscal_quarter=3, period_end=date(2025, 9, 30))
        equinox = _company('Equinox Gold')
        doc = Document.objects.create(company=equinox, title='Interim Financial Statements - Q1 2026',
                                      document_type='financial_stmt',
                                      file_url='https://www.equinoxgold.com/20260507-Q1Results.pdf')
        transcript = _fd(equinox, 'https://www.equinoxgold.com/wp-content/uploads/2026/08/20260507-Q1Results.pdf',
                         'Transcript', 'Q1 | 2026 Q1 Financial Statements Transcript', status='processed',
                         document=doc, fiscal_year=2026, fiscal_quarter=1)

        out = StringIO()
        call_command('fix_financial_document_kinds', stdout=out)
        self.assertEqual(FinancialDocument.objects.get(id=french.id).status, 'discovered')  # dry run

        call_command('fix_financial_document_kinds', '--apply', stdout=StringIO())
        french.refresh_from_db()
        english.refresh_from_db()
        transcript.refresh_from_db()
        self.assertEqual(french.status, 'archived')
        self.assertEqual(english.status, 'discovered')
        self.assertEqual(transcript.status, 'processed')  # needs --reject-processed

        from unittest.mock import MagicMock
        collection = MagicMock()
        collection.get.return_value = {'ids': []}
        with patch('core.tasks_financials._chroma_collection', return_value=collection):
            call_command('fix_financial_document_kinds', '--apply', '--reject-processed', stdout=StringIO())
        transcript.refresh_from_db()
        doc.refresh_from_db()
        self.assertEqual((transcript.status, transcript.document_id), ('rejected', None))
        self.assertEqual(doc.document_type, 'other')  # kept, relabelled
        self.assertTrue(list(Path(self.tmp.name).glob('fix_financial_document_kinds-*.json')))

    def test_reindex_updates_metadata_without_re_embedding(self):
        from unittest.mock import MagicMock
        from core.models import Document, DocumentChunk
        equinox = _company('Equinox Gold')
        doc = Document.objects.create(company=equinox, title='Interim Financial Statements - Q1 2025',
                                      document_type='financial_stmt', file_url='https://www.equinoxgold.com/t.pdf')
        DocumentChunk.objects.create(document=doc, chunk_index=0, text='Operator: good morning',
                                     token_count=5, chroma_id='c-1')
        _fd(equinox, 'https://www.equinoxgold.com/wp-content/uploads/2025/05/20250508-Q1Results.pdf',
            'Transcript', 'Q1 | 2025 Q4 Financial Statements Transcript', status='processed', document=doc,
            fiscal_year=2025, fiscal_quarter=1)
        collection = MagicMock()
        collection.get.return_value = {'ids': ['c-1']}
        with patch('core.tasks_financials._chroma_collection', return_value=collection):
            call_command('fix_financial_document_kinds', '--apply', '--reject-processed', '--reindex',
                         stdout=StringIO())
        collection.upsert.assert_not_called()
        meta = collection.update.call_args.kwargs['metadatas'][0]
        self.assertEqual((meta['doc_kind'], meta['document_type']), ('', 'other'))

    def test_hand_fix_is_guarded_by_company_and_filename(self):
        other = _company('Someone Else')
        fd = _fd(other, 'https://x.com/unrelated.pdf', 'FS', '', doc_kind='annual_mda')
        with patch('core.management.commands.fix_financial_document_kinds.HAND_FIXES',
                   [(fd.id, 'Aston Bay', 'management_discussions_and_analysis_q4', {'doc_kind': 'annual_fs'}, 'x')]):
            call_command('fix_financial_document_kinds', '--apply', stdout=StringIO())
        fd.refresh_from_db()
        self.assertEqual(fd.doc_kind, 'annual_mda')


def _collection(ids):
    from unittest.mock import MagicMock
    collection = MagicMock()
    collection.get.return_value = {'ids': list(ids)}
    return collection


class ReviewFixReclassifyTests(TestCase):
    """Review F2-1: every row, whole companies, and flags the link cannot recompute."""

    def setUp(self):
        from core.models import FinancialHuntState
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = patch('core.management.commands.reclassify_financial_documents.backup_dir',
                  return_value=Path(self.tmp.name))
        p.start()
        self.addCleanup(p.stop)
        self.a, self.b = _company('Alpha Gold'), _company('Beta Gold')
        for c in (self.a, self.b):
            FinancialHuntState.objects.create(company=c, fiscal_year_end_month=12, fiscal_year_end_day=31)

    def _transcripts(self, company, n):
        return [_fd(company, f'https://x.com/{company.id}/call-{i}.pdf', 'Transcript',
                    'Financials | Q1 Financial Statements Transcript', fiscal_year=2025, fiscal_quarter=1)
                for i in range(n)]

    def test_no_default_limit_and_limit_cuts_between_companies(self):
        a_rows, b_rows = self._transcripts(self.a, 3), self._transcripts(self.b, 3)
        out = StringIO()
        call_command('reclassify_financial_documents', '--all', '--apply', '--limit', '4', stdout=out)
        statuses = lambda rs: {type(r).objects.get(id=r.id).status for r in rs}  # noqa: E731
        # Alpha whole (3 rows), Beta not at all: never 4 rows with Beta split.
        self.assertEqual(statuses(a_rows), {'archived'})
        self.assertEqual(statuses(b_rows), {'discovered'})
        self.assertIn('3 row(s) of companies after id', out.getvalue())
        call_command('reclassify_financial_documents', '--all', '--apply', stdout=StringIO())
        self.assertEqual(statuses(b_rows), {'archived'})

    def test_flagged_only_run_keeps_a_duplicate_its_unflagged_twin_justifies(self):
        kw = dict(doc_kind='interim_fs', fiscal_year=2025, fiscal_quarter=3, period_end=date(2025, 9, 30),
                  status='archived', error_message='manual')
        flagged = _fd(self.a, 'https://x.com/fs-q3-2025.pdf', 'Q3 2025 Financial Statements',
                      'Financials | September 30, 2025', review_flags=['duplicate_period'], needs_review=True, **kw)
        _fd(self.a, 'https://x.com/fs-q3-2025-v2.pdf', 'Q3 2025 Financial Statements',
            'Financials | September 30, 2025', **kw)
        call_command('reclassify_financial_documents', '--apply', stdout=StringIO())  # flagged rows only
        flagged.refresh_from_db()
        self.assertIn('duplicate_period', flagged.review_flags)

    def test_content_audit_flags_survive_a_replay(self):
        fd = _fd(self.a, 'https://x.com/fs-q3-2025.pdf', 'Q3 2025 Financial Statements',
                 'Financials | September 30, 2025', fiscal_year=2025, fiscal_quarter=3,
                 period_end=date(2025, 9, 30), status='archived', error_message='manual',
                 review_flags=['content_kind_mismatch'], needs_review=True)
        call_command('reclassify_financial_documents', '--all', '--apply', stdout=StringIO())
        fd.refresh_from_db()
        self.assertIn('content_kind_mismatch', fd.review_flags)
        self.assertTrue(fd.needs_review)

    def _processed_mda_read_as_fs(self):
        from core.models import Document, DocumentChunk
        doc = Document.objects.create(company=self.a, title='old', document_type='financial_stmt',
                                      file_url='https://x.com/Alpha-FS-MDA-2025-Q3.pdf')
        DocumentChunk.objects.create(document=doc, chunk_index=0, token_count=5, chroma_id='a-0',
                                     text="Management's Discussion and Analysis\n## Overview\nAlpha explores.")
        return _fd(self.a, 'https://x.com/Alpha-FS-MDA-2025-Q3.pdf', 'Q3 – MD&A', 'Financials | Q3',
                   status='processed', document=doc, includes_mda=True, fiscal_year=2025, fiscal_quarter=3,
                   period_end=date(2025, 9, 30))

    def test_plain_apply_rewrites_metadata_and_refuses_without_chroma(self):
        from django.core.management.base import CommandError
        fd = self._processed_mda_read_as_fs()
        with patch('core.tasks_financials._chroma_collection', return_value=None):
            with self.assertRaises(CommandError):
                call_command('reclassify_financial_documents', '--all', '--apply', stdout=StringIO())
        fd.refresh_from_db()
        self.assertEqual(fd.doc_kind, 'interim_fs')  # nothing written
        self.assertFalse(list(Path(self.tmp.name).glob('*.json')))
        collection = _collection(['a-0'])
        with patch('core.tasks_financials._chroma_collection', return_value=collection):
            call_command('reclassify_financial_documents', '--all', '--apply', stdout=StringIO())
        fd.refresh_from_db()
        self.assertEqual(fd.doc_kind, 'interim_mda')
        collection.upsert.assert_not_called()
        self.assertEqual(collection.update.call_args.kwargs['metadatas'][0]['doc_kind'], 'interim_mda')
        # A later --reindex reaches the row although nothing about it changes.
        collection = _collection(['a-0'])
        with patch('core.tasks_financials._chroma_collection', return_value=collection):
            call_command('reclassify_financial_documents', '--all', '--apply', '--reindex', stdout=StringIO())
        self.assertEqual(collection.update.call_args.kwargs['metadatas'][0]['doc_kind'], 'interim_mda')


class ReviewFixKindsCommandTests(TestCase):
    """Review F2-2: hand fixes always reach Chroma; a French twin needs a processed English copy."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = patch('core.management.commands.reclassify_financial_documents.backup_dir',
                  return_value=Path(self.tmp.name))
        p.start()
        self.addCleanup(p.stop)

    def _tinka(self):
        from core.models import Document, DocumentChunk
        tinka = _company('Tinka Resources Limited')
        doc = Document.objects.create(company=tinka, title='Interim Financial Statements - Q3 2025',
                                      document_type='financial_stmt', file_url='https://tinka.com/TKMDASep30-2025.pdf')
        DocumentChunk.objects.create(document=doc, chunk_index=0, token_count=5, chroma_id='t-0',
                                     text="Management's Discussion and Analysis\n## Overview\nTinka explores Ayawilca.")
        fd = _fd(tinka, 'https://tinka.com/wp-content/uploads/2026/01/TKMDASep30-2025.pdf', 'Download',
                 'FS | Sep 30, 2025', status='processed', document=doc, fiscal_year=2025, fiscal_quarter=3,
                 period_end=date(2025, 9, 30))
        fixes = [(fd.id, 'Tinka', 'TKMDASep30-2025',
                  {'doc_kind': 'annual_mda', 'includes_mda': False, 'fiscal_quarter': 4}, 'annual MD&A')]
        return fd, fixes

    @staticmethod
    def _patched(fixes, collection):
        from contextlib import ExitStack
        stack = ExitStack()
        stack.enter_context(patch('core.management.commands.fix_financial_document_kinds.HAND_FIXES', fixes))
        stack.enter_context(patch('core.tasks_financials._chroma_collection', return_value=collection))
        return stack

    def test_hand_fix_rewrites_metadata_without_reindex_and_reindex_repairs(self):
        fd, fixes = self._tinka()
        collection = _collection(['t-0'])
        with self._patched(fixes, collection):
            call_command('fix_financial_document_kinds', '--apply', stdout=StringIO())
        fd.refresh_from_db()
        self.assertEqual(fd.doc_kind, 'annual_mda')
        collection.upsert.assert_not_called()
        self.assertEqual(collection.update.call_args.kwargs['metadatas'][0]['doc_kind'], 'annual_mda')
        # Already fixed: a plain re-run leaves Chroma alone, --reindex rewrites it.
        collection = _collection(['t-0'])
        with self._patched(fixes, collection):
            call_command('fix_financial_document_kinds', '--apply', stdout=StringIO())
        collection.update.assert_not_called()
        with self._patched(fixes, collection):
            call_command('fix_financial_document_kinds', '--apply', '--reindex', stdout=StringIO())
        self.assertEqual(collection.update.call_args.kwargs['metadatas'][0]['doc_kind'], 'annual_mda')

    def test_hand_fix_refuses_to_start_without_chroma(self):
        from django.core.management.base import CommandError
        fd, fixes = self._tinka()
        with self._patched(fixes, None):
            with self.assertRaises(CommandError):
                call_command('fix_financial_document_kinds', '--apply', stdout=StringIO())
        fd.refresh_from_db()
        self.assertEqual(fd.doc_kind, 'interim_fs')
        self.assertFalse(is_hand_fixed(fd.classification_reasons))
        self.assertFalse(list(Path(self.tmp.name).glob('*.json')))

    def test_processed_french_twin_needs_a_processed_english_copy(self):
        from core.models import Document
        wallbridge = _company('Wallbridge Mining Company Limited')
        base = 'https://wallbridgemining.com/_resources/financials/'
        kw = dict(doc_kind='interim_mda', fiscal_year=2025, fiscal_quarter=3, period_end=date(2025, 9, 30))
        english = _fd(wallbridge, base + 'wmcl-mda-q3-2025.pdf', '',
                      'Français | Sep 30, 2025 3rd Quarter Management Discussion & Analysis', **kw)
        doc = Document.objects.create(company=wallbridge, title='MD&A', document_type='mda',
                                      file_url=base + 'fr/MDA_20250930.pdf')
        french = _fd(wallbridge, base + 'fr/MDA_20250930.pdf', '', 'Français | 30 septembre 2025 Rapport de gestion',
                     status='processed', document=doc, **kw)
        with patch('core.tasks_financials._chroma_collection', return_value=_collection([])):
            call_command('fix_financial_document_kinds', '--apply', '--reject-processed', stdout=StringIO())
        french.refresh_from_db()
        self.assertEqual(french.status, 'processed')  # the English one is only 'discovered'
        english.status = 'processed'
        english.save()
        with patch('core.tasks_financials._chroma_collection', return_value=_collection([])):
            call_command('fix_financial_document_kinds', '--apply', '--reject-processed', stdout=StringIO())
        french.refresh_from_db()
        self.assertEqual(french.status, 'rejected')


class ReviewFixHunterTests(SimpleTestCase):
    """Review minors on the hunter: IR hosts, combined files, the French signal."""

    def test_a_partners_investor_site_is_not_followed(self):
        html = ('<a href="/about/">About</a><a href="/projects/">Projects</a><a href="/news/">News</a>'
                '<a href="https://bigparent.com/">Our partner</a>'
                '<a href="https://investors.bigparent.com/financials/">Financial Reports</a>'
                '<a href="/investors/financials/">Financials</a>')
        with patch.object(financial_hunter, 'is_safe_candidate_url', return_value=True):
            strong, _ = _discover_financial_pages(html, 'https://smallco.com/')
        self.assertEqual(strong, ['https://smallco.com/investors/financials/'])

    def test_statements_anchor_on_a_combined_filename_stays_combined(self):
        v = _v('Financial Statements', 'https://x.com/Q3-2025-FS-and-MDA.pdf', 'Financials | Sep 30 2025', (12, 31))
        self.assertEqual((v['kind'], v['includes_mda']), ('interim_fs', True))
        # Nuvau (#1407) still: an anchor naming only the MD&A decides.
        v = _v('Q3 – MD&A', 'https://nuvauminerals.com/Nuvau-Minerals-Inc-FS-MDA-2025-Q3.pdf',
               'Reports and Filings | Q3 – Financials Q3 – MD&A', (12, 31))
        self.assertEqual((v['kind'], v['includes_mda']), ('interim_mda', False))

    def test_french_signal_ignores_bilingual_rows_and_a_bare_mars(self):
        v = _v('Q2 Financial Statements', 'https://x.com/fs-q2-2025.pdf',
               'Financials | June 30 2025 Financial Statements / États financiers', (12, 31))
        self.assertFalse(v['is_french'])
        v = _v('Q2 2025 Interim Financial Statements', 'https://x.com/FS_Q2_2025.pdf',
               'Financials | Q2 Mars Gold Corp', (12, 31))
        self.assertFalse(v['is_french'])
        v = _v('', 'https://x.com/EF_20260331.pdf', 'Financiers | 31 mars 2026 États financiers', (12, 31))
        self.assertTrue(v['is_french'])
