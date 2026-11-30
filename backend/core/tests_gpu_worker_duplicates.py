"""
The GPU worker's duplicate check (gpu_worker.GPUWorker.find_duplicate_document,
2026-11-24).

A technical report reached under a second address was stored again: 14 copies
of 13 reports were removed on 2026-11-24 (a SEDAR+ link and the company's PDF,
an upload and the company's PDF, www. and the bare host, two folders of one
site, a ?v= cache-buster). A new technical document with the chunk count and
opening chunk of one the company has is now attached to it and nothing is
stored. No database, no droplet.
"""

from contextlib import contextmanager
from datetime import datetime
from unittest import mock

from django.test import SimpleTestCase

import gpu_worker as gw

OPENING = ('<!-- image --> ## SLR 7 ## NI 43-101 Technical Report on the Preliminary Economic Assessment '
           '## Omai Gold Project, Guyana ## Omai Gold Mines Corp. Prepared by: SLR Consulting (Canada) Ltd. '
           'Effective Date: July 31, 2026 Signature Date: October 2, 2026 Qualified Persons: ...')


class FakeCursor:
    """Answers the duplicate query with `rows` and records every statement."""

    def __init__(self, rows=(), company_id=10):
        self.rows = list(rows)
        self.company_id = company_id
        self.executed = []
        self._last = None

    def execute(self, sql, params=None):
        self.executed.append((' '.join(sql.split()), params))
        self._last = sql

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return {'id': self.company_id}


class FakeDb:
    def __init__(self, cursor):
        self.cur = cursor

    @contextmanager
    def cursor(self):
        yield self.cur


def worker(cursor):
    w = object.__new__(gw.GPUWorker)
    w.db = FakeDb(cursor)
    w.processor = mock.Mock()
    return w


def job(document_type='ni43101', document_id=None):
    return gw.ProcessingJob(id=8507, document_id=document_id, document_type=document_type,
                            file_url='https://omaigoldmines.com/site/assets/files/5486/slr_omai_ni43-101_rev0.pdf',
                            company_id=None, company_name='Omai Gold Mines Corp.', status='pending',
                            created_at=datetime(2026, 10, 20), metadata={})


def chunks(n=197, opening=OPENING):
    return [{'text': opening, 'word_count': 50}] + [{'text': f'chunk {i}', 'word_count': 2} for i in range(1, n)]


class FindDuplicateTests(SimpleTestCase):
    def test_same_count_and_opening_is_the_document_on_file(self):
        cur = FakeCursor(rows=[{'id': 6393, 'text': OPENING.replace(' ## ', '\n## ')}])
        self.assertEqual(worker(cur).find_duplicate_document(cur, 10, 'ni43101', chunks()), 6393)
        sql, params = cur.executed[0]
        self.assertIn('count(*)', sql)
        self.assertEqual(params[0], 10)
        self.assertEqual(params[2], 197)          # only documents with as many chunks are asked for

    def test_another_opening_is_another_document(self):
        cur = FakeCursor(rows=[{'id': 6393, 'text': OPENING.replace('July 31, 2026', 'March 1, 2025')}])
        self.assertIsNone(worker(cur).find_duplicate_document(cur, 10, 'ni43101', chunks()))

    def test_a_deck_or_a_filing_is_never_matched(self):
        # A deck or a statement updated with new figures can keep its cover and length.
        cur = FakeCursor(rows=[{'id': 6393, 'text': OPENING}])
        for kind in ('presentation', 'financial_stmt', 'mda', 'fact_sheet', 'news_release'):
            self.assertIsNone(worker(cur).find_duplicate_document(cur, 10, kind, chunks()), kind)
        self.assertEqual(cur.executed, [])

    def test_an_image_only_opening_says_nothing(self):
        opening = '<!-- image --> <!-- image --> Figure 1'
        cur = FakeCursor(rows=[{'id': 6393, 'text': opening}])
        self.assertIsNone(worker(cur).find_duplicate_document(cur, 10, 'ni43101', chunks(opening=opening)))
        self.assertEqual(cur.executed, [])


class AttachTests(SimpleTestCase):
    def test_a_duplicate_job_is_pointed_at_the_document_on_file(self):
        cur = FakeCursor(rows=[{'id': 6393, 'text': OPENING}])
        w = worker(cur)
        with mock.patch.object(gw.GPUWorker, '_resolve_company_id', return_value=10):
            self.assertEqual(w.attach_to_duplicate(job(), chunks()), 6393)
        sql, params = cur.executed[-1]
        self.assertTrue(sql.startswith('UPDATE document_processing_jobs SET document_id'))
        self.assertEqual(params, (6393, 8507))

    def test_reprocessing_a_document_on_file_is_not_checked(self):
        cur = FakeCursor(rows=[{'id': 6393, 'text': OPENING}])
        self.assertIsNone(worker(cur).attach_to_duplicate(job(document_id=6393), chunks()))
        self.assertEqual(cur.executed, [])

    def test_a_financial_filing_is_not_checked(self):
        cur = FakeCursor(rows=[{'id': 6393, 'text': OPENING}])
        self.assertIsNone(worker(cur).attach_to_duplicate(job(document_type='financial_statement'), chunks()))
        self.assertEqual(cur.executed, [])

    def test_no_match_stores_as_before(self):
        cur = FakeCursor(rows=[])
        with mock.patch.object(gw.GPUWorker, '_resolve_company_id', return_value=10):
            self.assertIsNone(worker(cur).attach_to_duplicate(job(), chunks()))
        self.assertFalse(any(s.startswith('UPDATE') for s, _ in cur.executed))


class ProcessJobTests(SimpleTestCase):
    def run_job(self, duplicate):
        w = worker(FakeCursor())
        w.processor.download_document.return_value = ('/tmp/report.pdf', None)
        w.processor.extract_text.return_value = ('text ' * 1000, 120, None)
        w.processor.chunk_text.return_value = chunks()
        with mock.patch.object(gw.GPUWorker, 'update_job_status'), \
                mock.patch.object(gw.GPUWorker, 'attach_to_duplicate', return_value=duplicate), \
                mock.patch.object(gw.GPUWorker, 'store_chunks', return_value=197) as store:
            return w.process_job(job()), store

    def test_a_duplicate_stores_nothing(self):
        result, store = self.run_job(6393)
        store.assert_not_called()
        self.assertTrue(result.success)
        self.assertEqual((result.chunks_created, result.duplicate_of), (0, 6393))

    def test_a_new_report_is_stored(self):
        result, store = self.run_job(None)
        store.assert_called_once()
        self.assertEqual((result.chunks_created, result.duplicate_of), (197, None))

    def test_the_job_says_which_document_it_holds(self):
        cur = FakeCursor()
        worker(cur).update_job_status(8507, 'completed', result=gw.ProcessingResult(
            success=True, chunks_created=0, processing_time_seconds=95.0, duplicate_of=6393))
        sql, params = cur.executed[0]
        self.assertIn('progress_message = %s', sql)
        self.assertIn('document 6393', params[3])


class UrlAllowlistTests(SimpleTestCase):
    """2026-11-30: Mundoro's deck on Ploy's CDN (job 9455) was refused."""

    def test_ploys_cdn_is_allowed_and_a_lookalike_is_not(self):
        deck = ('https://cdn.ploy.ai/612024aa-4b20-4c3d-8d60-f26a06724fd8/user/'
                '54a9d7e5-mundoro-corporate-presentation-november-2026.pdf')
        self.assertEqual(gw.is_url_allowed(deck, resolve_dns=False)[0], True)
        self.assertEqual(gw.is_url_allowed('https://cdn.ploy.ai.evil.test/x.pdf', resolve_dns=False)[0], False)
        self.assertEqual(gw.is_url_allowed('https://evilcdn.ploy.ai/x.pdf', resolve_dns=False)[0], False)
