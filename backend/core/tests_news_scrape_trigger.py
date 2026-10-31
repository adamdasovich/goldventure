"""
POST /api/news/scrape/ (`news_scrape_trigger`) and the `?since=` filter on
GET /api/news/scrape/status/ (`news_scrape_status`) that the dashboard uses
to learn the id of the NewsScrapeJob row the worker creates for a trigger.
The enqueue is patched: there is no broker in the test environment.
"""

from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import NewsScrapeJob

User = get_user_model()


class NewsScrapeTriggerTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(username="root", email="root@example.com",
                                                   password="a-long-enough-password")
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def test_trigger_returns_the_task_id_and_the_queued_at_to_find_the_job_by(self):
        fake = mock.Mock(id="celery-task-id")
        with mock.patch("core.tasks.scrape_mining_news_task.apply_async", return_value=fake) as enqueue:
            before = timezone.now()
            res = self.client.post("/api/news/scrape/")
        self.assertEqual(res.status_code, 202, res.content)
        job = NewsScrapeJob.objects.get()
        enqueue.assert_called_once_with(
            kwargs={"user_id": self.admin.id, "job_id": job.id}, queue="scrape")
        self.assertEqual(res.data["status"], "pending")
        self.assertEqual(res.data["task_id"], "celery-task-id")
        self.assertEqual(res.data["job_id"], job.id, "the view creates the row so the id is known")
        self.assertEqual(job.triggered_by, self.admin)
        self.assertFalse(job.is_scheduled)
        self.assertEqual(res.data["triggered_by"], "root")
        from django.utils.dateparse import parse_datetime
        queued_at = parse_datetime(res.data["queued_at"])
        self.assertIsNotNone(queued_at)
        self.assertGreaterEqual(queued_at, before)

    def test_trigger_refuses_while_a_job_is_pending(self):
        running = NewsScrapeJob.objects.create(status="running", started_at=timezone.now())
        with mock.patch("core.tasks.scrape_mining_news_task.apply_async") as enqueue:
            res = self.client.post("/api/news/scrape/")
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.data["job_id"], running.id)
        enqueue.assert_not_called()

    def test_status_list_since_returns_only_the_jobs_created_after_the_trigger(self):
        old = NewsScrapeJob.objects.create(status="completed", is_scheduled=True)
        NewsScrapeJob.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(hours=3))
        cutoff = timezone.now() - timedelta(seconds=1)
        new = NewsScrapeJob.objects.create(status="pending", triggered_by=self.admin)

        res = self.client.get("/api/news/scrape/status/", {"since": cutoff.isoformat()})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual([j["id"] for j in res.data["jobs"]], [new.id])
        self.assertFalse(res.data["jobs"][0]["is_scheduled"])
        self.assertEqual(res.data["jobs"][0]["triggered_by"], "root")

        res = self.client.get("/api/news/scrape/status/")
        self.assertEqual({j["id"] for j in res.data["jobs"]}, {old.id, new.id})

    def test_status_list_rejects_a_bad_since(self):
        res = self.client.get("/api/news/scrape/status/", {"since": "yesterday"})
        self.assertEqual(res.status_code, 400)
