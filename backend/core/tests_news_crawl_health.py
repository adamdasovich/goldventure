"""News-crawl health (core/news_crawl_health.py): the verdict on a crawl,
who gets checked, the repair and the mail."""

from datetime import date, timedelta
from unittest import mock

from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from core import news_crawl_health as health
from core.models import Company, NewsCrawlCheck, NewsRelease

TODAY = date(2026, 11, 22)


def row(title, day, url=None):
    return {"title": title, "release_date": day,
            "url": url or "https://x.com/news/" + title.lower().replace(" ", "-")}


def item(title, day=None, url=None):
    return {"title": title, "date": day.isoformat() if day else None,
            "url": url or "https://x.com/news-releases/" + title.lower().replace(" ", "-")}


A = "Westhaven Reports New High Grade South Zone Results at Shovelnose"
B = "Westhaven Announces Grant of Incentive Stock Options to Officers"
C = "Westhaven Extends High-Grade Gold and Silver Mineralization Below South Zone"


class JudgeTests(SimpleTestCase):
    def test_releases_all_on_file(self):
        rows = [row(A, date(2026, 9, 22)), row(B, date(2026, 8, 7))]
        out = health.judge([item(A, date(2026, 9, 22)), item(B, date(2026, 8, 7))], rows, TODAY)
        self.assertEqual((out["verdict"], out["items"], out["missing"]), ("ok", 2, 0))
        self.assertEqual(out["newest_on_site"], date(2026, 9, 22))

    def test_the_site_shows_a_release_we_do_not_hold(self):
        rows = [row(A, date(2026, 9, 22))]
        out = health.judge([item(A, date(2026, 9, 22)), item(C, date(2026, 11, 4))], rows, TODAY)
        self.assertEqual((out["verdict"], out["missing"]), ("missing", 1))
        self.assertEqual(out["missing_items"][0]["date"], date(2026, 11, 4))

    def test_a_release_on_file_under_another_address_is_not_missing(self):
        # The site moved its pages; the headline and the date are the row's.
        rows = [row(A, date(2026, 9, 22), url="https://x.com/news/old-address")]
        out = health.judge([item(A, date(2026, 9, 22), url="https://x.com/news-media/new-address")], rows, TODAY)
        self.assertEqual(out["verdict"], "ok")

    def test_a_release_on_file_is_dated_by_its_row(self):
        # Targa's listing prints no year: the crawl read its Nov 25, 2024 release as 2026-11-25.
        rows = [row(A, date(2024, 11, 25)), row(B, date(2026, 8, 7))]
        out = health.judge([item(A, date(2026, 11, 25), url=rows[0]["url"]), item(B, date(2026, 8, 7))], rows, TODAY)
        self.assertEqual((out["verdict"], out["newest_on_site"]), ("ok", date(2026, 8, 7)))

    def test_a_slug_two_releases_share_dates_nothing(self):
        # the same slug under two dated directories, newest first as the table orders them; the item's
        # address is a www twin of the newer one
        rows = [row(B, date(2026, 9, 25), url="https://x.com/news/2026-09-25/q2-results"),
                row(A, date(2024, 9, 2), url="https://x.com/news/2024-09-02/q2-results")]
        out = health.judge([item(B, date(2026, 9, 25), url="https://www.x.com/news/2026-09-25/q2-results")],
                           rows, TODAY)
        self.assertEqual((out["verdict"], out["newest_on_site"]), ("ok", date(2026, 9, 25)))

    def test_releases_read_without_a_date(self):
        rows = [row(A, date(2026, 6, 4))]
        out = health.judge([item(B), item(C)], rows, TODAY)
        self.assertEqual((out["verdict"], out["dated"]), ("undated", 0))

    def test_nothing_read_where_we_hold_this_years_releases(self):
        self.assertEqual(health.judge([], [row(A, date(2026, 9, 22))], TODAY)["verdict"], "blind")

    def test_nothing_read_and_nothing_ever_held(self):
        self.assertEqual(health.judge([], [], TODAY)["verdict"], "blind")

    def test_nothing_read_from_a_company_silent_for_years(self):
        self.assertEqual(health.judge([], [row(A, date(2024, 3, 1))], TODAY)["verdict"], "quiet")


class CandidateTests(TestCase):
    def setUp(self):
        today = timezone.localtime().date()
        self.stale = Company.objects.create(name="Stale Gold", website="https://stale.example", is_active=True)
        self.fresh = Company.objects.create(name="Fresh Gold", website="https://fresh.example", is_active=True)
        self.never = Company.objects.create(name="Never Gold", website="https://never.example", is_active=True)
        self.no_site = Company.objects.create(name="No Site Gold", website="", is_active=True)
        self.inactive = Company.objects.create(name="Gone Gold", website="https://gone.example", is_active=False)
        self.checked = Company.objects.create(name="Checked Gold", website="https://checked.example", is_active=True)
        for company, days in ((self.stale, 60), (self.fresh, 5), (self.inactive, 90), (self.checked, 80)):
            NewsRelease.objects.create(company=company, title=f"{company.name} Reports Drilling Results",
                                       release_date=today - timedelta(days=days), url=f"{company.website}/news/a")
        NewsCrawlCheck.objects.create(company=self.checked, checked_at=timezone.now() - timedelta(days=3), verdict="ok")

    def test_stale_and_never_are_due_and_the_rest_are_not(self):
        ids = [c.id for c in health.candidates(10)]
        self.assertEqual(set(ids), {self.stale.id, self.never.id})

    def test_a_check_two_weeks_old_is_due_again_after_the_unchecked(self):
        NewsCrawlCheck.objects.filter(company=self.checked).update(checked_at=timezone.now() - timedelta(days=20))
        ids = [c.id for c in health.candidates(10)]
        self.assertEqual(ids[-1], self.checked.id)
        self.assertEqual(len(ids), 3)


class RunTests(TestCase):
    def setUp(self):
        today = timezone.localtime().date()
        self.company = Company.objects.create(name="Westhaven Gold Corp.", website="https://w.example", is_active=True)
        NewsRelease.objects.create(company=self.company, title=A, release_date=today - timedelta(days=61),
                                   url="https://w.example/news/a")
        self.newer = item(C, today - timedelta(days=18))

    def _run(self, items):
        with mock.patch("core.news_crawl_health.crawl", return_value=(items, "https://w.example/news-media/")) as crawl, \
             mock.patch("core.tasks.scrape_company_news_task.delay") as scrape, \
             mock.patch("core.email_service.EmailService.send_admin_notice") as mail:
            counts = health.run(5)
        return counts, crawl, scrape, mail

    def test_missing_is_stored_repaired_and_mailed_once(self):
        counts, _, scrape, mail = self._run([self.newer])
        check = NewsCrawlCheck.objects.get(company=self.company)
        self.assertEqual((check.verdict, check.missing, check.notified_verdict), ("missing", 1, "missing"))
        self.assertEqual(counts, {"missing": 1, "mailed": 1})
        scrape.assert_called_once_with(self.company.id)
        self.assertIn("Westhaven Gold Corp.", mail.call_args.args[1])
        self.assertIn("wide scrape", mail.call_args.args[1])
        self.assertIsNotNone(check.wide_scrape_at)
        # A fortnight on, still missing: no second scrape inside 30 days, no second mail.
        NewsCrawlCheck.objects.filter(pk=check.pk).update(checked_at=timezone.now() - timedelta(days=15))
        counts, _, scrape, mail = self._run([self.newer])
        self.assertFalse(scrape.called)
        self.assertFalse(mail.called)
        self.assertEqual(counts["mailed"], 0)

    def test_a_recovery_and_a_relapse_is_news_again(self):
        self._run([])
        check = NewsCrawlCheck.objects.get(company=self.company)
        self.assertEqual((check.verdict, check.notified_verdict), ("blind", "blind"))
        NewsCrawlCheck.objects.filter(pk=check.pk).update(checked_at=timezone.now() - timedelta(days=15))
        _, _, _, mail = self._run([item(A, timezone.localtime().date() - timedelta(days=61))])
        check.refresh_from_db()
        self.assertEqual((check.verdict, check.notified_verdict), ("ok", ""))
        self.assertFalse(mail.called)
        NewsCrawlCheck.objects.filter(pk=check.pk).update(checked_at=timezone.now() - timedelta(days=15))
        _, _, _, mail = self._run([])
        self.assertTrue(mail.called)

    def test_too_many_missing_is_left_to_a_person(self):
        today = timezone.localtime().date()
        many = [item(f"Westhaven Reports Drill Hole Number {i} Results at the Shovelnose Gold Project",
                     today - timedelta(days=20 + i)) for i in range(health.WIDE_SCRAPE_MAX + 1)]
        _, _, scrape, mail = self._run(many)
        self.assertFalse(scrape.called)
        self.assertIn("not queued", mail.call_args.args[1])

    def test_a_crawl_that_fails_is_an_error_not_a_verdict_on_the_site(self):
        with mock.patch("core.news_crawl_health.crawl", side_effect=RuntimeError("browser died")), \
             mock.patch("core.email_service.EmailService.send_admin_notice"):
            health.run(5)
        check = NewsCrawlCheck.objects.get(company=self.company)
        self.assertEqual(check.verdict, "error")
        self.assertIn("browser died", check.note)

    def test_the_switch_keeps_it_to_reporting(self):
        with mock.patch.dict("os.environ", {"NEWS_CRAWL_HEALTH_AUTOSCRAPE": "0"}):
            _, _, scrape, mail = self._run([self.newer])
        self.assertFalse(scrape.called)
        self.assertTrue(mail.called)


class TaskTests(TestCase):
    def test_one_run_at_a_time(self):
        from django.core.cache import cache
        from core.tasks_news_health import LOCK_KEY, check_news_crawl_health_task
        cache.add(LOCK_KEY, 1, 60)
        try:
            with mock.patch("core.news_crawl_health.run") as run:
                out = check_news_crawl_health_task.apply().get()
            self.assertEqual(out, {"skipped": "locked"})
            self.assertFalse(run.called)
        finally:
            cache.delete(LOCK_KEY)
        with mock.patch("core.news_crawl_health.run", return_value={"ok": 2, "mailed": 0}) as run:
            self.assertEqual(check_news_crawl_health_task.apply(kwargs={"limit": 2}).get(), {"ok": 2, "mailed": 0})
        run.assert_called_once_with(2)


class LimitTests(SimpleTestCase):
    def test_the_check_outlasts_the_crawlers_own_limit(self):
        # A crawl over more than six months gives its sweep 300 s, checked
        # before each page (website_crawler, time_limit_no_news). At 280 s the
        # check cut the blind crawls off and called them 'error' (Cygnus
        # Metals, 2026-11-23).
        self.assertGreaterEqual(health.CRAWL_TIMEOUT_S, 360)

    def test_a_full_run_fits_its_task(self):
        from core.tasks_news_health import LOCK_TTL, check_news_crawl_health_task
        self.assertGreater(check_news_crawl_health_task.soft_time_limit, health.PER_RUN * health.CRAWL_TIMEOUT_S)
        self.assertGreater(LOCK_TTL, check_news_crawl_health_task.time_limit)
