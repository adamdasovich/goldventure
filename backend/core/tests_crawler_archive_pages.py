"""The older pages of a known listing (website_crawler._ArchiveWalk).

A crawl over more than six months read the known news page and stopped
there. Talisker's listing has 25 numbered pages and three year pages,
Silver Hammer's a page per year; the forms below are the ones a read of
353 listings found on 2026-11-23. No database, no network."""
import asyncio
from datetime import datetime, timedelta
from unittest import mock

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from core.tests_changes_2026_11_17 import FakeCrawler, NoApiSession, failed, page_result
from mcp_servers import website_crawler as wc


def soup(html):
    return BeautifulSoup(html, 'html.parser')


def place(url):
    return wc._archive_place(url)


class ArchivePlaceTests(SimpleTestCase):
    def test_a_year_or_a_page_number_is_taken_out_of_the_listing(self):
        listing = place('https://www.taliskerresources.com/news/news-releases/')
        self.assertEqual(listing, ('taliskerresources.com', '/news/news-releases', (), None, None, 0))
        for url, year, chain, number in (
                ('https://www.taliskerresources.com/news/news-releases/2025', 2025, None, 0),
                ('https://taliskerresources.com/news/news-releases/2025/', 2025, None, 0),
                ('https://www.taliskerresources.com/news/news-releases/page2', None, 'path', 2),
                ('https://www.taliskerresources.com/news/news-releases/2025/page4', 2025, 'path', 4),
                ('https://www.taliskerresources.com/news/news-releases/page/3/', None, 'path', 3),
                ('https://www.taliskerresources.com/news/news-releases?page=7', None, 'page', 7),
                ('https://www.taliskerresources.com/news/news-releases/?year=2024', 2024, None, 0)):
            found = place(url)
            self.assertEqual(found[:3], listing[:3], url)
            self.assertEqual((found.year, found.chain, found.number), (year, chain, number), url)

    def test_a_year_written_with_a_hyphen(self):
        # Cerrado: /news-media/news-2026, its other years and their pages.
        listing = place('https://www.cerradogold.com/news-media/news-2026')
        self.assertEqual((listing.base, listing.year), ('/news-media/news', 2026))
        older = place('https://www.cerradogold.com/news-media/news-2025')
        self.assertEqual((older[:3], older.year), (listing[:3], 2025))
        paged = place('https://www.cerradogold.com/news-media/news-2026?start=10')
        self.assertEqual((paged[:4], paged.chain, paged.number), (listing[:4], 'start', 10))

    def test_the_page_keys_of_webflow_elementor_and_wordpress(self):
        for key in ('page', 'paged', 'rg_page', '72ef64b7_page', 'e-page-01d083e', 'query-0-page', 'start'):
            self.assertTrue(wc._is_page_key(key), key)
            found = place(f'https://junior.test/news?{key}=2')
            self.assertEqual((found.base, found.rest, found.chain, found.number), ('/news', (), key, 2), key)

    def test_what_is_not_a_page_number(self):
        for key in ('page_id', 'id', 'p', 'lang', 'news_id'):
            self.assertFalse(wc._is_page_key(key), key)
        # A WordPress page id stays part of the address: another page altogether.
        self.assertEqual(place('https://junior.test/?page_id=326').rest, (('page_id', '326'),))
        # Squarespace's cursor is a timestamp, not a page number: since
        # 2026-11-24 it is followed as its own run (tests_crawler_squarespace_cursor),
        # and it never reads as page 1,745,812,860,449 of a numbered one.
        cursor = place('https://junior.test/news?offset=1745812860449')
        self.assertEqual(cursor.chain, 'offset')
        self.assertNotEqual(cursor.number, 1745812860449)

    def test_a_query_that_is_not_about_pages_keeps_listings_apart(self):
        self.assertNotEqual(place('https://junior.test/news?category=media')[:3],
                            place('https://junior.test/news')[:3])
        # Blue Lagoon: the year in the query, the page in the path.
        found = place('https://bluelagoonresources.com/news/page/2/?current_year=2026')
        self.assertEqual(found, ('bluelagoonresources.com', '/news', (), 2026, 'path', 2))

    def test_addresses_it_cannot_place(self):
        for url in ('mailto:ir@junior.test', '/news/2025', 'https://junior.test/news/page/2/?page=3',
                    'https://junior.test/news?year=2025&current_year=2024'):
            self.assertIsNone(place(url), url)


TALISKER = 'https://www.taliskerresources.com/news/news-releases/'
TALISKER_LISTING = '''
<a href="/news/news-releases/2026">2026</a><a href="/news/news-releases/2025">2025</a>
<a href="/news/news-releases/2024">2024</a>
<a href="/news/news-releases/talisker-provides-ore-sorter-facility-construction-19640/">Talisker Provides Ore
 Sorter Facility Construction Update</a>
<a href="/news/news-releases/page2">2</a><a href="/news/news-releases/page3">3</a>
<a href="/news/news-releases/page10">10</a><a href="/news/news-releases/page25">25</a>
<a href="/projects/2025">Drilling in 2025</a><a href="https://www.sedarplus.ca/page2">SEDAR+</a>
'''
TALISKER_2025 = '''
<a href="/news/news-releases/2026">2026</a><a href="/news/news-releases/2024">2024</a>
<a href="/news/news-releases/2025/">1</a><a href="/news/news-releases/2025/page2">2</a>
<a href="/news/news-releases/2025/page3">3</a><a href="/news/news-releases/2025/page4">4</a>
'''


class LinksTests(SimpleTestCase):
    def links(self, html, url):
        return wc._archive_links(soup(html), url)

    def test_the_next_page_is_the_lowest_number_above_the_page(self):
        links = self.links(TALISKER_LISTING, TALISKER)
        following = wc._next_pages(links, place(TALISKER))
        self.assertEqual([u for u, _p in following], ['https://www.taliskerresources.com/news/news-releases/page2'])
        page3 = 'https://www.taliskerresources.com/news/news-releases/page3'
        html = TALISKER_LISTING.replace('page3">3', 'page4">4')
        self.assertEqual([u for u, _p in wc._next_pages(self.links(html, page3), place(page3))],
                         ['https://www.taliskerresources.com/news/news-releases/page4'])

    def test_the_last_page_has_no_next(self):
        page25 = 'https://www.taliskerresources.com/news/news-releases/page25'
        self.assertEqual(wc._next_pages(self.links(TALISKER_LISTING, page25), place(page25)), [])

    def test_a_year_page_continues_with_its_own_pages(self):
        url = 'https://www.taliskerresources.com/news/news-releases/2025'
        following = wc._next_pages(self.links(TALISKER_2025, url), place(url))
        self.assertEqual([u for u, _p in following],
                         ['https://www.taliskerresources.com/news/news-releases/2025/page2'])
        # The listing's own run is not the year's.
        self.assertEqual(wc._next_pages(self.links(TALISKER_LISTING, url), place(url)), [])

    def test_the_years_of_the_window_newest_first(self):
        links = self.links(TALISKER_LISTING, TALISKER)
        years = wc._year_pages(links, place(TALISKER), 2025, 2026)
        self.assertEqual([p.year for _u, p in years], [2026, 2025])
        self.assertEqual(years[0][0], 'https://www.taliskerresources.com/news/news-releases/2026')
        # /projects/2025 is another section's year.
        self.assertEqual(len(wc._year_pages(links, place(TALISKER), 2000, 2030)), 3)

    def test_a_listing_that_is_a_year_takes_the_other_years(self):
        url = 'https://orestone.ca/news/2026'
        html = ('<a href="/news/2026/">2026</a><a href="/news/2025/">2025</a><a href="/news/2019/">2019</a>'
                '<a href="/news/2025/orestone-drills-captain">Orestone Drills 240 Metres at Captain</a>')
        years = wc._year_pages(self.links(html, url), place(url), 2022, 2026)
        self.assertEqual([u for u, _p in years], ['https://orestone.ca/news/2025/'])

    def test_a_year_menu_counts_when_its_values_are_addresses(self):
        url = 'https://silvertigermetals.com/news/2026'
        menu = ('<select><option value="">Year</option>'
                '<option value="https://silvertigermetals.com/news/2025/">2025</option>'
                '<option value="/news/2024/">2024</option></select>')
        years = wc._year_pages(self.links(menu, url), place(url), 2022, 2026)
        self.assertEqual([p.year for _u, p in years], [2025, 2024])
        # Bare years are a script's values; joined to the address they would
        # name /news/2025 on a listing nobody linked it from.
        scripted = '<select><option value="2025">2025</option><option value="2024">2024</option></select>'
        self.assertEqual(self.links(scripted, 'https://nevadaking.ca/news/'), [])

    def test_rel_next_is_a_link_like_any_other(self):
        url = 'https://newfoundgold.ca/en/news-releases'
        html = '<head><link rel="next" href="https://newfoundgold.ca/en/news-releases/page/2/"></head>'
        self.assertEqual([u for u, _p in wc._next_pages(self.links(html, url), place(url))],
                         ['https://newfoundgold.ca/en/news-releases/page/2/'])
        self.assertEqual(self.links('<link rel="stylesheet" href="/news-releases/page/2/">', url), [])

    def test_rel_next_at_another_address_counts_when_it_is_numbered(self):
        # K2 Gold: the list set into /investors/news continues at /news/page/2/.
        url = 'https://k2gold.com/investors/news'
        html = '<head><link rel="next" href="https://k2gold.com/news/page/2/"></head>'
        self.assertEqual(wc._next_pages(self.links(html, url), place(url)), [])
        self.assertEqual([u for u, _p in wc._rel_next_page(soup(html), url, place(url))],
                         ['https://k2gold.com/news/page/2/'])
        # On a single post rel="next" is the next post; another host is not followed.
        for href in ('https://k2gold.com/k2-gold-drills-240-metres-at-wels/', 'https://newswire.test/page/2/'):
            self.assertEqual(wc._rel_next_page(soup(f'<link rel="next" href="{href}">'), url, place(url)), [], href)

    def test_each_list_on_a_page_has_its_own_run(self):
        # Avino (Webflow): three lists, each with its own key.
        url = 'https://www.avino.com/news-media'
        html = ('<a href="?72ef64b7_page=2">Next</a><a href="?73047391_page=2">Next</a>'
                '<a href="?72ef64b7_page=3">3</a>')
        first = wc._next_pages(self.links(html, url), place(url))
        self.assertEqual(sorted(p.chain for _u, p in first), ['72ef64b7_page', '73047391_page'])
        self.assertEqual({p.number for _u, p in first}, {2})
        page2 = 'https://www.avino.com/news-media?72ef64b7_page=2'
        self.assertEqual([p.number for _u, p in wc._next_pages(self.links(html, page2), place(page2))], [3])


# ── the sweep ───────────────────────────────────────────────────────────────

SITE = 'https://junior.test'
KNOWN = f'{SITE}/media'
TODAY = datetime.now()
# One of the sweep's last guesses; nothing before the sweep asks for it (the
# home page, its very last, is also read before the sweep starts).
LATE_PATTERN = f'{SITE}/news-and-updates/news/default.aspx'


def release_rows(days_ago):
    return ''.join(
        f'<div class="w-dyn-item"><a href="/media/junior-mines-drill-results-hole-{d}">'
        f'<div class="date-tag">{TODAY - timedelta(days=d):%B %d, %Y}</div>'
        f'<h4>Junior Mines Reports Drill Results from Hole JM-{d} at Main Zone</h4></a></div>'
        for d in days_ago)


def listing_page(days_ago, links=()):
    """A page of releases. Three rows at least: the strategy that reads
    this markup takes fewer for something else (WEBFLOW_MIN_ITEMS)."""
    assert len(days_ago) >= wc.WEBFLOW_MIN_ITEMS
    nav = ''.join(f'<a href="{href}">{text}</a>' for href, text in links)
    return page_result(f'<html><body><div class="w-dyn-items">{release_rows(days_ago)}</div>'
                       f'<nav>{nav}</nav></body></html>')


class ArchiveSweepTests(SimpleTestCase):
    def sweep(self, pages, months=48, **kwargs):
        """`pages`: address -> answer, or a function (url, n) that answers."""
        crawler = FakeCrawler(pages if callable(pages) else
                              lambda url, n: pages.get(url.rstrip('/'), failed(404)))
        with mock.patch.object(wc, 'AsyncWebCrawler', lambda config=None: crawler), \
                mock.patch.object(wc.aiohttp, 'ClientSession', NoApiSession), \
                mock.patch.object(wc, 'is_safe_url', return_value=True), \
                mock.patch.object(wc, '_news_browser_config', return_value=None):
            items, _successful = asyncio.run(wc.crawl_html_news_pages(SITE, months=months, **kwargs))
        return [c.rstrip('/') for c in crawler.calls], items

    PAGER = (('/media/page2', '2'), ('/media/page3', '3'), ('/media/page4', '4'), ('/media/page9', '9'))
    NUMBERED = {
        KNOWN: listing_page((5, 20, 41), PAGER),
        f'{KNOWN}/page2': listing_page((100, 200, 300), PAGER),
        f'{KNOWN}/page3': listing_page((600, 900, 1200), PAGER),
        f'{KNOWN}/page4': listing_page((1600, 1700, 1800), PAGER),     # all before the window
        f'{KNOWN}/page5': listing_page((2000, 2100, 2200), PAGER),
    }

    def test_numbered_pages_are_read_until_one_is_past_the_window(self):
        calls, items = self.sweep(self.NUMBERED, custom_news_url=KNOWN)
        self.assertEqual(len(items), 9)
        self.assertEqual([c for c in calls if '/page' in c],
                         [f'{KNOWN}/page2', f'{KNOWN}/page3', f'{KNOWN}/page4'])
        # The listing is current: once its pages are read the sweep ends.
        self.assertNotIn(f'{SITE}/news/all', calls)
        self.assertNotIn(f'{SITE}/press-releases', calls)

    def test_the_daily_crawl_reads_the_listing_alone(self):
        calls, items = self.sweep(self.NUMBERED, months=3, custom_news_url=KNOWN)
        self.assertEqual(len(items), 3)
        self.assertEqual([c for c in calls if '/page' in c], [])
        self.assertNotIn(f'{SITE}/news/all', calls)

    def test_a_cached_listing_is_followed_too(self):
        calls, items = self.sweep(self.NUMBERED, cached_news_url=KNOWN)
        self.assertEqual(len(items), 9)
        self.assertIn(f'{KNOWN}/page3', calls)

    def test_a_page_the_sweep_guessed_is_not_followed(self):
        pages = {f'{SITE}/news': listing_page((5, 20, 41), (('/news/page2', '2'),)),
                 f'{SITE}/news/page2': listing_page((100, 200, 300))}
        calls, items = self.sweep(pages)
        self.assertEqual(len(items), 3)
        self.assertNotIn(f'{SITE}/news/page2', calls)

    def year_links(self):
        return tuple((f'/media/{TODAY.year - back}/', str(TODAY.year - back)) for back in range(0, 7))

    def test_year_pages_inside_the_window(self):
        years = self.year_links()
        pages = {KNOWN: listing_page((5, 20, 41), years),
                 f'{KNOWN}/{TODAY.year}': listing_page((5, 20, 41), years),
                 f'{KNOWN}/{TODAY.year - 1}': listing_page((400, 450, 480), years),
                 f'{KNOWN}/{TODAY.year - 2}': listing_page((760, 800, 830), years),
                 f'{KNOWN}/{TODAY.year - 3}': listing_page((1130, 1160, 1190), years),
                 f'{KNOWN}/{TODAY.year - 5}': listing_page((1900, 1950, 1990), years)}
        calls, items = self.sweep(pages, custom_news_url=KNOWN)
        self.assertEqual(len(items), 12)
        first_year = (TODAY - timedelta(days=48 * 30)).year
        asked = [c for c in calls if c.startswith(f'{KNOWN}/')]
        self.assertEqual(asked, [f'{KNOWN}/{year}' for year in range(TODAY.year, first_year - 1, -1)])
        self.assertNotIn(f'{SITE}/news/all', calls)

    def test_a_year_page_that_repeats_the_listing_is_still_asked_for_its_page_2(self):
        # The listing shows the newest of the year and has no pages itself.
        year = f'{KNOWN}/{TODAY.year}'
        pager = ((f'/media/{TODAY.year}/page2', '2'),)
        pages = {KNOWN: listing_page((5, 20, 41), ((f'/media/{TODAY.year}/', str(TODAY.year)),)),
                 year: listing_page((5, 20, 41), pager),
                 f'{year}/page2': listing_page((60, 70, 80), pager)}
        calls, items = self.sweep(pages, custom_news_url=KNOWN)
        self.assertEqual(len(items), 6)
        self.assertIn(f'{year}/page2', calls)

    def test_where_the_listing_has_pages_a_year_that_adds_nothing_ends_there(self):
        year = f'{KNOWN}/{TODAY.year}'
        pages = {KNOWN: listing_page((5, 20, 41), (('/media/page2', '2'), (f'/media/{TODAY.year}/', 'This year'))),
                 f'{KNOWN}/page2': listing_page((60, 70, 80), (('/media/page2', '2'),)),
                 year: listing_page((5, 20, 41, 60, 70, 80), ((f'/media/{TODAY.year}/page2', '2'),)),
                 f'{year}/page2': listing_page((90, 95, 99))}
        calls, items = self.sweep(pages, custom_news_url=KNOWN)
        self.assertEqual(len(items), 6)
        self.assertEqual([c for c in calls if c.startswith(f'{KNOWN}/')], [f'{KNOWN}/page2', year])

    def test_the_most_pages_one_crawl_reads(self):
        pages = {KNOWN: listing_page((5, 20, 41), (('/media/page2', '2'),))}
        for n in range(2, 9):
            pages[f'{KNOWN}/page{n}'] = listing_page((n * 50, n * 50 + 7, n * 50 + 14),
                                                     ((f'/media/page{n + 1}', str(n + 1)),))
        with mock.patch.object(wc, 'ARCHIVE_PAGES_MAX', 3):
            calls, items = self.sweep(pages, custom_news_url=KNOWN)
        self.assertEqual([c for c in calls if '/page' in c], [f'{KNOWN}/page2', f'{KNOWN}/page3', f'{KNOWN}/page4'])
        self.assertEqual(len(items), 12)

    def test_rel_next_leads_to_the_archive_and_its_pages(self):
        first = page_result(f'<html><head><link rel="next" href="{SITE}/archive/page/2/"></head><body>'
                            f'<div class="w-dyn-items">{release_rows((5, 20, 41))}</div></body></html>')
        pages = {KNOWN: first,
                 f'{SITE}/archive/page/2': listing_page((100, 200, 300), (('/archive/page/3/', '3'),)),
                 f'{SITE}/archive/page/3': listing_page((400, 500, 600), (('/archive/page/2/', '2'),))}
        calls, items = self.sweep(pages, custom_news_url=KNOWN)
        self.assertEqual(len(items), 9)
        self.assertEqual([c for c in calls if '/archive/' in c], [f'{SITE}/archive/page/2', f'{SITE}/archive/page/3'])
        self.assertNotIn(f'{SITE}/news/all', calls)

    # A thorough crawl (the 48-month scrape) and the cached URL, which nobody
    # chose: its older pages are read and the sweep still runs in full.

    def test_thorough_a_cached_listing_has_its_older_pages_read_and_the_sweep_runs(self):
        calls, items = self.sweep(self.NUMBERED, cached_news_url=KNOWN, thorough=True)
        self.assertEqual(len(items), 9)
        older = [f'{KNOWN}/page2', f'{KNOWN}/page3', f'{KNOWN}/page4']
        self.assertEqual([c for c in calls if '/page' in c], older)
        # The older pages come right after the listing, before any guess.
        self.assertLess(calls.index(f'{KNOWN}/page4'), calls.index(f'{SITE}/news/all'))
        self.assertIn(LATE_PATTERN, calls, 'the sweep ran to its last patterns')

    def test_thorough_the_older_pages_are_read_on_their_own_time(self):
        # 200 s a page: two pages pass ARCHIVE_SECONDS_MAX and the third is
        # left; the sweep, limited to 300 s, still runs to its last pattern.
        class Clock(datetime):
            current = datetime.now()

            @classmethod
            def now(cls, tz=None):
                return cls.current

        def answer(url, n):
            if '/page' in url:
                Clock.current += timedelta(seconds=200)
            return self.NUMBERED.get(url.rstrip('/'), failed(404))

        with mock.patch.object(wc, 'datetime', Clock):
            calls, items = self.sweep(answer, cached_news_url=KNOWN, thorough=True)
        self.assertEqual([c for c in calls if '/page' in c], [f'{KNOWN}/page2', f'{KNOWN}/page3'])
        self.assertEqual(len(items), 9)
        self.assertIn(LATE_PATTERN, calls)
        # Any other crawl: the listing is current, so the sweep is over once
        # its older pages are read.
        Clock.current = datetime.now()
        with mock.patch.object(wc, 'datetime', Clock):
            calls, _items = self.sweep(answer, cached_news_url=KNOWN)
        self.assertNotIn(LATE_PATTERN, calls)

    def test_thorough_a_cached_listing_with_no_older_pages_does_not_end_the_sweep(self):
        pages = {KNOWN: listing_page((5, 20, 41))}
        calls, items = self.sweep(pages, cached_news_url=KNOWN, thorough=True)
        self.assertEqual(len(items), 3)
        self.assertIn(f'{SITE}/press-releases', calls)
        self.assertIn(LATE_PATTERN, calls, 'the sweep ran to its last patterns')
        # Any other crawl ends on it, as before.
        calls, _items = self.sweep(pages, cached_news_url=KNOWN)
        self.assertNotIn(f'{SITE}/press-releases', calls)

    def test_thorough_a_stale_cached_year_does_not_end_the_sweep(self):
        # Fifteen releases, none of the last 90 days: one old year of a listing.
        old = tuple(range(400, 400 + 15 * 7, 7))
        pages = {KNOWN: listing_page(old, (('/media/page2', '2'),)),
                 f'{KNOWN}/page2': listing_page((600, 620, 640))}
        calls, items = self.sweep(pages, cached_news_url=KNOWN, thorough=True)
        self.assertEqual(len(items), 18)
        self.assertIn(f'{KNOWN}/page2', calls)
        self.assertIn(f'{SITE}/press-releases', calls)
        calls, _items = self.sweep(pages, cached_news_url=KNOWN)
        self.assertNotIn(f'{SITE}/press-releases', calls)

    def test_thorough_a_chosen_listing_ends_the_sweep_as_ever(self):
        pages = {KNOWN: listing_page((5, 20, 41))}
        calls, _items = self.sweep(pages, custom_news_url=KNOWN, thorough=True)
        self.assertNotIn(f'{SITE}/press-releases', calls)

    def test_an_older_page_that_fails_ends_its_run_and_the_sweep_still_ends(self):
        pages = {KNOWN: listing_page((5, 20, 41), (('/media/page2', '2'),)),
                 f'{KNOWN}/page2': failed(503)}
        calls, items = self.sweep(pages, custom_news_url=KNOWN)
        self.assertEqual(len(items), 3)
        self.assertIn(f'{KNOWN}/page2', calls)
        self.assertNotIn(f'{SITE}/news/all', calls)


class ArchiveGapsTests(SimpleTestCase):
    """What the walk of 2026-11-23 left out, closed the same evening: a
    first scrape with no known address, a listing the WordPress API had
    already read, an older page that failed to load once."""

    sweep = ArchiveSweepTests.sweep

    def test_a_first_history_scrape_follows_the_listing_it_finds(self):
        pages = {f'{SITE}/news': listing_page((5, 20, 41), (('/news/page2', '2'),)),
                 f'{SITE}/news/page2': listing_page((100, 200, 300))}
        calls, items = self.sweep(pages, thorough=True)
        self.assertIn(f'{SITE}/news/page2', calls)
        self.assertEqual(len(items), 6)

    def test_a_listing_the_api_had_already_read_is_still_followed(self):
        from core.tests_crawler_cached_address import _posts, _wordpress_session
        pages = {KNOWN: listing_page((5, 20, 41), (('/media/page2', '2'),)),
                 f'{KNOWN}/page2': listing_page((100, 200, 300))}
        crawler = FakeCrawler(lambda url, n: pages.get(url.rstrip('/'), failed(404)))
        with mock.patch.object(wc, 'AsyncWebCrawler', lambda config=None: crawler), \
                mock.patch.object(wc.aiohttp, 'ClientSession', _wordpress_session(_posts((5, 20, 41)))), \
                mock.patch.object(wc, 'is_safe_url', return_value=True), \
                mock.patch.object(wc, '_news_browser_config', return_value=None):
            items, _successful = asyncio.run(wc.crawl_html_news_pages(SITE, months=48, cached_news_url=KNOWN))
        self.assertIn(f'{KNOWN}/page2', [c.rstrip('/') for c in crawler.calls])
        self.assertEqual(len(items), 6)

    def test_an_older_page_that_fails_once_is_asked_again(self):
        asked = {'page2': 0}

        def answer(url, n):
            url = url.rstrip('/')
            if url == f'{KNOWN}/page2':
                asked['page2'] += 1
                return failed(503) if asked['page2'] == 1 else listing_page((100, 200, 300))
            if url == KNOWN:
                return listing_page((5, 20, 41), (('/media/page2', '2'),))
            return failed(404)

        calls, items = self.sweep(answer, custom_news_url=KNOWN)
        self.assertEqual(asked['page2'], 2)
        self.assertEqual(len(items), 6)

    def test_a_page_that_fails_twice_is_not_asked_a_third_time(self):
        pages = {KNOWN: listing_page((5, 20, 41), (('/media/page2', '2'),)),
                 f'{KNOWN}/page2': failed(503)}
        calls, items = self.sweep(pages, custom_news_url=KNOWN)
        self.assertEqual(calls.count(f'{KNOWN}/page2'), 2)
        self.assertEqual(len(items), 3)
