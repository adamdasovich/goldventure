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


class RelabelRecheckTests(TestCase):
    """A person's relabel recomputes content_kind_mismatch from the content
    audit under the new kind (2026-12-09): Domestic Metals FD9040 / FD9042,
    MD&As relabelled from statements on 2026-12-08, kept the flag though the
    audit read no mismatch any more."""

    setUp = FinalizeTieBreakTests.setUp
    make = FinalizeTieBreakTests.make
    n = 0

    def processed(self, chunks, kind, flags, reviewed=()):
        self.n += 1
        fd = self.make(chunks, kind=kind, url=f'https://domesticmetals.com/media/MDA-{self.n}.pdf')
        FinancialDocument.objects.filter(id=fd.id).update(
            status='processed', review_flags=list(flags), reviewed_flags=list(reviewed), needs_review=False)
        fd.refresh_from_db()
        return fd

    def test_the_flag_follows_the_audit(self):
        from core.management.commands.reclassify_financial_documents import recheck_content_kind
        relabelled = self.processed(MDA, 'interim_mda', ['content_kind_mismatch'], ['content_kind_mismatch'])
        self.assertTrue(recheck_content_kind(relabelled))
        self.assertEqual((relabelled.review_flags, relabelled.needs_review), ([], False))
        wrong = self.processed(MDA, 'interim_fs', [])
        self.assertTrue(recheck_content_kind(wrong))
        self.assertEqual((wrong.review_flags, wrong.needs_review), (['content_kind_mismatch'], True))
        self.assertFalse(recheck_content_kind(wrong))

    def test_apply_financial_decisions_rechecks_a_relabel(self):
        import json
        import tempfile
        from io import StringIO
        from pathlib import Path

        from django.core.management import call_command

        fd = self.processed(MDA, 'interim_fs', ['content_kind_mismatch'])
        decisions = {'rows': [{'id': fd.id, 'company': 'Domestic', 'action': 'relabel',
                               'fields': {'doc_kind': 'interim_mda'}, 'reviewed': ['content_kind_mismatch'],
                               'why': "the 'Download FS' button serves the MD&A"}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'decisions.json'
            path.write_text(json.dumps(decisions), encoding='utf-8')
            with (
                patch('core.management.commands.reclassify_financial_documents.backup_dir', return_value=Path(tmp)),
                patch('core.tasks_financials._chroma_collection', return_value=FakeCollection()),
                patch('core.management.commands.apply_financial_decisions.reindex_financial'),
            ):
                call_command('apply_financial_decisions', str(path), '--apply', stdout=StringIO())
        fd.refresh_from_db()
        self.assertEqual(fd.doc_kind, 'interim_mda')
        self.assertNotIn('content_kind_mismatch', fd.review_flags)


class CoverPeriodConflictTests(TestCase):
    """A cover naming a period the row's kind cannot have is its own flag
    since 2026-12-11 (cover_period_conflict); it raised content_kind_mismatch,
    which the review queue describes as a text of the other family."""

    setUp = FinalizeTieBreakTests.setUp
    make = FinalizeTieBreakTests.make
    processed = RelabelRecheckTests.processed
    n = 0

    def annual_statements(self):
        chunks = tier_one_like()
        chunks[0] = (0, 'TIER ONE SILVER', '## TIER ONE SILVER\nConsolidated Financial Statements\n'
                                           'For the years ended December 31, 2025 and 2024')
        return chunks

    def test_an_annual_cover_on_an_interim_row(self):
        fd = self.make(self.annual_statements(), url='https://domesticmetals.com/media/FS-Q1-2026.pdf')
        with patch(ASSESS) as ask:
            self.assertEqual(finalize_one(fd, FakeCollection(), pipeline_config()), 'finalized')
        self.assertEqual(ask.call_count, 0)
        fd.refresh_from_db()
        self.assertIn('cover_period_conflict', fd.review_flags)
        self.assertNotIn('content_kind_mismatch', fd.review_flags)
        self.assertTrue(fd.needs_review)
        self.assertEqual(fd.fiscal_quarter, 1)

    def test_a_cover_that_fits_raises_nothing(self):
        fd = self.make(self.annual_statements(), kind='annual_fs',
                       url='https://domesticmetals.com/media/FS-2025.pdf')
        finalize_one(fd, FakeCollection(), pipeline_config())
        fd.refresh_from_db()
        self.assertNotIn('cover_period_conflict', fd.review_flags)
        self.assertNotIn('content_kind_mismatch', fd.review_flags)

    def test_a_persons_relabel_clears_it(self):
        from core.management.commands.reclassify_financial_documents import recheck_content_kind
        fd = self.processed(self.annual_statements(), 'interim_fs', ['cover_period_conflict'])
        self.assertTrue(recheck_content_kind(fd))
        self.assertNotIn('cover_period_conflict', fd.review_flags)

    def test_the_section_relabel_keeps_it_and_recomputes_the_audit_flag(self):
        from core.management.commands.relabel_financial_sections import relabel_plan
        fd = self.processed(self.annual_statements(), 'interim_fs', ['cover_period_conflict', 'content_kind_mismatch'])
        chunks = list(DocumentChunk.objects.filter(document_id=fd.document_id).order_by('chunk_index')
                      .values_list('chunk_index', 'section_title', 'text'))
        _ranges, flags = relabel_plan(fd, chunks)
        self.assertIn('cover_period_conflict', flags)
        self.assertNotIn('content_kind_mismatch', flags)
