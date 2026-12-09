"""
crawl_company_website's merge of the technical-page crawl (2026-12-08): the
main crawl's copy of an address both found is kept, except that a report the
technical page names over a main-crawl 'other' or statement takes the
technical page's type (tech_merge_trial.py, the 12-08 discovery run).
"""

import asyncio
from unittest import mock

from django.test import SimpleTestCase

from mcp_servers import website_crawler as wc

SITE = 'https://testgold.com'


def main_doc(name, doc_type):
    return {'url': f'{SITE}/files/{name}?v=1', 'title': name, 'document_type': doc_type, 'date': '2025-01-01'}


def tech_doc(name, subtype):
    return {'url': f'{SITE}/files/{name}', 'title': 'Technical Document', 'document_subtype': subtype,
            'document_type': wc.canonicalize_document_type(subtype), 'source': 'technical_documents_page'}


class TechMergeTests(SimpleTestCase):
    def merge(self, main, tech):
        async def discover(self, start_url, max_depth=2, max_pages=50):
            return [dict(d) for d in main]

        async def technical(url):
            return [dict(d) for d in tech]

        with mock.patch.object(wc.MiningDocumentCrawler, 'discover_documents', discover), \
                mock.patch.object(wc, 'crawl_technical_documents', technical):
            docs = asyncio.run(wc.crawl_company_website(SITE))
        return {d['url'].split('?')[0].rsplit('/', 1)[-1]: (d['document_type'], d.get('document_subtype'))
                for d in docs}

    def test_a_named_report_over_other_or_a_statement_takes_the_technical_type(self):
        out = self.merge(
            [main_doc('2025_MRE.pdf', 'other'), main_doc('Troilus-TR-and-MRE.pdf', 'financial_statement'),
             main_doc('PEA-FINAL-2020.pdf', 'other')],
            [tech_doc('2025_MRE.pdf', 'resource_estimate'), tech_doc('Troilus-TR-and-MRE.pdf', 'resource_estimate'),
             tech_doc('PEA-FINAL-2020.pdf', 'pea')])
        self.assertEqual(out['2025_MRE.pdf'], ('ni43101', 'resource_estimate'))
        self.assertEqual(out['Troilus-TR-and-MRE.pdf'], ('ni43101', 'resource_estimate'))
        self.assertEqual(out['PEA-FINAL-2020.pdf'], ('pea', 'pea'))

    def test_the_main_crawls_copy_stands_otherwise(self):
        out = self.merge(
            [main_doc('WRLG_PFS_slides.pdf', 'news_release'), main_doc('WRLG-Q1-2026-FS-FINAL.pdf', 'other'),
             main_doc('FS-Q1-2026.pdf', 'financial_statement'), main_doc('Electrician.pdf', 'other')],
            [tech_doc('WRLG_PFS_slides.pdf', 'feasibility_study'), tech_doc('WRLG-Q1-2026-FS-FINAL.pdf',
                                                                            'technical_report'),
             tech_doc('FS-Q1-2026.pdf', 'technical_report'), tech_doc('Electrician.pdf', 'technical_report'),
             tech_doc('Only-On-The-Tech-Page-NI-43-101.pdf', 'ni_43_101')])
        self.assertEqual(out['WRLG_PFS_slides.pdf'], ('news_release', None))
        self.assertEqual(out['WRLG-Q1-2026-FS-FINAL.pdf'], ('other', None))
        self.assertEqual(out['FS-Q1-2026.pdf'], ('financial_statement', None))
        self.assertEqual(out['Electrician.pdf'], ('other', None))
        self.assertEqual(out['Only-On-The-Tech-Page-NI-43-101.pdf'], ('ni43101', 'ni_43_101'))
