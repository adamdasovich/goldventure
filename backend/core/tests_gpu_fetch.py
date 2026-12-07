"""
core/gpu_fetch.py mirrors the GPU worker's allow decision so the Technical
Reports page can say, on a shortlist row, that the worker will refuse the
address. These tests hold the mirror to the worker: its lists must equal the
worker's, and it must answer as gpu_worker.is_url_allowed does.
"""
from unittest import mock

from django.test import SimpleTestCase, TestCase

import gpu_worker as gw
from core import gpu_fetch
from core.models import Company

DOMAINS = {'acme.com', 'oreterra.com'}

# address, fetched?
CASES = [
    # The row that was queued on 2026-12-07: a Google Drive viewer page.
    ('https://drive.google.com/file/d/10-zlWbxO3s2heCRY371pntKxBqTMHC7C/view?usp=sharing', False),
    ('https://www.dropbox.com/s/abc123/Technical%20Report?dl=0', False),
    ('https://docs.google.com/document/d/abc/edit', False),
    # The company's own site, with or without ".pdf", with or without www.
    ('https://acme.com/reports/NI-43-101.pdf', True),
    ('https://www.acme.com/download?file=technical-report', True),
    ('http://ir.acme.com/files/report', True),
    # Another site: only HTTPS with ".pdf" in the path, on a common TLD.
    ('https://example.com/files/report.pdf', True),
    ('https://example.com/files/Report.PDF?v=3', True),
    ('http://example.com/files/report.pdf', False),
    ('https://example.com/files/report', False),
    ('https://example.co.uk/files/report.pdf', True),
    ('https://example.com.au/files/report.pdf', True),
    ('https://example.de/files/report.pdf', False),
    ('https://example.ai/files/report.pdf', False),
    # Listed document hosts.
    ('https://www.sedarplus.ca/csa-party/records/document.html?id=8fdcf88e', True),
    ('https://api.investi.com.au/api/announcements/sxg/abc', True),
    ('https://www.sec.gov/Archives/edgar/data/1/000.htm', True),
    # Object stores and CDNs, by pattern.
    ('https://wp-pelangio-exp-2025.s3.ca-central-1.amazonaws.com/media/report', True),
    ('https://d123abc.cloudfront.net/report', True),
    ('https://pub-0a1b2c3d.r2.dev/report', True),
    ('https://cdn.ploy.ai/site/deck', True),
    ('https://wp-banyangold-2026.tor1.cdn.digitaloceanspaces.com/media/2025/08/report', True),
    # An upload from the reviewer's computer, on our own host.
    ('https://juniorminingintelligence.com/media/report_uploads/abc/TREK_PROJECT_FINAL.pdf', True),
    # Not an address the worker takes at all.
    ('ftp://acme.com/report.pdf', False),
    ('', False),
    ('not an address', False),
]


class MirrorTests(SimpleTestCase):
    def test_the_lists_are_the_workers(self):
        self.assertEqual(list(gpu_fetch.STATIC_DOMAINS), list(gw.ALLOWED_URL_DOMAINS))
        self.assertEqual([(p.pattern, p.flags) for p in gpu_fetch.HOST_PATTERNS],
                         [(p.pattern, p.flags) for p in gw.ALLOWED_HOST_PATTERNS])

    def test_it_answers_as_the_worker_does(self):
        with mock.patch.object(gw, '_COMPANY_DOMAINS', set(DOMAINS)):
            for url, fetched in CASES:
                # resolve_dns off: the allow decision alone, no lookup from a test.
                worker, reason = gw.is_url_allowed(url, resolve_dns=False)
                self.assertEqual(worker, fetched, f'{url}: the worker says {reason}')
                self.assertEqual(gpu_fetch.will_fetch(url, DOMAINS), worker, url)

    def test_with_no_company_known_a_handler_on_its_site_is_refused(self):
        # What the company list is for: its own site's download handler.
        url = 'https://www.acme.com/download?file=technical-report'
        self.assertTrue(gpu_fetch.will_fetch(url, DOMAINS))
        self.assertFalse(gpu_fetch.will_fetch(url, set()))


class CompanyDomainTests(TestCase):
    def test_the_hosts_of_active_companies_sites_as_the_worker_loads_them(self):
        for name, website, active in (
            ('Acme Silver', 'https://www.acme.com/', True),
            ('Bolt Gold', 'https://boltgold.ca', True),
            ('Sub Domain Co', 'https://ir.subdomain.co/investors', True),
            ('No Scheme', 'noscheme.com', True),          # no host to parse: left out, as the worker does
            ('Blank', '', True),
            ('Gone Mining', 'https://gone.com', False),   # inactive
        ):
            Company.objects.create(name=name, status='public', ticker_symbol=name[:3].upper(), exchange='TSXV',
                                   website=website, is_active=active)
        self.assertEqual(gpu_fetch.company_domains(), {'acme.com', 'boltgold.ca', 'ir.subdomain.co'})
