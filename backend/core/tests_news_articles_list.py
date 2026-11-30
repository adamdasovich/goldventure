"""The homepage media list (core/views/news_articles.news_articles_list):
newest day first, and within a day one article from each source in turn
(11eaf287, 2026-11-29). Every source stores its articles at midnight of
their Toronto day, so a day's rows all tie on the date."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import NewsArticle, NewsSource

TOR = ZoneInfo("America/Toronto")


def _midnight(days_ago):
    day = timezone.localtime().date() - timedelta(days=days_ago)
    return datetime.combine(day, time(0), tzinfo=TOR)


class NewsArticlesListTests(TestCase):
    def setUp(self):
        cache.clear()
        self.tnm = NewsSource.objects.create(name="The Northern Miner", url="https://www.northernminer.com/")
        self.mdc = NewsSource.objects.create(name="Mining.com", url="https://www.mining.com/")
        self.rw = NewsSource.objects.create(name="Resource World", url="https://resourceworld.com/")
        self.n = 0

    def _art(self, source, days_ago, visible=True, published=True):
        self.n += 1
        return NewsArticle.objects.create(
            title=f"{source.name} story {self.n}", url=f"{source.url}a/{self.n}/", source=source,
            published_at=_midnight(days_ago) if published else None, is_visible=visible)

    def _get(self, **params):
        response = self.client.get(reverse("news_articles_list"), params)
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_one_source_at_a_time_within_a_day(self):
        tnm = [self._art(self.tnm, 1) for _ in range(3)]
        mdc = [self._art(self.mdc, 1) for _ in range(2)]
        rw = [self._art(self.rw, 1)]
        older = self._art(self.mdc, 2)
        ids = [a["id"] for a in self._get(limit=20)["articles"]]
        # Turn 1: each source's newest (by source id on the tie), turn 2 the
        # next of each, turn 3 the last; then the day before.
        self.assertEqual(ids, [tnm[2].id, mdc[1].id, rw[0].id,
                               tnm[1].id, mdc[0].id,
                               tnm[0].id,
                               older.id])

    def test_the_first_five_are_not_one_source(self):
        for _ in range(6):
            self._art(self.tnm, 0)
        for _ in range(3):
            self._art(self.mdc, 0)
        names = [a["source_name"] for a in self._get(limit=5)["articles"]]
        self.assertEqual(names, ["The Northern Miner", "Mining.com"] * 2 + ["The Northern Miner"])

    def test_hidden_and_old_articles_are_left_out(self):
        shown = self._art(self.tnm, 1)
        self._art(self.mdc, 1, visible=False)
        self._art(self.rw, 30)
        body = self._get()
        self.assertEqual([a["id"] for a in body["articles"]], [shown.id])
        self.assertEqual(body["total"], 1)

    def test_undated_article_counts_as_recent(self):
        undated = self._art(self.rw, 0, published=False)
        self.assertIn(undated.id, [a["id"] for a in self._get()["articles"]])

    def test_source_filter_offset_and_limit(self):
        tnm = [self._art(self.tnm, 1) for _ in range(3)]
        self._art(self.mdc, 1)
        body = self._get(source=self.tnm.id, offset=1, limit=1)
        self.assertEqual(body["total"], 3)
        self.assertEqual([a["id"] for a in body["articles"]], [tnm[1].id])
        self.assertEqual(self._get(limit=500)["limit"], 50)

    def test_bad_parameters(self):
        response = self.client.get(reverse("news_articles_list"), {"limit": "x"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self._get(offset=-5)["offset"], 0)
