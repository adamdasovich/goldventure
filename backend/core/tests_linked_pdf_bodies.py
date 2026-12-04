"""
A release page that is a headline and a link to the release as a PDF
(Red Canyon's Wix pages, 2026-11-22): which links count, and whether the
PDF is this release. No database.
"""
from django.test import SimpleTestCase

from core.news_bodies import linked_pdf_urls, pdf_is_the_release

PAGE = 'https://www.redcanyonresources.com/news/red-canyon-drilling-intercepts'

HTML = """
<html><body>
<header><a href="/_files/ugd/presentation.pdf">Presentation</a></header>
<nav><a href="/_files/ugd/menu.pdf">Fact sheet</a></nav>
<main>
  <h1>Red Canyon Drilling Intercepts Copper-Gold Mineralization</h1>
  <a href="/_files/ugd/4d0be6_714298.pdf">Download</a>
  <a href="https://www.redcanyonresources.com/_files/ugd/4d0be6_714298.pdf">Download</a>
  <a href="https://redcanyonresources.com/_files/ugd/second.PDF?x=1">Maps</a>
  <a href="https://elsewhere.example.com/file.pdf">Other site</a>
  <a href="/news/another-release">Next</a>
  <a href="mailto:ir@redcanyonresources.com">Email</a>
</main>
<footer><a href="/_files/ugd/policy.pdf">Privacy</a></footer>
</body></html>
"""

PDF_HEAD = (
    'News Release \nCSE: REDC | OTCQB: REDRF \n \nRed Canyon Drilling Intercepts Copper-Gold '
    'Mineralization at its \n100% Owned Camp Target  \nVancouver, British Columbia, November 18, 2026: '
    'Red Canyon Resources Ltd. is pleased to announce drill results of its initial 2,079 metre program.'
)


class LinkedPdfUrlsTests(SimpleTestCase):
    def test_own_host_first_then_other_hosts_without_navigation(self):
        self.assertEqual(linked_pdf_urls(HTML, PAGE), [
            'https://www.redcanyonresources.com/_files/ugd/4d0be6_714298.pdf',
            'https://redcanyonresources.com/_files/ugd/second.PDF?x=1',
            'https://elsewhere.example.com/file.pdf',
        ])

    def test_the_link_named_by_the_headline_comes_first(self):
        title = 'Red Canyon Drilling Intercepts Copper-Gold Mineralization at its Camp Target'
        html = ('<html><body><a href="/files/a.pdf">Red Canyon Closes Financing</a>'
                f'<a href="https://cdn.example.net/b.pdf">{title}</a>'
                '<iframe src="/viewer/c.pdf"></iframe></body></html>')
        self.assertEqual(linked_pdf_urls(html, PAGE, title), [
            'https://www.redcanyonresources.com/viewer/c.pdf',
            'https://cdn.example.net/b.pdf',
            'https://www.redcanyonresources.com/files/a.pdf',
        ])

    def test_bytes_and_a_page_without_pdfs(self):
        self.assertEqual(linked_pdf_urls(b'<html><body><a href="/news/x">x</a></body></html>', PAGE), [])


class PdfIsTheReleaseTests(SimpleTestCase):
    def test_slug_shaped_title_matches_the_pdf_headline(self):
        title = 'Red Canyon Drilling Intercepts Copper Gold Mineralization At Its 100%25 Owned Camp Target'
        self.assertTrue(pdf_is_the_release(title, PDF_HEAD))

    def test_another_release_of_the_same_company_does_not(self):
        self.assertFalse(pdf_is_the_release('Red Canyon Closes Flow Through Financing', PDF_HEAD))

    def test_a_title_with_too_few_words_is_refused(self):
        self.assertFalse(pdf_is_the_release('CSE :REDC|OTCQB :REDRF', PDF_HEAD))
        self.assertFalse(pdf_is_the_release('', PDF_HEAD))

    def test_headline_far_into_the_pdf_does_not_count(self):
        title = 'Red Canyon Drilling Intercepts Copper Gold Mineralization'
        self.assertFalse(pdf_is_the_release(title, 'x ' * 4000 + PDF_HEAD))


class HomePagePdfTests(SimpleTestCase):
    """An address that now ends on the site's home page: that page's PDFs
    (the company's deck, its fact sheet) are not this release's unless one
    is linked under its headline (Cassiar 84 R29098, 2026-12-03)."""

    TITLE = 'Cassiar Gold Intersects Significant Gold Mineralization at Taurus Deposit'
    URL = 'https://cassiargold.com/cassiar-gold-intersects-significant-gold-mineralization-at-taurus-deposit/'
    HOME = ('<html><body><main><a href="/images/documents/presentations/2026/deck.pdf">Corporate Presentation</a>'
            '<a href="/images/documents/fact_sheet/2026/Fact%20Sheet.pdf">Company Factsheet</a></main></body></html>')
    FACT_SHEET = ('CASSIAR GOLD CORP. Cassiar Gold Corp. is focused on the 100% owned, district-scale orogenic '
                  'Cassiar Gold Property ... significant gold mineralization at the Taurus Deposit intersects ...')

    def test_landed_on_root(self):
        from core.news_bodies import landed_on_root
        self.assertTrue(landed_on_root(self.URL, 'https://cassiargold.com/'))
        self.assertTrue(landed_on_root(self.URL, 'https://www.cassiargold.com'))
        self.assertFalse(landed_on_root(self.URL, self.URL))
        self.assertFalse(landed_on_root(self.URL, 'https://cassiargold.com/news/'))
        self.assertFalse(landed_on_root('https://cassiargold.com/', 'https://cassiargold.com/'))

    def test_named_only_keeps_the_pdf_under_the_headline(self):
        html = self.HOME.replace('</main>', f'<a href="/files/taurus.pdf">{self.TITLE}</a></main>')
        self.assertEqual(linked_pdf_urls(html, 'https://cassiargold.com/', self.TITLE, named_only=True),
                         ['https://cassiargold.com/files/taurus.pdf'])
        self.assertEqual(linked_pdf_urls(self.HOME, 'https://cassiargold.com/', self.TITLE, named_only=True), [])

    def walk_pdfs(self, landed, html):
        import time
        from types import SimpleNamespace
        from unittest import mock

        from core import news_bodies as nb
        release = SimpleNamespace(title=self.TITLE)
        walk = nb._Walk(release, self.URL, '', False, ('page', 'pdf'), time.monotonic() + 60)
        with mock.patch.object(nb, '_pdf_text', return_value=(self.FACT_SHEET, 'pdfplumber')) as read:
            got = list(walk._pdfs(html, landed, 'pdf', browser_ok=False))
        return got, read, walk

    def test_the_home_pages_fact_sheet_is_not_read(self):
        # It would pass pdf_is_the_release: its words are the headline's.
        self.assertTrue(pdf_is_the_release(self.TITLE, self.FACT_SHEET))
        got, read, walk = self.walk_pdfs('https://cassiargold.com/', self.HOME)
        self.assertEqual(got, [])
        read.assert_not_called()
        self.assertIn('no PDF linked under the headline', walk.notes[-1])

    def test_the_release_page_still_offers_its_pdfs(self):
        page = ('<html><body><main><a href="/files/taurus-release.pdf">Download</a>'
                '<a href="/files/taurus-maps.pdf">Maps</a></main></body></html>')
        got, read, _ = self.walk_pdfs(self.URL, page)
        self.assertEqual(read.call_count, 2)
        self.assertEqual(len(got), 2)


class DeckLinkTests(SimpleTestCase):
    """A PDF whose link names a deck or a fact sheet is not offered as the
    release (Cerro de Pasco's release pages: 'View Presentation' and 'View
    Factsheet' and no release; 2026-12-03)."""

    PAGE = 'https://www.pascoresources.com/news-and-media/news-releases/cerro-de-pasco-reports-results'
    HTML = ('<html><body><main><a href="/_resources/presentations/corporate-presentation.pdf">View Presentation</a>'
            '<a href="/_resources/factsheet.pdf"> View Factsheet</a>'
            '<a href="/_resources/news/2024/Dec18.pdf" title="Download">PDF</a></main></body></html>')

    def test_deck_and_fact_sheet_links_are_left_out(self):
        self.assertEqual(linked_pdf_urls(self.HTML, self.PAGE, 'Cerro de Pasco Resources Reports Additional Results'),
                         ['https://www.pascoresources.com/_resources/news/2024/Dec18.pdf'])

    def test_unless_the_headline_names_one(self):
        urls = linked_pdf_urls(self.HTML, self.PAGE, 'Cerro de Pasco Releases Updated Corporate Presentation')
        self.assertIn('https://www.pascoresources.com/_resources/presentations/corporate-presentation.pdf', urls)

    def test_a_link_that_is_the_headline_stays(self):
        title = 'Cerro de Pasco to Give a Presentation at the Precious Metals Summit'
        html = f'<html><body><a href="/files/summit.pdf">{title}</a></body></html>'
        self.assertEqual(linked_pdf_urls(html, self.PAGE, title), ['https://www.pascoresources.com/files/summit.pdf'])
