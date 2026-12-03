"""
A WordPress post published again under a -N slug is not another release
(website_crawler._wp_repost_copies; log tag WP-REPOST, 2026-12-03).

NexGold's site republished two posts of July 2026 thirty times (slugs -5 to
-18, dated July 17 to August 6) and a C$10M closing and three other releases
the same way; its posts endpoint lists every copy, and a history crawl stored
them, the store's same-headline match spanning three days. Within one API
list, posts with the same headline and the same body are one release: the
earliest is kept. A reused headline over another body is another release
(Grizzly's five "Announces Private Placement"). No database, no network.
"""

from django.test import SimpleTestCase

from mcp_servers import website_crawler as wc

SITE = 'https://nexgold.com'
GRANTS = ('<p>TORONTO, July 3, 2026 (GLOBE NEWSWIRE) — NexGold Mining Corp. announces that it has granted '
          'an aggregate of 2,450,000 stock options and 1,100,000 restricted share units to directors, officers, '
          'employees and consultants of the Company under its omnibus equity incentive plan.</p>')
DRILL = ('<p>TORONTO, July 9, 2026 (GLOBE NEWSWIRE) — NexGold Mining Corp. is pleased to report results from the '
         'infill drill program at its Goldboro Gold Project in Nova Scotia, including 61.22 g/t gold over 12.0 '
         'metres and 5.85 g/t gold over 13.0 metres.</p>')


def post(slug, date, title, content):
    return {'id': hash(slug) % 100000, 'date': f'{date}T09:00:00', 'link': f'{SITE}/{slug}/',
            'title': {'rendered': title}, 'content': {'rendered': content, 'protected': False}}


class RepostCopiesTests(SimpleTestCase):
    def test_later_copies_of_a_post_are_named(self):
        posts = [post('nexgold-announces-equity-grants-15', '2026-08-06', 'NexGold Announces Equity Grants', GRANTS),
                 post('nexgold-intersects-61-22-g-t-14', '2026-08-06', 'NexGold Intersects 61.22 g/t Gold', DRILL),
                 post('nexgold-announces-equity-grants-5', '2026-07-17', 'NexGold Announces Equity Grants', GRANTS),
                 post('nexgold-intersects-61-22-g-t', '2026-07-09', 'NexGold Intersects 61.22 g/t Gold', DRILL),
                 post('nexgold-announces-equity-grants', '2026-07-03', 'NexGold Announces Equity Grants', GRANTS)]
        self.assertEqual(wc._wp_repost_copies(posts), {
            f'{SITE}/nexgold-announces-equity-grants-15/', f'{SITE}/nexgold-announces-equity-grants-5/',
            f'{SITE}/nexgold-intersects-61-22-g-t-14/'})

    def test_markup_and_entities_do_not_make_a_copy_another_post(self):
        posts = [post('equity-grants', '2026-07-03', 'NexGold Announces Equity Grants', GRANTS),
                 post('equity-grants-2', '2026-07-17', 'NexGold Announces Equity&nbsp;Grants',
                      GRANTS.replace('<p>', '<p class="x">\n').replace('—', '&#8212;'))]
        self.assertEqual(wc._wp_repost_copies(posts), {f'{SITE}/equity-grants-2/'})

    def test_a_reused_headline_over_another_body_is_another_release(self):
        first = GRANTS.replace('2,450,000 stock options', '900,000 stock options')
        posts = [post('announces-private-placement', '2025-02-27', 'Grizzly Announces Private Placement', first),
                 post('announces-private-placement-2', '2025-09-15', 'Grizzly Announces Private Placement', GRANTS)]
        self.assertEqual(wc._wp_repost_copies(posts), set())

    def test_the_same_body_under_another_headline_stays(self):
        posts = [post('grants', '2026-07-03', 'NexGold Announces Equity Grants', GRANTS),
                 post('grants-fr', '2026-07-03', 'NexGold annonce l’octroi d’options', GRANTS)]
        self.assertEqual(wc._wp_repost_copies(posts), set())

    def test_an_empty_body_says_nothing(self):
        """Page-builder sites give an empty `content`: two posts with one
        headline and no body may be two releases."""
        posts = [post('placement', '2026-02-01', 'Company Closes Private Placement', ''),
                 post('placement-2', '2026-05-01', 'Company Closes Private Placement', '<div></div>')]
        self.assertEqual(wc._wp_repost_copies(posts), set())

    def test_malformed_posts_are_skipped(self):
        self.assertEqual(wc._wp_repost_copies([None, 'x', {'title': 'no link'}]), set())
        self.assertEqual(wc._wp_repost_copies(None), set())
