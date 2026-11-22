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
