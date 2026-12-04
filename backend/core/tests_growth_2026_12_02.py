"""The growth and retention changes of 2026-12-02: the question given back
for an unwritten answer, the daily visit stamp, the unlimited-interest mark,
saved views, documents in the alerts digest, the Friday Snapshot's watchlist
block, the public sample briefing's wording, what moved an index, the
editor's post on X and the claim outreach email."""

from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                      "LOCATION": "growth-2026-12-02"}}


def _user(name="reader", **kw):
    return get_user_model().objects.create_user(username=name, email=f"{name}@x.test",
                                                password="x" * 16, **kw)


def _company(name="Alpha Gold Corp.", ticker="AGC", **kw):
    from core.models import Company
    return Company.objects.create(name=name, status="public", exchange="tsxv",
                                  ticker_symbol=ticker, is_active=True, **kw)


class TextUnwrittenTests(SimpleTestCase):
    def test_cases(self):
        from claude_integration.client_optimized import NO_ANSWER_TEXT, RAN_OUT_TEXT
        from core.socrates_publishing import text_unwritten
        self.assertTrue(text_unwritten("", False))
        self.assertTrue(text_unwritten("  ", True))
        self.assertTrue(text_unwritten(RAN_OUT_TEXT, True))
        self.assertTrue(text_unwritten(f"Let me look.\n\n{NO_ANSWER_TEXT}", True))
        # The stand-in text without the partial mark is an ordinary answer.
        self.assertFalse(text_unwritten(RAN_OUT_TEXT, False))
        self.assertFalse(text_unwritten("A real answer.", True))


@override_settings(CACHES=LOCMEM)
class UnwrittenAnswerRefundTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = _user()

    def _ask(self, message, partial):
        from core.views import ai_chat
        usage = ai_chat.get_or_create_ai_usage(self.user)
        reserved, _ = usage.try_reserve_message()
        self.assertTrue(reserved)
        result = {"message": message, "partial": partial,
                  "usage": {"total_tokens": 1000}, "tool_calls": []}
        with mock.patch.object(ai_chat, "OptimizedClaudeClient") as client, \
                mock.patch.object(ai_chat, "persist_turns", return_value=None):
            client.return_value.chat.return_value = result
            out = ai_chat.answer_question(self.user, "Q?", usage=usage, options={"save": False})
        usage.refresh_from_db()
        return out, usage

    def test_unwritten_answer_gives_the_question_back(self):
        from claude_integration.client_optimized import RAN_OUT_TEXT
        out, usage = self._ask(RAN_OUT_TEXT, True)
        self.assertEqual(usage.messages_today, 0)
        self.assertEqual(usage.total_messages, 0)
        self.assertFalse(out["first_question"])

    def test_written_answer_is_charged(self):
        out, usage = self._ask("An answer with figures.", False)
        self.assertEqual(usage.messages_today, 1)
        self.assertEqual(usage.total_messages, 1)
        self.assertTrue(out["first_question"])


@override_settings(CACHES=LOCMEM)
class SeenTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_stamped_once_a_day(self):
        from core.authentication import note_seen
        user = _user()
        self.assertTrue(note_seen(user))
        first = get_user_model().objects.get(pk=user.pk).last_seen_at
        self.assertIsNotNone(first)
        self.assertFalse(note_seen(user))
        self.assertEqual(get_user_model().objects.get(pk=user.pk).last_seen_at, first)

    def test_a_jwt_request_stamps_it(self):
        from rest_framework_simplejwt.tokens import RefreshToken
        user = _user()
        api = APIClient()
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")
        api.get("/api/socrates/usage/")
        self.assertIsNotNone(get_user_model().objects.get(pk=user.pk).last_seen_at)

    def test_no_cache_no_failure(self):
        from core.authentication import note_seen
        user = _user()
        with mock.patch("core.authentication.cache.add", side_effect=RuntimeError("down")):
            self.assertFalse(note_seen(user))


@override_settings(CACHES=LOCMEM)
class UnlimitedInterestTests(TestCase):
    def test_marked_once_and_reported(self):
        user = _user()
        api = APIClient()
        api.force_authenticate(user)
        self.assertFalse(api.get("/api/socrates/usage/").json()["unlimited_interest"])
        self.assertEqual(api.post("/api/socrates/unlimited-interest/").status_code, 200)
        first = get_user_model().objects.get(pk=user.pk).socrates_unlimited_interest_at
        api.post("/api/socrates/unlimited-interest/")
        self.assertEqual(get_user_model().objects.get(pk=user.pk).socrates_unlimited_interest_at, first)
        # force_authenticate keeps the instance it was given; a real request
        # loads the user from the database through the JWT.
        api.force_authenticate(get_user_model().objects.get(pk=user.pk))
        self.assertTrue(api.get("/api/socrates/usage/").json()["unlimited_interest"])

    def test_quality_mail_counts_it(self):
        from core.socrates_quality import quality_stats, render_report
        u = _user()
        get_user_model().objects.filter(pk=u.pk).update(socrates_unlimited_interest_at=timezone.now())
        stats = quality_stats(days=7)
        self.assertEqual(stats["unlimited_interest_total"], 1)
        self.assertIn("unlimited questions", render_report(stats))


class SavedViewPathTests(SimpleTestCase):
    def test_clean_path(self):
        from core.views.saved_views import clean_path
        self.assertEqual(clean_path("/investor-tools/liquidity-screener?band=thin"),
                         "/investor-tools/liquidity-screener?band=thin")
        self.assertEqual(clean_path("/insiders?company=38"), "/insiders?company=38")
        for bad in ("", "//evil.test/x", "https://evil.test/investor-tools/x", "/admin/users",
                    "/investor-tools/x#frag", "javascript:alert(1)", "/investor-tools/" + "a" * 600):
            self.assertEqual(clean_path(bad), "", bad)


class SavedViewApiTests(TestCase):
    def setUp(self):
        self.user = _user()
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def test_save_list_update_delete(self):
        r = self.api.post("/api/account/saved-views/",
                          {"path": "/investor-tools/warrant-radar", "title": "Radar", "tool": "warrant-radar"},
                          format="json")
        self.assertEqual(r.status_code, 201)
        vid = r.json()["id"]
        again = self.api.post("/api/account/saved-views/",
                              {"path": "/investor-tools/warrant-radar", "title": "Renamed"}, format="json")
        self.assertEqual(again.json()["id"], vid)
        rows = self.api.get("/api/account/saved-views/").json()["results"]
        self.assertEqual([(x["id"], x["title"]) for x in rows], [(vid, "Renamed")])
        self.assertEqual(self.api.delete(f"/api/account/saved-views/{vid}/").status_code, 204)
        self.assertEqual(self.api.get("/api/account/saved-views/").json()["results"], [])

    def test_refusals(self):
        from core.models.users import SavedView
        self.assertEqual(self.api.post("/api/account/saved-views/", {"path": "https://x.test/"},
                                       format="json").status_code, 400)
        for i in range(SavedView.MAX_PER_USER):
            SavedView.objects.create(user=self.user, path=f"/investor-tools/t{i}", title=str(i))
        self.assertEqual(self.api.post("/api/account/saved-views/", {"path": "/investor-tools/new"},
                                       format="json").status_code, 400)
        other = SavedView.objects.create(user=_user("other"), path="/insiders", title="x")
        self.assertEqual(self.api.delete(f"/api/account/saved-views/{other.id}/").status_code, 404)


class AlertsDocumentsTests(TestCase):
    def setUp(self):
        from core.models import Watchlist
        self.user = _user()
        self.company = _company()
        w = Watchlist.objects.create(user=self.user, name="Mine", is_default=True)
        w.companies.add(self.company)
        self.today = date(2026, 12, 2)
        self.until = timezone.now() + timedelta(minutes=1)
        self.since = timezone.now() - timedelta(hours=24)

    def _doc(self, kind, title, doc_date):
        from core.models import Document
        return Document.objects.create(company=self.company, title=title, document_type=kind,
                                       document_date=doc_date, file_url="https://x.test/a.pdf")

    def _collect(self, **prefs):
        from core.tasks_alerts import collect_alerts
        base = {"news": True, "financings": True, "insiders": True, "documents": True,
                "price_move_pct": None}
        base.update(prefs)
        return collect_alerts(self.user, self.since, self.until, self.today, prefs=base)

    def test_new_report_counted_old_filing_and_deck_left_out(self):
        self._doc("ni43101", "Maiden resource", None)
        self._doc("financial_stmt", "FY2022 statements", date(2022, 12, 31))
        self._doc("presentation", "Deck", date(2026, 11, 30))
        digest = self._collect()
        docs = digest["companies"][0]["documents"]
        self.assertEqual([d["title"] for d in docs], ["Maiden resource"])
        self.assertEqual(digest["counts"]["documents"], 1)

    def test_switched_off(self):
        self._doc("mda", "Q3 MD&A", date(2026, 9, 30))
        self.assertIsNone(self._collect(documents=False))

    def test_the_setting_is_accepted(self):
        api = APIClient()
        api.force_authenticate(self.user)
        r = api.patch("/api/account/notifications/", {"alert_preferences": {"documents": False}},
                      format="json")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["alert_preferences"]["documents"])


class SnapshotWatchlistTests(TestCase):
    def test_href_keeps_the_fragment_last(self):
        from core.snapshot_watchlist import _href
        url = _href("/dashboard#start-here")
        self.assertTrue(url.endswith("#start-here"))
        self.assertIn("/dashboard?utm_source=email", url)

    def test_no_watchlist(self):
        from core.snapshot_watchlist import watchlist_block_html
        self.assertIn("Pick your metals", watchlist_block_html(_user()))

    def test_a_release_at_a_watched_company(self):
        from core.models import NewsRelease, Watchlist
        from core.snapshot_watchlist import watchlist_block_html
        user, company = _user(), _company()
        Watchlist.objects.create(user=user, name="Mine", is_default=True).companies.add(company)
        NewsRelease.objects.create(company=company, title="Drills 10 m of 5 g/t", url="https://x.test/r",
                                   release_date=timezone.localdate())
        html = watchlist_block_html(user)
        self.assertIn("Alpha Gold Corp.", html)
        self.assertIn("1 release", html)

    def test_quiet_week(self):
        from core.models import Watchlist
        from core.snapshot_watchlist import watchlist_block_html
        user = _user()
        Watchlist.objects.create(user=user, name="Mine", is_default=True).companies.add(_company())
        self.assertIn("Nothing was recorded", watchlist_block_html(user))


class SampleWordingTests(SimpleTestCase):
    def test_reworded(self):
        from core.views.dashboard import _sample_wording
        self.assertEqual(
            _sample_wording("A quiet seven days across your 5 watched companies. AGC led your watchlist."),
            "A quiet seven days across these 5 companies. AGC led this list.")
        self.assertEqual(_sample_wording("2 news releases across your companies."),
                         "2 news releases across these companies.")
        self.assertIsNone(_sample_wording(None))


class ContributionsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from core.models import IndexConstituent, IndexDefinition, IndexValue, StockPrice
        from core.models.indexes import ensure_definitions
        ensure_definitions()
        cls.master = IndexDefinition.objects.get(code="jmi")
        d1, d2 = date(2026, 11, 2), date(2026, 11, 3)
        cls.a = _company("A Corp", "AAA")
        cls.b = _company("B Corp", "BBB")
        for c, shares in ((cls.a, 1_000_000), (cls.b, 500_000)):
            IndexConstituent.objects.create(index=cls.master, company=c, effective_from=date(2026, 10, 1),
                                            shares=shares, weighting="cap")
        # 2,000,000 of market value over a divisor of 2,000: level 1,000;
        # then A 1.00 -> 1.10 (+100,000) and B 2.00 -> 1.90 (-50,000).
        for d, level in ((d1, "1000"), (d2, "1025")):
            IndexValue.objects.create(index=cls.master, date=d, level=Decimal(level),
                                      divisor=Decimal("2000"), divisor_after=Decimal("2000"))
        for c, p1, p2 in ((cls.a, "1.00", "1.10"), (cls.b, "2.00", "1.90")):
            StockPrice.objects.create(company=c, date=d1, close_price=Decimal(p1), volume=1000)
            StockPrice.objects.create(company=c, date=d2, close_price=Decimal(p2), volume=1000)

    def test_points_sum_to_the_change(self):
        from core.index_calc import contributions
        out = contributions(self.master, date(2026, 11, 2), date(2026, 11, 3))
        self.assertEqual(out["change_points"], 25.0)
        self.assertEqual(out["explained_points"], 25.0)
        self.assertEqual([(m["name"], m["points"], m["ret_pct"]) for m in out["up"]], [("A Corp", 50.0, 10.0)])
        self.assertEqual([(m["name"], m["points"], m["ret_pct"]) for m in out["down"]], [("B Corp", -25.0, -5.0)])

    def test_one_level_is_none(self):
        from core.index_calc import contributions
        self.assertIsNone(contributions(self.master, date(2026, 11, 3), date(2026, 11, 3)))

    @override_settings(CACHES=LOCMEM)
    def test_endpoint(self):
        cache.clear()
        self.master.is_published = True
        self.master.save()
        r = APIClient().get("/api/indexes/jmi/movers/?span=day").json()
        self.assertEqual(r["span"], "day")
        self.assertEqual(r["up"][0]["company_id"], self.a.id)


@override_settings(CACHES=LOCMEM)
class PostToXTests(TestCase):
    def setUp(self):
        from core.models import SocratesDialogue, SocratesTurn
        self.editor = get_user_model().objects.create_superuser(username="ed", email="ed@x.test",
                                                                password="x" * 16)
        self.d = SocratesDialogue.objects.create(user=self.editor, title="What did the PFS say?",
                                                 is_public=True, public_slug="what-did-the-pfs-say-1",
                                                 published_at=timezone.now())
        SocratesTurn.objects.create(dialogue=self.d, role="user", content="What did the PFS say?")
        SocratesTurn.objects.create(dialogue=self.d, role="assistant", content="It said...")
        self.api = APIClient()
        self.api.force_authenticate(self.editor)
        self.url = f"/api/admin/socrates-answers/{self.d.id}/post-x/"

    def test_text(self):
        from core.views.socrates_answers import X_HEADING_MAX, x_post_text
        text = x_post_text(self.d)
        self.assertTrue(text.endswith(
            "\nhttps://jmi.rocks/ask-socrates/q/what-did-the-pfs-say-1"
            "?utm_source=x&utm_medium=social&utm_campaign=socrates_answer"), text)
        long = SimpleNamespace(title="word " * 100, public_title="", public_slug="s")
        with mock.patch("core.views.socrates_answers.publishing.heading", return_value="word " * 100):
            self.assertLessEqual(len(x_post_text(long).split("\n")[0]), X_HEADING_MAX)

    def test_posts_once(self):
        with mock.patch("core.social.x_client.is_configured", return_value=True), \
                mock.patch("core.social.x_client.post_to_x", return_value={"id": "123"}) as post:
            self.assertEqual(self.api.post(self.url).status_code, 200)
            self.assertEqual(self.api.post(self.url).status_code, 409)
        self.assertEqual(post.call_count, 1)
        self.d.refresh_from_db()
        self.assertEqual(self.d.x_post_id, "123")

    def test_not_public(self):
        self.d.is_public = False
        self.d.save()
        with mock.patch("core.social.x_client.post_to_x") as post:
            self.assertEqual(self.api.post(self.url).status_code, 400)
        post.assert_not_called()


class ClaimOutreachRenderTests(SimpleTestCase):
    def test_footer_and_no_round(self):
        from core.management.commands.send_claim_outreach import render
        c = SimpleNamespace(id=5, name="Beta Metals Ltd.", slug="beta-metals", exchange="tsxv")
        subject, body = render(c, "ir@beta.test", {"round": None, "releases": 12, "technical": 1,
                                                   "deck": None}, "1 Main St, Toronto")
        self.assertIn("Beta Metals Ltd.", subject)
        self.assertIn("The Editor\nJunior Mining Intelligence", body)
        self.assertIn("12 news releases", body)
        self.assertIn("1 technical report", body)
        self.assertIn("1 Main St, Toronto", body)
        self.assertIn('Reply "no thanks"', body)
        self.assertNotIn("Open Financings list", body)

    def test_possessive_of_a_name_ending_in_s(self):
        from core.management.commands.send_claim_outreach import render
        c = SimpleNamespace(id=6, name="Gamma Resources", slug="gamma", exchange="tsxv")
        _, body = render(c, "info@gamma.test", {"round": None, "releases": 0, "technical": 0,
                                                "deck": None}, "1 Main St")
        self.assertIn("as Gamma Resources' contact address", body)


class ClaimOutreachRoundTests(SimpleTestCase):
    """Which open round the claim email may quote (2026-12-02)."""

    @staticmethod
    def _r(**kw):
        base = dict(financing_type="private_placement", notes="", press_release_url="",
                    closing_date=None, announced_date=date(2026, 11, 20))
        base.update(kw)
        return SimpleNamespace(**base)

    def test_only_rounds_an_outside_investor_can_join(self):
        from core.management.commands.send_claim_outreach import joinable
        self.assertTrue(joinable(self._r()))
        self.assertTrue(joinable(self._r(financing_type="bought_deal")))
        for kind in ("debt", "royalty_stream", "warrant_exercise", "other"):
            self.assertFalse(joinable(self._r(financing_type=kind)), kind)
        self.assertFalse(joinable(self._r(
            press_release_url="https://x.test/news/american-eagle-announces-top-up-investment-from-south32")))
        self.assertFalse(joinable(self._r(notes='Created from news flag: "X Announces Top-Up Investment"\nmore')))
        # Only the headline line counts: a placement's notes may mention a top-up right.
        self.assertTrue(joinable(self._r(
            notes='Created from news flag: "X Announces Placement"\nA holder waived its top-up right.')))

    def test_a_round_that_has_most_likely_closed_is_stale(self):
        from core.management.commands.send_claim_outreach import stale
        today = date(2026, 12, 2)
        self.assertFalse(stale(self._r(closing_date=date(2026, 11, 30)), today))
        self.assertFalse(stale(self._r(closing_date=date(2026, 11, 18)), today))
        self.assertTrue(stale(self._r(closing_date=date(2026, 11, 4)), today))
        self.assertFalse(stale(self._r(announced_date=date(2026, 10, 28)), today))
        self.assertTrue(stale(self._r(announced_date=date(2026, 9, 11)), today))


class ToolSectorTests(SimpleTestCase):
    """The sector lines of the Dilution and Resource Growth trackers
    (core/tool_sector.py, 2026-12-02)."""

    def test_dilution_summary(self):
        from core.tool_sector import dilution_summary
        self.assertIsNone(dilution_summary([]))
        s = dilution_summary([0.05, 0.10, 0.30, 0.60])
        self.assertEqual(s['companies'], 4)
        self.assertEqual(s['median_pct'], 20.0)
        self.assertEqual(s['over_25_pct'], 2)
        self.assertEqual(s['over_50_pct'], 1)

    def test_resource_changes_first_to_latest(self):
        from core.tool_sector import resource_changes
        by_project = {
            1: {date(2022, 1, 1): 1_000_000.0, date(2024, 1, 1): 1_500_000.0},  # +50%
            2: {date(2023, 6, 1): 800_000.0, date(2025, 6, 1): 600_000.0},  # -25%
            3: {date(2024, 1, 1): 500_000.0},  # one estimate: not compared
            4: {date(2021, 1, 1): 0.0, date(2024, 1, 1): 900_000.0},  # no gold at first: one point
            5: {date(2020, 1, 1): 1_000.0, date(2024, 1, 1): 1_000_000.0},  # 1000x: a unit slip
        }
        changes, years, inconsistent = resource_changes(by_project)
        self.assertEqual(sorted(round(c, 2) for c in changes), [-0.25, 0.5])
        self.assertEqual(inconsistent, 1)
        self.assertEqual(len(years), 2)
