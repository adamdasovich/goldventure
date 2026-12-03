"""
A headline is stored without written-out HTML entities (core.models.news:
unescape_headline, applied by ScrapedNewsMixin.upsert_from_scrape).

On 2026-12-02, 16 stored headlines at 7 companies carried one: Orosur's
"Anz&aacute;" (which also kept the BrighterIR and irtools copies of a release
from matching), Midland's "d&rsquo;exploration", Radius's "Gold&#039;s".

No network.
"""

from datetime import date

from django.test import SimpleTestCase, TestCase

from core.models import Company, NewsRelease
from core.models.news import unescape_headline


class UnescapeHeadlineTests(SimpleTestCase):
    def test_entities_become_characters(self):
        self.assertEqual(unescape_headline('Opening new fronts at Anz&aacute;'), 'Opening new fronts at Anzá')
        self.assertEqual(unescape_headline('programme d&rsquo;exploration'), 'programme d’exploration')
        self.assertEqual(unescape_headline("Radius Gold&#039;s Tierra Roja"), "Radius Gold's Tierra Roja")
        self.assertEqual(unescape_headline('Cu &gt; 1% &amp; Au &#x2014; results'), 'Cu > 1% & Au — results')

    def test_words_with_an_ampersand_stay(self):
        for title in ('R&D Tax Credit Received', 'Q&A with the CEO', 'AT&T Tower Lease', 'M&A Update',
                      'Gold & Silver Results', 'R&D;'):
            self.assertEqual(unescape_headline(title), title)

    def test_tags_come_off(self):
        self.assertEqual(unescape_headline('<strong>DLP Resources Announces Upsizing</strong>'),
                         'DLP Resources Announces Upsizing')
        self.assertEqual(unescape_headline('<br><br>Sranan Gold Reports Tapanahony Drill Results'),
                         'Sranan Gold Reports Tapanahony Drill Results')
        self.assertEqual(unescape_headline('Grades <0.5 g/t Excluded'), 'Grades <0.5 g/t Excluded')

    def test_empty(self):
        self.assertEqual(unescape_headline(''), '')
        self.assertIsNone(unescape_headline(None))


class StoreUnescapesTests(TestCase):
    def test_created_and_updated_rows_carry_the_character(self):
        company = Company.objects.create(name='Orosur Mining Inc', status='public', is_active=True)
        url = 'https://www.orosur.ca/news/anza-restarts'
        row, created = NewsRelease.upsert_from_scrape(
            company, url, {'title': 'Anz&aacute; restarts with strong set of drilling results'},
            create_defaults={'release_date': date(2026, 1, 8), 'release_type': 'other'})
        self.assertTrue(created)
        row.refresh_from_db()
        self.assertEqual(row.title, 'Anzá restarts with strong set of drilling results')

        row2, created2 = NewsRelease.upsert_from_scrape(
            company, url, {'title': 'Anz&aacute; restarts with strong set of drilling results &ndash; update'},
            create_defaults={'release_date': date(2026, 1, 8), 'release_type': 'other'})
        self.assertFalse(created2)
        row2.refresh_from_db()
        self.assertEqual(row2.title, 'Anzá restarts with strong set of drilling results – update')
