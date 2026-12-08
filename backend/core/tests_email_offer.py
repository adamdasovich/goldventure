"""The email offer of 2026-12-08: the reader's own week shown beside the
offer (core/snapshot_watchlist.preview, GET account/notifications/preview/),
both watchlist emails on for new accounts (migration 0174), and Start
here's email step reading the alerts flag (dashboard._onboarding)."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient


def _user(name="reader", **kw):
    return get_user_model().objects.create_user(username=name, email=f"{name}@x.test",
                                                password="x" * 16, **kw)


def _company(name="Alpha Gold Corp.", ticker="AGC"):
    from core.models import Company
    return Company.objects.create(name=name, status="public", exchange="tsxv",
                                  ticker_symbol=ticker, is_active=True)


def _watch(user, *companies):
    from core.models import Watchlist
    w = Watchlist.objects.create(user=user, name="Mine", is_default=True)
    w.companies.add(*companies)


class DefaultsTests(TestCase):
    def test_new_account_has_both_watchlist_emails_on(self):
        u = _user()
        self.assertTrue(u.email_briefing_enabled)
        self.assertTrue(u.email_alerts_enabled)
        self.assertTrue(u.email_weekly_industry_report_enabled)

    def test_switching_one_off_is_kept(self):
        u = _user()
        api = APIClient()
        api.force_authenticate(u)
        r = api.patch("/api/account/notifications/", {"email_alerts_enabled": False}, format="json")
        self.assertEqual(r.status_code, 200)
        u.refresh_from_db()
        self.assertFalse(u.email_alerts_enabled)
        self.assertTrue(u.email_briefing_enabled)


class PreviewTests(TestCase):
    def test_nothing_watched(self):
        from core.snapshot_watchlist import preview
        p = preview(_user())
        self.assertEqual(p["watched"], 0)
        self.assertEqual(p["companies"], [])
        self.assertEqual(p["window_days"], 7)

    def test_quiet_week(self):
        from core.snapshot_watchlist import preview
        u = _user()
        _watch(u, _company(), _company("Beta Copper Ltd.", "BCU"))
        p = preview(u)
        self.assertEqual((p["watched"], p["active"], p["companies"]), (2, 0, []))

    def test_a_release_is_counted_and_busiest_first(self):
        from core.models import NewsRelease
        from core.snapshot_watchlist import preview
        u = _user()
        a, b = _company(), _company("Beta Copper Ltd.", "BCU")
        _watch(u, a, b)
        for i in range(2):
            NewsRelease.objects.create(company=b, title=f"Drills {i} m of 5 g/t",
                                       url=f"https://x.test/b{i}", release_date=timezone.localdate())
        NewsRelease.objects.create(company=a, title="Closes placement", url="https://x.test/a",
                                   release_date=timezone.localdate())
        p = preview(u)
        self.assertEqual(p["active"], 2)
        self.assertEqual(p["companies"][0]["name"], "Beta Copper Ltd.")
        self.assertEqual(p["companies"][0]["line"], "2 releases")
        self.assertEqual(p["companies"][1]["line"], "1 release")
        self.assertEqual(set(p["companies"][0]), {"company_id", "name", "ticker", "line"})

    def test_at_most_three_rows(self):
        from core.models import NewsRelease
        from core.snapshot_watchlist import preview
        u = _user()
        cos = [_company(f"Co {i} Corp.", f"C{i}") for i in range(5)]
        _watch(u, *cos)
        for c in cos:
            NewsRelease.objects.create(company=c, title=f"{c.name} news", url=f"https://x.test/{c.id}",
                                       release_date=timezone.localdate())
        p = preview(u)
        self.assertEqual(p["active"], 5)
        self.assertEqual(len(p["companies"]), 3)


class PreviewEndpointTests(TestCase):
    def test_needs_a_session(self):
        r = APIClient().get("/api/account/notifications/preview/")
        self.assertIn(r.status_code, (401, 403))

    def test_shape(self):
        u = _user()
        _watch(u, _company())
        api = APIClient()
        api.force_authenticate(u)
        r = api.get("/api/account/notifications/preview/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["watched"], 1)


class OnboardingTests(TestCase):
    def test_alerts_flag_is_in_the_block(self):
        from core.views.dashboard import _onboarding
        u = _user()
        u.email_alerts_enabled = False
        u.save(update_fields=["email_alerts_enabled"])
        block = _onboarding(u)
        self.assertIs(block["email_alerts_enabled"], False)
        self.assertIn("email_briefing_enabled", block)
