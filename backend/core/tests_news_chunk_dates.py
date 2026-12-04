"""A release's news chunks follow its date, headline, address and company (core/news_chunk_dates.py, 2026-11-30).

The seven releases re-dated on 2026-11-29 kept their old date on all 30 of
their chunks, in Postgres (source_date) and in Chroma (the 'date' metadata),
and Socrates quotes a passage's date from them. The same day 1,089 releases
had chunks under another headline or address; a headline is inside the
embedded text, so those are rebuilt from the stored text where it is the
release's own.
"""
import json
import tempfile
from datetime import date, datetime, timezone as dt_timezone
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

    def test_an_edit_of_another_field_touches_no_chunks(self):
        from core.admin import NewsReleaseAdmin
        admin = NewsReleaseAdmin(NewsRelease, AdminSite())
        obj = NewsRelease.objects.get(pk=self.rel.pk)
        obj.is_material = not obj.is_material
        with mock.patch('core.news_chunk_dates.sync_chunks') as sync, \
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


# ---------------------------------------------------------------------------
# Headline, address and company
# ---------------------------------------------------------------------------

OLD_TITLE = 'Volta Closes First Tranche'
NEW_TITLE = 'Volta Metals Closes First Tranche of LIFE Offering'
URL = 'https://volta.example/news/volta-closes-first-tranche'
DAY = date(2026, 6, 8)
CHECKED = datetime(2026, 6, 9, 12, 0, tzinfo=dt_timezone.utc)
BODY = (f"{NEW_TITLE} Toronto, Ontario, June 8, 2026 - Volta Metals Ltd. (CSE: VLTA) is pleased to announce "
        "that it has closed the first tranche of its non-brokered LIFE offering for gross proceeds of "
        "$1,250,000 through the sale of 5,000,000 units at $0.25 per unit. Each unit consists of one common "
        "share and one common share purchase warrant exercisable at $0.40 for 24 months. Proceeds will fund "
        "exploration at the Springer rare earth project in Ontario and general working capital. The company "
        "expects to close a second tranche before the end of the month.")


class _WordTokenizer:
    """Tokens are words, so a test needs neither tiktoken nor its files."""

    def encode(self, text):
        return text.split(' ')

    def decode(self, tokens):
        return ' '.join(tokens)


def _processor(collection=None):
    """NewsContentProcessor with a stand-in Chroma collection and tokenizer."""
    from mcp_servers.news_content_processor import NewsContentProcessor
    proc = NewsContentProcessor.__new__(NewsContentProcessor)
    proc.company_id, proc.user, proc._tools = None, None, {}
    proc._chroma_client, proc._embedding_function = None, None
    proc._collection = collection if collection is not None else mock.MagicMock()
    proc.tokenizer = _WordTokenizer()
    return proc


class SourcesBase(TestCase):
    def setUp(self):
        self.co = Company.objects.create(name='Volta Metals Test Ltd.', ticker_symbol='VLTA', exchange='cse')
        self.rel = NewsRelease.objects.create(company=self.co, title=NEW_TITLE, url=URL, release_date=DAY,
                                              full_text=BODY, body_status='stored', body_checked_at=CHECKED)
        self.chunks = [self.chunk(0, f'Title: {OLD_TITLE}\n\n{BODY[:300]}'), self.chunk(1, BODY[250:])]

    def chunk(self, i, text, title=OLD_TITLE, url=URL, company=None, release=None):
        release = release or self.rel
        return NewsChunk.objects.create(
            news_release=release, company=company or self.co, content_type='news_release', chunk_index=i,
            text=text, token_count=3, chroma_id=f'news_release_{release.id}_chunk_{i}', source_title=title,
            source_url=url, source_date=DAY)

    def rows(self, release=None):
        return list(NewsChunk.objects.filter(news_release=release or self.rel).order_by('chunk_index'))


class DriftTests(SourcesBase):
    def test_another_headline_address_or_company(self):
        from core.news_chunk_dates import drifted
        self.assertEqual(drifted([self.rel.id]), {self.rel.id: {'chunks': 2, 'headline': 2, 'address': 0,
                                                                 'company': 0}})
        other_co = Company.objects.create(name='Somewhere Else Corp')
        NewsChunk.objects.filter(id=self.chunks[1].id).update(source_url='https://volta.example/2025/x',
                                                             company=other_co)
        self.assertEqual(drifted([self.rel.id])[self.rel.id], {'chunks': 2, 'headline': 2, 'address': 1,
                                                                'company': 1})

    def test_case_whitespace_scheme_and_www_are_no_difference(self):
        from core.news_chunk_dates import drifted
        NewsChunk.objects.filter(news_release=self.rel).update(
            source_title='  volta metals closes first   tranche of LIFE offering ',
            source_url='http://www.volta.example/news/volta-closes-first-tranche/')
        self.assertEqual(drifted([self.rel.id]), {})


class PlanTests(SourcesBase):
    def plan(self, moved=False):
        from core.news_chunk_dates import plan_for
        release = NewsRelease.objects.get(pk=self.rel.pk)
        return plan_for(release, [c.text for c in self.rows()], moved=moved)

    def test_the_stored_text_holds_every_chunk(self):
        self.assertEqual(self.plan(), 'rebuild')

    def test_moved_and_the_text_states_the_headline(self):
        self.assertEqual(self.plan(moved=True), 'rebuild')

    def test_moved_and_the_text_does_not_state_the_headline(self):
        # Banyan 9173: chunks from a /2025/ page; the text may be the old page's
        NewsRelease.objects.filter(pk=self.rel.pk).update(full_text=BODY[len(NEW_TITLE):])
        NewsChunk.objects.filter(id=self.chunks[0].id).update(text=f'Title: {OLD_TITLE}\n\n{BODY[len(NEW_TITLE):300]}')
        self.assertEqual(self.plan(moved=True), 'fresh_read')
        self.assertEqual(self.plan(moved=False), 'rebuild')

    def test_a_chunk_not_in_the_stored_text(self):
        NewsChunk.objects.filter(id=self.chunks[1].id).update(text='A passage from some other page entirely.')
        self.assertEqual(self.plan(), 'text_changed')
        NewsRelease.objects.filter(pk=self.rel.pk).update(full_text='')
        self.assertEqual(self.plan(), 'text_changed')


class RefreshTests(SourcesBase):
    def test_rebuilt_from_the_stored_text(self):
        from core.news_chunk_dates import refresh_chunk_sources
        collection = mock.MagicMock()
        out = refresh_chunk_sources([self.rel.id], processor=_processor(collection))
        self.assertEqual((out['releases'], out['headline'], out['rebuild'], out['rebuilt'], out['failed']),
                         (1, 1, [self.rel.id], 1, {}))
        rows = self.rows()
        self.assertEqual(out['chunks_made'], len(rows))
        self.assertTrue(rows[0].text.startswith(f'Title: {NEW_TITLE}\n\n'))
        self.assertEqual({(r.source_title, r.source_url, r.source_date, r.company_id) for r in rows},
                         {(NEW_TITLE, URL, DAY, self.co.id)})
        # the old vectors went by their own ids, the new ones carry the headline
        self.assertIn(self.chunks[0].chroma_id, collection.delete.call_args_list[0].kwargs['ids'])
        metas = collection.add.call_args.kwargs['metadatas']
        self.assertEqual({(m['title'], m['url'], m['date']) for m in metas}, {(NEW_TITLE, URL, str(DAY))})
        # a rebuild is not a fetch: the row's body fields stay
        rel = NewsRelease.objects.get(pk=self.rel.pk)
        self.assertEqual((rel.full_text, rel.body_status, rel.body_checked_at), (BODY, 'stored', CHECKED))
        self.assertEqual(refresh_chunk_sources([self.rel.id], processor=_processor())['releases'], 0)

    def test_moved_rebuilt_at_the_new_address(self):
        from core.news_chunk_dates import refresh_chunk_sources
        NewsChunk.objects.filter(news_release=self.rel).update(source_title=NEW_TITLE,
                                                               source_url='https://volta.example/2025/old')
        out = refresh_chunk_sources([self.rel.id], processor=_processor())
        self.assertEqual((out['address'], out['rebuilt']), (1, 1))
        self.assertEqual({r.source_url for r in self.rows()}, {URL})

    def test_left_when_the_text_may_be_the_old_page_s(self):
        from core.news_chunk_dates import refresh_chunk_sources, sources_summary
        NewsRelease.objects.filter(pk=self.rel.pk).update(full_text=BODY[len(NEW_TITLE):])
        NewsChunk.objects.filter(news_release=self.rel).update(source_url='https://volta.example/2025/old')
        before = [(r.id, r.text) for r in self.rows()]
        proc = _processor()
        with mock.patch.object(proc, '_process_news_item') as made:
            out = refresh_chunk_sources([self.rel.id], processor=proc)
        made.assert_not_called()
        self.assertEqual((out['fresh_read'], out['rebuilt']), ([self.rel.id], 0))
        self.assertEqual([(r.id, r.text) for r in self.rows()], before)
        self.assertIn(f'want a fresh read', sources_summary(out))
        self.assertIn(f'#{self.rel.id}', sources_summary(out))

    def test_a_text_the_processor_refuses_keeps_the_old_chunks(self):
        from core.news_chunk_dates import refresh_chunk_sources
        # the same body under another headline: the processor takes it for a template page
        NewsRelease.objects.create(company=self.co, title='Volta Reports Springer Assays', url=URL + '-2',
                                   release_date=DAY, full_text=BODY)
        before = [r.id for r in self.rows()]
        out = refresh_chunk_sources([self.rel.id], processor=_processor())
        self.assertEqual((out['rebuilt'], list(out['failed'])), (0, [self.rel.id]))
        self.assertEqual([r.id for r in self.rows()], before)

    def test_a_failure_is_recorded_and_the_rest_go_on(self):
        from core.news_chunk_dates import refresh_chunk_sources
        second = NewsRelease.objects.create(company=self.co, title='Volta Metals Starts Drilling at Springer Now',
                                            url='https://volta.example/news/drilling', release_date=DAY,
                                            full_text='Volta Metals Starts Drilling at Springer Now. ' + BODY[60:])
        self.chunk(0, 'Volta Metals Starts Drilling at Springer Now. ' + BODY[60:300], title='Volta Drills',
                   url=second.url, release=second)
        collection = mock.MagicMock()
        collection.add.side_effect = [ConnectionError('chroma down'), None]
        out = refresh_chunk_sources(None, processor=_processor(collection))
        self.assertEqual(sorted(out['rebuild']), sorted([self.rel.id, second.id]))
        self.assertEqual((out['rebuilt'], list(out['failed'])), (1, [min(self.rel.id, second.id)]))
        self.assertIn('ConnectionError', out['failed'][min(self.rel.id, second.id)])

    def test_a_dry_run_and_a_limit(self):
        from core.news_chunk_dates import refresh_chunk_sources
        proc = _processor()
        with mock.patch.object(proc, '_process_news_item', return_value=2) as made:
            out = refresh_chunk_sources([self.rel.id], apply=False, processor=proc)
            self.assertEqual((out['rebuild'], out['rebuilt']), ([self.rel.id], 0))
            refresh_chunk_sources([self.rel.id], processor=proc, limit=0)
        made.assert_not_called()

    def test_nothing_to_do_builds_no_processor(self):
        from core.news_chunk_dates import refresh_chunk_sources
        NewsChunk.objects.filter(news_release=self.rel).update(source_title=NEW_TITLE)
        with mock.patch('core.news_chunk_dates._new_processor', side_effect=AssertionError('built')):
            self.assertEqual(refresh_chunk_sources([self.rel.id])['releases'], 0)
            self.assertEqual(refresh_chunk_sources([])['releases'], 0)


class CrawlTests(SourcesBase):
    """The daily crawl's upsert queues a rebuild when it gives a row with
    chunks another headline or address."""

    def upsert(self, url=URL, title=NEW_TITLE, keep_ids=()):
        with mock.patch('core.tasks_news_bodies.refresh_chunk_sources_task.apply_async') as queued, \
                self.captureOnCommitCallbacks(execute=True):
            obj, created = NewsRelease.upsert_from_scrape(self.co, url, defaults={'title': title},
                                                          create_defaults={'release_date': DAY}, keep_ids=keep_ids)
        self.assertFalse(created)
        return queued

    def test_a_new_headline_is_queued(self):
        # A headline the stored text states (one it does not is kept:
        # NewsRelease.keeps_headline).
        NewsRelease.objects.filter(pk=self.rel.pk).update(title=OLD_TITLE)
        queued = self.upsert(title=NEW_TITLE)
        queued.assert_called_once_with(args=[[self.rel.id]], countdown=300)

    def test_a_new_address_is_queued(self):
        queued = self.upsert(url='https://volta.example/investors/news/volta-closes-first-tranche')
        queued.assert_called_once()
        self.assertEqual(NewsRelease.objects.get(pk=self.rel.pk).url,
                         'https://volta.example/investors/news/volta-closes-first-tranche')

    def test_the_same_headline_and_address_are_not(self):
        self.upsert().assert_not_called()

    def test_a_flagged_row_keeps_its_headline_and_is_not(self):
        self.upsert(title='Something Else', keep_ids={self.rel.id}).assert_not_called()

    def test_a_row_without_chunks_is_not(self):
        NewsChunk.objects.filter(news_release=self.rel).delete()
        NewsRelease.objects.filter(pk=self.rel.pk).update(title=OLD_TITLE)
        self.upsert(title=NEW_TITLE).assert_not_called()
        self.assertEqual(NewsRelease.objects.get(pk=self.rel.pk).title, NEW_TITLE)

    def test_the_task_rebuilds(self):
        from core.tasks_news_bodies import refresh_chunk_sources_task
        with mock.patch('core.news_chunk_dates._new_processor', return_value=_processor()):
            out = refresh_chunk_sources_task([self.rel.id])
        self.assertEqual((out['rebuilt'], out['left']), (1, []))
        self.assertTrue(self.rows()[0].text.startswith(f'Title: {NEW_TITLE}'))


class SourcesPathTests(SourcesBase):
    def setUp(self):
        super().setUp()
        self.request = RequestFactory().post('/')
        self.request.user = get_user_model().objects.create_superuser('ed', 'ed@example.com', 'x' * 14)

    def save(self, **fields):
        from core.admin import NewsReleaseAdmin
        admin = NewsReleaseAdmin(NewsRelease, AdminSite())
        obj = NewsRelease.objects.get(pk=self.rel.pk)
        for k, v in fields.items():
            setattr(obj, k, v)
        # core.signals' own vector cleanup after a chunk delete would reach
        # for a Chroma server; the processor's stand-in collection is the test.
        with mock.patch('core.news_chunk_dates._new_processor', return_value=_processor()), \
                mock.patch('core.frontend_cache.revalidate_companies', return_value={'ok': True}), \
                mock.patch('core.signals._flush'), \
                mock.patch.object(admin, 'message_user') as told, \
                self.captureOnCommitCallbacks(execute=True):
            admin.save_model(self.request, obj, None, True)
        return told

    def test_a_headline_edit_rebuilds(self):
        NewsChunk.objects.filter(news_release=self.rel).update(source_title=NEW_TITLE)   # in step
        new = 'Volta Metals Closes the First Tranche of Its LIFE Offering'
        NewsRelease.objects.filter(pk=self.rel.pk).update(full_text=BODY.replace(NEW_TITLE, new))
        NewsChunk.objects.filter(id=self.chunks[0].id).update(
            text=f'Title: {NEW_TITLE}\n\n{BODY.replace(NEW_TITLE, new)[:300]}')
        told = self.save(title=new)
        told.assert_not_called()
        self.assertEqual({r.source_title for r in self.rows()}, {new})
        self.assertTrue(self.rows()[0].text.startswith(f'Title: {new}'))

    def test_an_address_edit_the_text_cannot_follow_is_told(self):
        NewsRelease.objects.filter(pk=self.rel.pk).update(full_text=BODY[len(NEW_TITLE):])
        NewsChunk.objects.filter(news_release=self.rel).update(source_title=NEW_TITLE)
        told = self.save(url='https://volta.example/news/2026/volta-tranche')
        self.assertIn('want a fresh read', told.call_args.args[1])
        self.assertEqual({r.source_url for r in self.rows()}, {URL})   # left as they were


class SourcesCommandTests(SourcesBase):
    def test_dry_run_then_apply(self):
        out = StringIO()
        call_command('sync_news_chunk_dates', stdout=out)
        text = out.getvalue()
        self.assertIn('1 release(s) whose chunks carry another (1 headline, 0 address, 0 company)', text)
        self.assertIn('To rebuild from the stored text: 1', text)
        self.assertIn(f"headline {OLD_TITLE!r}", text)
        self.assertTrue(NewsChunk.objects.filter(source_title=OLD_TITLE).exists())
        out = StringIO()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch('core.news_chunk_dates._new_processor', return_value=_processor()):
            call_command('sync_news_chunk_dates', '--apply', '--backup-dir', tmp, stdout=out)
            backup = json.loads(open(out.getvalue().split('Backup written: ')[1].split('\n')[0],
                                     encoding='utf-8').read())
        self.assertEqual({c['pk'] for c in backup['rebuilt_chunks']}, {c.id for c in self.chunks})
        self.assertIn('Rebuilt 1 release(s) from their stored text', out.getvalue())
        self.assertFalse(NewsChunk.objects.filter(source_title=OLD_TITLE).exists())
