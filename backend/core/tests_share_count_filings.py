"""
The share count a filing states (core/share_count_filings.py): the three
section shapes seen on prod on 2026-10-19 (a dated sentence, a table row
under a dated header, a roll-forward of balances), the choice between
figures, and the refresh's disagreement list.
"""
from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase, TestCase

from core.models import Company, Document, DocumentChunk, FinancialDocument, FinancialDocumentSection, StockPrice
from core.share_count_filings import (FILING_TOLERANCE, choose, extract_share_count, filing_disagreements,
                                      filing_share_count, format_disagreement, judge)
from core.tasks_share_counts import format_report, _empty_report


def one(text, heading='', period_end=None):
    return choose(extract_share_count(text, heading), period_end)


class SentenceTests(SimpleTestCase):
    def test_dated_sentence_with_a_comparative(self):
        # Freegold: the first figure, dated by the sentence's first date.
        r = one("The Company is authorized to issue unlimited Common Shares without par value. As at August 13, "
                "2026, there were 577,819,843 outstanding Common Shares compared to 532,845,270 outstanding "
                "shares at December 31, 2025.")
        self.assertEqual((r['count'], r['as_of'], r['how']), (577_819_843, date(2026, 8, 13), 'sentence'))

    def test_report_date_named_then_dated(self):
        # Canada Nickel.
        r = one("As at the date of this MD&amp;A, September 16, 2026, the Company had 258,799,171 common shares "
                "issued and outstanding, 32,344,132 warrants outstanding, 13,516,134 stock options outstanding.")
        self.assertEqual((r['count'], r['as_of']), (258_799_171, date(2026, 9, 16)))

    def test_report_date_without_a_date_is_undated(self):
        # Power Metallic, Aztec.
        r = one("As of the date of this Interim MD&amp;A, the Company has the following securities issued and "
                "outstanding: (a) 236,945,816 Common Shares; (b) 32,183,499 Warrants; and (c) 12,650,000 Stock options.")
        self.assertEqual((r['count'], r['as_of']), (236_945_816, None))
        r = one("(a) As of the date of the MDA the Company has 189,711,309 issued and outstanding common shares. "
                "The authorized share capital is unlimited no-par value common shares.")
        self.assertEqual((r['count'], r['as_of']), (189_711_309, None))

    def test_report_date_figure_does_not_take_the_comparatives_date(self):
        r = one("As of the date of this MD&A, the Company had 120,000,000 common shares outstanding, compared "
                "to 100,000,000 at June 30, 2025.")
        self.assertEqual((r['count'], r['as_of']), (120_000_000, None))

    def test_undated_later_figure_outranks_the_period_end_one(self):
        # Lode Gold: the year-end count, then "since the year end ... has".
        text = ("As at December 31, 2025, the Company had 50,773,166 shares, 5,076,494 options, and 22,304,189 "
                "warrants outstanding.\nWith significant warrant exercise activity since the December 31, 2025 "
                "year end, the Company has 61,967,636 shares, 4,890,185 options, 1,251,800 DSUs and 8,343,195 "
                "warrants outstanding.")
        r = one(text, period_end=date(2025, 12, 31))
        self.assertEqual((r['count'], r['as_of']), (61_967_636, None))
        # Without a period end nothing places the undated figure, and the
        # dated one stands (every processed filing has a period end).
        self.assertEqual(one(text)['count'], 50_773_166)
        # A dated figure after the period end outranks an undated one.
        text = ("The Company has 50,000,000 shares outstanding.\nAs at the date of this MD&A, September 16, "
                "2026, the Company had 58,000,000 common shares issued and outstanding.")
        self.assertEqual(one(text, period_end=date(2026, 7, 31))['count'], 58_000_000)

    def test_shares_outstanding_before_the_number(self):
        r = one("Common shares outstanding: 147,961,825 as at August 28, 2026.")
        self.assertEqual((r['count'], r['as_of']), (147_961_825, date(2026, 8, 28)))

    def test_issuances_grants_and_instruments_are_not_counts(self):
        # Aston Bay, Nuvau, Metals Creek, Tectonic, Fury (prod 2026-10-19).
        for text in (
            "On July 22, 2026, the Company granted incentive stock options exercisable to acquire 3,100,000 "
            "common shares of the Company to certain officers at an exercise price of $0.05 per share; "
            "options outstanding.",
            "(c) During the three month period ended March 31, 2026, the Company issued 3,622,500 common shares "
            "at a price of $0.75 in respect of the exercise of share purchase warrants outstanding.",
            "The common shares were issued at a price of $0.7904 per share, resulting in the issuance of "
            "6,325,910 common shares outstanding.",
            "- stock options to purchase an aggregate of 3,200,000 common shares expiring at various dates "
            "between June 10, 2026 and July 2026, outstanding",
            "Subsequent to June 30, 2026, the Company issued 1,782,110 common shares pursuant to the exercise "
            "of warrants outstanding at an exercise price of $1.00 per share",
            "As at March 31, 2026, there were 6,427,274 and 13,029,435 share options and warrants outstanding, "
            "respectively, with a weighted average exercise price of $0.94 and $1.00, respectively.",
            "(c) As at the date of the MDA the Company has 10,150,086 share purchase warrants outstanding.",
        ):
            self.assertEqual(extract_share_count(text), [], text[:60])
        # The count's own sentence in the same section still reads.
        r = one("As at April 9, 2026 the Company has 215,966,866 common shares issued and outstanding as well as:\n"
                "- stock options to purchase an aggregate of 3,200,000 common shares expiring between June 10, "
                "2026 and July 2026")
        self.assertEqual((r['count'], r['as_of']), (215_966_866, date(2026, 4, 9)))

    def test_a_sentence_without_outstanding_is_not_a_count(self):
        self.assertEqual(extract_share_count("As at May 20, 2026, the Company had 7,239,241 common shares."), [])

    def test_small_numbers_options_and_warrants_are_not_counts(self):
        self.assertEqual(extract_share_count(
            "Subsequent to June 30, 2026, the Company issued 27,500 common shares through the exercise of "
            "27,500 stock options at an average exercise price of C$1.20."), [])
        self.assertEqual(extract_share_count(
            "As at June 30, 2026 there were 13,516,134 stock options and 32,344,132 warrants outstanding."), [])


class TableTests(SimpleTestCase):
    def test_report_date_column_wins(self):
        # Outcrop: dollar signs on a share count, the MD&A-date column last.
        text = ("## Disclosure of Data for Outstanding Common Shares, Stock Options, Warrants and DSU\n"
                "The following table summarizes the outstanding common shares, stock options and warrants:\n"
                "|                                | As at February 28, 2026   | Date of this MD&A   |\n"
                "|--------------------------------|---------------------------|---------------------|\n"
                "| Common Shares                  | $ 483,598,209             | $ 487,630,909       |\n"
                "| Stock Options                  | 25,406,250                | 25,425,000          |\n")
        r = one(text)
        self.assertEqual((r['count'], r['as_of'], r['how']), (487_630_909, None, 'table'))

    def test_date_of_report_column(self):
        # Blue Lagoon.
        text = ("| Security description            | June 30, 2026   | Date of report   |\n"
                "|---------------------------------|-----------------|------------------|\n"
                "| Common shares                   | 156,563,934     | 175,611,888      |\n"
                "| Warrants                        | 6,843,350       | 6,843,350        |\n")
        r = one(text)
        self.assertEqual((r['count'], r['as_of']), (175_611_888, None))

    def test_comparative_columns_take_the_latest_year(self):
        text = ("|                 | 2026         | 2025         |\n"
                "|-----------------|--------------|--------------|\n"
                "| Common shares   | 156,563,934  | 150,000,000  |\n")
        self.assertEqual(one(text)['count'], 156_563_934)
        text = ("|                 | June 30, 2026 | December 31, 2025 |\n"
                "|-----------------|---------------|-------------------|\n"
                "| Common shares   | 156,563,934   | 150,000,000       |\n")
        r = one(text)
        self.assertEqual((r['count'], r['as_of']), (156_563_934, date(2026, 6, 30)))

    def test_row_without_a_header_takes_the_first_cell(self):
        # Copper Fox, the row alone in its chunk.
        r = one("| Common shares outstanding              | 590,535,986 | 590,535,986 |")
        self.assertEqual((r['count'], r['as_of']), (590_535_986, None))

    def test_warrant_and_issue_rows_are_not_share_rows(self):
        self.assertEqual(extract_share_count(
            "| Common Share Purchase Warrants | 68,095,808 | 63,863,000 |\n"
            "| Shares issued for warrant exercise | 25,375,000 | 0 |"), [])


class RollForwardTests(SimpleTestCase):
    def test_latest_balance_row_under_a_share_heading(self):
        # Peruvian Metals.
        text = ("## Other MD&amp;A Requirements\nCommon shares outstanding:\n"
                "|                                    | #                  |\n"
                "|------------------------------------|--------------------|\n"
                "| Balance, June 30, 2026             | 147,936,450        |\n"
                "| Shares issued for warrant exercise | 25,375             |\n"
                "| Balance, August 28, 2026           | 147,961,825        |\n"
                "| Warrants outstanding:              |                    |\n"
                "| Balance, June 30, 2026 Exercised   | 8,559,559 (25,375) |\n")
        r = one(text, heading='Common shares outstanding')
        self.assertEqual((r['count'], r['as_of'], r['how']), (147_961_825, date(2026, 8, 28), 'rollforward'))

    def test_shares_column_from_the_table_header(self):
        # Sun Peak: three columns, shares first.
        text = ("## Outstanding Share Data as at the date of this MD&amp;A\n"
                "|                                     |   Common Shares Issued and Outstanding | Share Purchase Warrants   | Stock Options   |\n"
                "|-------------------------------------|----------------------------------------|---------------------------|-----------------|\n"
                "| Balance as at June 30, 2026         |                            164,217,196 | 9,883,236                 | 10,675,000      |\n"
                "| Exercise of Options                 |                                225,000 | -                         | (225,000)       |\n"
                "| Balance as at August 20, 2026       |                            164,442,196 | 9,883,236                 | 10,450,000      |\n")
        r = one(text, heading='Outstanding Share Data as at the date of this MD&amp;A')
        self.assertEqual((r['count'], r['as_of']), (164_442_196, date(2026, 8, 20)))

    def test_option_roll_forwards_are_ignored(self):
        # E3 Lithium, filed under mda_share_data by the heading rule.
        text = ("## Stock Options\n"
                "|                            | Stock Options   |   Weighted Average Exercise Price ($) |\n"
                "|----------------------------|-----------------|---------------------------------------|\n"
                "| Balance, January 1, 2025   | 6,761,750       |                                  2.05 |\n"
                "| Granted                    | 2,091,000       |                                  0.84 |\n"
                "| Balance, December 31, 2025 | 7,027,753       |                                  1.95 |\n")
        self.assertEqual(extract_share_count(text, heading='Stock Options'), [])
        # Under a share-capital heading, an options table with a price column still does not count.
        text = ("|                            | Number          |   Weighted Average Exercise Price ($) |\n"
                "|----------------------------|-----------------|---------------------------------------|\n"
                "| Balance, December 31, 2025 | 7,027,753       |                                  1.95 |\n")
        self.assertEqual(extract_share_count(text, heading='Share Capital'), [])


class FilingCountTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Strike Point Gold', status='public', exchange='tsxv',
                                              ticker_symbol='SKP', shares_outstanding=7_239_241,
                                              shares_outstanding_source='tmx',
                                              shares_outstanding_as_of=date(2026, 10, 17), is_active=True)

    def add_filing(self, period_end, text, heading='Share Capital', status='processed'):
        doc = Document.objects.create(company=self.company, title='MD&A', file_url='https://x.test/mda.pdf',
                                      document_type=Document.DOCUMENT_TYPES[0][0])
        DocumentChunk.objects.create(document=doc, chunk_index=0, text='cover', token_count=1)
        DocumentChunk.objects.create(document=doc, chunk_index=1, text=text, token_count=10)
        fd = FinancialDocument.objects.create(
            company=self.company, document=doc, doc_kind='interim_mda', status=status,
            source_url=f'https://x.test/{period_end}.pdf', canonical_url=f'https://x.test/{period_end}.pdf',
            period_end=period_end, fiscal_year=period_end.year, fiscal_quarter=2)
        FinancialDocumentSection.objects.create(financial_document=fd, section_type='mda_share_data',
                                                heading=heading, first_chunk_index=1, last_chunk_index=1)
        return fd

    def test_latest_processed_filing_is_read(self):
        self.add_filing(date(2026, 3, 31), "As at May 20, 2026, the Company had 7,239,241 common shares outstanding.")
        fd = self.add_filing(date(2026, 6, 30),
                             "As at the date of this MD&A, October 8, 2026, the Company had 102,239,241 common "
                             "shares issued and outstanding.")
        f = filing_share_count(self.company)
        self.assertEqual((f['count'], f['as_of'], f['financial_document_id']), (102_239_241, date(2026, 10, 8), fd.id))
        self.assertEqual(f['period_label'], 'Q2 2026')

    def test_old_filings_and_restated_consolidations_are_not_disagreements(self):
        today = date(2026, 10, 19)
        # Prospector Metals: the latest processed MD&A is years old.
        self.add_filing(date(2021, 6, 30), "As at August 20, 2021, the Company had 134,444,203 common shares outstanding.")
        f = filing_share_count(self.company)
        self.assertEqual(judge(self.company, f, FILING_TOLERANCE, today)[0], 'old')
        self.assertEqual(filing_disagreements([self.company], today=today), [])
        # A row with no period end is aged by its fiscal year.
        FinancialDocument.objects.filter(company=self.company).update(period_end=None, fiscal_year=2024)
        f = filing_share_count(self.company)
        self.assertEqual(judge(self.company, f, FILING_TOLERANCE, today)[0], 'old')
        # CopperEx: the filing is pre-consolidation, the history restated 10:1 after it.
        self.company.shares_outstanding = 3_183_301
        self.company.save()
        self.add_filing(date(2026, 6, 30), "As at August 25, 2026, the Company had 31,833,014 common shares outstanding.")
        f = filing_share_count(self.company)
        self.assertEqual(f['count'], 31_833_014)
        self.assertEqual(judge(self.company, f, FILING_TOLERANCE, today)[0], 'disagrees')
        StockPrice.objects.create(company=self.company, date=date(2026, 9, 17), close_price=Decimal('0.55'),
                                  volume=1000, source='Stockwatch (split-adj 10:1 to 2026-09-17)')
        verdict, ratio, why = judge(self.company, f, FILING_TOLERANCE, today)
        self.assertEqual(verdict, 'consolidation')
        self.assertIn('split-adj 10:1 to 2026-09-17', why)
        self.assertEqual(filing_disagreements([self.company], today=today), [])
        # A filing dated after the restatement is not explained by it.
        self.add_filing(date(2026, 9, 30), "As at October 8, 2026, the Company had 31,833,014 common shares outstanding.")
        f = filing_share_count(self.company)
        self.assertEqual(judge(self.company, f, FILING_TOLERANCE, today)[0], 'disagrees')

    def test_disagreement_is_reported_and_agreement_is_not(self):
        self.add_filing(date(2026, 6, 30),
                        "As at October 8, 2026, the Company had 102,239,241 common shares issued and outstanding.")
        rows = filing_disagreements([self.company], today=date(2026, 10, 19))
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]['ours'], rows[0]['filing']), (7_239_241, 102_239_241))
        self.assertEqual(rows[0]['ratio'].quantize(Decimal('0.01')), Decimal('14.12'))
        line = format_disagreement(rows[0])
        self.assertIn('102,239,241 as at 2026-10-08', line)
        self.assertIn('14.12x', line)
        self.assertIn("9 days before the exchange's", line)
        self.assertIn('may lag the filing', line)
        # Within tolerance: nothing.
        self.company.shares_outstanding = 100_000_000
        self.company.save()
        self.assertEqual(filing_disagreements([self.company], today=date(2026, 10, 19)), [])
        # A company with no filing on file: nothing.
        other = Company.objects.create(name='Other', status='public', exchange='tsxv', ticker_symbol='OTH',
                                       shares_outstanding=1_000_000, is_active=True)
        self.assertEqual(filing_disagreements([other], today=date(2026, 10, 19)), [])

    def test_unprocessed_filings_are_not_read(self):
        self.add_filing(date(2026, 6, 30), "As at October 8, 2026, the Company had 102,239,241 common shares.",
                        status='queued')
        self.assertIsNone(filing_share_count(self.company))

    def test_report_carries_the_block(self):
        self.add_filing(date(2026, 6, 30),
                        "As at October 8, 2026, the Company had 102,239,241 common shares issued and outstanding.")
        report = _empty_report(apply=False)
        report['filing_disagrees'] = filing_disagreements([self.company], today=date(2026, 10, 19))
        text = format_report(report)
        self.assertIn('Filings disagree', text)
        self.assertIn('Strike Point Gold', text)
        self.assertNotIn('Filings disagree', format_report(_empty_report(apply=False)))
