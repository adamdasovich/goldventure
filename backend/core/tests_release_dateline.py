"""A fresh row's listing date moved to its dateline (2026-12-03,
`news_bodies.set_off_dateline`, `dateline_correction`, `align_to_dateline`).

A listing dates a release by the day the site posted it: Andina Copper's
addresses end in the posting time ('...-2026-02-17-030002' for a release
datelined February 16), NexGold's site posted GlobeNewswire's release of
March 25, 2026 on the 31st. The first stored text of a row the crawl has just
made corrects the date when its opening writes the dateline as one.
"""
from datetime import date, timedelta
from unittest import mock

from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from core.models import Company, NewsRelease
from core.news_bodies import align_to_dateline, dateline_correction, set_off_dateline

NEXGOLD = ("NexGold Initiates 30,000-Metre Infill Drill Program at the Goldboro Gold Project in Nova Scotia "
           "TORONTO, March 25, 2026 (GLOBE NEWSWIRE) — NexGold Mining Corp. (TSXV: NEXG) is pleased to announce "
           "it has commenced a detailed Reverse Circulation infill drill program at Goldboro. " * 2)


class SetOffDatelineTests(SimpleTestCase):
    T = 'Company Announces Something'

    def read(self, opening, posted=None):
        return set_off_dateline(self.T, f'{self.T} {opening} The Company is pleased to report results.', posted)

    def test_the_dateline_forms(self):
        self.assertEqual(self.read('Toronto, Ontario, April 11, 2025 – Bold Ventures Inc.'), date(2025, 4, 11))
        self.assertEqual(self.read('MONTREAL, May 26, 2026 (GLOBE NEWSWIRE) -- Osisko'), date(2026, 5, 26))
        self.assertEqual(self.read('HALIFAX, NS, Nov. 3, 2022 /CNW/ - GoGold'), date(2022, 11, 3))
        self.assertEqual(self.read('1 October 2025 - Vancouver - Andina Copper'), date(2025, 10, 1))
        self.assertEqual(self.read('October 7, 2025 - TheNewswire - Vancouver'), date(2025, 10, 7))
        self.assertEqual(self.read('Ottawa, Ontario (February 27, 2026) – Northern Shield'), date(2026, 2, 27))
        self.assertEqual(self.read('VANCOUVER, BC / ACCESSWIRE / December 2, 2026 / Company'), date(2026, 12, 2))
        self.assertEqual(self.read('Vancouver, British Columbia--(Newsfile Corp. - December 2, 2026) - Andina'),
                         date(2026, 12, 2))

    def test_a_first_date_not_set_off_ends_the_search(self):
        # Prospector: the dateline ends in a full stop; the set-off date
        # further down is an earlier release ('dated ... August 28, 2026 (the').
        self.assertIsNone(self.read('Vancouver, BC September 2nd, 2026. Prospector announced the sale, previously '
                                    'announced in news releases of July 31, 2026 – and more'))
        # A quarter end in a sub-headline is not a dateline.
        self.assertIsNone(self.read('Record output in the quarter, June 30, 2026 quarter. HALIFAX, July 9, 2026 /CNW/'))
        # ... unless the release says it looks back to it ("three months to").
        self.assertEqual(self.read('Output for the three months to June 30, 2026 rose. HALIFAX, July 9, 2026 /CNW/'),
                         date(2026, 7, 9))

    def test_a_bracket_opening_a_definition_is_not_a_dateline(self):
        self.assertIsNone(self.read('Vancouver, BC – Prospector Metals Corp. sold the assets, its news releases '
                                    'of August 28, 2026 (the "Transaction")'))

    def test_a_posting_stamp_over_the_release_is_read_past(self):
        opening = 'June 9, 2026 Download PDF Reno, Nevada – June 4, 2026 – Western Exploration Inc.'
        self.assertEqual(self.read(opening, posted=date(2026, 6, 9)), date(2026, 6, 4))
        self.assertIsNone(self.read(opening, posted=date(2026, 6, 10)))   # not the stored day: not a stamp
        # Radius: a stamp and no dated dateline; the next date is not set off.
        self.assertIsNone(self.read('July 21, 2026 View PDF Vancouver, British Columbia – Radius Gold Inc. visited '
                                    'the property on July 15, 2026 and', posted=date(2026, 7, 21)))

    def test_a_date_referred_back_to_is_skipped(self):
        self.assertEqual(self.read('Further to its news release dated March 2, 2026 - Vancouver, March 5, 2026 – Co'),
                         date(2026, 3, 5))


class AlignToDatelineTests(TestCase):
    def setUp(self):
        self.co = Company.objects.create(name='NexGold Mining Corp.', ticker_symbol='NEXG', exchange='tsxv')
        self.rel = NewsRelease.objects.create(
            company=self.co, title='NexGold Initiates 30,000-Metre Infill Drill Program at the Goldboro Gold Project '
                                   'in Nova Scotia',
            url='https://nexgold.com/news/infill-drill-program', release_date=date(2026, 3, 31))
        self.made(date(2026, 3, 31))

    def made(self, day, hour=11):
        at = timezone.make_aware(timezone.datetime(day.year, day.month, day.day, hour, 0))
        NewsRelease.objects.filter(id=self.rel.id).update(created_at=at)
        self.rel.refresh_from_db()
        return at

    def now(self, days=0):
        return self.rel.created_at + timedelta(days=days)

    def test_a_fresh_row_takes_its_dateline(self):
        with mock.patch('django.utils.timezone.now', return_value=self.now(0)):
            self.assertTrue(align_to_dateline(self.rel, NEXGOLD))
        self.rel.refresh_from_db()
        self.assertEqual(self.rel.release_date, date(2026, 3, 25))

    def test_an_old_row_is_left(self):
        self.assertIsNone(dateline_correction(self.rel, NEXGOLD, now=self.now(8)))
        self.assertEqual(dateline_correction(self.rel, NEXGOLD, now=self.now(6)), date(2026, 3, 25))

    def test_a_row_made_long_after_its_date_is_left(self):
        self.made(date(2026, 4, 6))   # a history crawl's row: the date is not a posting day
        self.assertIsNone(dateline_correction(self.rel, NEXGOLD, now=self.now(0)))

    def test_more_than_a_week_or_a_later_dateline_is_left(self):
        late = NEXGOLD.replace('March 25, 2026', 'March 20, 2026')
        self.assertIsNone(dateline_correction(self.rel, late, now=self.now(0)))
        later = NEXGOLD.replace('March 25, 2026', 'April 2, 2026')
        self.assertIsNone(dateline_correction(self.rel, later, now=self.now(0)))
        same = NEXGOLD.replace('March 25, 2026', 'March 31, 2026')
        self.assertIsNone(dateline_correction(self.rel, same, now=self.now(0)))

    def test_asx_keeps_sydneys_day(self):
        Company.objects.filter(id=self.co.id).update(exchange='asx')
        self.rel = NewsRelease.objects.select_related('company').get(id=self.rel.id)
        self.assertIsNone(dateline_correction(self.rel, NEXGOLD, now=self.now(0)))

    def test_a_dual_listed_issuer_marked_as_filing_exchange_forms_keeps_its_day(self):
        # Mithril, Resouro and AuMEGA are stored under their TSX-V listing.
        Company.objects.filter(id=self.co.id).update(exchange='tsxv', files_exchange_forms=True)
        self.rel = NewsRelease.objects.select_related('company').get(id=self.rel.id)
        self.assertIsNone(dateline_correction(self.rel, NEXGOLD, now=self.now(0)))
        Company.objects.filter(id=self.co.id).update(files_exchange_forms=False)
        self.rel = NewsRelease.objects.select_related('company').get(id=self.rel.id)
        self.assertEqual(dateline_correction(self.rel, NEXGOLD, now=self.now(0)), date(2026, 3, 25))

    def test_a_twin_on_the_dateline_keeps_the_date(self):
        NewsRelease.objects.create(company=self.co, title=self.rel.title, url='https://nexgold.com/news/infill.pdf',
                                   release_date=date(2026, 3, 25))
        with mock.patch('django.utils.timezone.now', return_value=self.now(0)):
            self.assertFalse(align_to_dateline(self.rel, NEXGOLD))
        self.rel.refresh_from_db()
        self.assertEqual(self.rel.release_date, date(2026, 3, 31))

    def test_never_raises(self):
        with mock.patch('core.news_bodies.dateline_correction', side_effect=RuntimeError('boom')):
            self.assertFalse(align_to_dateline(self.rel, NEXGOLD))


class FetchStoresTheDatelineTests(TestCase):
    """fetch_and_store_body moves the date before the text is chunked."""

    def test_the_chunks_get_the_dateline(self):
        from core import news_bodies
        co = Company.objects.create(name='NexGold Mining Corp.', ticker_symbol='NEXG', exchange='tsxv')
        rel = NewsRelease.objects.create(
            company=co, title='NexGold Initiates 30,000-Metre Infill Drill Program at the Goldboro Gold Project '
                              'in Nova Scotia',
            url='https://nexgold.com/news/infill-drill-program', release_date=date(2026, 3, 31))
        made = timezone.make_aware(timezone.datetime(2026, 3, 31, 11, 0))
        NewsRelease.objects.filter(id=rel.id).update(created_at=made)
        rel.refresh_from_db()
        seen = {}

        def process(self_, kind, rid, company, title, url, release_date, existing_text=None):
            seen['date'] = release_date
            NewsRelease.objects.filter(id=rid).update(full_text=existing_text)
            return 1

        walk = mock.Mock(browser_left_out=False, read_something=True, notes=[], unsafe=False, landed=rel.url,
                         links=[])
        with mock.patch.object(news_bodies, '_walk', return_value=(('page', NEXGOLD, 'page', True), walk, [])), \
                mock.patch('mcp_servers.news_content_processor.NewsContentProcessor._process_news_item', process), \
                mock.patch('django.utils.timezone.now', return_value=rel.created_at):
            status = news_bodies.fetch_and_store_body(rel)
        self.assertEqual(status, 'stored')
        self.assertEqual(seen['date'], date(2026, 3, 25))
        rel.refresh_from_db()
        self.assertEqual(rel.release_date, date(2026, 3, 25))
