"""The IndexNow sitemap sweep (core/social/indexnow.py, core/tasks_indexnow.py).

What these hold in place (2026-12-08): the sweep sends the sitemap addresses
that are new or whose lastmod changed, once per change; a dry run sends and
records nothing; a refusal records nothing, so the next run sends the same
addresses; an address that leaves the sitemap and returns unchanged is not
sent again; the task's off switch. No database, no network.
"""
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from core.social import indexnow

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                      'LOCATION': 'indexnow-tests'}}
BASE = 'https://juniorminingintelligence.com'

SITEMAP = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url>
<loc>{BASE}</loc>
<lastmod>2026-11-03T00:00:00.000Z</lastmod>
<changefreq>daily</changefreq>
</url>
<url>
<loc>{BASE}/core-shack</loc>
<changefreq>weekly</changefreq>
</url>
<url>
<loc>{BASE}/companies/38-new-found-gold/news?a=1&amp;b=2</loc>
<lastmod>2026-12-07T00:00:00.000Z</lastmod>
</url>
</urlset>"""


def accepted(*args, **kwargs):
    return mock.Mock(status_code=202, text='')


@override_settings(CACHES=LOCMEM, INDEXNOW_KEY='testkey')
class SitemapSweepTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_parse_reads_each_url_with_its_lastmod(self):
        entries = indexnow.parse_sitemap(SITEMAP)
        self.assertEqual(list(entries), [
            BASE, f'{BASE}/core-shack', f'{BASE}/companies/38-new-found-gold/news?a=1&b=2'])
        self.assertEqual(entries[BASE], '2026-11-03T00:00:00.000Z')
        self.assertEqual(entries[f'{BASE}/core-shack'], '')

    def test_changed_is_new_or_moved_lastmod(self):
        entries = {'a': '1', 'b': '2', 'c': ''}
        self.assertEqual(indexnow.changed_urls(entries, {}), ['a', 'b', 'c'])
        self.assertEqual(indexnow.changed_urls(entries, {'a': '1', 'b': '1', 'c': ''}), ['b'])

    @mock.patch('core.social.indexnow.requests.post')
    def test_dry_run_sends_and_records_nothing(self, post):
        out = indexnow.submit_sitemap_changes(apply=False, entries=indexnow.parse_sitemap(SITEMAP))
        self.assertEqual((out['changed'], out['never_sent'], out['submitted']), (3, 3, 0))
        post.assert_not_called()
        self.assertIsNone(cache.get(indexnow.SENT_KEY))

    @mock.patch('core.social.indexnow.requests.post', side_effect=accepted)
    def test_each_change_is_sent_once(self, post):
        entries = indexnow.parse_sitemap(SITEMAP)
        first = indexnow.submit_sitemap_changes(apply=True, entries=entries)
        self.assertEqual(first['submitted'], 3)
        self.assertEqual(post.call_args.kwargs['json']['urlList'], list(entries))

        again = indexnow.submit_sitemap_changes(apply=True, entries=entries)
        self.assertEqual((again['changed'], again['submitted']), (0, 0))
        self.assertEqual(post.call_count, 1)

        moved = dict(entries)
        moved[BASE] = '2026-12-08T00:00:00.000Z'
        third = indexnow.submit_sitemap_changes(apply=True, entries=moved)
        self.assertEqual(third['submitted'], 1)
        self.assertEqual(post.call_args.kwargs['json']['urlList'], [BASE])

    @mock.patch('core.social.indexnow.requests.post', side_effect=accepted)
    def test_an_address_that_returns_unchanged_is_not_resent(self, post):
        entries = indexnow.parse_sitemap(SITEMAP)
        indexnow.submit_sitemap_changes(apply=True, entries=entries)
        collapsed = {BASE: entries[BASE]}
        self.assertEqual(indexnow.submit_sitemap_changes(apply=True, entries=collapsed)['changed'], 0)
        self.assertEqual(indexnow.submit_sitemap_changes(apply=True, entries=entries)['changed'], 0)
        self.assertEqual(post.call_count, 1)

    @mock.patch('core.social.indexnow.requests.post',
                return_value=mock.Mock(status_code=429, text='slow down'))
    def test_a_refusal_records_nothing(self, post):
        entries = indexnow.parse_sitemap(SITEMAP)
        with self.assertRaises(indexnow.IndexNowError):
            indexnow.submit_sitemap_changes(apply=True, entries=entries)
        self.assertIsNone(cache.get(indexnow.SENT_KEY))

    @mock.patch('core.social.indexnow.requests.post')
    def test_seed_records_without_sending(self, post):
        entries = indexnow.parse_sitemap(SITEMAP)
        self.assertEqual(indexnow.record_sitemap_as_sent(entries), 3)
        self.assertEqual(indexnow.submit_sitemap_changes(apply=True, entries=entries)['changed'], 0)
        post.assert_not_called()


@override_settings(CACHES=LOCMEM, INDEXNOW_KEY='testkey')
class SweepTaskTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_off_switch(self):
        from core.tasks_indexnow import indexnow_sitemap_changes_task
        with mock.patch.dict('os.environ', {'INDEXNOW_SITEMAP_SWEEP': '0'}), \
                mock.patch('core.social.indexnow.submit_sitemap_changes') as run:
            self.assertEqual(indexnow_sitemap_changes_task(), {'skipped': 'off'})
        run.assert_not_called()

    def test_refusal_is_logged_and_lock_released(self):
        from core.tasks_indexnow import LOCK_KEY, indexnow_sitemap_changes_task
        with mock.patch('core.social.indexnow.submit_sitemap_changes',
                        side_effect=indexnow.IndexNowError('HTTP 429: slow down')):
            out = indexnow_sitemap_changes_task()
        self.assertIn('429', out['error'])
        self.assertIsNone(cache.get(LOCK_KEY))
