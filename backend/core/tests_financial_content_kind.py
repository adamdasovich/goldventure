"""Jev as the tie-breaker of the financial finalize audit (2026-12-08,
core/financial_content_decisions.py): asked only when the audit reads the
other family than the row claims; a sure answer re-kinds the row, a release
or a deck is held, anything else leaves the flag. Jev is always mocked."""
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

import core.tasks  # noqa: F401  (core.tasks_financials alone is a circular import)
from core import financial_content_decisions as fcd
from core.models import Company, Document, DocumentChunk, DocumentProcessingJob, FinancialDocument
from core.tasks_financials import finalize_one, pipeline_config
from core.tests_fix_f1 import FILLER, FakeCollection, tier_one_like

MDA = [(0, '', "## MANAGEMENT'S DISCUSSION AND ANALYSIS FOR THE THREE MONTHS ENDED MARCH 31, 2026\n" + FILLER),
       (1, 'Results of Operations', '## Results of Operations\n' + FILLER),
       (2, 'Liquidity and Capital Resources', '## Liquidity and Capital Resources\n' + FILLER),
       (3, 'Off-Balance Sheet Arrangements', '## Off-Balance Sheet Arrangements\nNone.')]
ASSESS = 'core.financial_content_decisions.assess'


class DecideTests(SimpleTestCase):
    def test_rules(self):
        self.assertEqual(fcd.decide('interim_fs', ('mda', 0.98)).kind, 'interim_mda')
        self.assertEqual(fcd.decide('annual_mda', ('financial_statements', 0.93)).kind, 'annual_fs')
        self.assertEqual(fcd.decide('interim_fs', ('mda', 0.84)).action, '')
        self.assertEqual(fcd.decide('interim_fs', ('news_release', 0.99)).action, 'hold')
        self.assertEqual(fcd.decide('interim_fs', ('presentation', 0.90)).action, '')
        self.assertEqual(fcd.decide('annual_fs', ('aif_or_circular', 0.99)).action, '')
        self.assertEqual(fcd.decide('annual_fs', ('financial_statements', 0.99)).action, '')
        self.assertEqual(fcd.decide('annual_report', ('mda', 0.99)).action, '')
        self.assertEqual(fcd.decide('interim_fs', None).action, '')
        self.assertTrue(fcd.is_content_kinded([fcd.decide('interim_fs', ('mda', 0.98)).reason]))


class FinalizeTieBreakTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Domestic Metals Corp.', status='public', is_active=True,
                                              website='https://domesticmetals.com')

    def make(self, chunks, kind='interim_fs', url='https://domesticmetals.com/media/MDA-Q1-2026.pdf'):
        doc = Document.objects.create(company=self.company, title='upload', document_type='financial_stmt',
                                      file_url=url)
        DocumentChunk.objects.bulk_create([
            DocumentChunk(document=doc, chunk_index=i, section_title=t, text=x, token_count=100,
                          chroma_id=f'doc{doc.id}-{i}') for i, t, x in chunks])
        job = DocumentProcessingJob.objects.create(url=url, status='completed', document=doc,
                                                   document_type='financial_statement')
        return FinancialDocument.objects.create(
            company=self.company, document=doc, processing_job=job, doc_kind=kind, source_url=url,
            canonical_url=url, status='queued', fiscal_year=2026, fiscal_quarter=1,
            classification_reasons=['the link names only the statements'])

    def test_a_sure_reading_rekinds_and_clears_the_duplicate(self):
        statements = self.make(tier_one_like(), url='https://domesticmetals.com/media/FS-Q1-2026.pdf')
        finalize_one(statements, FakeCollection(), pipeline_config())
        fd = self.make(MDA)
        FinancialDocument.objects.filter(id__in=[statements.id, fd.id]).update(review_flags=['duplicate_period'],
                                                                              needs_review=True)
        fd.refresh_from_db()
        collection = FakeCollection()
        with patch(ASSESS, return_value=('mda', 0.98)) as ask:
            self.assertEqual(finalize_one(fd, collection, pipeline_config()), 'finalized')
        self.assertEqual(ask.call_count, 1)
        self.assertIn('Domestic Metals', ask.call_args[0][0])
        fd.refresh_from_db()
        statements.refresh_from_db()
        self.assertEqual(fd.doc_kind, 'interim_mda')
        self.assertTrue(fcd.is_content_kinded(fd.classification_reasons))
        self.assertNotIn('content_kind_mismatch', fd.review_flags)
        self.assertNotIn('duplicate_period', fd.review_flags)
        self.assertNotIn('duplicate_period', statements.review_flags)
        metas = [m for _, _, ms in collection.upserted for m in ms]
        self.assertTrue(metas and all(m['doc_kind'] == 'interim_mda' for m in metas))
        self.assertEqual(fd.document.document_type, 'mda')

    def test_an_unsure_reading_keeps_the_flag(self):
        fd = self.make(MDA)
        with patch(ASSESS, return_value=('mda', 0.84)):
            finalize_one(fd, FakeCollection(), pipeline_config())
        fd.refresh_from_db()
        self.assertEqual(fd.doc_kind, 'interim_fs')
        self.assertIn('content_kind_mismatch', fd.review_flags)

    def test_a_release_is_held(self):
        fd = self.make(MDA, url='https://adyton.com/ADY_Q1_2026_Financials_Filing_Announcement.pdf')
        with patch(ASSESS, return_value=('news_release', 0.99)):
            self.assertEqual(finalize_one(fd, FakeCollection(), pipeline_config()), 'held')
        fd.refresh_from_db()
        self.assertEqual(fd.status, 'rejected')
        self.assertIn('news release', fd.error_message)

    def test_jev_unavailable_or_failing_leaves_the_audit(self):
        fd = self.make(MDA)
        with patch(ASSESS, side_effect=RuntimeError('down')):
            self.assertEqual(finalize_one(fd, FakeCollection(), pipeline_config()), 'finalized')
        fd.refresh_from_db()
        self.assertEqual(fd.doc_kind, 'interim_fs')
        self.assertIn('content_kind_mismatch', fd.review_flags)

    def test_no_question_when_the_audit_agrees(self):
        fd = self.make(tier_one_like(), url='https://domesticmetals.com/media/FS-Q1-2026.pdf')
        with patch(ASSESS) as ask:
            self.assertEqual(finalize_one(fd, FakeCollection(), pipeline_config()), 'finalized')
        self.assertEqual(ask.call_count, 0)

    def test_the_catalogue_replay_keeps_a_rekind(self):
        from core.management.commands.reclassify_financial_documents import keeps_classification
        fd = self.make(MDA)
        with patch(ASSESS, return_value=('mda', 0.98)):
            finalize_one(fd, FakeCollection(), pipeline_config())
        fd.refresh_from_db()
        self.assertTrue(keeps_classification(fd))
