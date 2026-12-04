"""
The store keeps a row's headline when its stored text states that headline
and not the one a crawl now gives (core.models.news:
NewsRelease.keeps_headline, called by ScrapedNewsMixin.upsert_from_scrape).

Laurion's list links two headlines (the Vass engagement and the January 12
drilling release) to one Jan12.pdf; the row was retitled by hand on
2026-12-03 to the release its text holds, and a history crawl reading the
list would have put the Vass headline back. Power Metallic's cards show a
short form of each headline, which the daily crawl wrote over hand-corrected
headlines until the crawler read the release pages (2026-11-25).

No network: the crawler is never called.
"""

from datetime import date

from django.test import TestCase

from core.models import Company, NewsRelease

LAURION_URL = 'https://www.laurion.ca/news/2024/Jan12.pdf'
JAN12 = 'Laurion Mineral Exploration Inc. Reports Drilling Results from the Ishkoday Project'
VASS = 'Laurion Mineral Exploration Inc. Engages Douglas Vass as Strategic Advisor'
JAN12_TEXT = (
    'NEWS RELEASE\nToronto, Ontario - January 12, 2024 - '
    + JAN12 + '\nLaurion Mineral Exploration Inc. ("Laurion" or the "Company") is pleased to report '
    'assay results from its 2023 drilling program at the Ishkoday Project ... ' * 3
)


class KeepsHeadlineTests(TestCase):
    def setUp(self):
        self.co = Company.objects.create(name='Laurion Mineral Exploration Inc.', slug='laurion')

    def row(self, title, text='', url=LAURION_URL):
        return NewsRelease.objects.create(company=self.co, title=title, url=url, full_text=text,
                                          release_type='other', release_date=date(2024, 1, 12))

    def crawl(self, title, url=LAURION_URL):
        obj, created = NewsRelease.upsert_from_scrape(self.co, url, defaults={'title': title},
                                                      create_defaults={'release_date': date(2024, 1, 12)})
        self.assertFalse(created)
        obj.refresh_from_db()
        return obj

    def test_a_headline_the_text_states_is_kept_against_one_it_does_not(self):
        r = self.row(JAN12, JAN12_TEXT)
        self.assertEqual(self.crawl(VASS).title, JAN12)
        self.assertEqual(r.pk, NewsRelease.objects.get().pk)

    def test_a_headline_the_text_states_replaces_one_it_does_not(self):
        # The crawler's own glue taken off (Karus, 2026-12-03): the clean
        # headline is in the text, the stored one is not.
        glued = 'Latest · January 12, 2024' + JAN12 + 'Read release'
        self.row(glued, JAN12_TEXT)
        self.assertEqual(self.crawl(JAN12).title, JAN12)

    def test_a_short_form_does_not_replace_the_headline(self):
        self.row(JAN12, JAN12_TEXT)
        self.assertEqual(self.crawl('Ishkoday: drilling results').title, JAN12)

    def test_without_a_text_the_crawl_decides(self):
        self.row(JAN12)
        self.assertEqual(self.crawl(VASS).title, VASS)

    def test_a_text_that_states_neither_lets_the_crawl_decide(self):
        self.row(JAN12, 'Cookie settings. We use cookies to improve your experience ' * 20)
        self.assertEqual(self.crawl(VASS).title, VASS)

    def test_a_text_that_states_both_lets_the_crawl_decide(self):
        # A news list stored as a text names every headline.
        self.row(JAN12, 'Latest news\n' + VASS + '\n' + JAN12 + '\n' + 'More news ' * 50)
        self.assertEqual(self.crawl(VASS).title, VASS)

    def test_the_address_still_moves_when_the_headline_is_kept(self):
        self.row(JAN12, JAN12_TEXT, url='http://laurion.ca/news/2024/Jan12.pdf')
        obj = self.crawl(VASS, url=LAURION_URL)
        self.assertEqual((obj.title, obj.url), (JAN12, LAURION_URL))

    def test_the_same_headline_is_not_a_change(self):
        self.row(JAN12, JAN12_TEXT)
        with self.assertNoLogs('core.models.news', level='INFO'):
            self.assertEqual(self.crawl(JAN12.upper()).title, JAN12.upper())
