"""Releases with a stored body and no chunks are embedded from that text,
whatever their date (core/news_bodies.embed_stored_bodies, 2026-11-30)."""

from datetime import date
from unittest import mock

from django.test import TestCase

from core.models import Company, NewsChunk, NewsRelease
from core.news_bodies import embed_stored_bodies, unembedded_with_text
from core.news_summaries import NOT_A_RELEASE_MARK

BODY = "Troilus Mining Corp. announces the closing of its bought deal. " * 20


def _release(company, title, day, **kw):
    return NewsRelease.objects.create(company=company, title=title, release_type="financing",
                                      release_date=day, url=f"https://x.com/{title[:12]}-{day}", **kw)


class StoredTextEmbedTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Troilus Mining Corporation", is_active=True, status="public")
        # A year old: outside the nightly embed's 30 days.
        self.old = _release(self.company, "Troilus Closes $172.5 Million Bought Deal", date(2025, 11, 20),
                            full_text=BODY)
        self.no_text = _release(self.company, "Troilus Grants Options", date(2026, 11, 1))
        self.embedded = _release(self.company, "Troilus Drills 2 g/t", date(2026, 11, 10), full_text=BODY + "x")
        NewsChunk.objects.create(news_release=self.embedded, company=self.company, content_type="news_release",
                                 chunk_index=0, text="t", token_count=1, chroma_id="news_release_x_chunk_0")
        self.judged = _release(self.company, "Troilus Webinar Replay", date(2026, 11, 12), full_text=BODY + "y",
                               summary_model=NOT_A_RELEASE_MARK)

    def test_selects_text_without_chunks_at_any_date(self):
        self.assertEqual([r.id for r in unembedded_with_text()], [self.old.id])

    def test_embeds_from_the_stored_text_without_a_fetch(self):
        processor = mock.Mock()
        processor._process_news_item.return_value = 4
        out = embed_stored_bodies(processor=processor)
        self.assertEqual(out, {'found': 1, 'embedded': 1, 'chunks': 4, 'refused': 0, 'failed': 0})
        kwargs = processor._process_news_item.call_args.kwargs
        self.assertEqual(kwargs['existing_text'], BODY)
        self.assertEqual(processor._process_news_item.call_args.args[:2], ('news_release', self.old.id))

    def test_a_refused_text_and_a_failure_are_counted_and_left(self):
        _release(self.company, "Troilus Second Old Release", date(2025, 10, 1), full_text=BODY + "z")
        processor = mock.Mock()
        processor._process_news_item.side_effect = [0, RuntimeError("chroma down")]
        out = embed_stored_bodies(processor=processor)
        self.assertEqual(out, {'found': 2, 'embedded': 0, 'chunks': 0, 'refused': 1, 'failed': 1})

    def test_limit(self):
        _release(self.company, "Troilus Second Old Release", date(2025, 10, 1), full_text=BODY + "z")
        processor = mock.Mock()
        processor._process_news_item.return_value = 1
        out = embed_stored_bodies(limit=1, processor=processor)
        self.assertEqual(out['found'], 1)
        # Newest first.
        self.assertEqual(processor._process_news_item.call_args.args[1], self.old.id)

    def test_the_task_is_routed_and_scheduled(self):
        from django.conf import settings
        self.assertEqual(settings.CELERY_TASK_ROUTES['core.tasks_news_bodies.embed_stored_bodies_task'],
                         {'queue': 'scrape'})
        entry = settings.CELERY_BEAT_SCHEDULE['embed-stored-bodies-daily']
        self.assertEqual(entry['task'], 'core.tasks_news_bodies.embed_stored_bodies_task')
