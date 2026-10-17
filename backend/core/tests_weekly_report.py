"""
Unit tests for the weekly industry report's pure functions.

Covers the balance-sheet row parser behind the report's Financial filings
section (core/reports/financial_filings.py) and the gate that keeps the
public report from publishing more insider rows than the free tier sees
(core/reports/insider_activity.py). Nothing here needs a database;
everything is SimpleTestCase.

Every balance-sheet row and table below is copied from a filing the pipeline
has actually processed, not invented. The note-column rows are the two that
shipped wrong figures to a public page on 2026-09-27: APGO published cash
of $5 against $56,390,654 held, and BSK $14 against $984,285, because the
note reference in its own column parsed as the amount.

Three things are under test: the row parser (_first_number), the block walk
that finds the current subtotals a statement does not label
(_current_block_totals), and the check that drops a total the rest of the
statement contradicts (_check_current_totals).

Run from backend/ (call the venv's interpreter, not a bare `python`):
    venv/Scripts/python.exe manage.py test core.tests_weekly_report
On the server: source venv/bin/activate, then the same with `python`.
"""

from django.test import SimpleTestCase

from core.entitlements import FREE_PREVIEW_COUNT
from core.reports.financial_filings import (
    _ROW_LABELS,
    _check_current_totals,
    _current_block_totals,
    _drop_repeated_label,
    _first_number,
    _norm_label,
    _scale_and_currency,
    _scale_multiplier,
    _note_and_mda_chunks,
    _scale_chunk_indices,
)
from core.reports.insider_activity import public_insider_view


def cells(row: str) -> list[str]:
    """The cells after the label, exactly as extract_statement_metrics splits them."""
    return row.split('|')[2:]


class BalanceSheetRowTests(SimpleTestCase):
    """_first_number: the current period's amount from a statement row."""

    def test_note_column_before_dollar_amounts(self):
        # APGO interim statements, period 2026-05-31. Published $5 until fixed.
        row = '| Cash and cash equivalents | 5 | $ 56,390,654 | $ 31,702,286 |'
        self.assertEqual(_first_number(cells(row)), 56390654.0)

    def test_note_column_before_plain_amounts(self):
        # BSK interim statements, period 2026-06-30. Published $14 until fixed.
        row = '| Cash and cash equivalents |     14 | 984,285 | 1,925,396 |'
        self.assertEqual(_first_number(cells(row)), 984285.0)

    def test_note_then_a_current_amount_under_100_in_thousands(self):
        # A statement in thousands whose cash fell below 100: the middle figure is
        # the current period, not the first one that is not note-shaped.
        for row, current in (('| Cash and cash equivalents | 4 | 56 | 1,234 |', 56.0),
                             ('| Total current liabilities | 7 | 78 | 215 |', 78.0),
                             ('| Cash | 12 | 99 | 1,234 |', 99.0),
                             ('| Cash | 5 | 56,390 | 31,702 |', 56390.0)):
            self.assertEqual(_first_number(cells(row)), current, row)

    def test_empty_note_column(self):
        # 1911 Gold, interim 2026-06-30. Figures are in thousands; the scale
        # is applied by the caller, not here.
        row = '| Cash and cash equivalents |  | 4,138 | 23,578 |'
        self.assertEqual(_first_number(cells(row)), 4138.0)

    def test_currency_sign_in_its_own_cell(self):
        # Omai Gold Mines, interim 2026-06-30.
        row = '| Cash (Note 3) | $ | 5,431,197 $ | 11,725,932 |'
        self.assertEqual(_first_number(cells(row)), 5431197.0)

    def test_note_reference_inside_the_label(self):
        # Almaden Minerals, interim 2026-06-30. No note column at all.
        row = '| Cash and cash equivalents (Note 12) | 5,930,082 | 6,171,157 |'
        self.assertEqual(_first_number(cells(row)), 5930082.0)

    def test_small_amounts_without_separators_are_kept(self):
        # A shell with three-figure cash and no thousands separator: the
        # first figure is the amount, not a note.
        row = '| Cash | 876 | 900 |'
        self.assertEqual(_first_number(cells(row)), 876.0)

    def test_leading_small_integer_is_a_note_even_without_separators(self):
        row = '| Cash | 5 | 876 |'
        self.assertEqual(_first_number(cells(row)), 876.0)

    def test_single_bare_figure_is_taken_as_the_amount(self):
        # Every cell parsed and only one figure present, so it is the
        # amount rather than an orphaned note reference.
        row = '| Cash | 42 |'
        self.assertEqual(_first_number(cells(row)), 42.0)

    def test_current_period_wins_over_a_separated_prior_period(self):
        # Cash of $876 now against $1,234 a year ago. Preferring the cell
        # with the thousands separator would publish the prior period.
        row = '| Cash | 876 | 1,234 |'
        self.assertEqual(_first_number(cells(row)), 876.0)

    def test_multiple_note_references_in_one_column(self):
        row = '| Cash and cash equivalents | 4, 7 | $ 56,390,654 | $ 31,702,286 |'
        self.assertEqual(_first_number(cells(row)), 56390654.0)

    def test_note_beside_an_unreadable_amount_yields_nothing(self):
        # A dash where the figure should be. Reporting the note number as
        # cash is the bug this parser exists to avoid, so prefer no value.
        row = '| Cash | 5 | — | 1,234 |'
        self.assertIsNone(_first_number(cells(row)))

    def test_parentheses_are_negative(self):
        row = '| Working capital | (1,234) | 5,678 |'
        self.assertEqual(_first_number(cells(row)), -1234.0)

    def test_non_numeric_cell_ends_the_run(self):
        row = '| Cash | see note | 1,234 |'
        self.assertIsNone(_first_number(cells(row)))

    def test_no_figures_at_all(self):
        self.assertIsNone(_first_number(cells('| Cash |  |  |')))
        self.assertIsNone(_first_number([]))

    def test_note_column_carrying_the_amount_column_currency_sign(self):
        # Silvercorp, interim 2026-06-30. Docling put the amount column's "$"
        # in the note column and merged both periods into one cell, so "26" is
        # note 26. Reading that note published $26,000 of cash against $386.8M
        # held. The merged cell is still readable: both periods are there in
        # order, and the current one is the first, exactly as it is in every
        # row that kept its columns. This returned a dash until 2026-09-27.
        row = '| Cash and cash equivalents | 26 $ | 386,757 $ 421,989 |'
        self.assertEqual(_first_number(cells(row)), 386757.0)

    def test_space_separated_thousands(self):
        # Québec issuers filing in French write "1 745 164", sometimes with a
        # non-breaking space.
        self.assertEqual(_first_number(cells('| x | 1 745 164 | 1 896 448 |')), 1745164.0)
        self.assertEqual(_first_number(cells('| x | 1 745 164 |')), 1745164.0)

    def test_a_merged_cell_still_needs_two_amounts(self):
        # Not every cell with a stray sign is a merged pair; one amount and a
        # sign is an ordinary cell, and anything else is still unreadable.
        self.assertEqual(_first_number(cells('| x | 386,757 $ |')), 386757.0)
        self.assertIsNone(_first_number(cells('| x | 386,757 $ see note |')))

    def test_a_number_groups_with_one_separator_throughout(self):
        # Two periods merged with no sign between them. Letting a comma and a
        # space group the same figure read this as 386,757,421,989.
        self.assertIsNone(_first_number(cells('| Cash | 386,757 421,989 |')))
        self.assertIsNone(_first_number(cells('| Cash | 1 745,164 |')))

    def test_two_small_figures_are_the_two_periods(self):
        # A statement in thousands has line items under 100. A balance sheet
        # carries two period columns, so two figures cannot include a note.
        self.assertEqual(_first_number(cells('| Prepaid | 45 | 60 |')), 45.0)

    def test_three_small_figures_are_a_note_and_two_periods(self):
        self.assertEqual(_first_number(cells('| Prepaid | 5 | 45 | 60 |')), 45.0)

    def test_decimal_amounts(self):
        # OceanaGold reports in millions: "$ 654.8" is $654.8M once the
        # caller applies the scale its heading declares.
        row = '| Cash and cash equivalents |  | $ 654.8 | $ 476.5 |'
        self.assertEqual(_first_number(cells(row)), 654.8)
        self.assertEqual(_first_number(cells('| x | 1,234.56 |')), 1234.56)

    def test_lettered_sub_note_in_the_note_column(self):
        # Lavras Gold's note column reads "3(e)", which is a reference and
        # not a figure.
        row = '| Cash | 3(e) | 4,202,850 | 1,649,592 |'
        self.assertEqual(_first_number(cells(row)), 4202850.0)


class ScaleMultiplierTests(SimpleTestCase):
    """Which multiplier a statement's own wording implies."""

    def test_whole_dollars(self):
        self.assertEqual(_scale_multiplier('(expressed in Canadian dollars)'), 1)

    def test_thousands(self):
        self.assertEqual(_scale_multiplier('(in thousands of Canadian dollars)'), 1000)

    def test_millions(self):
        # OceanaGold's interim statements.
        self.assertEqual(
            _scale_multiplier('(in millions of United States dollars - unaudited)'),
            1_000_000,
        )

    def test_the_other_money_spellings(self):
        for text, scale in (('($000)', 1000), ("(000's)", 1000), ('(US$ millions)', 1_000_000),
                            ('(thousands of dollars)', 1000), ('(in thousands)', 1000)):
            self.assertEqual(_scale_multiplier(text), scale, text)

    def test_shares_in_millions_do_not_scale_a_thousands_statement(self):
        # Reading this as millions would overstate the balance sheet a
        # thousandfold on a public page.
        text = ('(in thousands of Canadian dollars, except shares '
                'outstanding, which are in millions)')
        self.assertEqual(_scale_multiplier(text), 1000)

    def test_shares_in_thousands_do_not_scale_a_millions_statement(self):
        # The mirror case: "thousands always wins" understated this a
        # thousandfold.
        text = ('(in millions of United States dollars - unaudited)\n'
                'Weighted average shares outstanding (in thousands)')
        self.assertEqual(_scale_multiplier(text), 1_000_000)
        self.assertEqual(
            _scale_multiplier('(in millions)\nNumber of shares (in thousands)'), 1_000_000)
        self.assertEqual(_scale_multiplier('(in millions)\n(thousands of shares)'), 1_000_000)

    def test_an_unqualified_tie_is_left_unread(self):
        # Nothing says which scale is the money's, so no figure is published.
        self.assertIsNone(_scale_multiplier('(in thousands)\n(in millions)'))
        self.assertIsNone(_scale_multiplier(
            '(in thousands of Canadian dollars)\n(in millions of Canadian dollars)'))

    def test_except_share_amounts_does_not_disqualify_the_scale(self):
        # "except share and per share amounts" follows the money scale on the
        # same line; it must not read as a share count.
        self.assertEqual(
            _scale_multiplier('(in thousands, except share and per share amounts)'), 1000)


class RepeatedLabelCellTests(SimpleTestCase):
    """Docling sometimes writes the row label twice, which used to end the
    row before its figures. extract_statement_metrics drops the repeat by
    comparing the two cells with _norm_label."""

    def test_spacing_is_ignored_when_comparing(self):
        self.assertEqual(
            _norm_label(' Cash and cash  equivalents (note 3) '),
            _norm_label('Cash and cash equivalents (note 3)'),
        )

    def test_different_labels_are_not_equal(self):
        self.assertNotEqual(
            _norm_label('Cash and cash equivalents'),
            _norm_label('Restricted cash'),
        )


class CashLabelTests(SimpleTestCase):
    """The cash row's label, as the statements in the catalogue spell it."""

    def matches(self, label: str) -> bool:
        return bool(_ROW_LABELS['cash'].match(f'| {label} | 1,234 | 5,678 |'))

    def test_the_usual_spellings(self):
        for label in ('Cash', 'Cash and cash equivalents', 'Cash and equivalents',
                      'Cash and cash equivalents (Note 12)'):
            self.assertTrue(self.matches(label), label)

    def test_singular_equivalent(self):
        # Nicola Mining.
        self.assertTrue(self.matches('Cash and cash equivalent'))

    def test_ampersand(self):
        # Omai Gold Mines.
        self.assertTrue(self.matches('Cash & cash equivalents (Note 3)'))

    def test_nested_parentheses_in_the_note_reference(self):
        # Freegold Ventures. A flat [^)|]* stopped at the inner ")" and left a
        # stray one before the cell boundary.
        self.assertTrue(self.matches('Cash and cash equivalents (Note 2 (c))'))

    def test_french(self):
        # Puma Exploration files in French and English on one statement.
        self.assertTrue(self.matches('Trésorerie et équivalents de trésorerie'))
        self.assertTrue(self.matches('Tresorerie'))

    def test_rows_that_are_not_the_cash_line(self):
        for label in ('Cash flows from operating activities', 'Restricted cash',
                      'Cash paid for interest', 'Amounts receivable'):
            self.assertFalse(self.matches(label), label)


class ScaleAndCurrencyTests(SimpleTestCase):
    """_scale_and_currency: are the figures in thousands, and in which dollar.

    The statement's own heading is read first, then the rest of the filing
    around it. Docling does not always leave the scale line on the statement it
    governs — Heliostar's sits on the income statement, the cash-flow statement
    and the notes, but not on the statement of financial position — and read
    without it $43.0M of cash publishes as $43,047.
    """

    HELIOSTAR_HEADING = (
        '## HELIOSTAR METALS LTD. CONDENSED CONSOLIDATED INTERIM FINANCIAL STATEMENTS\n'
        '## For the three and six months ended June 30, 2026 and 2025 (Unaudited)\n'
        '|                             | Note   | June 30, 2026   | December 31, 2025   |')
    HELIOSTAR_SIBLING = (
        '## Condensed Consolidated Interim Statements of Earnings (Loss)\n'
        '(Unaudited - Presented in thousands of US dollars, except share and '
        'per share amounts)')

    def test_scale_on_a_sibling_statement_of_the_same_filing(self):
        self.assertEqual(
            _scale_and_currency(self.HELIOSTAR_HEADING, self.HELIOSTAR_SIBLING),
            (True, 'USD'))

    def test_the_heading_alone_does_not_say(self):
        self.assertEqual(_scale_and_currency(self.HELIOSTAR_HEADING, ''), (False, None))

    def test_the_filing_text_can_only_add_a_scale(self):
        # 1911 Gold states the scale in its own heading; nothing in the rest of
        # the filing can take it away.
        heading = ('## 1911 Gold Corporation Condensed Interim Statements of '
                   'Financial Position\n(Unaudited - expressed in thousands of '
                   'Canadian dollars)')
        for filing in ('', 'Statements of Cash Flows', 'expressed in Canadian dollars'):
            self.assertEqual(_scale_and_currency(heading, filing), (True, 'CAD'))

    def test_dollars_stay_dollars(self):
        heading = ('## Condensed Interim Consolidated Statements of Financial Position\n'
                   '(Expressed in Canadian Dollars)')
        self.assertEqual(_scale_and_currency(heading, 'Notes to the statements'),
                         (False, 'CAD'))

    def test_the_nearest_currency_wins(self):
        # A Canadian issuer reporting in US dollars names both; the statement's
        # own heading is the one that governs it.
        self.assertEqual(
            _scale_and_currency('(Expressed in thousands of United States dollars)',
                                '(amounts in Canadian dollars unless stated)'),
            (True, 'USD'))

    def test_the_other_scale_spellings(self):
        for line in ('(in thousands)', '(thousands of dollars)', "(000's)", '($000)',
                     'Tabular amounts are in thousands of US dollars'):
            self.assertTrue(_scale_and_currency(line, '')[0], line)


class ScaleWindowTests(SimpleTestCase):
    """_scale_chunk_indices: which chunks may speak for the balance sheet's
    scale.

    The primary statements of a filing share one scale, so any of them can
    supply the line Docling dropped from the balance sheet. The notes and an
    MD&A cannot: each states the scale of its own tables, and "tabular amounts
    are in thousands" read as the balance sheet's scale multiplies a
    whole-dollar statement by a thousand. The cover page is reached separately,
    through the lead-in chunks.
    """

    # Heliostar's real layout, interim to 2026-06-30.
    HELIOSTAR = [('front_matter', 0, 1), ('balance_sheet', 2, 2),
                 ('income_statement', 3, 3), ('equity_changes', 4, 4),
                 ('cash_flow', 5, 6), ('notes', 7, 7)]

    def test_the_sibling_statements_count(self):
        # Chunk 3 is the income statement, which carries the line the balance
        # sheet lost. Chunks 0-1 (cover) and 7 (notes) do not count.
        self.assertEqual(
            _scale_chunk_indices(self.HELIOSTAR, 'balance_sheet', 3, 3),
            {2, 3, 4, 5})

    def test_a_note_preamble_is_excluded(self):
        sections = [('balance_sheet', 4, 4), ('notes', 5, 9)]
        self.assertEqual(_scale_chunk_indices(sections, 'balance_sheet', 3, 3), {4})

    def test_an_mda_is_excluded(self):
        sections = [('mda_liquidity', 0, 3), ('balance_sheet', 4, 5),
                    ('mda_other', 6, 8)]
        self.assertEqual(_scale_chunk_indices(sections, 'balance_sheet', 3, 3), {4, 5})

    def test_no_section_of_that_type(self):
        self.assertEqual(
            _scale_chunk_indices([('mda_overview', 0, 5)], 'balance_sheet', 3, 3), set())

    def test_the_window_does_not_run_below_zero(self):
        sections = [('balance_sheet', 1, 1), ('cash_flow', 2, 2)]
        self.assertEqual(_scale_chunk_indices(sections, 'balance_sheet', 3, 3), {1, 2})

    def test_the_lead_in_excludes_notes_and_mda(self):
        # The lead-in reads the cover page, which is front matter, so it cannot
        # use the allow-list above. It excludes the notes and any MD&A instead:
        # Silvercorp's balance sheet is preceded by a note, and narrowing only
        # the window would have left that route open.
        self.assertEqual(
            _note_and_mda_chunks(self.HELIOSTAR), {7})
        silvercorp = [('front_matter', 0, 2), ('income_statement', 3, 4),
                      ('notes', 5, 5), ('income_statement', 6, 7),
                      ('balance_sheet', 8, 9)]
        self.assertEqual(_note_and_mda_chunks(silvercorp), {5})
        combined = [('mda_overview', 0, 4), ('balance_sheet', 5, 6), ('notes', 7, 9)]
        self.assertEqual(_note_and_mda_chunks(combined), {0, 1, 2, 3, 4, 7, 8, 9})
        self.assertEqual(_note_and_mda_chunks([('balance_sheet', 0, 1)]), set())


class BalanceSheetBlockTests(SimpleTestCase):
    """_current_block_totals: the current subtotals of a statement of financial
    position, found by walking the table's blocks.

    Every table below is a real one, copied from a statement the pipeline has
    processed, with long runs of non-current rows cut where they carry nothing
    the parser has to decide about. Before this existed the report read only a
    row labelled "Total current assets", which 100 of 164 processed statements
    never print, so working capital showed a dash for two filings in three.
    """

    def totals(self, table: str) -> tuple:
        out = _current_block_totals(table)
        return out['total_current_assets'], out['total_current_liabilities']

    def test_unlabelled_subtotal_rows(self):
        # 1911 Gold, interim Q1 2026, in thousands. The subtotal of each block
        # carries no label at all, and the section heading is a bare "Current".
        table = """
| Assets                                       |        |                    |                       |
| Current                                      |        |                    |                       |
| Cash and cash equivalents                    |        | 25,427             | 23,578                |
| Marketable securities                        |        | 47                 | 52                    |
| Inventories                                  |        | 129                | -                     |
| Prepaid expenses and other                   |      5 | 1,673              | 1,276                 |
|                                              |        | 27,276             | 24,906                |
| Non-current                                  |        |                    |                       |
| Restricted cash                              |     19 | 400                | 400                   |
| Mineral properties, plant and equipment, net |      6 | 46,734             | 35,073                |
| Total assets                                 |        | 74,410             | 60,379                |
| Liabilities                                  |        |                    |                       |
| Current                                      |        |                    |                       |
| Accounts payable and accrued liabilities     |      7 | 9,531              | 5,507                 |
| Accrued compensation and benefits            |        | 367                | 747                   |
| Flow-through share premium liability         |     11 | 2,677              | 3,585                 |
| Lease obligation                             |      9 | 428                | 564                   |
|                                              |        | 13,003             | 10,403                |
| Non-current                                  |        |                    |                       |
| Total liabilities                             |       | 33,297             | 14,695                |
"""
        out = _current_block_totals(table)
        self.assertEqual(out['total_current_assets'], 27276.0)
        self.assertEqual(out['total_current_liabilities'], 13003.0)
        self.assertEqual(out['sources']['total_current_assets'], 'unlabelled')
        self.assertEqual(out['total_assets'], 74410.0)
        self.assertEqual(out['total_liabilities'], 33297.0)

    def test_no_subtotal_at_all_the_items_are_the_total(self):
        # Aston Bay, interim to 2024-12-31: no current subtotal on either side.
        # The assets block ends at "Total assets", which agrees with the items
        # because the company holds nothing non-current; the liabilities block
        # does print its own total.
        table = """
| ASSETS                                           |                     |                  |
| Current assets                                   |                     |                  |
| Cash                                             | $1,753,931          | $552,894         |
| Sales tax recoverable                            | 26,762              | 17,191           |
| Prepaid expenses                                 | 43,967              | 95,149           |
| Total assets                                     | $1,824,660          | $665,234         |
| LIABILITIES AND SHAREHOLDERS' EQUITY             |                     |                  |
| Current liabilities                              |                     |                  |
| Accounts payable and accrued liabilities         | $88,871             | $413,895         |
| Loan payable (note 4)                            | -                   | 644,778          |
| Deferred premium on flow-through shares (note 5) | 22,582              | -                |
| Total current liabilities                        | 111,453             | 1,058,673        |
| Shareholders' equity                             |                     |                  |
| Share capital (note 6)                           | 24,392,921          | 22,331,458       |
"""
        out = _current_block_totals(table)
        self.assertEqual(out['total_current_assets'], 1824660.0)
        self.assertEqual(out['sources']['total_current_assets'], 'sum-confirmed')
        self.assertEqual(out['total_current_liabilities'], 111453.0)
        self.assertEqual(out['sources']['total_current_liabilities'], 'labelled')
        # Equity of $1,713,207 is what is left, so the two agree.
        self.assertEqual(out['total_current_assets'] - out['total_current_liabilities'],
                         1713207.0)

    def test_non_current_items_carry_no_heading(self):
        # Kuya Silver, interim to 2026-06-30. The non-current assets follow the
        # current subtotal with no heading of their own, so only the first
        # unlabelled row can be the current total.
        table = """
| ASSETS                                                    |                 |                     |
| Current                                                   |                 |                     |
| Cash                                                      | $ 25,533,978    | $ 9,339,023         |
| Trade receivables                                         | 428,126         | 29,549              |
| Prepaids and other current assets (Note 11)               | 243,210         | 249,440             |
| Inventories (Note 4)                                      | 1,247,490       | 673,287             |
| Value-added tax and other taxes                           | 1,389,543       | 1,331,625           |
|                                                           | 28,842,347      | 11,622,924          |
| Value-added tax and other taxes                           | 485,992         | 504,060             |
| Facilities and equipment (Note 5)                         | 704,217         | 492,591             |
| Exploration and evaluation assets (Note 6)                | 22,548,263      | 23,386,552          |
|                                                           | 23,738,472      | 24,519,416          |
|                                                           | $ 52,580,819    | $ 36,142,340        |
| LIABILITIES                                               |                 |                     |
| Current                                                   |                 |                     |
| Accounts payable and accrued liabilities (Notes 7 and 11) | $ 1,849,919     | $ 1,760,570         |
| Reclamation provision (Note 6)                            | 1,759,192       | 1,796,338           |
|                                                           | 3,609,111       | 3,556,908           |
| SHAREHOLDERS' EQUITY                                      |                 |                     |
| Share capital (Note 9)                                    | 79,787,414      | 62,190,100          |
"""
        self.assertEqual(self.totals(table), (28842347.0, 3609111.0))

    def test_equity_items_end_the_liabilities_block(self):
        # Prince Silver, annual 2025-07-31. Docling rendered "LIABILITIES AND
        # SHAREHOLDERS' EQUITY (DEFICIENCY)" as "ENCY)", so the equity heading
        # is gone and the row below the equity items holds total equity of
        # $9,741,117. Only $199,547 of payables is a current liability.
        table = """
| ASSETS                                            |                 |                 |
| Current                                           |                 |                 |
| Cash                                              | $ 3,185,465     | $ 11,613        |
| Receivables and prepaids (Note 4)                 | 99,699          | -               |
|                                                   | 3,285,164       | 11,613          |
| Reclamation deposit (Note 6)                      | 25,744          | -               |
| Exploration and evaluation assets (Note 6)        | 6,629,756       | 69,500          |
|                                                   | $ 9,940,664     | $ 81,113        |
| ENCY)                                             |                 |                 |
| Current                                           |                 |                 |
| Accounts payable and accrued liabilities (Note 8) | $ 199,547       | $ 122,787       |
| deficiency)                                       |                 |                 |
| Share capital (Note 7)                            | 11,111,652      | 665,016         |
| Reserves (Note 7)                                 | 129,957         | 18,804          |
| Deficit                                           | (1,500,492)     | (725,494)       |
|                                                   | 9,741,117       | (41,674)        |
|                                                   | $ 9,940,664     | $ 81,113        |
"""
        self.assertEqual(self.totals(table), (3285164.0, 199547.0))

    def test_held_for_sale_rows_are_items_not_headings(self):
        # Aldebaran, interim to 2026-03-31. "Assets held for sale" begins with
        # the word the assets heading uses, and reading it as a heading dropped
        # $19.5M out of the current total.
        table = """
| ASSETS                                     |    |        |                  |                 |
| Current assets                             |    |        |                  |                 |
| Cash and cash equivalents                  |  4 | $      | 49,381,584 $     | 18,711,686      |
| Receivables                                |    |        | 40,037           | 11,916          |
| Prepaid expenses and deposits              |    |        | 465,878          | 227,470         |
| Due from related parties                   |  8 |        | 7,225            | 3,068           |
| Assets held for sale                       |  5 |        | 19,502,198       | -               |
|                                            |    |        | 69,396,922       | 18,954,140      |
| Exploration advances                       |  6 |        | 1,421,962        | 883,788         |
| Total Assets                               |    | $      | 211,577,373 $    | 169,931,052     |
| LIABILITIES AND EQUITY                     |    |        |                  |                 |
| Current Liabilities                        |    |        |                  |                 |
| Accounts payable and accrued liabilities   |    | $      | 6,356,920 $      | 4,684,730       |
| Due to related parties                     |  8 |        | -                | 80,546          |
| Liabilities held for sale                  |  5 |        | 564,729          | -               |
|                                            |    |        | 6,921,649        | 4,765,276       |
| Non-Current Liabilities                    |    |        |                  |                 |
"""
        self.assertEqual(self.totals(table), (69396922.0, 6921649.0))

    def test_equity_securities_are_a_current_asset(self):
        # CanAlaska, interim to 2026-07-31, in thousands. "Equity securities"
        # is a current asset, not the equity section.
        table = """
| Assets                                            |                  |                   |
| Current assets                                    |                  |                   |
| Cash and cash equivalents (note 4)                | 4,330            | 4,061             |
| Short-term investments (note 5)                   | 22,500           | 25,500            |
| Other receivables                                 | 893              | 830               |
| Equity securities (note 6)                        | 2,579            | 3,303             |
| Total current assets                              | 30,302           | 33,694            |
| Non-current assets                                |                  |                   |
| Reclamation bonds                                 | 31               | 31                |
| Total assets                                      | 31,332           | 34,734            |
| Liabilities                                       |                  |                   |
| Current liabilities                               |                  |                   |
| Trade and other payables                          | 2,922            | 1,909             |
| Current portion of lease liabilities (note 9)     | 128              | 125               |
| Deferred flow-through premium (note 10)           | 29               | 1,453             |
|                                                   | 3,079            | 3,487             |
| Non-current portion of lease liabilities (note 9) | 419              | 453               |
|                                                   | 3,498            | 3,940             |
| Equity                                            |                  |                   |
"""
        out = _current_block_totals(table)
        # The labelled row answers for the assets; "Current portion of lease
        # liabilities" is a line item, not a second heading.
        self.assertEqual(out['total_current_assets'], 30302.0)
        self.assertEqual(out['total_current_liabilities'], 3079.0)

    def test_the_heading_label_repeats_on_the_subtotal_row(self):
        # Canstar Resources, interim to 2026-03-31: the subtotal rows carry the
        # section's own label, and the liabilities heading was merged into the
        # row above so that block is never opened at all.
        table = """
| Assets                                                             |         |                    |                             |
| Current assets                                                     |         |                    |                             |
| Cash and cash equivalents                                          |         | 541,127            | 193,685                     |
| Prepaid expenses and deposits                                      | 6, 12   | 295,680            | 70,839                      |
| Amounts receivable                                                 | 7       | 88,016             | 79,431                      |
| Marketable securities                                              | 4       | 50,000             | 224,607                     |
| Investments                                                        | 5       | 1,662,580          | -                           |
| Current assets                                                     |         | 2,637,403          | 568,562                     |
| Equipment                                                          | 9       | 10,171             | 12,098                      |
| Total assets                                                       |         | 2,647,574          | 580,660                     |
| Liabilities and shareholders' equity (deficit) Current liabilities |         |                    |                             |
| Accounts payable and accrued liabilities                           | 12      | 610,055            | 405,577                     |
| Loan payable                                                       | 10      | 1,398,584          | -                           |
| Current liabilities                                                |         | 2,008,639          | 405,577                     |
| Total liabilities                                                  |         | 2,008,639          | 831,803                     |
| Shareholders' Equity                                               |         |                    |                             |
"""
        out = _current_block_totals(table)
        self.assertEqual(self.totals(table), (2637403.0, 2008639.0))
        self.assertEqual(out['sources']['total_current_liabilities'], 'repeated-heading')

    def test_a_trailing_subtotal_with_no_section_heading(self):
        # Erdene, annual 2025: the statement prints no "Current assets"
        # heading, only a subtotal row after the items.
        table = """
| Assets                                 |       |               |               |
| Cash and cash equivalents              |       | $ 4,659,397   | $ 7,298,399   |
| Receivables                            |       | 319,428       | 14,910        |
| Prepaid expenses                       |       | 215,979       | 69,988        |
| Current assets                         |       | 5,194,804     | 7,383,297     |
| Investment in associate                | 5     | 46,925,365    | 53,109,742    |
| Non-current assets                     |       | 50,871,889    | 55,616,916    |
| Total Assets                           |       | $ 56,066,693  | $ 63,000,213  |
| Liabilities                            |       |               |               |
| Trade and other payables               |       | $ 1,444,437   | $ 782,851     |
| Lease liabilities                      |       | 24,875        | -             |
| Current liabilities                    |       | 1,469,312     | 782,851       |
| Non-current liabilities                |       | 63,958        | -             |
| Total Liabilities                      |       | 1,533,270     | 782,851       |
| Equity                                 |       |               |               |
"""
        self.assertEqual(self.totals(table), (5194804.0, 1469312.0))

    def test_heading_merged_with_its_first_line_item(self):
        # CopperEx, annual 2025: a colon joined the current-liabilities heading
        # to the payables row that follows it.
        table = """
| Assets                                                        |        |              |              |
| Current assets:                                               |        |              |              |
| Cash                                                          |        | 26,348       | 305,323      |
| Taxes and other receivable                                    |        | 982          | 5,514        |
| Prepaid expenses and deposits                                 |        | 7,074        | 40,791       |
|                                                               |        | 34,404       | 351,628      |
| Non-current assets:                                           |        |              |              |
| Mining interests                                              |      7 | 698,682      | 1,700,597    |
| Total assets                                                  |        | 733,086      | 2,052,225    |
| Liabilities                                                   |        |              |              |
| Current liabilities: Accounts payable and accrued liabilities |      9 | 670,521      | 546,243      |
|                                                               |        | 670,521      | 546,243      |
| Equity                                                        |        |              |              |
"""
        self.assertEqual(self.totals(table), (34404.0, 670521.0))

    def test_a_misspelled_subtotal_label(self):
        # Apollo Silver, interim to 2026-02-28: "Total current assts".
        table = """
| ASSETS                                     |           |                     |                     |
| Current assets                             |           |                     |                     |
| Cash and cash equivalents                  | 5         | $ 57,933,039        | $ 31,702,286        |
| Receivables                                |           | 375,997             | 158,574             |
| Prepaid expenses and deposits              | 6         | 381,508             | 1,891,786           |
| Total current assts                        |           | 58,690,544          | 33,752,646          |
| Non-current assets Property and            |           |                     |                     |
| equipment                                  | 7         | 251,633             | 211,687             |
| TOTAL ASSETS                               |           | 58,942,177          | 33,964,333          |
| LIABILITIES                                |           |                     |                     |
| Current liabilities                        |           |                     |                     |
| Accounts payable and accrued liabilities   |           | 473,855             | 592,208             |
| Lease liability                            | 8(b)      | 88,112              | 100,275             |
| Total current liabilities                  |           | 561,967             | 692,483             |
| Non-current liabilities                    |           |                     |                     |
"""
        self.assertEqual(self.totals(table), (58690544.0, 561967.0))

    def test_share_settled_liabilities_stay_in_the_block(self):
        # Blackrock Silver, interim to 2026-04-30. A share compensation
        # liability is settled in shares but is still a current liability, so
        # it must not be mistaken for the start of the equity section.
        table = """
| Assets                                     |                  |                    |
| Current assets                             |                  |                    |
| Cash and cash equivalents                  | $ 24,171,908     | $ 7,694,159        |
| Amounts receivable                         | 199,668          | 121,998            |
| Prepaid expenses and deposits (Note 4)     | 348,979          | 229,201            |
| Total current assets                       | 24,720,555       | 8,045,358          |
| Non-current assets                         |                  |                    |
| Total assets                               | $ 32,769,105     | $ 16,255,184       |
| Liabilities and Shareholders' Equity       |                  |                    |
| Current liabilities                        |                  |                    |
| Accounts payable and accrued liabilities   | $ 1,355,307      | $ 370,232          |
| Due to related parties (Note 8)            | 81,426           | 84,956             |
| Lease liability (Note 12)                  | 28,875           | 29,348             |
| Share compensation liability (Note 7)      | 338,934          | 284,954            |
| Total current liabilities                  | 1,804,542        | 769,490            |
| Long-term liabilities                      |                  |                    |
"""
        self.assertEqual(self.totals(table), (24720555.0, 1804542.0))

    def test_grand_total_standing_in_for_a_single_current_liability(self):
        # Blue Sky Uranium, interim to 2026-06-30: payables are the company's
        # only liability, so "Total Liabilities" is also the current total.
        table = """
| ASSETS                                     |        |                   |                       |
| Current assets                             |        |                   |                       |
| Cash and cash equivalents                  |     14 | 984,285           | 1,925,396             |
| Accounts receivable                        |        | 19,844            | 36,634                |
| Prepaid expenses                           |        | 39,179            | 141,535               |
| Total current assets                       |        | 1,043,308         | 2,103,565             |
| Non-current assets                         |        |                   |                       |
| Mineral property interests                 |      3 | 673,307           | 604,878               |
| Total non-current assets                   |        | 673,308           | 604,879               |
| Total Assets                               |        | 1,716,616         | 2,708,444             |
| LIABILITIES                                |        |                   |                       |
| Current liabilities                        |        |                   |                       |
| Accounts payable and accrued liabilities   |      7 | 949,058           | 1,047,814             |
| Total Liabilities                          |        | 949,058           | 1,047,814             |
| SHAREHOLDERS' EQUITY                       |        |                   |                       |
"""
        out = _current_block_totals(table)
        self.assertEqual(self.totals(table), (1043308.0, 949058.0))
        self.assertEqual(out['sources']['total_current_liabilities'], 'sum-confirmed')

    def test_a_statement_whose_liabilities_are_not_in_the_section(self):
        # Nevada King, interim to 2026-06-30: the classified balance-sheet
        # range stops after the assets, so there is no liability total to find
        # and working capital stays a dash rather than being guessed.
        table = """
| ASSETS                            |        | $               | $                |
| Current assets                    |        |                 |                  |
| Cash and cash equivalents         |        | 15,668,522      | 4,335,584        |
| Short-term investments            |      6 | 2,500,000       | -                |
| Prepaid expenses and other        |        | 287,888         | 408,717          |
| Total current assets              |        | 18,456,410      | 4,744,301        |
| Non-current assets                |        |                 |                  |
| Exploration and evaluation assets |      3 | 14,291,136      | 14,291,136       |
| Total non-current assets          |        | 15,024,042      | 14,958,091       |
| TOTAL ASSETS                      |        | 33,480,452      | 19,702,392       |
"""
        self.assertEqual(self.totals(table), (18456410.0, None))

    def test_long_lived_assets_inside_the_block_void_the_sum(self):
        # No subtotal and no "Non-current" heading: the items run straight into
        # the mineral properties, so anything added up here would be the
        # company's whole balance sheet. A dash beats that.
        table = """
| ASSETS                            |                 |                  |
| Current assets                    |                 |                  |
| Cash                              | 100,000         | 90,000           |
| Receivables                       | 10,000          | 9,000            |
| Mineral property interests        | 5,000,000       | 4,800,000        |
| LIABILITIES                       |                 |                  |
"""
        self.assertEqual(self.totals(table), (None, None))

    def test_no_table_and_no_blocks(self):
        self.assertEqual(self.totals(''), (None, None))
        self.assertEqual(self.totals('Off-Balance Sheet Arrangements\nNone.\n'), (None, None))

    # --- guards found by reviewing the walk rather than by reading statements.
    # None of these shapes appears in the 296 documents processed on
    # 2026-09-27, so each one is a wrong number waiting for the filing that
    # has it.

    def test_liabilities_are_never_filed_as_current_assets(self):
        # Two failures at once: the assets block runs into the mineral
        # properties so it is discarded, and the liabilities heading is
        # garbled the way Docling garbles Prince Silver's. A bare "Current"
        # then has to be read as the liabilities it is, not as a second pass
        # at the assets.
        table = """
| ASSETS                                   |             |             |
| Current                                  |             |             |
| Cash                                     | 100,000     | 90,000      |
| Mineral property interests               | 5,000,000   | 4,800,000   |
| ENCY)                                    |             |             |
| Current                                  |             |             |
| Accounts payable and accrued liabilities | 250,000     | 240,000     |
|                                          | 250,000     | 240,000     |
"""
        self.assertEqual(self.totals(table), (None, 250000.0))

    def test_a_grand_total_cannot_vouch_for_a_polluted_block(self):
        # With no current subtotal printed, the block swallows the non-current
        # liabilities, and "Total liabilities" is then the total of exactly the
        # rows counted, so it agrees trivially. Only $250,000 is current.
        table = """
| LIABILITIES                              |             |             |
| Current                                  |             |             |
| Accounts payable and accrued liabilities | 250,000     | 240,000     |
| Convertible debentures                   | 4,000,000   | 3,900,000   |
| Warrant liability                        | 750,000     | 700,000     |
| Total liabilities                        | 5,000,000   | 4,840,000   |
"""
        self.assertEqual(self.totals(table), (None, None))

    def test_an_unreadable_row_voids_a_summed_block(self):
        # Apollo Silver's real row: the "8(b)" note stops the cell scan, so the
        # $88,112 never reaches the sum. Publishing $473,855 where $561,967
        # belongs understates the liability, which no later check catches.
        table = """
| LIABILITIES                              |             |             |
| Current liabilities                      |             |             |
| Accounts payable and accrued liabilities | 473,855     | 592,208     |
| Lease liability                          | 8(b)        | 88,112      |
| Non-current liabilities                  |             |             |
"""
        self.assertEqual(self.totals(table), (None, None))

    def test_a_printed_subtotal_survives_an_unreadable_row(self):
        # The statement's own figure is authoritative whatever the parser could
        # make of the rows above it.
        table = """
| LIABILITIES                              |             |             |
| Current liabilities                      |             |             |
| Accounts payable and accrued liabilities | 473,855     | 592,208     |
| Lease liability                          | 8(b)        | 88,112      |
| Total current liabilities                | 561,967     | 692,483     |
"""
        self.assertEqual(self.totals(table), (None, 561967.0))

    def test_a_dash_in_the_amount_column_is_zero_not_a_failure(self):
        # Aston Bay's loan payable was repaid, so the current period is a dash.
        # The block is still summable and comes to $111,453.
        table = """
| LIABILITIES AND SHAREHOLDERS' EQUITY             |            |            |
| Current liabilities                              |            |            |
| Accounts payable and accrued liabilities         | $88,871    | $413,895   |
| Loan payable (note 4)                            | -          | 644,778    |
| Deferred premium on flow-through shares (note 5) | 22,582     | -          |
| Shareholders' equity                             |            |            |
"""
        self.assertEqual(self.totals(table), (None, 111453.0))

    def test_current_portions_are_current(self):
        # "Current portion of lease liabilities" carries a label the
        # non-current list matches, and CanAlaska, Blue Lagoon and Heliostar
        # all have one inside current liabilities.
        table = """
| Liabilities                                       |        |        |
| Current liabilities                               |        |        |
| Trade and other payables                          | 2,922  | 1,909  |
| Current portion of lease liabilities (note 9)     | 128    | 125    |
| Non-current portion of lease liabilities (note 9) | 419    | 453    |
"""
        self.assertEqual(self.totals(table), (None, 3050.0))

    def test_an_mda_scale_line_does_not_reach_the_statements(self):
        # _scale_window excludes MD&A chunks, so a combined annual report whose
        # MD&A tables are in thousands cannot multiply a whole-dollar balance
        # sheet by a thousand. The pure part of that decision:
        self.assertEqual(
            _scale_and_currency('(Expressed in Canadian dollars)', ''), (False, 'CAD'))


class RepeatedLabelBlockTests(SimpleTestCase):
    """The block walk drops a label Docling repeated into the first cell, as
    the labelled-row path always did. Without it every line item read as an
    unreadable row and the block discarded its own printed subtotal."""

    def test_revival_gold_repeats_every_label(self):
        # Revival Gold, annual to 2025-12-31 (document 515), non-current and
        # equity rows cut.
        table = """
| ASSETS                                            | ASSETS                                            |                           |                       |
| Current assets                                    | Current assets                                    |                           |                       |
| Cash and cash equivalents (note 3)                | Cash and cash equivalents (note 3)                | $ 18,500,813              | $ 1,314,973           |
| Amounts receivable (note 4)                       | Amounts receivable (note 4)                       | 35,568                    | 55,391                |
| Prepaid expenses and deposits                     | Prepaid expenses and deposits                     | 1,120,616                 | 465,101               |
| Total current assets                              | Total current assets                              | 19,656,997                | 1,835,465             |
| Non-current assets                                | Non-current assets                                |                           |                       |
| Exploration and evaluation assets (note 5)        | Exploration and evaluation assets (note 5)        | 33,631,899                | 33,571,118            |
| Total non-current assets                          | Total non-current assets                          | 33,830,952                | 33,699,749            |
| Total assets                                      | Total assets                                      | $ 53,487,949              | $ 35,535,214          |
| LIABILITIES AND EQUITY                            | LIABILITIES AND EQUITY                            |                           |                       |
| Current liabilities                               | Current liabilities                               |                           |                       |
| Accounts payable and accrued liabilities (note 7) | Accounts payable and accrued liabilities (note 7) | $ 2,052,622               | $ 1,646,997           |
| Total current liabilities                         | Total current liabilities                         | 2,052,622                 | 1,646,997             |
| Equity                                            | Equity                                            |                           |                       |
| Share capital (note 8)                            | Share capital (note 8)                            | 118,133,902               | 89,990,953            |
"""
        out = _current_block_totals(table)
        self.assertEqual(out['total_current_assets'], 19656997.0)
        self.assertEqual(out['total_current_liabilities'], 2052622.0)
        self.assertEqual(out['sources']['total_current_assets'], 'labelled')
        self.assertEqual(out['total_assets'], 53487949.0)

    def test_an_empty_label_is_not_a_repeat(self):
        # 1911 Gold's unlabelled subtotal row: an empty label and an empty
        # first cell must not be read as a repeat and shift the amounts.
        self.assertEqual(_drop_repeated_label('', ['', ' 27,276 ']), ['', ' 27,276 '])


class CurrentTotalCheckTests(SimpleTestCase):
    """_check_current_totals: a figure the rest of the statement contradicts is
    dropped, because working capital goes on a public page where a wrong number
    is worse than the dash it replaces."""

    def metrics(self, **kw):
        out = {'cash': None, 'total_current_assets': None,
               'total_current_liabilities': None}
        out.update(kw)
        return out

    def blocks(self, **kw):
        out = {'total_assets': None, 'total_liabilities': None}
        out.update(kw)
        return out

    def test_current_assets_below_the_cash_they_include(self):
        out = self.metrics(cash=5000000.0, total_current_assets=200000.0)
        _check_current_totals(out, self.blocks(), 1)
        self.assertIsNone(out['total_current_assets'])

    def test_current_assets_above_total_assets(self):
        # Canstar's statement repeats the "Current assets" label, and reading
        # the repeat as another line item summed to $5,284,977 against total
        # assets of $2,647,574.
        out = self.metrics(cash=541127.0, total_current_assets=5284977.0)
        _check_current_totals(out, self.blocks(total_assets=2647574.0), 1)
        self.assertIsNone(out['total_current_assets'])

    def test_current_liabilities_above_total_liabilities(self):
        out = self.metrics(total_current_liabilities=9741117.0)
        _check_current_totals(out, self.blocks(total_liabilities=199547.0), 1)
        self.assertIsNone(out['total_current_liabilities'])

    def test_the_thousands_scale_is_applied_to_both_sides(self):
        # The metrics are in dollars, the grand totals in the table's own
        # units, so a statement in thousands must not fail its own check.
        out = self.metrics(cash=25427000.0, total_current_assets=27276000.0,
                           total_current_liabilities=13003000.0)
        _check_current_totals(out, self.blocks(total_assets=74410.0,
                                               total_liabilities=33297.0), 1000)
        self.assertEqual(out['total_current_assets'], 27276000.0)
        self.assertEqual(out['total_current_liabilities'], 13003000.0)

    def test_figures_the_statement_corroborates_survive(self):
        out = self.metrics(cash=1753931.0, total_current_assets=1824660.0,
                           total_current_liabilities=111453.0)
        _check_current_totals(out, self.blocks(total_assets=1824660.0), 1)
        self.assertEqual(out['total_current_assets'], 1824660.0)
        self.assertEqual(out['total_current_liabilities'], 111453.0)


class PublicInsiderViewTests(SimpleTestCase):
    """The report is anonymous and statically cached, so it publishes only
    the free-tier slice of the lists the insider endpoints gate."""

    def section(self):
        return {
            'buyers': [{'ticker': f'B{i}'} for i in range(8)],
            'sellers': [{'ticker': f'S{i}'} for i in range(4)],
            'cluster_buys': [{'names': ['Someone']} for _ in range(2)],
            'placements': [{'financing_id': 1}],
            'buy_value': 358599.7,
            'buyer_count': 24,
            'companies_active': 20,
        }

    def test_gated_lists_are_capped(self):
        out = public_insider_view(self.section())
        self.assertEqual(len(out['buyers']), FREE_PREVIEW_COUNT)
        self.assertEqual(len(out['sellers']), FREE_PREVIEW_COUNT)

    def test_lists_shorter_than_the_cap_are_untouched(self):
        out = public_insider_view(self.section())
        self.assertEqual(len(out['cluster_buys']), 2)
        self.assertEqual(len(out['placements']), 1)

    def test_withheld_counts_are_reported(self):
        out = public_insider_view(self.section())
        self.assertEqual(out['buyers_withheld'], 8 - FREE_PREVIEW_COUNT)
        self.assertEqual(out['sellers_withheld'], 4 - FREE_PREVIEW_COUNT)
        self.assertEqual(out['cluster_buys_withheld'], 0)

    def test_ungated_aggregates_survive(self):
        # These are not gated on /api/insiders/recent/, and the page needs
        # them to say how big the week was.
        out = public_insider_view(self.section())
        self.assertEqual(out['buy_value'], 358599.7)
        self.assertEqual(out['buyer_count'], 24)
        self.assertEqual(out['companies_active'], 20)

    def test_the_snapshot_is_not_mutated(self):
        original = self.section()
        public_insider_view(original)
        self.assertEqual(len(original['buyers']), 8)
        self.assertNotIn('buyers_withheld', original)

    def test_missing_and_empty_sections(self):
        self.assertIsNone(public_insider_view(None))
        self.assertEqual(public_insider_view({}), {})
        out = public_insider_view({'buyers': None})
        self.assertEqual(out['buyers'], [])
        self.assertEqual(out['buyers_withheld'], 0)


class IndexNarrativeTests(SimpleTestCase):
    """The JMI indexes reach the narrative prompt and the emailed report's
    introduction (core/reports/narrative.py, core/reports/render.py)."""

    ROW = {
        'code': 'jmi', 'name': 'JMI Junior Mining Index', 'level': 1042.5, 'wow_change_pct': 1.3,
        'since_base_pct': 4.25, 'members': 220, 'small_sample': False, 'is_new': True,
        'base_label': '1,000 on March 2, 2026',
        'best': {'name': 'Best Corp', 'ticker': 'BST', 'ret_pct': 40.0}, 'worst': None,
        'added': [], 'removed': ['Gone Corp'],
    }

    def test_digest_carries_the_indexes(self):
        from core.reports.narrative import _digest_for_prompt
        digest = _digest_for_prompt({'indexes': [self.ROW]})
        self.assertEqual(len(digest['jmi_indexes']), 1)
        ix = digest['jmi_indexes'][0]
        self.assertEqual(ix['name'], 'JMI Junior Mining Index')
        self.assertEqual(ix['wow_change_pct'], 1.3)
        self.assertTrue(ix['new_this_month'])
        self.assertEqual(ix['base'], '1,000 on March 2, 2026')
        self.assertEqual(ix['best_member']['ticker'], 'BST')
        self.assertIsNone(ix['worst_member'])
        self.assertEqual(ix['removed'], ['Gone Corp'])
        self.assertEqual(_digest_for_prompt({})['jmi_indexes'], [])

    def test_intro_only_while_new(self):
        from core.reports.render import _render_indexes_intro_html
        html = _render_indexes_intro_html([self.ROW])
        self.assertIn('New this month', html)
        self.assertIn('set to 1,000 on March 2, 2026', html)
        self.assertIn('set to 500 on April 1, 2027',
                      _render_indexes_intro_html([{**self.ROW, 'base_label': '500 on April 1, 2027'}]))
        self.assertEqual(_render_indexes_intro_html([{**self.ROW, 'is_new': False}]), '')
        self.assertEqual(_render_indexes_intro_html([]), '')
