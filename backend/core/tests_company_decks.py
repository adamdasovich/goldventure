"""Decks, fact sheets and circulars for Socrates (2026-11-30): the deck
refresh (core/company_decks.py), company_web_read reading a PDF, and the
documents tools' presentation and circular kinds."""

from datetime import date, timedelta
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from core import company_decks as decks


class ClassifierTests(SimpleTestCase):
    def test_deck_and_fact_sheet_links(self):
        self.assertEqual(decks.deck_type('Corporate Presentation'), 'presentation')
        self.assertEqual(decks.deck_type('', 'https://x.com/_resources/presentations/028-1911%20Gold-Corp%20Presentation.pdf'),
                         'presentation')
        self.assertEqual(decks.deck_type('Download', 'https://x.com/_resources/factsheets/1911Gold-Factsheet.pdf'),
                         'fact_sheet')
        self.assertEqual(decks.deck_type('Fact Sheet'), 'fact_sheet')
        self.assertEqual(decks.deck_type('PEA Webinar Presentation'), 'presentation')

    def test_reports_filings_and_circulars_are_not_decks(self):
        for text in ('NI 43-101 Technical Report presentation', 'Q3 2026 MD&A', 'Management Information Circular',
                     'Form of Proxy', 'News Release', 'Financial Statements Q2'):
            self.assertIsNone(decks.deck_type(text), text)

    def test_one_address_whatever_its_cache_buster_and_www(self):
        a = 'https://www.1911gold.com/_resources/presentations/corporate-presentation.pdf?v=123005'
        b = 'https://1911gold.com/_resources/presentations/corporate-presentation.pdf?v=083102'
        self.assertEqual(decks.identity(a), decks.identity(b))
        self.assertNotEqual(decks.identity(a), decks.identity('https://1911gold.com/_resources/presentations/other.pdf'))

    def test_ranking_recent_year_then_corporate_then_site_order(self):
        y = timezone.localdate().year
        cands = [
            {'url': 'https://x.com/agm-presentation.pdf', 'title': 'AGM Presentation', 'position': 0},
            {'url': 'https://x.com/corporate-presentation.pdf', 'title': 'Corporate Presentation', 'position': 1},
            {'url': f'https://x.com/wp-content/uploads/{y - 1}/03/deck.pdf', 'title': 'Presentation', 'position': 2},
            {'url': f'https://x.com/wp-content/uploads/{y}/10/webinar.pdf', 'title': 'Webinar Presentation', 'position': 3},
            # E3 Lithium, 2026-11-30: an old year counts for nothing.
            {'url': 'https://x.com/investor-day-presentation.pdf', 'title': f'Investor Day {y - 3}', 'position': 4},
        ]
        order = [c['url'].rsplit('/', 1)[-1] for c in decks.rank_candidates(cands)]
        # "Investor" counts as a corporate deck, so the old investor day sits
        # above the AGM deck but below the current corporate one.
        self.assertEqual(order, ['webinar.pdf', 'deck.pdf', 'corporate-presentation.pdf',
                                 'investor-day-presentation.pdf', 'agm-presentation.pdf'])

    def test_a_deck_is_dated_by_its_name_when_the_cover_reads_an_older_date(self):
        # Dry run of 2026-11-30: the cover reader took a date from the cautionary text.
        fireweed = 'https://x.com/wp-content/uploads/2026/11/2026-11-12-FWZ-Corporate-Presentation.pdf'
        self.assertEqual(decks.deck_date('Corporate Presentation Download Here', fireweed,
                                         ['Corporate Presentation', 'dated May 9, 2017']), date(2026, 11, 12))
        self.assertEqual(decks.name_date('View Corporation Presentation',
                                         'https://x.com/wp-content/uploads/2026/11/WLF-Nov24-2026-CanoeRockland.pdf'),
                         date(2026, 11, 24))
        self.assertEqual(decks.name_date('', 'https://x.com/699/lara_exploration_corporate_presentation_october_2026.pdf'),
                         date(2026, 10, 1))
        self.assertEqual(decks.deck_date('Corporate Presentation', 'https://x.com/deck.pdf',
                                         ['CORPORATE PRESENTATION SEPTEMBER 2026']), date(2026, 9, 1))
        self.assertIsNone(decks.deck_date('Download', 'https://x.com/deck.pdf', ['']))

    def test_financials_on_a_deck_page_are_not_a_deck(self):
        self.assertIsNone(decks.deck_type('Financials', 'https://x.com/2026/02/20180630_FireFox_Gold_Corp_FS_SEDAR.pdf'))
        self.assertIsNone(decks.deck_type('MDA', 'https://x.com/20180630_FireFox_Silverstone_Resources_Corp_MDA_SEDAR.pdf'))
        self.assertIsNone(decks.deck_type('Presentation', 'https://x.com/SLR_20260827_Galway_ClarenceStream_MRE_NI43-101_Rev1.pdf'))

    def test_a_file_named_before_last_year_or_too_long_is_not_fetched(self):
        y = timezone.localdate().year
        company = mock.Mock(use_egress_proxy=False)
        company.name = 'Gold Co'
        cands = [
            {'url': f'https://x.com/Mines-California-Sept{y - 2}.pdf', 'title': 'Mines', 'type': 'presentation', 'position': 0},
            {'url': 'https://x.com/' + 'a' * 500 + '.pdf', 'title': 'Fact Sheet', 'type': 'fact_sheet', 'position': 1},
        ]
        fetch = mock.Mock()
        decisions, notes = decks.decide(company, cands, fetch=fetch)
        fetch.assert_not_called()
        self.assertEqual(decisions, [])
        self.assertTrue(any('too old' in n for n in notes) and any('500 characters' in n for n in notes))

    def test_pdf_text_of_something_that_is_not_a_pdf_is_empty(self):
        self.assertEqual(decks.pdf_pages(b'<html>not a pdf</html>'), ([], 0))
        self.assertEqual(decks.pages_text(['Cover', '', 'Third']), '[Page 1]\nCover\n\n[Page 3]\nThird')


HOME = b"""<html><body>
<a href="/investors/presentations/">Presentations</a>
<a href="/about/">About</a>
<a href="/_resources/factsheets/Gold-Factsheet.pdf?v=1">Fact Sheet</a>
<a href="https://elsewhere.test/presentations/">Off site</a>
</body></html>"""
DECK_PAGE = b"""<html><body>
<a href="/_resources/presentations/028-Gold-Corp%20Presentation.pdf">October 2026 Corporate Presentation</a>
<a href="/_resources/presentations/PEA-Webinar-Presentation.pdf">PEA Webinar Presentation</a>
<a href="/_resources/reports/NI-43-101-Technical-Report.pdf">NI 43-101 Technical Report</a>
</body></html>"""


class FinderTests(SimpleTestCase):
    def test_reads_the_home_page_then_the_presentations_page_it_links(self):
        company = mock.Mock(website='https://www.goldco.test', use_egress_proxy=False)
        company.name = 'Gold Co'
        pages = {'https://www.goldco.test/': HOME, 'https://www.goldco.test/investors/presentations/': DECK_PAGE}

        def fetch(url, proxy_url=''):
            if url not in pages:
                raise OSError('404')
            return url, 'text/html', pages[url]

        cands, read = decks.find_deck_links(company, fetch=fetch, pause=0)
        self.assertEqual(read[:2], ['https://www.goldco.test/', 'https://www.goldco.test/investors/presentations/'])
        self.assertNotIn('https://elsewhere.test/presentations/', read)
        kinds = [(c['type'], c['url'].rsplit('/', 1)[-1]) for c in cands]
        self.assertEqual(kinds, [('fact_sheet', 'Gold-Factsheet.pdf?v=1'),
                                 ('presentation', '028-Gold-Corp%20Presentation.pdf'),
                                 ('presentation', 'PEA-Webinar-Presentation.pdf')])
        best = decks.rank_candidates([c for c in cands if c['type'] == 'presentation'])[0]
        self.assertIn('028-Gold-Corp', best['url'])


ASTON_PAGE = b"""<html><body>
<a href="https://wp-aston.s3.ca-central-1.amazonaws.com/media/2026/02/Aston-Bay-Corpdeck_Jan2026_reduced.pdf">Aston Bay Corpdeck_Jan2026_reduced</a>
<a href="https://www.goldco.test/files/2025-10.pdf">Download</a>
<a href="https://www.goldco.test/files/AR-2025.pdf">Annual Report 2025</a>
</body></html>"""


class FinderOnDeckPagesTests(SimpleTestCase):
    """Aston Bay, 2026-11-30: its deck link on file is its presentations page,
    and the deck there is called a 'Corpdeck'."""

    def company(self):
        company = mock.Mock(website='https://www.goldco.test', use_egress_proxy=False)
        company.name = 'Gold Co'
        return company

    def test_a_pdf_on_a_deck_page_is_a_deck_unless_it_says_otherwise(self):
        self.assertEqual(decks.deck_type('Aston Bay Corpdeck_Jan2026_reduced'), 'presentation')
        pages = {'https://www.goldco.test/investors/presentations/': ASTON_PAGE}

        def fetch(url, proxy_url=''):
            if url not in pages:
                raise OSError('404')
            return url, 'text/html', pages[url]

        cands, read = decks.find_deck_links(self.company(), fetch=fetch, pause=0,
                                            start_pages=['https://www.goldco.test/investors/presentations/'])
        self.assertEqual(read[0], 'https://www.goldco.test/investors/presentations/')
        self.assertEqual([(c['type'], c['url'].rsplit('/', 1)[-1]) for c in cands],
                         [('presentation', 'Aston-Bay-Corpdeck_Jan2026_reduced.pdf'), ('presentation', '2025-10.pdf')])

    def test_a_page_link_on_file_that_answers_with_a_pdf_is_a_candidate(self):
        def fetch(url, proxy_url=''):
            if url == 'https://www.goldco.test/download?file=deck':
                return url, 'application/pdf', b'%PDF-1.7 ...'
            raise OSError('404')

        cands, _read = decks.find_deck_links(self.company(), fetch=fetch, pause=0,
                                             start_pages=['https://www.goldco.test/download?file=deck'])
        self.assertEqual([(c['type'], c['url']) for c in cands],
                         [('presentation', 'https://www.goldco.test/download?file=deck')])


def _company(name='Deck Gold', website='https://www.deckgold.test'):
    from core.models import Company
    return Company.objects.create(name=name, ticker_symbol=name[:3].upper(), exchange='tsxv', is_active=True,
                                  status='public', website=website)


def _deck(company, url, dated=None, days_old=0, chunks=0, doc_type='presentation'):
    from core.models import Document, DocumentChunk
    d = Document.objects.create(company=company, title=url.rsplit('/', 1)[-1], document_type=doc_type,
                                file_url=url, document_date=dated)
    if days_old:
        Document.objects.filter(id=d.id).update(created_at=timezone.now() - timedelta(days=days_old))
        d.refresh_from_db()
    for i in range(chunks):
        DocumentChunk.objects.create(document=d, chunk_index=i, text=f'slide {i}', token_count=2)
    return d


URL = 'https://www.deckgold.test/_resources/presentations/corporate-presentation.pdf?v=123005'


class AssessApplyTests(TestCase):
    def setUp(self):
        self.c = _company()

    def assess(self, body=b'%PDF-1.7 deck', cover=None):
        texts = [f'Corporate Presentation {cover}' if cover else 'Corporate Presentation']
        with mock.patch.object(decks, 'pdf_pages', return_value=(texts, 30)):
            return decks.assess(self.c, 'presentation', URL, 'Corporate Presentation', body)

    def test_a_deck_not_on_file_is_new_and_apply_queues_it_once(self):
        from core.models import CompanyDocument, DocumentProcessingJob
        d = self.assess(cover='October 2026')
        self.assertEqual(d['action'], 'new')
        self.assertEqual(d['cover_date'], '2026-10-01')
        job_id = decks.apply(self.c, d)
        job = DocumentProcessingJob.objects.get(id=job_id)
        self.assertEqual((job.url, job.document_type, job.status, job.company_name),
                         (URL, 'presentation', 'pending', 'Deck Gold'))
        row = CompanyDocument.objects.get(company=self.c)
        self.assertEqual((row.content_sha256, row.year, row.is_latest), (d['sha256'], 2026, True))
        self.assertIsNone(decks.apply(self.c, d))   # the job is still pending
        self.assertEqual(self.assess(cover='October 2026')['action'], 'queued_already')

    def test_the_same_file_again_is_unchanged_and_queues_nothing(self):
        from core.models import DocumentProcessingJob
        _deck(self.c, URL.replace('123005', '083102'), dated=date(2026, 8, 1), chunks=3)
        first = self.assess(cover='October 2026')
        self.assertEqual(first['action'], 'changed')        # no hash yet: the cover is after the copy
        decks.apply(self.c, first)
        DocumentProcessingJob.objects.update(status='completed')
        again = self.assess(cover='October 2026')
        self.assertEqual(again['action'], 'unchanged')
        self.assertIsNone(decks.apply(self.c, again))
        self.assertEqual(DocumentProcessingJob.objects.count(), 1)

    def test_another_file_at_a_recorded_address_is_changed(self):
        from core.models import CompanyDocument
        _deck(self.c, URL, dated=date(2026, 8, 1), chunks=3)
        CompanyDocument.objects.create(company=self.c, document_type='presentation', source_url=URL,
                                       title='Corporate Presentation', content_sha256='0' * 64)
        self.assertEqual(self.assess()['action'], 'changed')

    def test_before_the_hash_by_cover_date_else_by_age(self):
        doc = _deck(self.c, URL, dated=date(2026, 8, 7), chunks=3)
        self.assertEqual(self.assess(cover='August 2026')['action'], 'unchanged')    # same month
        self.assertEqual(self.assess(cover='October 2026')['action'], 'changed')
        from core.models import Document
        Document.objects.filter(id=doc.id).update(document_date=None)
        self.assertEqual(self.assess()['action'], 'unchanged')                        # processed today
        Document.objects.filter(id=doc.id).update(created_at=timezone.now() - timedelta(days=decks.STALE_DAYS + 1))
        self.assertEqual(self.assess()['action'], 'changed')

    def test_the_row_takes_the_year_of_the_decks_name_not_a_misread_cover(self):
        from core.models import CompanyDocument
        url = 'https://www.deckgold.test/files/2026-11-12-Corporate-Presentation.pdf'
        with mock.patch.object(decks, 'pdf_pages', return_value=(['Presentation', 'May 9, 2017'], 30)):
            d = decks.assess(self.c, 'presentation', url, 'Corporate Presentation', b'%PDF-1.7 x')
        self.assertEqual((d['cover_date'], d['deck_date']), ('2017-05-09', '2026-11-12'))
        decks.apply(self.c, d)
        self.assertEqual(CompanyDocument.objects.get(source_url=url).year, 2026)

    def test_a_cancelled_address_is_not_queued_again(self):
        from core.models import DocumentProcessingJob
        DocumentProcessingJob.objects.create(url=URL, document_type='presentation', company_name='Deck Gold',
                                             status='cancelled', error_message='not a deck')
        self.assertEqual(self.assess()['action'], 'cancelled_before')

    def test_the_profile_header_takes_the_new_row_but_not_over_an_editors_link(self):
        from core.models import CompanyDocument
        CompanyDocument.objects.create(company=self.c, document_type='presentation', year=2025,
                                       source_url='https://www.deckgold.test/old-deck.pdf', title='Old')
        decks.apply(self.c, self.assess(cover='October 2026'))
        self.assertEqual(decks.current_links(self.c)['presentation'].source_url, URL)
        CompanyDocument.objects.create(company=self.c, document_type='presentation', source_url='https://www.deckgold.test/chosen.pdf',
                                       title='Chosen', publication_date=date(2026, 9, 1), year=2026)
        self.assertEqual(decks.current_links(self.c)['presentation'].source_url, 'https://www.deckgold.test/chosen.pdf')

    def test_refresh_from_crawl_skips_reports_and_applies_the_best_deck(self):
        from core.models import DocumentProcessingJob
        docs = [
            {'url': 'https://www.deckgold.test/files/NI-43-101-presentation.pdf', 'title': 'NI 43-101 presentation',
             'document_type': 'presentation'},
            {'url': URL, 'title': 'Corporate Presentation', 'document_type': 'presentation'},
        ]
        fetched = []

        def fetch(url, pdf_max_bytes=None, proxy_url=''):
            fetched.append(url)
            return url, 'application/pdf', b'%PDF-1.7 deck'

        with mock.patch.object(decks, 'pdf_pages', return_value=(['Corporate Presentation'], 30)):
            out = decks.refresh_from_crawl(self.c, docs, apply_changes=True, fetch=fetch)
            dry = decks.refresh_from_crawl(self.c, docs, apply_changes=False, fetch=fetch)
        self.assertEqual(fetched, [URL, URL])
        self.assertEqual([(d['type'], d['action']) for d in out], [('presentation', 'new')])
        self.assertTrue(out[0]['job_id'])
        self.assertEqual(dry[0]['action'], 'queued_already')
        self.assertEqual(DocumentProcessingJob.objects.count(), 1)


class CompanyWebReadPdfTests(TestCase):
    def setUp(self):
        cache.clear()
        self.c = _company()

    def read(self, page):
        from mcp_servers.site_tools import SiteToolsServer
        return SiteToolsServer()._company_web_read(company='Deck Gold', page=page)

    def test_a_pdf_is_read_page_by_page_with_the_copy_on_file(self):
        stored = _deck(self.c, URL.replace('123005', '083102'), dated=date(2026, 8, 1), chunks=3)
        with mock.patch('core.financing_extraction.fetch_page',
                        return_value=(URL, 'application/pdf', b'%PDF-1.7')) as fetch, \
                mock.patch.object(decks, 'pdf_pages', return_value=(['True North mill', 'Rice Lake district'], 2)):
            out = self.read(URL)
        self.assertEqual(fetch.call_args.kwargs.get('pdf_max_bytes'), 25 * 1024 * 1024)
        self.assertTrue(out['found'])
        self.assertTrue(out['is_pdf'])
        self.assertIn('[Page 2]\nRice Lake district', out['text'])
        self.assertEqual(out['stored_copy']['document_id'], stored.id)

    def test_a_pdf_with_no_text_says_so_and_points_at_the_copy(self):
        stored = _deck(self.c, URL, chunks=3)
        with mock.patch('core.financing_extraction.fetch_page', return_value=(URL, 'application/pdf', b'%PDF-1.7')), \
                mock.patch.object(decks, 'pdf_pages', return_value=([''], 1)):
            out = self.read(URL)
        self.assertFalse(out['found'])
        self.assertEqual(out['stored_document_id'], stored.id)
        self.assertIn('no text layer', out['error'])


class DocumentToolTests(TestCase):
    def setUp(self):
        from core.models import CircularSection, CompanyDocument, InformationCircular
        self.c = _company()
        self.old = _deck(self.c, 'https://www.deckgold.test/old.pdf', dated=date(2026, 3, 1), chunks=2)
        self.new = _deck(self.c, URL, dated=date(2026, 10, 7), chunks=4)
        self.fact_sheet = _deck(self.c, 'https://www.deckgold.test/fs.pdf', dated=date(2026, 9, 1), chunks=1,
                                doc_type='fact_sheet')
        CompanyDocument.objects.create(company=self.c, document_type='presentation', source_url=URL, title='Deck')
        doc = _deck(self.c, 'https://www.deckgold.test/circ-2026.pdf', dated=date(2026, 6, 18), chunks=6,
                    doc_type='info_circular')
        self.circ = InformationCircular.objects.create(
            company=self.c, document=doc, status='processed', meeting_year=2026, meeting_date=date(2026, 6, 18),
            circular_kind='annual', source_url=doc.file_url, canonical_url=doc.file_url)
        InformationCircular.objects.create(company=self.c, meeting_year=2025, source_url='https://www.deckgold.test/c25.pdf',
                                           canonical_url='https://www.deckgold.test/c25.pdf')
        InformationCircular.objects.create(company=self.c, meeting_year=2024, status='rejected',
                                           source_url='https://www.deckgold.test/proxy.pdf',
                                           canonical_url='https://www.deckgold.test/proxy.pdf')
        CircularSection.objects.create(circular=self.circ, section_type='voting', first_chunk_index=0, last_chunk_index=2)
        CircularSection.objects.create(circular=self.circ, section_type='exec_comp', first_chunk_index=3, last_chunk_index=5)
        self.doc = doc

    def tool(self, name, **params):
        from mcp_servers.socrates_tools import SocratesToolsServer
        return SocratesToolsServer().execute_tool(name, params)

    def test_documents_list_has_decks_newest_first_and_circulars_by_meeting(self):
        out = self.tool('documents_list', company='Deck Gold', kind='all')
        decks_out = out['presentation']
        self.assertEqual([r['document_id'] for r in decks_out['results']],
                         [self.new.id, self.fact_sheet.id, self.old.id])
        self.assertEqual(decks_out['current_links'][0]['stored_document_id'], self.new.id)
        circ = out['circular']
        self.assertEqual(circ['total'], 2)                                   # the rejected link is not one
        self.assertEqual(circ['results'][0]['document_id'], self.doc.id)
        self.assertIsNone(circ['results'][1]['document_id'])                 # catalogued, not processed
        self.assertNotIn(self.doc.id, [r['document_id'] for r in out['technical'].get('results', [])])

    def test_the_dossier_names_the_latest_deck_and_circular(self):
        docs = self.tool('company_dossier', company='Deck Gold')['documents']
        self.assertEqual(docs['latest_presentations'][0]['document_id'], self.new.id)
        self.assertEqual(docs['presentation_link_on_profile'], URL)
        self.assertEqual((docs['circulars'], docs['latest_circular']['document_id']), (2, self.doc.id))

    def test_a_deck_with_no_text_is_not_named_the_latest(self):
        # MetalSource's deck, 2026-12-07: its job failed after the Document
        # row was made (document 8561, no chunks).
        empty = _deck(self.c, 'https://www.deckgold.test/deck-dec.pdf', dated=date(2026, 12, 5), chunks=0)
        docs = self.tool('company_dossier', company='Deck Gold')['documents']
        self.assertEqual(docs['latest_presentations'][0]['document_id'], self.new.id)
        listed = self.tool('documents_list', company='Deck Gold', kind='presentation')['presentation']['results']
        self.assertEqual((listed[0]['document_id'], listed[0]['searchable']), (empty.id, False))

    def test_the_newest_presentation_is_named_even_when_a_fact_sheet_is_newer(self):
        # 1911 Gold, 2026-11-30: its fact sheet and its October deck were processed the same hour.
        from mcp_servers.ni43101_reports import NI43101ReportsServer
        sheet = _deck(self.c, 'https://www.deckgold.test/fs-nov.pdf', dated=date(2026, 11, 1), chunks=1,
                      doc_type='fact_sheet')
        rag = mock.MagicMock()
        rag.search_documents.return_value = []
        with mock.patch.object(NI43101ReportsServer, 'rag_manager', new_callable=mock.PropertyMock, return_value=rag):
            out = self.tool('documents_search', query='deck', company='Deck Gold', kind='presentation')
        self.assertEqual(out['presentation']['newest_on_file']['document_id'], self.new.id)
        docs = self.tool('company_dossier', company='Deck Gold')['documents']
        self.assertEqual([r['document_id'] for r in docs['latest_presentations']], [self.new.id, self.old.id])
        self.assertEqual(docs['latest_fact_sheet']['document_id'], sheet.id)

    def _hit(self, doc, index, score=3.0):
        return {'text': f'chunk {index}', 'rerank_score': score,
                'metadata': {'document_id': doc.id, 'chunk_index': index}}

    def test_circular_search_uses_both_indexes_for_circulars_only_and_reads_the_section(self):
        from mcp_servers.ni43101_reports import NI43101ReportsServer
        rag = mock.Mock()
        rag.search_documents.return_value = [self._hit(self.doc, 1), self._hit(self.doc, 4)]
        with mock.patch.object(NI43101ReportsServer, 'rag_manager', new_callable=mock.PropertyMock, return_value=rag):
            out = self.tool('documents_search', query='CEO salary', company='Deck Gold', section_type='exec_comp')
        self.assertEqual(out['kind'], 'circular')                          # a circular section asks for circulars
        kwargs = rag.search_documents.call_args.kwargs
        self.assertEqual((kwargs['exclude_document_types'], kwargs['include_document_types']), ((), ['info_circular']))
        rows = out['circular']['results']
        self.assertEqual([(r['section_type'], r['source']['document_id']) for r in rows], [('exec_comp', self.doc.id)])
        self.assertTrue(out['found'])

    def test_presentation_search_is_its_own_leg_and_names_the_newest_deck(self):
        from mcp_servers.ni43101_reports import NI43101ReportsServer
        rag = mock.MagicMock()
        rag.collection.query.return_value = {'documents': [[]], 'metadatas': [[]], 'distances': [[]]}
        rag.search_documents.side_effect = lambda **kw: (
            [self._hit(self.new, 0)] if kw.get('include_document_types') else [])
        with mock.patch.object(NI43101ReportsServer, 'rag_manager', new_callable=mock.PropertyMock, return_value=rag):
            out = self.tool('documents_search', query='mill capacity', company='Deck Gold', kind='all')
        calls = [c.kwargs for c in rag.search_documents.call_args_list]
        technical = next(c for c in calls if 'include_document_types' not in c)
        self.assertIn('presentation', technical['exclude_document_types'])
        self.assertIn('info_circular', technical['exclude_document_types'])
        self.assertEqual(out['presentation']['results'][0]['source']['document_id'], self.new.id)
        self.assertEqual(out['presentation']['newest_on_file']['document_id'], self.new.id)


    def test_a_company_with_nothing_processed_is_not_searched(self):
        from mcp_servers.ni43101_reports import NI43101ReportsServer
        _company(name='Bare Gold', website='https://www.baregold.test')
        rag = mock.MagicMock()
        with mock.patch.object(NI43101ReportsServer, 'rag_manager', new_callable=mock.PropertyMock, return_value=rag):
            circ = self.tool('documents_search', query='CEO pay', company='Bare Gold', kind='circular')
            deck = self.tool('documents_search', query='mill', company='Bare Gold', kind='presentation')
        rag.search_documents.assert_not_called()
        self.assertFalse(circ['circular']['found'])
        self.assertIn('catalogued', circ['circular']['message'])
        self.assertFalse(deck['presentation']['found'])


class DeckDateRuleTests(TestCase):
    """2026-11-30: the hourly backfill dated 31 of the day's decks from the
    first date on their cautionary page, years too early."""

    def test_a_year_and_month_in_the_file_name_but_not_an_upload_folder(self):
        self.assertEqual(decks.name_date('2026 09 GT Corporate Presentation',
                                         'https://x.com/media/2026/10/05113148/2026_09_GT_Corporate_Presentation.pdf'),
                         date(2026, 9, 1))
        self.assertIsNone(decks.name_date('Corporate Presentation', 'https://x.com/wp-content/uploads/2026/11/deck.pdf'))
        self.assertIsNone(decks.name_date('Deck', 'https://x.com/files/2026-13-deck.pdf'))   # no month 13
        # A fuller date in the name wins: February 26 at noon, not December.
        self.assertEqual(decks.name_date('Corporate Presentation',
                                         'https://x.com/Corporate-Presentation-26Feb2025-12-pm-copy.pdf'),
                         date(2025, 2, 26))

    def test_the_name_wins_over_a_milestone_in_the_opening(self):
        # The latest-date rule, tried and dropped the same day, read Forte's 2025-11-04 deck as 2026-06-30.
        url = 'https://x.com/2025-11-04-forte-corporate-presentationv2.pdf'
        self.assertEqual(decks.deck_date('Corporate Presentation', url, ['PFS expected by June 30, 2026']),
                         date(2025, 11, 4))

    def test_the_backfill_dates_a_deck_by_the_rule_and_a_release_as_before(self):
        from io import StringIO

        from django.core.management import call_command

        from core.models import Document, DocumentChunk
        c = _company()
        deck = Document.objects.create(company=c, title='WLF Nov24 2026 CanoeRockland', document_type='presentation',
                                       file_url='https://www.deckgold.test/WLF-Nov24-2026-CanoeRockland.pdf')
        DocumentChunk.objects.create(document=deck, chunk_index=0, token_count=9,
                                     text='## CAUTIONARY STATEMENTS The report dated September 14, 2020 ...')
        release = Document.objects.create(company=c, title='news', document_type='news_release',
                                          file_url='https://www.deckgold.test/nr.pdf')
        DocumentChunk.objects.create(document=release, chunk_index=0, token_count=9,
                                     text='Vancouver, October 28, 2026 - Deck Gold reports ... the report dated '
                                          'September 24, 2019')
        call_command('backfill_document_dates', stdout=StringIO())
        deck.refresh_from_db()
        release.refresh_from_db()
        self.assertEqual(deck.document_date, date(2026, 11, 24))
        self.assertEqual(release.document_date, date(2026, 10, 28))


class CascadeMarkerTests(TestCase):
    """2026-11-30: the backfill's cascade matched 'doc:17' inside 'doc:170'."""

    def test_only_the_documents_own_estimates_are_re_dated(self):
        from core.management.commands.backfill_document_dates import Command
        from core.models import Document, Project, ResourceEstimate
        c = _company()
        p = Project.objects.create(company=c, name='Deck Project', project_stage='resource',
                                   primary_commodity='gold', country='Canada')
        doc = Document.objects.create(company=c, title='report', document_type='ni43101',
                                      file_url='https://www.deckgold.test/r.pdf', document_date=date(2025, 1, 1))
        old = date(2025, 1, 1)

        def estimate(marker):
            return ResourceEstimate.objects.create(project=p, category='indicated', tonnes=1000, report_date=old,
                                                   effective_date=old, report_url=marker)
        own, other = estimate(f'doc:{doc.id}'), estimate(f'doc:{doc.id}0')
        self.assertEqual(Command()._cascade(doc, old, date(2026, 3, 1), dry_run=False), 1)
        own.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual((own.report_date, other.report_date), (date(2026, 3, 1), old))


class DocumentSearchSpeedTests(SimpleTestCase):
    """2026-11-30: a search of every kind ran its kinds one after another
    (12 to 19 s), and a deck search ran its pipeline twice."""

    def test_the_kinds_run_at_once_outside_a_transaction(self):
        import threading
        import time as _time

        from mcp_servers.socrates_tools import SocratesToolsServer
        seen = []

        def leg(name):
            def run():
                seen.append(threading.current_thread() is threading.main_thread())
                _time.sleep(0.3)
                return {'found': True, 'name': name}
            return run
        warm = mock.Mock()
        started = _time.monotonic()
        out = SocratesToolsServer._run_legs({k: leg(k) for k in ('technical', 'financial', 'presentation')},
                                            warm=warm)
        self.assertLess(_time.monotonic() - started, 0.75)
        self.assertEqual({k: v['name'] for k, v in out.items()},
                         {'technical': 'technical', 'financial': 'financial', 'presentation': 'presentation'})
        self.assertEqual(seen, [False, False, False])
        warm.assert_called_once()

    def test_one_kind_runs_in_the_callers_thread(self):
        import threading

        from mcp_servers.socrates_tools import SocratesToolsServer
        out = SocratesToolsServer._run_legs({'technical': lambda: threading.current_thread() is threading.main_thread()})
        self.assertEqual(out, {'technical': True})


class DocumentSearchInTransactionTests(TestCase):
    def test_inside_a_transaction_the_kinds_run_in_order_in_the_callers_thread(self):
        import threading

        from mcp_servers.socrates_tools import SocratesToolsServer
        out = SocratesToolsServer._run_legs({k: (lambda: threading.current_thread() is threading.main_thread())
                                             for k in ('technical', 'financial')})
        self.assertEqual(out, {'technical': True, 'financial': True})

    def test_a_search_filtered_inside_the_index_makes_one_pass(self):
        from mcp_servers.ni43101_reports import NI43101ReportsServer
        rag = mock.Mock()
        # A full page of candidates none of which is visible: the widening
        # pass would run again with three times as many.
        rag.search_documents.side_effect = lambda **kw: [
            {'metadata': {'document_id': 10 ** 9}, 'text': 'x', 'rerank_score': 1.0}] * kw['n_results']
        with mock.patch.object(NI43101ReportsServer, 'rag_manager', new_callable=mock.PropertyMock, return_value=rag):
            NI43101ReportsServer()._vector_search({'query': 'q', 'max_results': 3,
                                                  'document_types': ['presentation']})
            self.assertEqual([c.kwargs['n_results'] for c in rag.search_documents.call_args_list], [9])
            rag.search_documents.reset_mock()
            NI43101ReportsServer()._vector_search({'query': 'q', 'max_results': 3})
            self.assertEqual([c.kwargs['n_results'] for c in rag.search_documents.call_args_list], [6, 18])


class RagIncludeFilterTests(SimpleTestCase):
    def test_both_legs_get_the_include_filter(self):
        from mcp_servers.rag_utils import RAGManager
        rm = RAGManager.__new__(RAGManager)
        rm.collection = mock.Mock()
        rm.collection.query.return_value = {'documents': [[]], 'metadatas': [[]], 'distances': [[]]}
        rm._hydrate_bm25_metadata = mock.Mock()
        with mock.patch('mcp_servers.rag_utils.bm25_search_postgres', return_value=[]) as bm25, \
                mock.patch('mcp_servers.rag_utils.rerank_results', return_value=[]):
            rm.search_documents('deck', n_results=3, threshold=False, exclude_document_types=(),
                                include_document_types=['presentation', 'fact_sheet'])
        self.assertEqual(rm.collection.query.call_args.kwargs['where'],
                         {'document_type': {'$in': ['presentation', 'fact_sheet']}})
        self.assertEqual(bm25.call_args.kwargs['include_document_types'], ['presentation', 'fact_sheet'])


class DiscoveryDeckTypeTests(SimpleTestCase):
    """The nightly discovery's two crawlers type decks and fact sheets as the
    deck refresh does (2026-12-08): no fact sheet had reached the refresh
    since the 2026-11-30 backfill, the main crawler knowing 'presentation'
    only and the technical-page reader typing a fact sheet 'other'."""

    def _types(self, *links):
        from mcp_servers.website_crawler import MiningDocumentCrawler
        crawler = MiningDocumentCrawler()
        crawler.pdf_urls = [{'url': url, 'link_text': text, 'source_page': 'https://x.com/investors/'}
                            for text, url in links]
        return [d['document_type'] for d in crawler._process_discovered_pdfs([])]

    def test_main_crawler_types_fact_sheets_and_decks(self):
        self.assertEqual(self._types(
            ('Fact Sheet', 'https://x.com/wp-content/uploads/2026/11/fact-sheet.pdf'),
            ('Download', 'https://x.com/_resources/factsheets/X-Factsheet.pdf'),
            ('Corporate Presentation', 'https://x.com/docs/corp-presentation-nov-2026.pdf'),
            ('Aston Bay Corpdeck_Jan2026_reduced', 'https://x.com/docs/abcorpdeck.pdf'),
        ), ['fact_sheet', 'fact_sheet', 'presentation', 'presentation'])

    def test_main_crawler_keeps_reports_and_filings_out_of_the_decks(self):
        self.assertEqual(self._types(
            ('NI 43-101 Technical Report', 'https://x.com/docs/report.pdf'),
            ('Q3 Financial Statements', 'https://x.com/docs/q3-fs.pdf'),
            ('ESG presentation', 'https://x.com/docs/esg.pdf'),
        ), ['ni43101', 'financial_statement', 'other'])

    def test_a_deck_linked_from_a_news_page_is_a_deck(self):
        # West Red Lake's "Corporate Presentation" to its PFS slides
        # (2026-12-11): typed a release for the page it sat on.
        from mcp_servers.website_crawler import MiningDocumentCrawler
        crawler = MiningDocumentCrawler()
        page = 'https://x.com/news/pfs-results/'
        crawler.pdf_urls = [
            {'url': 'https://x.com/uploads/WRLG_PFS_slides_11.04.26-Final_WEB.pdf',
             'link_text': 'Corporate Presentation', 'source_page': page},
            {'url': 'https://x.com/uploads/nr-2026-11-04.pdf', 'link_text': 'Download', 'source_page': page},
            {'url': 'https://x.com/uploads/deck.pdf', 'link_text': 'X Announces New Corporate Presentation',
             'source_page': page},
        ]
        types = {d['url'].rsplit('/', 1)[-1]: d['document_type'] for d in crawler._process_discovered_pdfs([])}
        self.assertEqual(types, {'WRLG_PFS_slides_11.04.26-Final_WEB.pdf': 'presentation',
                                 'nr-2026-11-04.pdf': 'news_release', 'deck.pdf': 'news_release'})

    def test_main_crawler_reads_sk_1300_and_written_out_technical_reports(self):
        # UEC's S-K 1300 summaries and Tier One's techrpt (2026-12-11).
        self.assertEqual(self._types(
            ('S-K 1300 Technical Report Summary', 'https://x.com/_resources/reports/Yuty-S-K-1300-report.pdf'),
            ('Tieronetechrpt08252022Ja', 'https://x.com/files/tieronetechrpt08252022ja.pdf'),
            ('Technical Report - Mineral Resource Estimate', 'https://x.com/_resources/financials/TR-and-MRE.pdf'),
        ), ['ni43101', 'ni43101', 'ni43101'])

    def test_technical_page_fallback_leaves_out_filings_jobs_and_releases(self):
        # The 12-08 trial's technical pages, counted 2026-12-11.
        from mcp_servers.report_hunter import technical_link_subtype as sub
        for name, url in (
            ('FS', 'https://x.com/a/WRLG-Q1-2026-FS-FINAL.pdf'),
            ('Download FS (PDF)', 'https://x.com/a/HBS-06-30-2026FINAL.pdf'),
            ('États financiers', 'https://x.com/a/FS_20260331.pdf'),
            ('3rd Quarter Management Discussion & Analysis', 'https://x.com/a/wmcl_m_da_q3_2024.pdf'),
            ('Technical Document', 'https://x.com/a/Electrician.pdf'),
            ('Technical Document', 'https://x.com/a/Casing-Crew-Technician.pdf'),
            ('FRENCH', 'https://x.com/a/fr_20261203.pdf'),
            ('Technical Document', 'https://x.com/a/2019_10_28_aug_newsrelease_aurynsamples.pdf'),
        ):
            self.assertEqual(sub(name, url), 'other', name + ' ' + url)
        for name, url in (
            ('S-K 1300 Technical Report Summary', 'https://x.com/a/Yuty-S-K-1300-report.pdf'),
            ('Treaty Creek Technical Report', 'https://x.com/a/2026-03-09-Treaty_Creek_Technical_Report.pdf'),
            ('Technical Document', 'https://x.com/a/tieronetechrpt08252022ja.pdf'),
            ('DOWNLOAD', 'https://x.com/a/AYMC_20260501-YT_TECHNICAL_REPORT_Birch_2025.pdf'),
            ('Download', 'https://x.com/a/2022-Valentine.pdf'),
        ):
            self.assertEqual(sub(name, url), 'technical_report', name + ' ' + url)
        self.assertEqual(sub('Feasibility Study (FS)', 'https://x.com/a/fs-2023.pdf'), 'feasibility_study')

    def test_technical_page_types_a_fact_sheet(self):
        from mcp_servers.report_hunter import technical_link_subtype
        self.assertEqual(technical_link_subtype('Project Fact Sheet', 'https://x.com/t/fs.pdf'), 'fact_sheet')
        self.assertEqual(technical_link_subtype('Download', 'https://x.com/t/Company_Factsheet_2026.pdf'),
                         'fact_sheet')
        self.assertEqual(technical_link_subtype('Corporate Presentation', 'https://x.com/t/p.pdf'), 'presentation')
        self.assertEqual(technical_link_subtype('Fact Sheet - PEA', 'https://x.com/t/pea.pdf'), 'pea')


class JevLinkCheckTests(SimpleTestCase):
    """2026-12-08: a candidate whose own words name no deck is put to Jev
    (company_decks.jev_refuses_link); a sure other reading skips it and does
    not use up one of the candidates tried."""

    def setUp(self):
        from types import SimpleNamespace
        self.company = SimpleNamespace(name='Athena Gold Corporation', former_names_list=[],
                                       use_egress_proxy=False, id=1)

    def _answer(self, kind, conf):
        from types import SimpleNamespace
        return SimpleNamespace(answers={'kind': SimpleNamespace(choice=kind, confidence=conf)})

    def _decide(self, cands, answer):
        from django.test import override_settings
        fetch = mock.Mock(return_value=('https://x.com/deck.pdf', b'%PDF-1.4'))
        with override_settings(TYPESAFE_API_KEY='k', JEV={'ENABLED': True}), \
                mock.patch('core.jev.ask', **answer) as ask, \
                mock.patch('core.company_decks.fetch_pdf', side_effect=lambda url, **kw: (url, b'%PDF-1.4')) as pdf, \
                mock.patch('core.company_decks.assess', side_effect=lambda c, t, url, *a: {'url': url, 'type': t}):
            decisions, notes = decks.decide(self.company, cands, fetch=fetch)
        return ask, pdf, decisions, notes

    def test_a_sure_other_reading_is_skipped_and_not_counted(self):
        cands = [{'url': f'https://x.com/policy-{i}.pdf', 'title': 'Privacy Policy', 'type': 'presentation',
                  'position': i} for i in range(4)]
        cands.append({'url': 'https://x.com/z-deck.pdf', 'title': 'Download', 'type': 'presentation', 'position': 9})
        answers = iter([self._answer('other', 1.0)] * 4 + [self._answer('deck', 0.97)])
        ask, pdf, decisions, notes = self._decide(cands, {'side_effect': lambda *a, **k: next(answers)})
        self.assertEqual([d['url'] for d in decisions], ['https://x.com/z-deck.pdf'])
        self.assertEqual(pdf.call_count, 1)
        self.assertEqual(sum('Jev reads the link as other' in n for n in notes), 4)
        self.assertIn('Athena Gold', ask.call_args[0][0]['company'])

    def test_words_naming_a_deck_are_not_asked_and_an_unsure_reading_is_taken(self):
        cands = [{'url': 'https://x.com/a.pdf', 'title': 'Corporate Presentation', 'type': 'presentation',
                  'position': 0}]
        ask, _pdf, decisions, _ = self._decide(cands, {'return_value': self._answer('other', 1.0)})
        self.assertEqual(ask.call_count, 0)
        self.assertEqual(len(decisions), 1)
        cands = [{'url': 'https://x.com/2025_09_fff_cp.pdf', 'title': '2025 09 fff cp', 'type': 'presentation',
                  'position': 0}]
        _ask, _pdf, decisions, _ = self._decide(cands, {'return_value': self._answer('filing_or_meeting_paper', 0.94)})
        self.assertEqual(len(decisions), 1)
        _ask, _pdf, decisions, _ = self._decide(cands, {'side_effect': RuntimeError('down')})
        self.assertEqual(len(decisions), 1)
