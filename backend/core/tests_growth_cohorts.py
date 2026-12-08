"""Sign-up cohorts and the returning watchers in the Monday quality mail
(core/growth_cohorts.py, 2026-12-04)."""

from datetime import datetime, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from core import growth_cohorts
from core.models import Company, UserAIUsage, Watchlist
from core.models.socrates import SocratesDialogue, SocratesSpend, SocratesTurn


def _at(year, month, day, hour=12):
    return timezone.make_aware(datetime(year, month, day, hour))


# A Monday, at noon in Toronto.
NOW = _at(2026, 12, 14)


class CohortTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.companies = [
            Company.objects.create(name=f"Co {i} Gold Corp.", status="public", exchange="tsxv",
                                   ticker_symbol=f"C{i}", is_active=True)
            for i in range(7)
        ]

    def _user(self, name, joined, seen=None, **flags):
        u = get_user_model().objects.create_user(username=name, email=f"{name}@x.test", password="x" * 16)
        # Both watchlist emails are on for a new account since 2026-12-08;
        # these readers are off unless the test says otherwise.
        flags = {"email_briefing_enabled": False, "email_alerts_enabled": False, **flags}
        get_user_model().objects.filter(pk=u.pk).update(date_joined=joined, last_seen_at=seen, **flags)
        return u

    def _watch(self, user, companies, name="My watchlist"):
        w = Watchlist.objects.create(user=user, name=name)
        w.companies.set(companies)

    def _ledger(self, user, at, source="chat"):
        row = SocratesSpend.objects.create(user=user, source=source, question="q")
        SocratesSpend.objects.filter(pk=row.pk).update(created_at=at)

    def _turn(self, user, at, mode=""):
        d = SocratesDialogue.objects.create(user=user, title="q")
        t = SocratesTurn.objects.create(dialogue=d, role="user", content="q", mode=mode)
        SocratesTurn.objects.filter(pk=t.pk).update(created_at=at)

    def setUp(self):
        # Opened before the first-session changes: asked two hours in, six
        # companies, the Saturday email, back after a month and seen this week.
        a = self._user("a", _at(2026, 11, 10, 10), seen=_at(2026, 12, 12), email_briefing_enabled=True)
        self._ledger(a, _at(2026, 11, 10, 12))
        self._watch(a, self.companies[:6])
        # Same week: asked three days in (a saved turn), two companies, back
        # after day 7 and not after day 30.
        b = self._user("b", _at(2026, 11, 12), seen=_at(2026, 12, 3))
        self._turn(b, _at(2026, 11, 15))
        self._watch(b, self.companies[:2])
        # Opened since: known from the lifetime counter alone, five distinct
        # companies over two lists that share one, the alerts digest.
        c = self._user("c", _at(2026, 12, 8), seen=_at(2026, 12, 9), email_alerts_enabled=True)
        UserAIUsage.objects.update_or_create(user=c, defaults={"total_messages": 2})
        self._watch(c, self.companies[:3])
        self._watch(c, self.companies[2:5], name="Second list")
        # Opened since: nothing but what is not a question of theirs.
        d = self._user("d", _at(2026, 12, 9))
        self._turn(d, _at(2026, 12, 12), mode="recurring")
        self._ledger(d, _at(2026, 12, 9, 13), source="preset_check")
        # Never readers: staff, the owner, a closed account.
        staff = self._user("staff", _at(2026, 12, 8), seen=_at(2026, 12, 13), is_staff=True)
        self._watch(staff, self.companies)
        self._user("owner", _at(2026, 12, 8), seen=_at(2026, 12, 13), is_superuser=True)
        self._user("closed", _at(2026, 12, 8), is_active=False)

    def test_the_table(self):
        s = growth_cohorts.summary(now=NOW)
        self.assertEqual(s["as_of"], "2026-12-14")
        self.assertEqual(s["readers"], 4)
        self.assertEqual((s["watching_5"], s["returning_watchers"], s["seen_7d"]), (2, 2, 2))
        weeks = {c["week"]: c for c in s["cohorts"]}
        self.assertEqual([c["week"] for c in s["cohorts"]][:2], ["2026-12-14", "2026-12-07"])
        self.assertEqual(len(s["cohorts"]), 8)
        self.assertEqual(weeks["2026-12-14"]["accounts"], 0)
        self.assertEqual(weeks["2026-11-09"], {
            "week": "2026-11-09", "accounts": 2, "asked": 2, "asked_24h": 1,
            "watching_any": 2, "watching_5": 1, "consent": 1,
            "d7_due": 2, "d7_back": 2, "d30_due": 2, "d30_back": 1,
        })
        self.assertEqual(weeks["2026-12-07"], {
            "week": "2026-12-07", "accounts": 2, "asked": 1, "asked_24h": 0,
            "watching_any": 1, "watching_5": 1, "consent": 1,
            "d7_due": 0, "d7_back": 0, "d30_due": 0, "d30_back": 0,
        })
        self.assertEqual((s["before"]["from"], s["before"]["to"], s["before"]["accounts"]),
                         ("2026-11-03", "2026-12-01", 2))
        self.assertEqual((s["since"]["from"], s["since"]["accounts"]), ("2026-12-02", 2))

    def test_an_account_is_due_only_once_it_is_that_old(self):
        s = growth_cohorts.summary(now=_at(2026, 12, 16))
        week = {c["week"]: c for c in s["cohorts"]}["2026-12-07"]
        # c (Dec 8) is seven days old and was last seen on day 1; d (Dec 9) too.
        self.assertEqual((week["d7_due"], week["d7_back"]), (2, 0))

    def test_the_lines(self):
        text = "\n".join(growth_cohorts.render_lines(growth_cohorts.summary(now=NOW)))
        self.assertIn("Returning watchers: 2 (watching 5+ companies and seen in the past 7 days)", text)
        self.assertIn("2 of 4 readers seen in 7 days", text)
        self.assertIn("week of 2026-11-09", text)
        self.assertIn("Asked within a day: 50% (1 of 2) before the first-session changes of 2026-12-02, "
                      "0% (0 of 2) since", text)
        self.assertIn("Watching 5+: 50% (1 of 2) before", text)
        row = next(line for line in text.splitlines() if "week of 2026-11-09" in line)
        self.assertEqual(row.split()[3:], ["2", "2", "1", "2", "1", "1", "2/2", "1/2"])
        fresh = next(line for line in text.splitlines() if "week of 2026-12-07" in line)
        self.assertEqual(fresh.split()[-2:], ["-", "-"])
        self.assertEqual(growth_cohorts.render_lines(None), [])

    def test_the_monday_mail_carries_it(self):
        from core.socrates_quality import quality_stats, render_report
        stats = quality_stats(days=7)
        self.assertEqual(stats["growth"]["readers"], 4)
        self.assertIn("Growth plan, as of", render_report(stats))

    def test_a_fault_here_leaves_the_report_standing(self):
        from core.socrates_quality import quality_stats, render_report
        with mock.patch("core.growth_cohorts.summary", side_effect=RuntimeError("boom")):
            stats = quality_stats(days=7)
        self.assertIsNone(stats["growth"])
        text = render_report(stats)
        self.assertIn("Ask Socrates, last 7 days", text)
        self.assertNotIn("Growth plan", text)


class SnapshotTests(TestCase):
    """The stored weekly reading (GrowthSnapshot, 2026-12-08)."""

    def _reader(self, name, **flags):
        u = get_user_model().objects.create_user(username=name, email=f"{name}@x.test", password="x" * 16)
        if flags:
            get_user_model().objects.filter(pk=u.pk).update(**flags)
        return u

    def test_record_and_the_history_line(self):
        from core.models.users import GrowthSnapshot
        self._reader("a")
        self._reader("b", email_alerts_enabled=False)
        first = growth_cohorts.summary(now=NOW - timedelta(days=7))
        self.assertEqual((first["saturday_off"], first["alerts_off"]), (0, 1))
        growth_cohorts.record(first)
        growth_cohorts.record(first)  # the same day again replaces it
        self.assertEqual(GrowthSnapshot.objects.count(), 1)
        row = GrowthSnapshot.objects.get()
        self.assertEqual((row.readers, row.alerts_off), (2, 1))
        self.assertNotIn("history", row.data)

        now = growth_cohorts.summary(now=NOW)
        self.assertEqual([h["taken_on"] for h in now["history"]], [first["as_of"]])
        text = "\n".join(growth_cohorts.render_lines(now))
        self.assertIn(f"Returning watchers, weeks before: {first['as_of'][5:]} 0", text)
        self.assertIn("Saturday 0, evening alerts 1 of 2 readers", text)

    def test_record_never_raises(self):
        self.assertIsNone(growth_cohorts.record(None))
        self.assertIsNone(growth_cohorts.record({"as_of": "not a date"}))

    def test_the_monday_task_stores_it_only_when_it_sends(self):
        from core.models.users import GrowthSnapshot
        from core.tasks_socrates import socrates_quality_report_task
        self._reader("a")
        with mock.patch("core.socrates_quality.report_recipients", return_value=[]):
            socrates_quality_report_task(send=False)
            self.assertEqual(GrowthSnapshot.objects.count(), 0)
            socrates_quality_report_task(send=True)
        self.assertEqual(GrowthSnapshot.objects.count(), 1)
