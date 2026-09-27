"""
Unit tests for the weekly industry report's pure functions.

Covers the balance-sheet row parser behind the report's Financial filings
section (core/reports/financial_filings.py) and the gate that keeps the
public report from publishing more insider rows than the free tier sees
(core/reports/insider_activity.py). Nothing here needs a database;
everything is SimpleTestCase.

Every balance-sheet row below is copied from a filing the pipeline has
actually processed, not invented. The note-column rows are the two that
shipped wrong figures to a public page on 2026-09-27: APGO published cash
of $5 against $56,390,654 held, and BSK $14 against $984,285, because the
note reference in its own column parsed as the amount.

Run on the server (the local venv is broken as of 2026-09-16):
    cd /var/www/goldventure/backend && source venv/bin/activate
    python manage.py test core.tests_weekly_report
"""

from django.test import SimpleTestCase

from core.entitlements import FREE_PREVIEW_COUNT
from core.reports.financial_filings import _first_number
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
