"""
The store's same-headline match ignores the company's own name in front of a
headline (core.models.news: strip_company_prefix, news_title_keys,
ScrapedNewsMixin.match_same_headline).

Orosur Mining's releases were stored from BrighterIR until 2026-05-13,
headlined "Orosur Mining Inc - Pepas West Expanding", and from irtools since,
without the name. A history scrape reads the irtools list back to 2022, and
without this every BrighterIR release would have been stored a second time.

No network: the crawler is never called.
"""

from datetime import date

from django.test import TestCase

from core.models import Company, NewsRelease
from core.models.news import news_title_key, news_title_keys, strip_company_prefix

OROSUR = ('Orosur Mining Inc',)


class StripCompanyPrefixTests(TestCase):
    def test_name_legal_form_and_separator_come_off(self):
        for title in ('Orosur Mining Inc - Pepas West Expanding',
                      'Orosur Mining Inc. - Pepas West Expanding',
                      'OROSUR MINING, INC.: Pepas West Expanding',
                      'Orosur Mining Inc | Pepas West Expanding',
                      'Orosur Mining Inc – Pepas West Expanding',
                      'Orosur Mining - Pepas West Expanding'):
            self.assertEqual(strip_company_prefix(title, OROSUR), 'Pepas West Expanding', title)

    def test_a_doubled_prefix_comes_off_twice(self):
        self.assertEqual(
            strip_company_prefix('Orosur Mining Inc - Orosur Mining Inc. - Directors purchase of shares', OROSUR),
            'Directors purchase of shares')

    def test_a_name_running_into_the_headline_stays(self):
        for title in ('Orosur Mining Announces Discovery at El Cedro',
                      'Orosur Mining Inc Announces Discovery at El Cedro',
                      'Orosur Mining Inc'):
            self.assertEqual(strip_company_prefix(title, OROSUR), title)

    def test_another_companys_name_stays(self):
        title = 'Newmont Corporation - Strategic Investment in Orosur Mining'
        self.assertEqual(strip_company_prefix(title, OROSUR), title)
        # Nor does the company's name anywhere but at the very start.
        title = 'Update - Orosur Mining Inc - Pepas West Expanding'
        self.assertEqual(strip_company_prefix(title, OROSUR), title)

    def test_a_dash_inside_a_word_is_not_a_separator(self):
        title = 'Gold X-Ray Survey Results Released Today'
        self.assertEqual(strip_company_prefix(title, ('Gold X Corp',)), title)

    def test_former_and_legal_names_count(self):
        names = ('Orosur Gold Corp', '', 'Orosur Mining Inc')
        self.assertEqual(strip_company_prefix('Orosur Mining Inc - Pepas West Expanding', names),
                         'Pepas West Expanding')

    def test_keys(self):
        self.assertEqual(news_title_keys('Orosur Mining Inc - Pepas West Expanding', None, OROSUR),
                         {'orosur mining inc pepas west expanding', 'pepas west expanding'})
        # Without names, the plain key alone, as news_title_key gives it.
        self.assertEqual(news_title_keys('Orosur Mining Inc - Pepas West Expanding'),
                         {news_title_key('Orosur Mining Inc - Pepas West Expanding')})
        # A headline that is only the name keys on nothing new; a remainder
        # under 20 characters is not trusted.
        self.assertEqual(news_title_keys('Orosur Mining Inc -', None, OROSUR), frozenset())
        self.assertEqual(news_title_keys('Orosur Mining Inc - Colombia update', None, OROSUR),
                         {'orosur mining inc colombia update'})


class SameHeadlineAcrossPrefixTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(
            name='Orosur Mining Inc', legal_name='Orosur Mining Inc', status='public',
            website='https://www.orosur.ca/', is_active=True)

    def _stored(self, title, url, day):
        return NewsRelease.objects.create(company=self.company, title=title, url=url,
                                          release_date=day, release_type='other')

    def _upsert(self, title, url, day, company=None):
        return NewsRelease.upsert_from_scrape(
            company=company or self.company, url=url, defaults={'title': title},
            create_defaults={'release_date': day, 'release_type': 'other'})

    def test_irtools_item_is_the_brighterir_row(self):
        kept = self._stored('Orosur Mining Inc - Pepas West Expanding',
                            'https://polaris.brighterir.com/public/orosur_mining/news/rns/story/x8v999w',
                            date(2026, 5, 13))
        obj, created = self._upsert('Pepas West Expanding',
                                    'https://cdn.irtools.co.uk/pdf/0aa0aa0a-0000-0000-0000-000000000001.pdf',
                                    date(2026, 5, 13))
        self.assertEqual((obj.id, created), (kept.id, False))
        kept.refresh_from_db()
        # The stored row keeps its address and headline: a same-headline
        # match returns the row unchanged.
        self.assertEqual(kept.title, 'Orosur Mining Inc - Pepas West Expanding')
        self.assertTrue(kept.url.startswith('https://polaris.brighterir.com/'))
        self.assertEqual(NewsRelease.objects.filter(company=self.company).count(), 1)

    def test_prefixed_item_is_the_unprefixed_row(self):
        kept = self._stored('Full Year 2026 Results',
                            'https://cdn.irtools.co.uk/pdf/6c240cc6-0000-0000-0000-000000000002.pdf',
                            date(2026, 9, 28))
        obj, created = self._upsert('Orosur Mining Inc. - Full Year 2026 Results',
                                    'https://polaris.brighterir.com/public/orosur_mining/news/rns/story/abc',
                                    date(2026, 9, 29))
        self.assertEqual((obj.id, created), (kept.id, False))

    def test_a_doubled_prefix_matches(self):
        kept = self._stored('Orosur Mining Inc - Orosur Mining Inc. - Directors purchase of shares',
                            'https://polaris.brighterir.com/public/orosur_mining/news/rns/story/wvn3kzx',
                            date(2022, 3, 24))
        obj, created = self._upsert('Directors purchase of shares',
                                    'https://cdn.irtools.co.uk/pdf/0aa0aa0a-0000-0000-0000-000000000003.pdf',
                                    date(2022, 3, 24))
        self.assertEqual((obj.id, created), (kept.id, False))

    def test_a_company_given_by_its_key_matches_too(self):
        kept = self._stored('Orosur Mining Inc - Pepas West Expanding',
                            'https://polaris.brighterir.com/public/orosur_mining/news/rns/story/x8v999w',
                            date(2026, 5, 13))
        self.assertEqual(
            NewsRelease.match_same_headline(self.company.pk, 'Pepas West Expanding', date(2026, 5, 14)),
            kept)

    def test_a_former_name_counts(self):
        self.company.name = 'Orosur Gold Corp'
        self.company.legal_name = ''
        self.company.save()
        self.assertIn('Orosur Mining Inc', self.company.former_names_list)
        kept = self._stored('Orosur Mining Inc - Pepas West Expanding',
                            'https://polaris.brighterir.com/public/orosur_mining/news/rns/story/x8v999w',
                            date(2026, 5, 13))
        _, created = self._upsert('Pepas West Expanding',
                                  'https://cdn.irtools.co.uk/pdf/0aa0aa0a-0000-0000-0000-000000000004.pdf',
                                  date(2026, 5, 13))
        self.assertFalse(created)
        self.assertEqual(NewsRelease.objects.filter(company=self.company).count(), 1)
        self.assertEqual(NewsRelease.objects.get(company=self.company), kept)

    def test_another_companys_name_is_not_stripped(self):
        self._stored('Newmont Corporation - Strategic Investment in Orosur Mining',
                     'https://example.com/newmont-investment', date(2026, 6, 1))
        _, created = self._upsert('Strategic Investment in Orosur Mining',
                                  'https://cdn.irtools.co.uk/pdf/0aa0aa0a-0000-0000-0000-000000000005.pdf',
                                  date(2026, 6, 1))
        self.assertTrue(created)

    def test_the_name_alone_is_not_a_match(self):
        # The name plus a short word, either side: no stripped key, and the
        # plain keys differ.
        self._stored('Orosur Mining Inc - AGM', 'https://example.com/a', date(2026, 6, 1))
        _, created = self._upsert('Orosur Mining Inc - Q&A', 'https://example.com/b', date(2026, 6, 1))
        self.assertTrue(created)
        # A short remainder is not trusted against the bare words either.
        self._stored('Orosur Mining Inc - Colombia update', 'https://example.com/c', date(2026, 7, 1))
        _, created = self._upsert('Colombia update', 'https://example.com/d', date(2026, 7, 1))
        self.assertTrue(created)
        # A headline that is the name and nothing else.
        self._stored('Orosur Mining Inc -', 'https://example.com/e', date(2026, 8, 1))
        _, created = self._upsert('Orosur Mining Inc.', 'https://example.com/f', date(2026, 8, 1))
        self.assertTrue(created)

    def test_pairs_the_plain_key_matched_still_match(self):
        kept = self._stored('Orosur Mining Inc - Pepas Drilling Update Today',
                            'https://example.com/g', date(2026, 6, 10))
        obj, created = self._upsert('Orosur Mining Inc Pepas Drilling Update Today',
                                    'https://example.com/h', date(2026, 6, 10))
        self.assertEqual((obj.id, created), (kept.id, False))

    def test_outside_the_window_is_another_release(self):
        self._stored('Orosur Mining Inc - Pepas West Expanding',
                     'https://polaris.brighterir.com/public/orosur_mining/news/rns/story/x8v999w',
                     date(2026, 5, 13))
        _, created = self._upsert('Pepas West Expanding',
                                  'https://cdn.irtools.co.uk/pdf/0aa0aa0a-0000-0000-0000-000000000006.pdf',
                                  date(2026, 5, 20))
        self.assertTrue(created)
