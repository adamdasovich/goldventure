"""
A change of year-end read from a transition cover (core/year_end_change.py):
the three phrasings, the sentences that must not read as one, and what
finalize's cover read does with it on the hunt state and the row.
"""
from datetime import date

from django.test import SimpleTestCase, TestCase

from core.models import Company, Document, DocumentChunk, FinancialDocument, FinancialHuntState
from core.tasks_financials import _learn_period_from_text
from core.year_end_change import apply_year_end_change, detect_year_end_change


class DetectTests(SimpleTestCase):
    def test_long_transition_period(self):
        c = detect_year_end_change("Consolidated Financial Statements for the fifteen months ended March 31, 2025 "
                                   "and the year ended December 31, 2023 (expressed in Canadian dollars)")
        self.assertEqual((c['month'], c['day'], c['previous_month'], c['previous_day'], c['changed_after'], c['how']),
                         (3, 31, 12, 31, date(2023, 12, 31), 'long_transition'))
        c = detect_year_end_change("MANAGEMENT'S DISCUSSION AND ANALYSIS For the 13-month period ended January 31, 2026")
        self.assertEqual((c['month'], c['day'], c['previous_month'], c['previous_day'], c['changed_after']),
                         (1, 31, 12, 31, date(2024, 12, 31)))
        c = detect_year_end_change("for the eighteen months ending June 30, 2025")
        self.assertEqual((c['previous_month'], c['previous_day'], c['changed_after']), (12, 31, date(2023, 12, 31)))

    def test_short_transition_period_with_the_comparative_year(self):
        # Tudor / Heliostar: March 31 -> December 31 after 2025-03-31.
        c = detect_year_end_change("Audited Consolidated Financial Statements for the nine months ended December 31, "
                                   "2025 and the year ended March 31, 2025", annual=True)
        self.assertEqual((c['month'], c['day'], c['previous_month'], c['previous_day'], c['changed_after'], c['how']),
                         (12, 31, 3, 31, date(2025, 3, 31), 'short_transition'))
        c = detect_year_end_change("for the three and nine months ended December 31, 2025 and for the twelve months "
                                   "ended March 31, 2025", annual=True)
        self.assertEqual((c['month'], c['previous_month'], c['changed_after']), (12, 3, date(2025, 3, 31)))

    def test_stated_change(self):
        # ATEX: September 30 -> December 31; the filing's period end dates the change.
        c = detect_year_end_change("Financial statements for the year ended December 31, 2025. During the year "
                                   "the Company changed its fiscal year end from September 30 to December 31.")
        self.assertEqual((c['month'], c['day'], c['previous_month'], c['previous_day'], c['changed_after'], c['how']),
                         (12, 31, 9, 30, date(2024, 9, 30), 'stated_change'))
        c = detect_year_end_change("Change of year-end date from December 31 to March 31, 2024. Statements as at "
                                   "March 31, 2024.")
        self.assertEqual((c['month'], c['previous_month'], c['changed_after']), (3, 12, date(2023, 12, 31)))

    def test_short_form_needs_corroboration(self):
        # An ordinary Q3 interim of a December year-end, phrased with the
        # comparative year: nine months apart, exactly like a transition.
        q3 = ("Condensed Interim Consolidated Financial Statements for the nine months ended September 30, "
              "2026 and the year ended December 31, 2025")
        self.assertIsNone(detect_year_end_change(q3))
        # Catalogued as an annual filing, or saying so itself, it reads.
        self.assertEqual(detect_year_end_change(q3, annual=True)['month'], 9)
        self.assertEqual(detect_year_end_change(q3 + " (transition period)")['changed_after'], date(2025, 12, 31))
        self.assertEqual(detect_year_end_change(
            q3 + ". The Company changed its fiscal year end from December 31 to September 30.")['how'],
            'short_transition')

    def test_ordinary_covers_are_not_a_change(self):
        for text in (
            "Condensed Interim Consolidated Financial Statements for the three and nine months ended December 31, 2025",
            "for the three and six months ended June 30, 2026 (unaudited)",
            "Consolidated Financial Statements for the years ended December 31, 2025 and 2024",
            # Nine months named with the same year-end's comparative: a normal Q3 comparative.
            "for the nine months ended December 31, 2025 and the year ended December 31, 2024",
            # Twelve months is a year, not a transition.
            "for the twelve months ended December 31, 2025 and the year ended December 31, 2024",
            # The two dates are not the stated length apart.
            "for the nine months ended December 31, 2025 and the year ended June 30, 2024",
            "",
        ):
            self.assertIsNone(detect_year_end_change(text, annual=True), text[:50])


class ApplyTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Tudor Gold', status='public', exchange='tsxv',
                                              ticker_symbol='TUD', is_active=True)
        self.state = FinancialHuntState.objects.create(company=self.company, fiscal_year_end_month=3,
                                                       fiscal_year_end_day=31)
        self.doc = Document.objects.create(company=self.company, title='FS', file_url='https://x.test/fs.pdf',
                                           document_type=Document.DOCUMENT_TYPES[0][0])
        self.fd = FinancialDocument.objects.create(
            company=self.company, document=self.doc, doc_kind='annual_fs', status='queued',
            source_url='https://x.test/fs.pdf', canonical_url='https://x.test/fs.pdf')

    def chunks(self, cover):
        DocumentChunk.objects.create(document=self.doc, chunk_index=0, text=cover, token_count=20)
        return [(0, '', cover)]

    def test_apply_records_the_change_with_a_note(self):
        change = detect_year_end_change("for the nine months ended December 31, 2025 and the year ended March 31, 2025",
                                        annual=True)
        self.assertEqual(apply_year_end_change(self.state, self.fd, change, today=date(2026, 10, 19)), 'applied')
        self.state.refresh_from_db()
        self.assertEqual((self.state.fiscal_year_end_month, self.state.fiscal_year_end_day), (12, 31))
        self.assertEqual((self.state.previous_fiscal_year_end_month, self.state.previous_fiscal_year_end_day), (3, 31))
        self.assertEqual(self.state.fiscal_year_end_changed_after, date(2025, 3, 31))
        self.assertIn('2026-10-19: year-end 12/31, 3/31 until 2025-03-31', self.state.notes)
        self.assertIn(f'document {self.doc.id}', self.state.notes)
        # The same change again is known, not re-applied.
        self.assertEqual(apply_year_end_change(self.state, self.fd, change), 'known')
        self.assertEqual(self.state.notes.count('year-end 12/31'), 1)
        # A later annual cover repeating the change dates it from its own
        # period; the recorded change is the same one, so nothing moves.
        later = detect_year_end_change("Financial statements for the year ended December 31, 2027. The Company "
                                       "changed its fiscal year end from March 31 to December 31.")
        self.assertEqual(later['changed_after'], date(2026, 3, 31))
        self.assertEqual(apply_year_end_change(self.state, self.fd, later), 'known')
        self.state.refresh_from_db()
        self.assertEqual(self.state.fiscal_year_end_changed_after, date(2025, 3, 31))

    def test_locked_year_end_is_not_changed(self):
        self.state.fiscal_year_end_locked = True
        self.state.save()
        change = detect_year_end_change("for the nine months ended December 31, 2025 and the year ended March 31, 2025",
                                        annual=True)
        self.assertEqual(apply_year_end_change(self.state, self.fd, change), 'locked')
        self.state.refresh_from_db()
        self.assertEqual((self.state.fiscal_year_end_month, self.state.previous_fiscal_year_end_month), (3, None))

    def test_finalize_cover_read_applies_flags_and_reads_the_period_on_the_new_calendar(self):
        chunks = self.chunks("Audited Consolidated Financial Statements for the nine months ended December 31, 2025 "
                             "and the year ended March 31, 2025 (expressed in Canadian dollars)")
        self.assertFalse(_learn_period_from_text(self.fd, chunks))
        self.fd.refresh_from_db()
        self.state.refresh_from_db()
        self.assertEqual((self.state.fiscal_year_end_month, self.state.previous_fiscal_year_end_month,
                          self.state.fiscal_year_end_changed_after), (12, 3, date(2025, 3, 31)))
        # December 31, 2025 is the new calendar's year-end: Q4 of fiscal 2025, an annual period.
        self.assertEqual((self.fd.period_end, self.fd.fiscal_quarter, self.fd.fiscal_year),
                         (date(2025, 12, 31), 4, 2025))
        self.assertIn('year_end_changed', self.fd.review_flags)
        self.assertTrue(self.fd.needs_review)
        # A second read of the same cover changes nothing and adds no flag twice.
        self.assertFalse(_learn_period_from_text(self.fd, chunks))
        self.fd.refresh_from_db()
        self.assertEqual(self.fd.review_flags.count('year_end_changed'), 1)

    def test_locked_year_end_flags_the_row_without_changing_the_state(self):
        self.state.fiscal_year_end_locked = True
        self.state.save()
        chunks = self.chunks("for the fifteen months ended March 31, 2025")
        _learn_period_from_text(self.fd, chunks)
        self.fd.refresh_from_db()
        self.state.refresh_from_db()
        self.assertIn('year_end_changed', self.fd.review_flags)
        self.assertEqual((self.state.fiscal_year_end_month, self.state.previous_fiscal_year_end_month), (3, None))

    def test_locked_year_end_keeps_the_rows_quarter_too(self):
        # Locked at December 31; an annual row whose cover reads like a
        # change to September 30. The state refuses it, and the period is
        # not forced to annual on the refused calendar: September 30 stays
        # Q3 of the December year, which the annual kind cannot have.
        self.state.fiscal_year_end_month, self.state.fiscal_year_end_day = 12, 31
        self.state.fiscal_year_end_locked = True
        self.state.save()
        chunks = self.chunks("Consolidated Financial Statements for the nine months ended September 30, 2026 "
                             "and the year ended December 31, 2025")
        self.assertTrue(_learn_period_from_text(self.fd, chunks))     # the quarter was refused
        self.fd.refresh_from_db()
        self.state.refresh_from_db()
        self.assertEqual((self.state.fiscal_year_end_month, self.state.previous_fiscal_year_end_month), (12, None))
        self.assertNotEqual(self.fd.fiscal_quarter, 4)
        self.assertIn('year_end_changed', self.fd.review_flags)

    def test_an_ordinary_cover_leaves_the_state_alone(self):
        chunks = self.chunks("Consolidated Financial Statements for the years ended March 31, 2026 and 2025")
        _learn_period_from_text(self.fd, chunks)
        self.fd.refresh_from_db()
        self.state.refresh_from_db()
        self.assertEqual((self.state.fiscal_year_end_month, self.state.previous_fiscal_year_end_month), (3, None))
        self.assertNotIn('year_end_changed', self.fd.review_flags)
        self.assertEqual(self.fd.period_end, date(2026, 3, 31))
