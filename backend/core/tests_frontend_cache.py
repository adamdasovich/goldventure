"""core.frontend_cache asks every pm2 instance in turn (2026-11-28). No database."""
import os
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from core import frontend_cache


class FrontendCacheTests(SimpleTestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {'REVALIDATE_SECRET': 's3cret'})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_asks_until_both_instances_answered(self):
        answers = iter([{'instance': '0'}, {'instance': '0'}, {'instance': '1'}, {'instance': '0'}])
        with mock.patch.object(frontend_cache, '_post', side_effect=lambda paths, secret: next(answers)) as post:
            out = frontend_cache.revalidate(['/news'])
        self.assertTrue(out['ok'])
        self.assertEqual(out['instances'], ['0', '1'])
        self.assertEqual(post.call_count, 3)
        self.assertEqual(post.call_args[0][1], 's3cret')

    def test_gives_up_after_the_attempts_and_never_raises(self):
        with mock.patch.object(frontend_cache, '_post', side_effect=OSError('refused')) as post:
            out = frontend_cache.revalidate(['/news'])
        self.assertFalse(out['ok'])
        self.assertEqual(post.call_count, frontend_cache.ATTEMPTS)
        self.assertIn('refused', out['error'])

    def test_no_secret_no_call(self):
        with mock.patch.dict(os.environ, {'REVALIDATE_SECRET': ''}), \
                mock.patch.object(frontend_cache, '_post') as post:
            out = frontend_cache.revalidate(['/news'])
        self.assertFalse(out['ok'])
        post.assert_not_called()

    def test_company_paths(self):
        paths = frontend_cache.company_paths(SimpleNamespace(id=267, slug='bulgold-inc'))
        self.assertEqual(paths[:2], ['/companies/267-bulgold-inc', '/companies/267-bulgold-inc/news'])
        self.assertIn('/news/[commodity]', paths)
        # The profile's A/B arm B is cached under its own route (2026-12-11).
        self.assertIn('/companies/267-bulgold-inc/ab-b', paths)


class RevalidateCompaniesTests(SimpleTestCase):
    """One call for every company a repair touched (2026-11-29)."""

    def test_rows_in_one_call_and_never_raises(self):
        with mock.patch.object(frontend_cache, 'revalidate', return_value={'ok': True, 'instances': ['0', '1'],
                                                                           'calls': 2, 'error': ''}) as rv:
            out = frontend_cache.revalidate_companies([SimpleNamespace(pk=1, id=1, slug='a'),
                                                       SimpleNamespace(pk=2, id=2, slug='b'), None])
        rv.assert_called_once()
        paths = rv.call_args[0][0]
        self.assertEqual(paths.count('/news'), 1)
        self.assertIn('/companies/1-a', paths)
        self.assertIn('/companies/2-b/news', paths)
        self.assertEqual((out['ok'], out['companies']), (True, 2))
        self.assertIn('2 company', frontend_cache.summary(out))

    def test_nothing_to_drop(self):
        with mock.patch.object(frontend_cache, 'revalidate') as rv:
            out = frontend_cache.revalidate_companies(set())
        rv.assert_not_called()
        self.assertTrue(out['ok'])

    def test_a_lookup_that_fails_is_reported_not_raised(self):
        with mock.patch('core.models.Company.objects') as objects:
            objects.filter.side_effect = RuntimeError('db down')
            out = frontend_cache.revalidate_companies([7])
        self.assertFalse(out['ok'])
        self.assertIn('db down', out['error'])
        self.assertIn('revalidate_pages', frontend_cache.summary(out))
