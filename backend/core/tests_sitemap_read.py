"""The sitemap as an index of per-template sitemaps (2026-12-11, SEO audit
B2): core/sitemap_read.py, and the readers that follow it (the link check,
IndexNow, import_guides). No network."""
from unittest import mock

import requests
from django.test import SimpleTestCase

from core import link_check, sitemap_read
from core.management.commands import import_guides as ig
from core.social import indexnow

HOST = 'juniorminingintelligence.com'
BASE = f'https://{HOST}'


def urlset(*paths, lastmod=None):
    mod = f'<lastmod>{lastmod}</lastmod>' if lastmod else ''
    return ('<?xml version="1.0" encoding="UTF-8"?><urlset>'
            + ''.join(f'<url><loc>{BASE}{p}</loc>{mod}</url>' for p in paths) + '</urlset>')


INDEX = ('<?xml version="1.0" encoding="UTF-8"?>\n'
         '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
         f'<sitemap><loc>{BASE}/sitemaps/sitemap/pages.xml</loc>'
         '<lastmod>2026-12-11T10:00:00.000Z</lastmod></sitemap>\n'
         f'<sitemap><loc>{BASE}/sitemaps/sitemap/guides.xml</loc></sitemap>\n'
         '</sitemapindex>\n')
CHILDREN = {
    '/sitemaps/sitemap/pages.xml': urlset('/', '/methods', lastmod='2026-12-09'),
    '/sitemaps/sitemap/guides.xml': urlset('/guides/gold-grade-explained',
                                           '/investor-tools/dilution-tracker'),
}


class ExpandTests(SimpleTestCase):
    def test_a_urlset_comes_back_unchanged(self):
        xml = urlset('/a')
        self.assertEqual(sitemap_read.expand(xml, lambda p: self.fail('fetched')), xml)
        self.assertEqual(sitemap_read.child_paths(xml), [])

    def test_an_index_gives_its_children_joined(self):
        self.assertEqual(sitemap_read.child_paths(INDEX),
                         ['/sitemaps/sitemap/pages.xml', '/sitemaps/sitemap/guides.xml'])
        joined = sitemap_read.expand(INDEX, CHILDREN.get)
        self.assertIn(f'<loc>{BASE}/methods</loc>', joined)
        self.assertIn(f'<loc>{BASE}/guides/gold-grade-explained</loc>', joined)
        # The children's own addresses are not entries.
        self.assertNotIn('/sitemaps/sitemap/', joined)

    def test_a_child_that_does_not_load(self):
        get = {'/sitemaps/sitemap/pages.xml': CHILDREN['/sitemaps/sitemap/pages.xml']}.get
        with self.assertRaises(sitemap_read.SitemapError):
            sitemap_read.expand(INDEX, get)
        joined = sitemap_read.expand(INDEX, get, strict=False)
        self.assertIn('/methods', joined)
        self.assertNotIn('/guides/', joined)

    def test_an_index_inside_an_index_is_not_followed(self):
        get = {'/sitemaps/sitemap/pages.xml': INDEX, '/sitemaps/sitemap/guides.xml': urlset('/x')}.get
        with self.assertRaises(sitemap_read.SitemapError):
            sitemap_read.expand(INDEX, get)


class ReaderTests(SimpleTestCase):
    def test_the_link_check_reads_the_children(self):
        pages = {'/sitemap.xml': INDEX, **CHILDREN,
                 '/guides/gold-grade-explained': '<a href="/methods">m</a>'}
        calls = []

        def fetch(path, want_body):
            calls.append(path)
            return (200, pages.get(path, '')) if path != '/sitemaps/sitemap/missing.xml' else (502, '')
        report = link_check.run(BASE, fetch=fetch, pause=0)
        self.assertTrue(report.ok)
        self.assertIn('/guides/gold-grade-explained', calls)
        self.assertIn('/methods', calls)
        self.assertFalse(any(c.startswith('/sitemaps/sitemap/') and c not in CHILDREN for c in calls))

    def test_the_link_check_reports_a_child_that_does_not_open(self):
        def fetch(path, want_body):
            if path == '/sitemaps/sitemap/guides.xml':
                return 502, ''
            return 200, {'/sitemap.xml': INDEX, **CHILDREN}.get(path, '')
        report = link_check.run(BASE, fetch=fetch, pause=0)
        self.assertFalse(report.ok)
        self.assertIn(('/sitemaps/sitemap/guides.xml', 502, ''), report.pages_failed)

    def test_indexnow_reads_every_entry_with_its_lastmod(self):
        def get(url, timeout=None):
            path = url.split(HOST, 1)[1]
            resp = mock.Mock(text={'/sitemap.xml': INDEX, **CHILDREN}[path])
            resp.raise_for_status = mock.Mock()
            return resp
        with mock.patch('core.social.indexnow.requests.get', side_effect=get):
            entries = indexnow.fetch_sitemap()
            urls = indexnow.sitemap_urls()
        self.assertEqual(entries[f'{BASE}/methods'], '2026-12-09')
        self.assertEqual(entries[f'{BASE}/guides/gold-grade-explained'], '')
        self.assertEqual(len(entries), 4)
        self.assertEqual(sorted(urls), sorted(entries))

    def test_import_guides_finds_the_guides_in_a_child(self):
        class Session:
            headers = {}

            def get(self, url, timeout=None):
                text = {'/sitemap.xml': INDEX, **CHILDREN}[url.split('x.test', 1)[1]]
                resp = mock.Mock(text=text)
                resp.raise_for_status = mock.Mock()
                return resp
        paths = ig.discover_guide_paths(Session(), 'https://x.test')
        self.assertEqual(paths['/guides/gold-grade-explained'],
                         ig.PageSpec('gold-grade-explained', 'guide', False))
        self.assertEqual(paths['/investor-tools/dilution-tracker'],
                         ig.PageSpec('tool-dilution-tracker', 'tool', True))

    def test_import_guides_falls_back_when_a_child_fails(self):
        class Session:
            headers = {}

            def get(self, url, timeout=None):
                path = url.split('x.test', 1)[1]
                resp = mock.Mock(text={'/sitemap.xml': INDEX, **CHILDREN}.get(path, ''))
                resp.raise_for_status = mock.Mock(
                    side_effect=requests.HTTPError('502') if path.endswith('guides.xml') else None)
                return resp
        self.assertIsNone(ig.discover_guide_paths(Session(), 'https://x.test'))
