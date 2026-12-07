"""The Monday post on what moved the Junior Mining Index (core/social/
index_post.py, tasks_indexes.post_index_week_to_x_task; 2026-12-04)."""

from datetime import date, datetime
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.conf import settings
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from core.social.index_post import (
    DISCLAIMER, compose_index_post, index_url, post_url, visible_length, week_data,
)

BARE = "https://jmi.rocks/indexes/jmi?utm_source=x&utm_medium=social&utm_campaign=jmi_week"
# The close covered rides in the link (utm_content), so each week's address is its own.
URL = BARE + "&utm_content=2026-12-04"

DATA = {
    "code": "jmi", "name": "Junior Mining Index", "key": "2026-12-04",
    "from": "2026-11-27", "to": "2026-12-04", "level": 1603.03, "change_pct": 7.5036,
    "metal": "Gold", "metal_change_pct": 1.14,
    "up": [{"ticker": "ALDE", "points": 2.2}, {"ticker": "RDS", "points": 1.9}],
    "down": [{"ticker": "AAA", "points": -1.2}, {"ticker": "BBB", "points": -0.94}],
}


class ComposeTests(SimpleTestCase):
    def test_the_post(self):
        self.assertEqual(index_url("jmi"), BARE)
        self.assertEqual(index_url("jmi", "2026-12-04"), URL)
        self.assertEqual(compose_index_post(DATA), "\n".join([
            "Junior Mining Index, week to Dec 4: 1,603.03 (+7.5%). Gold +1.1%.",
            "Most points added: ALDE +2.2, RDS +1.9.",
            "Most taken: AAA -1.2, BBB -0.9.",
            f"What moved it, members and rules: {URL}",
            "Data only, not investment advice.",
        ]))

    def test_a_week_with_a_card_links_the_card_page(self):
        # The page whose share picture is the "What moved the JMI" card.
        card = "https://jmi.rocks/indexes/jmi/moved?utm_source=x&utm_medium=social&utm_campaign=jmi_week"
        self.assertEqual(index_url("jmi", "2026-12-04", card=True), card + "&utm_content=2026-12-04")
        self.assertEqual(index_url("jmi", card=True), card)
        text = compose_index_post({**DATA, "card": True})
        self.assertEqual(text.split("\n")[-2], f"What moved it, members and rules: {card}&utm_content=2026-12-04")
        self.assertLessEqual(visible_length(text, post_url({**DATA, "card": True})), 280)
        self.assertEqual(post_url(DATA), URL)

    def test_a_falling_week_with_nothing_beside_it(self):
        text = compose_index_post({**DATA, "change_pct": -3.21, "metal_change_pct": None, "up": [], "down": []})
        self.assertEqual(text.split("\n"), [
            "Junior Mining Index, week to Dec 4: 1,603.03 (-3.2%).",
            f"What moved it, members and rules: {URL}",
            DISCLAIMER,
        ])

    def test_a_long_post_sheds_the_metal_then_names_and_keeps_its_last_two_lines(self):
        def named(n, sign):
            return [{"ticker": f"A Company With A Long Name Number {i} Inc", "points": sign * (5 - i)}
                    for i in range(n)]

        # Four long names: over the limit with the metal and with two names
        # a list, inside it with one name a list.
        text = compose_index_post({**DATA, "up": named(2, 1), "down": named(2, -1)})
        self.assertLessEqual(visible_length(text, URL), 280)
        self.assertNotIn("Gold", text)
        self.assertIn("Number 0 Inc", text)
        self.assertNotIn("Number 1 Inc", text)
        self.assertEqual(text.split("\n")[-2:], [f"What moved it, members and rules: {URL}", DISCLAIMER])
        # The same post with its real address is far over 280: the link counts as 23.
        self.assertGreater(len(text), visible_length(text, URL))

    def test_the_client_counts_a_link_as_x_does(self):
        # 2026-12-07: the first Monday post was refused by post_to_x's own
        # guard at 317 raw characters; X counts the link as 23.
        from core.social import x_client
        card = {**DATA, "card": True,
                "up": [{"ticker": "WRLG", "points": 2.24}, {"ticker": "ALDE", "points": 1.93}],
                "down": [{"ticker": "PMET", "points": -1.27}, {"ticker": "GLAD", "points": -0.94}]}
        text = compose_index_post(card)
        self.assertGreater(len(text), 280)
        self.assertEqual(x_client.x_length(text), visible_length(text, post_url(card)))
        self.assertEqual(x_client.x_length("a https://example.com/" + "p" * 300 + " b"), 2 + 23 + 2)
        with mock.patch("requests_oauthlib.OAuth1Session") as session, \
                mock.patch.object(x_client, "_credentials", return_value=("a", "b", "c", "d")):
            session.return_value.post.return_value = mock.Mock(ok=True, json=lambda: {"data": {"id": "7"}})
            self.assertEqual(x_client.post_to_x(text), {"id": "7"})
        with self.assertRaises(ValueError):
            x_client.post_to_x("x" * 281)


@override_settings(X_INDEX_AUTOPOST_ENABLED=False)
class WeekTests(TestCase):
    MONDAY = date(2026, 12, 7)

    @classmethod
    def setUpTestData(cls):
        from core.models import Company, IndexConstituent, IndexDefinition, IndexValue, StockPrice
        from core.models.indexes import ensure_definitions
        ensure_definitions()
        cls.master = IndexDefinition.objects.get(code="jmi")
        IndexDefinition.objects.filter(pk=cls.master.pk).update(is_published=True)
        d1, d2 = date(2026, 11, 27), date(2026, 12, 4)
        cls.a = Company.objects.create(name="A Corp", status="public", exchange="tsxv",
                                       ticker_symbol="AAA", is_active=True)
        cls.b = Company.objects.create(name="B Corp", status="public", exchange="tsxv",
                                       ticker_symbol="BBB", is_active=True)
        for c, shares in ((cls.a, 1_000_000), (cls.b, 500_000)):
            IndexConstituent.objects.create(index=cls.master, company=c, effective_from=date(2026, 10, 1),
                                            shares=shares, weighting="cap")
        # 2,000,000 of market value over a divisor of 2,000: level 1,000;
        # then A 1.00 -> 1.10 (+50 points) and B 2.00 -> 1.90 (-25 points).
        for d, level in ((d1, "1000"), (d2, "1025")):
            IndexValue.objects.create(index=cls.master, date=d, level=Decimal(level),
                                      divisor=Decimal("2000"), divisor_after=Decimal("2000"))
        for c, p1, p2 in ((cls.a, "1.00", "1.10"), (cls.b, "2.00", "1.90")):
            StockPrice.objects.create(company=c, date=d1, close_price=Decimal(p1), volume=1000)
            StockPrice.objects.create(company=c, date=d2, close_price=Decimal(p2), volume=1000)

    def _gold(self, day, price):
        from core.models import MetalPrice
        MetalPrice.objects.create(metal="XAU", bid_price=Decimal(price), ask_price=Decimal(price),
                                  scraped_at=timezone.make_aware(datetime(day.year, day.month, day.day, 16)))

    def _post(self, **kw):
        from core.tasks_indexes import post_index_week_to_x_task
        with mock.patch("core.trading_calendar.today_et", return_value=self.MONDAY):
            return post_index_week_to_x_task(**kw)

    def test_the_week_as_the_database_has_it(self):
        self._gold(date(2026, 11, 26), "2000")   # the day before the window opens: within the slack
        self._gold(date(2026, 12, 4), "2100")
        data = week_data(today=self.MONDAY)
        self.assertEqual((data["key"], data["from"], data["to"]), ("2026-12-04", "2026-11-27", "2026-12-04"))
        self.assertEqual((data["name"], data["level"]), ("Junior Mining Index", 1025.0))
        self.assertAlmostEqual(data["change_pct"], 2.5)
        self.assertEqual(data["metal"], "Gold")
        self.assertAlmostEqual(data["metal_change_pct"], 5.0)
        self.assertEqual(data["up"], [{"ticker": "AAA", "points": 50.0}])
        self.assertEqual(data["down"], [{"ticker": "BBB", "points": -25.0}])
        # The week has a card for this close, so the post links its page.
        self.assertIs(data["card"], True)
        self.assertIn("/indexes/jmi/moved?", compose_index_post(data))
        self.assertEqual(compose_index_post(data).split("\n")[:3], [
            "Junior Mining Index, week to Dec 4: 1,025.00 (+2.5%). Gold +5.0%.",
            "Most points added: AAA +50.0.",
            "Most taken: BBB -25.0.",
        ])

    def test_a_card_that_cannot_be_made_leaves_the_link_on_the_index_page(self):
        with mock.patch("core.index_card.card_data", side_effect=RuntimeError("boom")):
            data = week_data(today=self.MONDAY)
        self.assertIs(data["card"], False)
        self.assertIn("https://jmi.rocks/indexes/jmi?utm_source=x", compose_index_post(data))
        with mock.patch("core.index_card.card_data", return_value={"reason": "no_rows"}):
            self.assertIs(week_data(today=self.MONDAY)["card"], False)
        # A card for another close is not this week's card.
        with mock.patch("core.index_card.card_data", return_value={"to": "2026-11-27", "rows": [{}]}):
            self.assertIs(week_data(today=self.MONDAY)["card"], False)

    def test_no_metal_price_near_the_window_is_no_metal(self):
        self._gold(date(2026, 11, 20), "2000")
        self._gold(date(2026, 12, 4), "2100")
        self.assertIsNone(week_data(today=self.MONDAY)["metal_change_pct"])

    def test_a_member_held_for_review_is_not_named(self):
        from core.models import IndexConstituent
        IndexConstituent.objects.filter(index=self.master, company=self.a).update(held_price=Decimal("1.00"))
        data = week_data(today=self.MONDAY)
        self.assertNotIn("AAA", [m["ticker"] for m in data["up"] + data["down"]])

    def test_nothing_is_said_of_a_carried_stale_or_private_index(self):
        from core.models import IndexDefinition, IndexValue
        self.assertEqual(week_data(today=date(2026, 12, 20))["reason"], "stale")
        IndexValue.objects.filter(index=self.master, date=date(2026, 12, 4)).update(status="carried")
        self.assertEqual(week_data(today=self.MONDAY)["reason"], "last_value_carried")
        IndexDefinition.objects.filter(pk=self.master.pk).update(is_published=False)
        self.assertEqual(week_data(today=self.MONDAY)["reason"], "no_index")

    def test_a_scheduled_run_posts_only_with_the_switch_on(self):
        from core.models import XPost
        with mock.patch("core.social.x_client.post_to_x", return_value={"id": "99"}) as post:
            self.assertEqual(self._post(scheduled=True), {"posted": False, "reason": "disabled"})
            self.assertEqual(post.call_count, 0)
            with override_settings(X_INDEX_AUTOPOST_ENABLED=True):
                self.assertTrue(self._post(scheduled=True)["posted"])
            self.assertEqual(post.call_count, 1)
        self.assertEqual(XPost.objects.get(kind="jmi_week", key="2026-12-04").x_post_id, "99")

    def test_one_post_per_close(self):
        from core.models import XPost
        with mock.patch("core.social.x_client.post_to_x", return_value={"id": "99"}) as post:
            first = self._post()
            again = self._post()
            self.assertEqual(post.call_count, 1)
            forced = self._post(force=True)
            self.assertEqual(post.call_count, 2)
        self.assertTrue(first["posted"])
        self.assertEqual((again["posted"], again["reason"], again["x_post_id"]), (False, "already_posted", "99"))
        self.assertTrue(forced["posted"])
        row = XPost.objects.get(kind="jmi_week", key="2026-12-04")
        self.assertTrue(row.text.startswith("Junior Mining Index, week to Dec 4: 1,025.00 (+2.5%)."))
        self.assertIsNotNone(row.posted_at)

    def test_a_refused_post_leaves_no_record(self):
        from core.models import XPost
        from core.social.x_client import XPostError
        with mock.patch("core.social.x_client.post_to_x", side_effect=XPostError("HTTP 403: forbidden")):
            with self.assertRaises(XPostError):
                self._post()
        self.assertFalse(XPost.objects.exists())

    def test_the_command_previews_and_sends_nothing(self):
        out = StringIO()
        with mock.patch("core.trading_calendar.today_et", return_value=self.MONDAY), \
                mock.patch("core.social.x_client.post_to_x") as post:
            call_command("post_index_week_to_x", stdout=out)
        self.assertEqual(post.call_count, 0)
        self.assertIn("Junior Mining Index, week to Dec 4: 1,025.00 (+2.5%).", out.getvalue())
        self.assertIn("dry run; add --post to publish", out.getvalue())


class ScheduleTests(SimpleTestCase):
    def test_monday_morning_on_the_default_queue_and_scheduled(self):
        entry = settings.CELERY_BEAT_SCHEDULE["indexes-week-x-post"]
        self.assertEqual(entry["task"], "core.tasks_indexes.post_index_week_to_x_task")
        self.assertEqual(entry["kwargs"], {"scheduled": True})
        cron = entry["schedule"]
        self.assertEqual((cron.hour, cron.minute, cron.day_of_week), ({8}, {30}, {1}))
        self.assertEqual(settings.CELERY_TASK_ROUTES["core.tasks_indexes.post_index_week_to_x_task"],
                         {"queue": "default"})
