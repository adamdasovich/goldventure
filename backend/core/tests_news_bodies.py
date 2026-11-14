"""Release bodies: fetch at store time, outcomes on the row, retries."""

from datetime import date
from unittest import mock

from django.test import TestCase, override_settings

from core.models import Company, NewsRelease
from core.news_bodies import (
    FINAL, MAX_ATTEMPTS, RETRYABLE, fetch_and_store_body, missing_body_queryset,
)

LONG = ("Gold Terra is pleased to announce the closing of its offering. " * 20).strip()


def _release(company, title="Gold Terra Announces Closing", day=date(2026, 10, 10), **kw):
    return NewsRelease.objects.create(company=company, title=title, release_type="financing",
                                      release_date=day, url=f"https://x.com/{title[:12]}-{day}", **kw)


class FetchAndStoreTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Gold Terra Resource Corp.", is_active=True, status="public")
        self.release = _release(self.company)

    def _run(self, plain, browser=None, allow_browser=False, process_result=1):
        with mock.patch("core.financing_extraction.fetch_release_text", side_effect=plain if callable(plain) else lambda u: plain), \
             mock.patch("core.financing_extraction.fetch_release_text_browser",
                        side_effect=browser if callable(browser) else lambda u: browser) as b, \
             mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._process_news_item",
                        return_value=process_result) as p:
            status = fetch_and_store_body(self.release, allow_browser=allow_browser)
        self.release.refresh_from_db()
        return status, b, p

    def test_a_readable_page_is_stored_and_embedded(self):
        status, browser, process = self._run(LONG)
        self.assertEqual(status, "stored")
        self.assertEqual(self.release.body_status, "stored")
        self.assertEqual(self.release.body_attempts, 1)
        self.assertIsNotNone(self.release.body_checked_at)
        self.assertEqual(process.call_count, 1)
        self.assertEqual(process.call_args.kwargs["existing_text"], LONG)
        self.assertFalse(browser.called)

    def test_the_text_is_kept_when_embedding_fails(self):
        with mock.patch("core.financing_extraction.fetch_release_text", return_value=LONG), \
             mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._process_news_item",
                        side_effect=RuntimeError("chroma down")):
            status = fetch_and_store_body(self.release, allow_browser=False)
        self.release.refresh_from_db()
        self.assertEqual(status, "stored")
        self.assertEqual(self.release.full_text, LONG)

    def test_an_empty_shell_falls_back_to_the_browser(self):
        status, browser, process = self._run("", browser=LONG, allow_browser=True)
        self.assertEqual(status, "stored")
        self.assertTrue(browser.called)
        self.assertEqual(process.call_args.kwargs["existing_text"], LONG)

    def test_an_empty_shell_without_a_browser_is_short_and_retryable(self):
        status, browser, process = self._run("", allow_browser=False)
        self.assertEqual(status, "short")
        self.assertIn("short", RETRYABLE)
        self.assertFalse(process.called)
        self.assertEqual(self.release.full_text, "")

    def test_a_not_found_page_is_final(self):
        from core.financing_extraction import ExtractionError
        with mock.patch("core.financing_extraction.fetch_release_text", return_value=""), \
             mock.patch("core.financing_extraction.fetch_release_text_browser",
                        side_effect=ExtractionError("Page not found (the site answers the old address with its own 404 page)")):
            status = fetch_and_store_body(self.release, allow_browser=True)
        self.release.refresh_from_db()
        # The plain get gave an empty shell and the browser said 404: the
        # browser's verdict is the specific one.
        self.assertEqual(status, "not_found")
        self.assertIn("not_found", FINAL)

    def test_a_template_page_is_final(self):
        # The same body already stored under another headline of the company
        # is the site's template, not this release.
        _release(self.company, title="A different headline", day=date(2026, 9, 1), full_text=LONG)
        status, _, process = self._run(LONG)
        self.assertEqual(status, "duplicate")
        self.assertIn("duplicate", FINAL)
        self.assertFalse(process.called)

    def test_an_unsafe_url_is_final(self):
        from core.financing_extraction import ExtractionError
        status, _, _ = self._run(lambda u: (_ for _ in ()).throw(ExtractionError("Refusing to fetch http://10.0.0.1: private")))
        self.assertEqual(status, "unsafe")

    def test_summariser_rejection_is_respected(self):
        from core.news_summaries import BODY_REJECTED_MARKS
        self.release.summary_model = BODY_REJECTED_MARKS[0]
        self.release.save(update_fields=["summary_model"])
        with mock.patch("core.financing_extraction.fetch_release_text") as fetch:
            status = fetch_and_store_body(self.release)
        self.assertEqual(status, "rejected")
        self.assertFalse(fetch.called)


class MissingQuerysetTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Gold Terra Resource Corp.", is_active=True, status="public")
        today = date.today()
        self.fresh = _release(self.company, title="Fresh", day=today)
        self.tried = _release(self.company, title="Tried twice", day=today, body_status="short", body_attempts=2)
        self.exhausted = _release(self.company, title="Exhausted", day=today, body_status="error", body_attempts=MAX_ATTEMPTS)
        self.final = _release(self.company, title="Final", day=today, body_status="not_found", body_attempts=1)
        self.has_text = _release(self.company, title="Has text", day=today, full_text=LONG, body_status="stored")

    def test_only_retryable_rows_under_the_cap(self):
        ids = set(missing_body_queryset(days=7).values_list("id", flat=True))
        self.assertEqual(ids, {self.fresh.id, self.tried.id})

    def test_include_final_takes_everything_without_text(self):
        ids = set(missing_body_queryset(days=7, include_final=True).values_list("id", flat=True))
        self.assertEqual(ids, {self.fresh.id, self.tried.id, self.exhausted.id, self.final.id})


class TaskTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Gold Terra Resource Corp.", is_active=True, status="public")
        self.release = _release(self.company)

    def test_task_fetches_with_a_browser_slot_and_skips_rows_with_text(self):
        from core.tasks_news_bodies import fetch_release_body_task
        with mock.patch("core.tasks_news_bodies.fetch_and_store_body", return_value="stored") as f:
            out = fetch_release_body_task.apply(args=[self.release.id]).get()
        self.assertEqual(out["status"], "stored")
        self.assertTrue(out["browser"])
        self.assertTrue(f.call_args.kwargs["allow_browser"])
        self.release.full_text = LONG
        self.release.save(update_fields=["full_text"])
        with mock.patch("core.tasks_news_bodies.fetch_and_store_body") as f:
            out = fetch_release_body_task.apply(args=[self.release.id]).get()
        self.assertEqual(out["skipped"], "has body")
        self.assertFalse(f.called)

    def test_task_respects_final_outcomes_unless_forced(self):
        from core.tasks_news_bodies import fetch_release_body_task
        NewsRelease.objects.filter(id=self.release.id).update(body_status="not_found", body_attempts=1)
        with mock.patch("core.tasks_news_bodies.fetch_and_store_body", return_value="stored") as f:
            self.assertEqual(fetch_release_body_task.apply(args=[self.release.id]).get()["skipped"], "not_found")
            self.assertFalse(f.called)
            out = fetch_release_body_task.apply(args=[self.release.id], kwargs={"force": True}).get()
        self.assertEqual(out["status"], "stored")

    def test_sweep_enqueues_the_window(self):
        from core.tasks_news_bodies import fetch_missing_release_bodies_task, fetch_release_body_task
        _release(self.company, title="Another", day=date.today())
        with mock.patch.object(fetch_release_body_task, "apply_async") as enqueue:
            out = fetch_missing_release_bodies_task.apply(kwargs={"days": 3650, "limit": 10}).get()
        self.assertEqual(out["enqueued"], 2)
        self.assertEqual(enqueue.call_count, 2)

    def test_storage_path_enqueues_a_fetch_for_a_created_row(self):
        from mcp_servers.news_release_storage import store_news_releases
        with mock.patch("core.tasks_news_bodies.fetch_release_body_task.apply_async") as enqueue, \
             mock.patch("mcp_servers.news_release_storage.classify_created_release"):
            store_news_releases(self.company.name, [
                {"title": "Gold Terra Starts Drilling", "url": "https://x.com/drilling", "date": "2026-10-12"},
            ])
        self.assertEqual(enqueue.call_count, 1)
        created = NewsRelease.objects.get(title="Gold Terra Starts Drilling")
        self.assertEqual(enqueue.call_args.kwargs["args"], [created.id])

    def test_the_switch_turns_the_enqueue_off(self):
        from core.tasks_news_bodies import enqueue_body_fetch, fetch_release_body_task
        with mock.patch.dict("os.environ", {"NEWS_BODY_FETCH_AUTO": "0"}), \
             mock.patch.object(fetch_release_body_task, "apply_async") as enqueue:
            enqueue_body_fetch(self.release.id)
        self.assertFalse(enqueue.called)


class OnDemandAttemptTests(TestCase):
    def test_a_tool_fetch_does_not_spend_the_attempt_budget(self):
        company = Company.objects.create(name="Discovery Silver Corp.", is_active=True, status="public")
        # Dated from today: the queryset's window is the last 30 days.
        from django.utils import timezone
        release = _release(company, title="Asset Purchase Agreement", day=timezone.localtime().date())
        with mock.patch("core.financing_extraction.fetch_release_text", return_value=""):
            for _ in range(3):
                fetch_and_store_body(release, allow_browser=False, embed=False, count_attempt=False)
        release.refresh_from_db()
        self.assertEqual(release.body_status, "short")
        self.assertEqual(release.body_attempts, 0)
        self.assertIn(release.id, missing_body_queryset(days=30).values_list("id", flat=True))


class RegistrationTests(TestCase):
    def test_the_worker_knows_every_new_task(self):
        """core.tasks imports the sibling modules; that is what registers them."""
        import core.tasks  # noqa: F401
        from config.celery import app
        for name in ("core.tasks_news_bodies.fetch_release_body_task",
                     "core.tasks_news_bodies.fetch_missing_release_bodies_task",
                     "core.tasks_financing_hygiene.financing_hygiene_task",
                     "core.tasks_socrates.socrates_quality_report_task"):
            self.assertIn(name, app.tasks, name)
        from django.conf import settings
        for entry in settings.CELERY_BEAT_SCHEDULE.values():
            self.assertIn(entry['task'], app.tasks, entry['task'])


class HttpErrorMappingTests(TestCase):
    def test_a_404_from_the_plain_fetch_is_final(self):
        company = Company.objects.create(name="Silverco Mining", is_active=True, status="public")
        release = _release(company, title="Intercepts")
        import requests
        with mock.patch("core.financing_extraction.fetch_release_text",
                        side_effect=requests.HTTPError("404 Client Error: Not Found for url: x")):
            status = fetch_and_store_body(release, allow_browser=False)
        self.assertEqual(status, "not_found")


class UrlRepairTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Silverco Mining", is_active=True, status="public",
                                              last_working_news_url="https://www.silvercomining.com/news")
        self.release = _release(self.company, title="Silverco Intercepts Silver")
        self.release.url = "https://www.silvercomining.com/silverco-intercepts-silver"
        self.release.save(update_fields=["url"])

    def test_alternates_prefer_the_cached_listing_and_stay_on_the_host(self):
        from core.news_bodies import alternate_urls
        alts = alternate_urls(self.release)
        self.assertEqual(alts[0], "https://www.silvercomining.com/news/silverco-intercepts-silver")
        self.assertIn("https://silvercomining.com/news/silverco-intercepts-silver", alts)
        self.assertIn("https://www.silvercomining.com/news-releases/silverco-intercepts-silver", alts)
        self.assertTrue(all("silvercomining.com" in a for a in alts))
        self.assertNotIn(self.release.url, alts)
        self.assertLessEqual(len(alts), 6)

    def test_a_not_found_page_is_repaired_from_an_alternate(self):
        good = "https://www.silvercomining.com/news/silverco-intercepts-silver"

        def fetch(url):
            if url == good:
                return LONG
            raise Exception("404 Client Error: Not Found for url: " + url)

        with mock.patch("core.financing_extraction.fetch_release_text", side_effect=fetch), \
             mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._process_news_item",
                        return_value=1):
            status = fetch_and_store_body(self.release, allow_browser=False)
        self.release.refresh_from_db()
        self.assertEqual(status, "stored")
        self.assertEqual(self.release.url, good)
        self.assertEqual(self.release.body_status, "stored")

    def test_no_alternate_answers_stays_not_found(self):
        with mock.patch("core.financing_extraction.fetch_release_text",
                        side_effect=Exception("404 Client Error: Not Found")), \
             mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._process_news_item",
                        return_value=1):
            status = fetch_and_store_body(self.release, allow_browser=False)
        self.release.refresh_from_db()
        self.assertEqual(status, "not_found")
        self.assertEqual(self.release.url, "https://www.silvercomining.com/silverco-intercepts-silver")


class PasteBoxTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient
        self.company = Company.objects.create(name="Discovery Silver Corp.", is_active=True, status="public")
        self.release = _release(self.company, title="Discovery Silver Reports Drill Results",
                                body_status="error", body_attempts=MAX_ATTEMPTS)
        self.admin = get_user_model().objects.create_user(username="adm", email="adm@x.test",
                                                           password="x" * 16, is_superuser=True)
        self.api = APIClient()
        self.api.force_authenticate(self.admin)

    def test_a_pasted_body_is_stored_and_embedded(self):
        with mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._process_news_item",
                        return_value=3) as p:
            r = self.api.post("/api/admin/news-bodies/paste/",
                              {"release_id": self.release.id, "text": LONG,
                               "url": "https://discoverysilver.com/news/drill-results/default.aspx"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertTrue(r.data["stored"])
        self.release.refresh_from_db()
        self.assertEqual(self.release.body_status, "stored")
        self.assertEqual(self.release.url, "https://discoverysilver.com/news/drill-results/default.aspx")
        self.assertEqual(self.release.body_attempts, MAX_ATTEMPTS)  # a paste is not an attempt
        self.assertEqual(p.call_args.kwargs["existing_text"], LONG)

    def test_junk_is_refused_and_nothing_written(self):
        r = self.api.post("/api/admin/news-bodies/paste/",
                          {"release_id": self.release.id, "text": "Just a moment... Checking your browser before accessing." + " x" * 300},
                          format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("challenge page", r.data["error"])
        self.release.refresh_from_db()
        self.assertEqual(self.release.body_status, "error")
        self.assertEqual(self.release.full_text, "")

    def test_only_superusers(self):
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient
        user = get_user_model().objects.create_user(username="u", email="u@x.test", password="x" * 16)
        api = APIClient()
        api.force_authenticate(user)
        r = api.post("/api/admin/news-bodies/paste/", {"release_id": self.release.id, "text": LONG}, format="json")
        self.assertEqual(r.status_code, 403)



class BoardTests(TestCase):
    """GET /api/admin/news-bodies/: the coverage table."""

    def test_a_release_with_several_chunks_counts_once(self):
        from datetime import timedelta
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient
        from core.models import NewsChunk
        company = Company.objects.create(name="Gold Terra Resource Corp.", is_active=True, status="public")
        day = date.today() - timedelta(days=4)
        chunked = _release(company, title="Chunked", day=day, full_text=LONG, body_status="stored")
        _release(company, title="Not chunked", day=day)
        for i in range(3):
            NewsChunk.objects.create(news_release=chunked, company=company, content_type="news_release",
                                     chunk_index=i, text=LONG[:200], token_count=40)
        api = APIClient()
        api.force_authenticate(get_user_model().objects.create_user(
            username="board", email="board@x.test", password="x" * 16, is_superuser=True))
        r = api.get("/api/admin/news-bodies/?days=30")
        self.assertEqual(r.status_code, 200)
        bucket = next(b for b in r.data["coverage"] if b["bucket"] == "2-7 days")
        self.assertEqual((bucket["releases"], bucket["with_text"], bucket["with_chunks"]), (2, 1, 1))
