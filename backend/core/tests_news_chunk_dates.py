"""A re-dated release's news chunks take its new date (core/news_chunk_dates.py, 2026-11-30).

The seven releases re-dated on 2026-11-29 kept their old date on all 30 of
their chunks, in Postgres (source_date) and in Chroma (the 'date' metadata),
and Socrates quotes a passage's date from them.
"""
import tempfile
from datetime import date
from io import StringIO
from unittest import mock

from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import RequestFactory, TestCase

from core.models import Company, NewsChunk, NewsRelease, ReleaseDateFlag
from core.news_chunk_dates import stale_chunks, summary, sync_chunk_dates

OLD, NEW = date(2026, 6, 10), date(2026, 6, 8)


class FakeCollection:
    """news_chunks as far as the sync uses it: get by id, update metadata."""

    def __init__(self, metas, fail=False):
        self.metas, self.fail, self.updates = dict(metas), fail, []

    def get(self, ids, include):
        if self.fail:
            raise ConnectionError('chroma down')
        found = [i for i in ids if i in self.metas]
        return {'ids': found, 'metadatas': [self.metas[i] for i in found]}

    def update(self, ids, metadatas):
        self.updates.append(list(ids))
        self.metas.update(zip(ids, metadatas))


class Base(TestCase):
    def setUp(self):
        self.co = Company.objects.create(name='Intrepid Metals Test Corp', ticker_symbol='ITX', exchange='tsxv')
        self.rel = NewsRelease.objects.create(company=self.co, title='Intrepid Metals to Update Investors',
                                              url='https://intrepid.example/news/update', release_date=NEW)
        self.other = NewsRelease.objects.create(company=self.co, title='Intrepid Drills Corral Copper',
                                                url='https://intrepid.example/news/corral', release_date=OLD)

        def chunk(i, release, day, chroma_id):
            return NewsChunk.objects.create(news_release=release, company=self.co, content_type='news_release',
                                            chunk_index=i, text=f'passage {i}', token_count=3,
                                            chroma_id=chroma_id, source_title=release.title, source_url=release.url,
                                            source_date=day)

        self.stale = [chunk(0, self.rel, OLD, 'nr-a'), chunk(1, self.rel, OLD, 'nr-b'), chunk(2, self.rel, OLD, None),
                      chunk(3, self.rel, None, 'nr-d')]
        self.right = chunk(0, self.other, OLD, 'nr-z')
        self.loose = NewsChunk.objects.create(company=self.co, content_type='news_release', chunk_index=0,
                                              text='no release', token_count=2, source_title='x', source_date=OLD)
        self.fake = FakeCollection({
            'nr-a': {'date': str(OLD), 'company': self.co.name, 'title': self.rel.title},
            'nr-b': {'date': str(NEW), 'company': self.co.name},     # Chroma already right, Postgres not
            'nr-z': {'date': str(OLD)},
        })

    def dates(self):
        return {c.id: NewsChunk.objects.get(id=c.id).source_date for c in self.stale + [self.right, self.loose]}


class SyncTests(Base):
    def test_stale_chunks_are_a_release_s_with_another_or_no_date(self):
        self.assertEqual(set(stale_chunks().values_list('id', flat=True)), {c.id for c in self.stale})
        self.assertEqual(stale_chunks([self.other.id]).count(), 0)

    def test_chroma_then_postgres(self):
        out = sync_chunk_dates([self.rel.id], collection=self.fake)
        self.assertEqual((out['chunks'], out['releases'], out['chroma'], out['not_in_chroma'], out['written'],
                          out['error']), (4, 1, 1, 1, 4, ''))
        # only the record with another date is rewritten, whole: its other keys stay
        self.assertEqual(self.fake.updates, [['nr-a']])
        self.assertEqual(self.fake.metas['nr-a'], {'date': str(NEW), 'company': self.co.name, 'title': self.rel.title})
        dates = self.dates()
        self.assertEqual({dates[c.id] for c in self.stale}, {NEW})
        self.assertEqual((dates[self.right.id], dates[self.loose.id]), (OLD, OLD))
        self.assertFalse(stale_chunks().exists())
        self.assertIn('4 chunk(s) of 1 release(s) re-dated (1 in Chroma, 1 not held there)', summary(out))

    def test_a_chroma_that_fails_leaves_both_as_they_were(self):
        before = self.dates()
        out = sync_chunk_dates([self.rel.id], collection=FakeCollection({}, fail=True))
        self.assertTrue(out['error'].startswith('ConnectionError'))
        self.assertEqual((out['written'], self.dates()), (0, before))
        self.assertIn('sync_news_chunk_dates --apply', summary(out))

    def test_a_dry_run_writes_nothing(self):
        before = self.dates()
        out = sync_chunk_dates([self.rel.id], apply=False, collection=self.fake)
        self.assertEqual((out['chunks'], out['written'], self.fake.updates, self.dates()), (4, 0, [], before))

    def test_a_chunk_from_another_address_is_left(self):
        # Banyan 9173: chunks made from a /2025/ page; the release was moved and is dated 2024 now
        moved = NewsChunk.objects.create(news_release=self.rel, company=self.co, content_type='news_release',
                                         chunk_index=9, text='another page', token_count=2, chroma_id='nr-m',
                                         source_title=self.rel.title, source_date=OLD,
                                         source_url='https://intrepid.example/news/2025/update')
        self.fake.metas['nr-m'] = {'date': str(OLD)}
        out = sync_chunk_dates([self.rel.id], collection=self.fake)
        self.assertEqual((out['chunks'], out['other_address'], out['other_releases'], out['written']), (4, 1, 1, 4))
        self.assertEqual((NewsChunk.objects.get(id=moved.id).source_date, self.fake.metas['nr-m']['date']),
                         (OLD, str(OLD)))
        self.assertIn('1 chunk(s) of 1 release(s) were made from another address', summary(out))

    def test_same_address(self):
        from core.news_chunk_dates import same_address
        self.assertTrue(same_address('http://www.Intrepid.example/news/update/', 'https://intrepid.example/news/update'))
        self.assertFalse(same_address('https://intrepid.example/news/2025/update', 'https://intrepid.example/news/update'))
        self.assertFalse(same_address('', ''))

    def test_nothing_to_do_never_opens_chroma(self):
        with mock.patch('core.news_chunk_dates.news_collection', side_effect=AssertionError('opened')):
            self.assertEqual(sync_chunk_dates([self.other.id])['written'], 0)
            self.assertEqual(sync_chunk_dates([])['chunks'], 0)


class PathTests(Base):
    """The re-dating paths re-date their chunks once the write commits."""

    def setUp(self):
        super().setUp()
        self.request = RequestFactory().post('/')
        self.request.user = get_user_model().objects.create_superuser('ed', 'ed@example.com', 'x' * 14)

    def test_the_release_admin_s_date_edit(self):
        from core.admin import NewsReleaseAdmin
        admin = NewsReleaseAdmin(NewsRelease, AdminSite())
        obj = NewsRelease.objects.get(pk=self.rel.pk)
        obj.release_date = date(2026, 6, 7)
        with mock.patch('core.news_chunk_dates.news_collection', return_value=self.fake), \
                mock.patch('core.frontend_cache.revalidate_companies', return_value={'ok': True}), \
                self.captureOnCommitCallbacks(execute=True):
            admin.save_model(self.request, obj, None, True)
        self.assertEqual({self.dates()[c.id] for c in self.stale}, {date(2026, 6, 7)})
        self.assertEqual(self.fake.metas['nr-a']['date'], '2026-06-07')

    def test_a_title_edit_alone_does_not_touch_chunks(self):
        from core.admin import NewsReleaseAdmin
        admin = NewsReleaseAdmin(NewsRelease, AdminSite())
        obj = NewsRelease.objects.get(pk=self.rel.pk)
        obj.title = 'Intrepid Metals to Update Investors at a Conference'
        with mock.patch('core.news_chunk_dates.sync_chunk_dates') as sync, \
                mock.patch('core.frontend_cache.revalidate_companies', return_value={'ok': True}), \
                self.captureOnCommitCallbacks(execute=True):
            admin.save_model(self.request, obj, None, True)
        sync.assert_not_called()

    def test_the_dateline_action(self):
        from core.admin import ReleaseDateFlagAdmin
        ReleaseDateFlag.objects.create(release=self.other, company=self.co, stored_date=OLD,
                                       dateline_date=date(2023, 6, 10))
        admin = ReleaseDateFlagAdmin(ReleaseDateFlag, AdminSite())
        with mock.patch('core.news_chunk_dates.news_collection', return_value=self.fake), \
                mock.patch.object(admin, 'message_user') as told, \
                mock.patch('core.frontend_cache.revalidate', return_value={'ok': True}), \
                self.captureOnCommitCallbacks(execute=True):
            admin.set_to_dateline(self.request, ReleaseDateFlag.objects.all())
        self.assertEqual(NewsChunk.objects.get(id=self.right.id).source_date, date(2023, 6, 10))
        self.assertEqual(self.fake.metas['nr-z']['date'], '2023-06-10')
        self.assertEqual(told.call_count, 1)   # the action's own line; no warning

    def test_the_admin_is_told_when_chroma_fails(self):
        from core.admin import NewsReleaseAdmin
        admin = NewsReleaseAdmin(NewsRelease, AdminSite())
        obj = NewsRelease.objects.get(pk=self.rel.pk)
        obj.release_date = date(2026, 6, 7)
        with mock.patch('core.news_chunk_dates.news_collection', return_value=FakeCollection({}, fail=True)), \
                mock.patch('core.frontend_cache.revalidate_companies', return_value={'ok': True}), \
                mock.patch.object(admin, 'message_user') as told, \
                self.captureOnCommitCallbacks(execute=True):
            admin.save_model(self.request, obj, None, True)
        self.assertIn('sync_news_chunk_dates --apply', told.call_args.args[1])
        self.assertEqual({self.dates()[c.id] for c in self.stale}, {OLD, None})   # left for the command


class CommandTests(Base):
    def test_dry_run_then_apply(self):
        out = StringIO()
        call_command('sync_news_chunk_dates', stdout=out)
        self.assertIn('4 chunk(s) of 1 release(s) carry another date', out.getvalue())
        self.assertIn(f'#{self.rel.id}', out.getvalue())
        self.assertTrue(stale_chunks().exists())
        out = StringIO()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch('core.news_chunk_dates.news_collection', return_value=self.fake):
            call_command('sync_news_chunk_dates', '--apply', '--backup-dir', tmp, stdout=out)
        self.assertIn('Backup written:', out.getvalue())
        self.assertIn('re-dated', out.getvalue())
        self.assertFalse(stale_chunks().exists())
