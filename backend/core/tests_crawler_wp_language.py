"""A bilingual WordPress site's English posts, and the French headlines the
language check let through (2026-11-24). No database.

Midland's root REST API lists its French posts and /en/wp-json its English
ones; only the root was asked, so the English archive before 2024 was never
read and a history crawl stored ten French headlines.
"""

import asyncio
from datetime import datetime, timedelta

from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc
from core.news_language import is_french_title

BASE = 'https://midland.test'


def post(n, language='', days_ago=0, title=None):
    day = datetime.now() - timedelta(days=days_ago)
    prefix = f'/{language}' if language else ''
    return {
        'title': {'rendered': title or f'Midland Begins a Drilling Program on Project {n}'},
        'link': f'{BASE}{prefix}/{day:%Y/%m/%d}/release-{n}/',
        'date': f'{day:%Y-%m-%d}T09:00:00',
    }


class _Session:
    """Answers each REST address from a dict; anything else is a 404."""

    def __init__(self, answers):
        self.answers = answers
        self.asked = []

    def get(self, url, *args, **kwargs):
        self.asked.append(url)
        answer = self.answers.get(url)
        session = self

        class _Response:
            status = answer if isinstance(answer, int) else (200 if answer is not None else 404)
            headers = {'Content-Type': 'application/json' if isinstance(answer, list) else 'text/html'}

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def read(self):
                raise AssertionError('read through _read_json_capped only')

        async def read_json(response):
            return session.answers[url]

        self._read_json = read_json
        return _Response()


def read(answers, language='en', months=48):
    session = _Session(answers)
    cutoff = datetime.now() - timedelta(days=months * 30)

    async def go():
        original = wc._read_json_capped

        async def fake(response):
            return await session._read_json(response)

        wc._read_json_capped = fake
        try:
            return await wc._wp_api_posts(session, f'{BASE}/wp-json/wp/v2/posts?per_page=100',
                                          BASE, language, cutoff)
        finally:
            wc._read_json_capped = original

    posts, status, address = asyncio.run(go())
    return posts, status, address, session.asked


class LanguageDirTests(SimpleTestCase):
    def test_the_known_address_names_the_directory(self):
        self.assertEqual(wc._language_dir('https://midland.test/en/news/'), 'en')
        self.assertEqual(wc._language_dir(None, '', 'https://midland.test/en'), 'en')
        self.assertEqual(wc._language_dir('https://midland.test/EN/news'), 'en')

    def test_no_directory(self):
        for address in ('https://x.test/news/', 'https://x.test/energy/news', 'https://x.test/',
                        'https://x.test/fr/nouvelles/', None):
            self.assertEqual(wc._language_dir(address), '', address)


class WordPressLanguageTests(SimpleTestCase):
    ROOT = f'{BASE}/wp-json/wp/v2/posts?per_page=100'
    EN = f'{BASE}/en/wp-json/wp/v2/posts?per_page=100'

    def test_the_english_api_replaces_the_french_root(self):
        french = [post(n, title='Midland annonce la clôture d’un placement privé') for n in range(5)]
        english = [post(n, 'en') for n in range(4)]
        posts, status, address, asked = read({self.ROOT: french, self.EN: english})
        self.assertEqual(status, 200)
        self.assertEqual(address, self.EN)
        self.assertEqual([p['link'] for p in posts], [p['link'] for p in english])
        self.assertEqual(asked, [self.ROOT, self.EN])

    def test_the_root_is_kept_when_the_directory_has_no_api(self):
        french = [post(n) for n in range(5)]
        posts, _, address, asked = read({self.ROOT: french})
        self.assertEqual(address, self.ROOT)
        self.assertEqual(len(posts), 5)
        self.assertEqual(asked, [self.ROOT, self.EN])

    def test_the_root_is_kept_when_the_directory_answers_the_same_posts(self):
        # A site that ignores the directory and serves the root list again.
        root = [post(n) for n in range(5)]
        posts, _, address, _ = read({self.ROOT: root, self.EN: root})
        self.assertEqual(address, self.ROOT)

    def test_the_root_is_kept_when_the_directory_is_a_second_address_for_the_same_posts(self):
        # English at / and at /en/ alike: the stored addresses are the root's.
        root = [post(n) for n in range(6)]
        alias = [post(n, 'en') for n in range(6)]
        posts, _, address, _ = read({self.ROOT: root, self.EN: alias})
        self.assertEqual(address, self.ROOT)
        self.assertEqual([p['link'] for p in posts], [p['link'] for p in root])

    def test_a_root_already_under_the_directory_is_not_asked_twice(self):
        english = [post(n, 'en') for n in range(5)]
        posts, _, address, asked = read({self.ROOT: english})
        self.assertEqual(asked, [self.ROOT])
        self.assertEqual(address, self.ROOT)

    def test_a_site_with_no_directory_is_asked_once(self):
        posts, _, _, asked = read({self.ROOT: [post(n) for n in range(5)]}, language='')
        self.assertEqual(asked, [self.ROOT])
        self.assertEqual(len(posts), 5)

    def test_a_refusal_is_reported(self):
        posts, status, _, asked = read({self.ROOT: 429})
        self.assertIsNone(posts)
        self.assertEqual(status, 429)
        self.assertEqual(asked, [self.ROOT])

    def test_not_a_post_list(self):
        for answer in ([], [{'id': 1}], ['x']):
            posts, status, _, _ = read({self.ROOT: answer}, language='')
            self.assertIsNone(posts, answer)


class WordPressOlderPagesTests(SimpleTestCase):
    ROOT = f'{BASE}/wp-json/wp/v2/posts?per_page=100'

    def page(self, start, days_per_post=5, size=100):
        return [post(n, days_ago=n * days_per_post) for n in range(start, start + size)]

    def test_older_pages_are_read_while_the_window_reaches_them(self):
        # 100 posts end 495 days back, inside 48 months: page 2 is wanted;
        # it ends 995 days back, still inside; page 3 is short and ends it.
        answers = {self.ROOT: self.page(0), f'{self.ROOT}&page=2': self.page(100),
                   f'{self.ROOT}&page=3': self.page(200, size=30)}
        posts, _, _, asked = read(answers, language='')
        self.assertEqual(len(posts), 230)
        self.assertEqual(asked, [self.ROOT, f'{self.ROOT}&page=2', f'{self.ROOT}&page=3'])

    def test_a_page_that_ends_before_the_window_is_the_last(self):
        # The daily crawl's three months: the first page already ends 495 days back.
        posts, _, _, asked = read({self.ROOT: self.page(0), f'{self.ROOT}&page=2': self.page(100)},
                                  language='', months=3)
        self.assertEqual(asked, [self.ROOT])
        self.assertEqual(len(posts), 100)

    def test_a_short_first_page_is_the_whole_list(self):
        posts, _, _, asked = read({self.ROOT: self.page(0, size=51)}, language='')
        self.assertEqual(asked, [self.ROOT])

    def test_no_more_than_the_page_limit(self):
        answers = {self.ROOT: self.page(0, days_per_post=0)}
        for n in range(2, 12):
            answers[f'{self.ROOT}&page={n}'] = self.page(0, days_per_post=0)
        posts, _, _, asked = read(answers, language='')
        self.assertEqual(len(asked), wc.WP_API_MAX_PAGES)

    def test_older_pages_are_read_from_the_english_api(self):
        en = f'{BASE}/en/wp-json/wp/v2/posts?per_page=100'
        french = [post(n, title=f'Midland débute un programme de forage sur le projet {n}') for n in range(100)]
        english = [post(n, 'en', days_ago=n * 5) for n in range(100)]
        older = [post(n, 'en', days_ago=n * 5) for n in range(100, 120)]
        posts, _, address, asked = read({self.ROOT: french, en: english, f'{en}&page=2': older})
        self.assertEqual(address, en)
        self.assertEqual(len(posts), 120)
        self.assertEqual(asked, [self.ROOT, en, f'{en}&page=2'])


class FrenchTitles2026_11_24(SimpleTestCase):
    def test_the_headlines_the_history_crawl_stored(self):
        for title in (
            'Exploration Midland annonce l’octroi d’options',
            'Simon Lussier se joint au conseil d’administration de Midland',
            'Midland et Probe Gold recommencent des travaux sur la découverte en '
            'cuivre-or-argent-molybdène sur l’option La Peltrie',
            'Midland identifie des minéralisations en cuivre-or-molybdène-argent sur le projet Saruman',
            'Midland et Probe Gold annoncent les résultats de sols (MMI) sur la découverte',
            'Midland annonce un placement privé d’actions accréditives avec investissement '
            'stratégique de Centerra Gold',
            'Midland annonce la clôture d’un placement privé de 6,1 million $ avec investissement '
            'stratégique de Centerra Gold',
            'Midland découvre un important système minéralisé à or-zinc-argent sur son projet '
            'Caniapisc Au à la Baie James',
            'Midland et Rio Tinto recommencent le forage sur les extensions de la zone '
            'nickel-cuivre Santos du projet Tête Nord',
            "NioBay annonce l'élection des administrateurs",
            'HARFANG COMPLÈTE UN FINANCEMENT ACCRÉDITIF',
        ):
            self.assertTrue(is_french_title(title), title)

    def test_english_headlines_naming_a_metal_or_a_french_place_stay(self):
        for title in (
            'Probe Gold Intersects 3.2 g/t Gold over 40 Metres at Val-d’Or East',
            'Midland and Probe Gold Resume Work on the La Peltrie Option',
            'Centerra Gold Makes Strategic Investment in Midland',
            'Radisson Drills 12 g/t Gold at O’Brien',
            'Côté Gold Mine Achieves Commercial Production',
            'D’Arcy Resources Begins Drilling at Lac des Iles',
            'Silver Storm Mining Ltd. La Parrilla Complex Update',
            'Gold Royalty Corp. Third Quarter 2026',
        ):
            self.assertFalse(is_french_title(title), title)

    def test_an_intercept_in_french(self):
        """Niobay's twin of 2026-12-03, stored beside its English release:
        'intercepte', 'mètre' and 'jusqu’à' were not French words to the rule."""
        self.assertTrue(is_french_title('NioBay intercepte jusqu’à 1,03 % sur 1 mètre en Nb2O5 et de 0,16 % en Ta2O5'))
        self.assertFalse(is_french_title('NioBay Intercepts up to 1.03% Nb2O5 Over 1 Metre and 0.16% Ta2O5'))
