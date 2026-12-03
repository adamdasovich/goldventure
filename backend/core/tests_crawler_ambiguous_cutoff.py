"""
An ambiguous numeric date is no longer cut by the crawl's window on its
first reading (mcp_servers/website_crawler.py, 2026-11-23).

`_add_news_item` dropped a release whose date read first as day-first fell
before the cutoff, though month-first put it inside the window, before
`resolve_ambiguous_dates` had read the site's order (only the Joomla list
checked its page's order itself). The item is now kept provisionally and
dropped after the resolve if the date it ends on is still before the cutoff.
"""

from datetime import datetime

from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

TITLE = 'Acme Gold Intersects 10.2 Metres of 4.1 g/t Gold at the Main Zone'
URL = 'https://acme.test/news/acme-intersects-main-zone'
# "03/11/2025" on a listing: 3 November month-first is inside a window that
# opens on 1 September 2025; 11 March day-first is before it.
CUTOFF = datetime(2025, 9, 1)
INSIDE, OUTSIDE = '2025-11-03', '2025-03-11'


def _day_first():
    return wc.AmbiguousDate(OUTSIDE, 'dmy', INSIDE)


def _add(date_value):
    news_by_url = {}
    added = wc._add_news_item(news_by_url, {'title': TITLE, 'url': URL, 'date': date_value}, CUTOFF, 'TEST')
    return added, list(news_by_url.values())


class AmbiguousCutoffTests(SimpleTestCase):
    def test_kept_until_the_sites_order_is_known_then_read_inside_the_window(self):
        added, items = _add(_day_first())
        self.assertTrue(added)
        self.assertEqual(wc.resolve_ambiguous_dates(items, {'mdy': 5, 'dmy': 0}), 1)
        kept = wc.drop_ambiguous_past_cutoff(items)
        self.assertEqual([i['date'] for i in kept], [INSIDE])
        self.assertNotIn(wc.AMBIGUOUS_CUTOFF_KEY, kept[0])

    def test_dropped_when_the_sites_order_is_the_first_reading(self):
        _added, items = _add(_day_first())
        wc.resolve_ambiguous_dates(items, {'mdy': 0, 'dmy': 5})
        self.assertEqual(wc.drop_ambiguous_past_cutoff(items), [])

    def test_dropped_when_the_site_says_nothing_either_way(self):
        _added, items = _add(_day_first())
        self.assertEqual(wc.resolve_ambiguous_dates(items, {}), 0)
        self.assertEqual(wc.drop_ambiguous_past_cutoff(items), [])

    def test_an_old_date_with_no_reading_inside_is_cut_at_once(self):
        self.assertEqual(_add('2025-05-20'), (False, []))
        self.assertEqual(_add(wc.AmbiguousDate('2024-03-04', 'dmy', '2024-04-03')), (False, []))

    def test_an_ordinary_date_inside_carries_no_mark(self):
        added, items = _add(INSIDE)
        self.assertTrue(added)
        self.assertNotIn(wc.AMBIGUOUS_CUTOFF_KEY, items[0])
        self.assertEqual(wc.drop_ambiguous_past_cutoff(items), items)


class LeadingMonthDayTests(SimpleTestCase):
    """Omai's /news/ prints the listing's month and day, no year, in front of
    each headline; three releases were stored a second time beside their PDF
    rows under those titles (2026-11-23)."""

    def test_the_listing_date_in_front_of_the_headline_comes_off(self):
        title, _ = wc.strip_title_furniture(
            'Nov 12 Omai Gold Intersects Multiple Gold Zones in Each Wenot Hole', '2026-11-12')
        self.assertEqual(title, 'Omai Gold Intersects Multiple Gold Zones in Each Wenot Hole')
        title, _ = wc.strip_title_furniture('Oct 08 Omai Gold Mobilizes Sixth Drill to Advance Exploration Targets',
                                            '2026-10-08')
        self.assertEqual(title, 'Omai Gold Mobilizes Sixth Drill to Advance Exploration Targets')

    def test_a_read_label_in_front_of_the_headline_comes_off(self):
        # Lode Gold's list (the 2026-11-16 resync proposed 50 such titles).
        title, _ = wc.strip_title_furniture('Read: LODE Gold Closes $1.51 Million Upsized Private Placement')
        self.assertEqual(title, 'LODE Gold Closes $1.51 Million Upsized Private Placement')
        title, _ = wc.strip_title_furniture('Readiness Review Completed at the Fremont Gold Mine Project')
        self.assertEqual(title, 'Readiness Review Completed at the Fremont Gold Mine Project')

    def test_another_date_or_no_listing_date_stays(self):
        for listing in ('2026-11-13', None):
            title, _ = wc.strip_title_furniture('Nov 12 Annual General Meeting Results Announced Today', listing)
            self.assertEqual(title, 'Nov 12 Annual General Meeting Results Announced Today', listing)


class TrailingReadMoreTests(SimpleTestCase):
    """Kuya's /news/all/ glues "READ MORE >>" to each headline; the pattern
    took one arrow only, so three releases were stored with it (2026-11-26)."""

    def test_a_doubled_arrow_comes_off(self):
        for raw in ('Kuya Silver Announces Grant of Stock OptionsREAD MORE >>',
                    'Kuya Silver Announces Grant of Stock Options Read more»»',
                    'Kuya Silver Announces Grant of Stock Options READ MORE >',
                    'Kuya Silver Announces Grant of Stock Options →→'):
            self.assertEqual(wc.strip_title_furniture(raw, '2026-10-19')[0],
                             'Kuya Silver Announces Grant of Stock Options', raw)

    def test_a_headline_with_no_link_text_is_unchanged(self):
        title = 'Kuya Silver Reports Q3 2026 Financial Results, Updates Progress on Bethania Mine Ramp-Up'
        self.assertEqual(wc.strip_title_furniture(title, '2026-11-23')[0], title)

    def test_a_bare_arrow_comes_off(self):
        """Andina Copper's list ends every headline with a bare ">", after a
        space or glued to the last word (57 rows on 2026-12-03)."""
        for raw, want in (
                ('Andina Copper Strengthens Board with Appointment of Letitia Wong as Non-Executive Director >',
                 'Andina Copper Strengthens Board with Appointment of Letitia Wong as Non-Executive Director'),
                ('Andina Copper Intersects 152m at 0.67% Cu from 54m, within 272m at 0.50% Cu>',
                 'Andina Copper Intersects 152m at 0.67% Cu from 54m, within 272m at 0.50% Cu'),
                ('Pampa Metals Closes Final Tranche of Private Placement>>',
                 'Pampa Metals Closes Final Tranche of Private Placement')):
            self.assertEqual(wc.strip_title_furniture(raw, '2026-12-03')[0], want, raw)

    def test_a_greater_than_sign_inside_the_headline_stays(self):
        title = 'Drilling Returns >30 g/t Gold Over 4 Metres at the North Zone'
        self.assertEqual(wc.strip_title_furniture(title, '2026-12-03')[0], title)
