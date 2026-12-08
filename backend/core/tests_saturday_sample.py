"""The Saturday email for a reader who watches no company (2026-12-08): the
week at the sample list (the five largest JMI Gold members) and "Pick your
metals", only while SATURDAY_SAMPLE_FOR_EMPTY_WATCHLIST is on."""

from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                      "LOCATION": "saturday-sample"}}


def _user(name="reader"):
    return get_user_model().objects.create_user(username=name, email=f"{name}@x.test", password="x" * 16)


def _company(name="Alpha Gold Corp.", ticker="AGC", cap=500_000_000):
    from core.models import Company
    return Company.objects.create(name=name, status="public", exchange="tsxv", ticker_symbol=ticker,
                                  is_active=True, market_cap_usd=cap)


@override_settings(CACHES=LOCMEM)
class SampleBriefingTests(TestCase):
    def setUp(self):
        self.user = _user()
        _company()
        _company("Beta Gold Ltd.", "BGL", 400_000_000)

    def test_built_from_the_sample_list(self):
        from core.views.dashboard import saturday_sample_briefing
        data = saturday_sample_briefing()
        self.assertTrue(data["sample"])
        self.assertEqual({c["name"] for c in data["companies"]}, {"Alpha Gold Corp.", "Beta Gold Ltd."})

    def test_the_email_says_why_and_offers_the_picker(self):
        from core.email_service import EmailService
        from core.views.dashboard import saturday_sample_briefing
        html = EmailService._render_weekly_briefing_html(
            self.user, saturday_sample_briefing(), "https://x.test/unsub", [],
            postal_address="1 Main St", first=True)
        self.assertIn("You don&#39;t watch any companies yet", html)
        self.assertIn("the five largest JMI Gold members", html)
        self.assertIn("Pick your metals →", html)
        self.assertIn("the Saturday email is on by default for every account. This is your first.", html)
        self.assertNotIn("round-up of the companies you watch", html)
        self.assertNotIn("watched companies", html)

    def test_the_send_has_its_own_subject_and_campaign(self):
        from core.email_service import EmailService
        from core.views.dashboard import saturday_sample_briefing
        with mock.patch.object(EmailService, "is_configured", return_value=True), \
                mock.patch.dict("os.environ", {"OUTREACH_POSTAL_ADDRESS": "1 Main St"}), \
                mock.patch.object(EmailService, "_send_html", return_value=True) as send:
            self.assertTrue(EmailService.send_weekly_briefing(
                self.user, saturday_sample_briefing(), "https://x.test/u"))
        self.assertEqual(send.call_args[0][1],
                         "Your Saturday briefing: five gold juniors, until you pick your own")
        self.assertIn("utm_campaign=saturday_sample", send.call_args[0][2])


@override_settings(CACHES=LOCMEM)
class SaturdayTaskTests(TestCase):
    def setUp(self):
        self.user = _user()
        _company()

    def _run(self):
        from core import tasks
        with mock.patch("core.tasks_socrates.recurring_answers", return_value=[]), \
                mock.patch("core.email_service.EmailService.send_weekly_briefing", return_value=True) as send:
            out = tasks.send_weekly_briefings_task.run()
        return out, send

    def test_switched_off_an_empty_watchlist_is_skipped(self):
        out, send = self._run()
        self.assertEqual((out["sent"], out["skipped"], out["sample"]), (0, 1, 0))
        send.assert_not_called()

    @override_settings(SATURDAY_SAMPLE_FOR_EMPTY_WATCHLIST=True)
    def test_switched_on_it_gets_the_sample_week_once(self):
        from core.models.users import WeeklyMailLog
        out, send = self._run()
        self.assertEqual((out["sent"], out["sample"]), (1, 1))
        self.assertTrue(send.call_args[0][1]["sample"])
        self.assertEqual(WeeklyMailLog.objects.filter(user=self.user, kind="briefing").count(), 1)
        out, send = self._run()
        self.assertEqual((out["sent"], out["already_sent"]), (0, 1))
        send.assert_not_called()
