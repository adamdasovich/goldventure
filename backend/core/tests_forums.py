"""The forums' index (core/forum_activity.py, core/views/forums.py): the
activity score and its windows, the suggestions beside an empty list, the
search's order, and join / leave."""

from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core import forum_activity as fa

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "forums-tests"}}


class ScoreTests(SimpleTestCase):
    def test_formula(self):
        # 2 posts * 1 + 1 comment * 0.5 + 2 participants * 2
        self.assertEqual(fa.score(2, 1, 2), 6.5)

    def test_weights_are_adjustable(self):
        self.assertEqual(fa.score(2, 1, 2, {"posts": 0, "comments": 0, "participants": 1}), 2)

    def test_participants_outweigh_one_voice(self):
        # Ten people saying one thing each beat one person posting ten times.
        self.assertGreater(fa.score(10, 0, 10), fa.score(10, 0, 1))


class ParamTests(SimpleTestCase):
    def test_window_and_sort_default(self):
        self.assertEqual(fa.parse_window("3d"), "3d")
        self.assertEqual(fa.parse_window("1y"), "7d")
        self.assertEqual(fa.parse_window(None), "7d")
        self.assertEqual(fa.parse_sort("members"), "members")
        self.assertEqual(fa.parse_sort("<script>"), "active")

    def test_clean_query(self):
        self.assertEqual(fa.clean_query("  New\x00  Found\n "), "New Found")
        self.assertEqual(fa.clean_query("$NFG"), "NFG")
        self.assertEqual(fa.clean_query(None), "")
        self.assertEqual(fa.clean_query("   "), "")
        self.assertEqual(len(fa.clean_query("x" * 500)), fa.QUERY_MAX_CHARS)


class RankTests(SimpleTestCase):
    def c(self, name, ticker):
        return SimpleNamespace(name=name, ticker_symbol=ticker)

    def test_order(self):
        q = "gold"
        ranks = {
            "exact ticker": fa._rank(self.c("Goldmining Inc.", "GOLD"), q),
            "ticker prefix": fa._rank(self.c("Golden Arrow", "GOLDX"), q),
            "name prefix": fa._rank(self.c("Goldcliff Resource", "GCN"), q),
            "word start": fa._rank(self.c("New Found Gold", "NFG"), q),
            "contains": fa._rank(self.c("Marigold Corp", "MRG"), q),
        }
        self.assertEqual(list(ranks.values()), sorted(ranks.values()))
        self.assertEqual(ranks["exact ticker"], 0)

    def test_case_insensitive(self):
        self.assertEqual(fa._rank(self.c("New Found Gold", "NFG"), "nfg"), 0)


@override_settings(CACHES=LOCMEM)
class ForumIndexTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from core.models import Company, ForumDiscussion, User

        cls.u1 = User.objects.create_user(username="ann", email="ann@x.test", password="x" * 16)
        cls.u2 = User.objects.create_user(username="bob", email="bob@x.test", password="x" * 16)
        cls.u3 = User.objects.create_user(username="cat", email="cat@x.test", password="x" * 16)

        def company(name, ticker, **kw):
            fields = {"is_active": True, "status": "public", "exchange": "tsxv", **kw}
            return Company.objects.create(name=name, ticker_symbol=ticker, **fields)

        cls.alpha = company("Alpha Gold Corp", "AGC")
        cls.nfg = company("New Found Gold", "NFG")
        cls.quiet = company("Quiet Copper", "QCU")
        cls.gold = company("Goldmining Inc.", "GOLD")
        cls.hidden = company("Pending Gold", "PGX", approval_status="pending_approval")
        cls.gone = company("Gone Silver", "GSV", is_active=False)

        cls.discussions = {
            c.id: ForumDiscussion.objects.create(company=c, title=c.name, created_by=cls.u1)
            for c in (cls.alpha, cls.nfg, cls.hidden, cls.gone)
        }

    def setUp(self):
        cache.clear()
        self.now = timezone.now()

    def post(self, company, user, ago, reply_to=None, deleted=False):
        from core.models import ForumMessage

        m = ForumMessage.objects.create(
            discussion=self.discussions[company.id], user=user, content="text", reply_to=reply_to,
            is_deleted=deleted,
        )
        ForumMessage.objects.filter(id=m.id).update(created_at=self.now - ago)
        return m

    def seed(self):
        # Alpha, two days ago: two posts by ann, a reply by bob, a deleted one.
        first = self.post(self.alpha, self.u1, timedelta(days=2))
        self.post(self.alpha, self.u1, timedelta(days=2))
        self.post(self.alpha, self.u2, timedelta(days=2), reply_to=first)
        self.post(self.alpha, self.u3, timedelta(days=2), deleted=True)
        # New Found Gold: one post two hours ago, one ten days ago.
        self.post(self.nfg, self.u3, timedelta(hours=2))
        self.post(self.nfg, self.u3, timedelta(days=10))
        # Hidden and inactive companies are busy but never listed.
        for c in (self.hidden, self.gone):
            for _ in range(5):
                self.post(c, self.u1, timedelta(hours=1))

    def test_ranked_by_score_over_the_window(self):
        self.seed()
        page = fa.active_forums(window="7d")
        names = [r["name"] for r in page.results]
        self.assertEqual(names, ["Alpha Gold Corp", "New Found Gold"])
        alpha = page.results[0]
        self.assertEqual((alpha["posts"], alpha["comments"], alpha["participants"]), (2, 1, 2))
        self.assertEqual(alpha["score"], 6.5)
        self.assertEqual(page.results[1]["score"], 3.0)  # 1 post, 1 participant
        self.assertTrue(alpha["forum_path"].endswith("?tab=forum"))

    def test_window_shortens(self):
        self.seed()
        self.assertEqual([r["name"] for r in fa.active_forums(window="24h").results], ["New Found Gold"])
        self.assertEqual(len(fa.active_forums(window="3d").results), 2)

    def test_last_active_is_the_newest_message_ever(self):
        self.seed()
        row = next(r for r in fa.active_forums(window="7d").results if r["name"] == "New Found Gold")
        self.assertIsNotNone(row["last_active"])

    def test_hidden_and_inactive_companies_not_listed(self):
        self.seed()
        names = {r["name"] for r in fa.active_forums(window="24h").results}
        self.assertNotIn("Pending Gold", names)
        self.assertNotIn("Gone Silver", names)

    def test_sorts(self):
        from core.models import ForumMembership

        self.seed()
        ForumMembership.objects.create(user=self.u1, company=self.nfg)
        ForumMembership.objects.create(user=self.u2, company=self.nfg)
        by_members = [r["name"] for r in fa.active_forums(window="7d", sort="members").results]
        self.assertEqual(by_members[0], "New Found Gold")
        by_recent = [r["name"] for r in fa.active_forums(window="7d", sort="recent").results]
        self.assertEqual(by_recent[0], "New Found Gold")

    def test_empty_list_comes_with_suggestions(self):
        from core.models import NewsRelease

        today = timezone.localtime(self.now).date()
        for i in range(3):
            NewsRelease.objects.create(company=self.quiet, title=f"Quiet {i}", release_date=today)
        NewsRelease.objects.create(company=self.gold, title="Gold", release_date=today)
        NewsRelease.objects.create(company=self.hidden, title="Hidden", release_date=today)
        NewsRelease.objects.create(company=self.gold, title="Old", release_date=today - timedelta(days=30))
        page = fa.active_forums(window="7d")
        self.assertEqual(page.results, [])
        self.assertEqual([(s["name"], s["releases"]) for s in page.suggestions],
                         [("Quiet Copper", 3), ("Goldmining Inc.", 1)])

    def test_suggestions_leave_out_listed_forums_and_later_pages(self):
        from core.models import NewsRelease

        self.seed()
        today = timezone.localtime(self.now).date()
        NewsRelease.objects.create(company=self.alpha, title="Alpha news", release_date=today)
        NewsRelease.objects.create(company=self.quiet, title="Quiet news", release_date=today)
        page = fa.active_forums(window="7d")
        self.assertEqual([s["name"] for s in page.suggestions], ["Quiet Copper"])
        self.assertEqual(fa.active_forums(window="7d", page=2).suggestions, [])

    def test_pages(self):
        self.seed()
        with mock.patch.object(fa, "PAGE_SIZE", 1):
            first = fa.active_forums(window="7d", page=1).as_dict()
            second = fa.active_forums(window="7d", page=2).as_dict()
        self.assertEqual((first["total"], first["has_more"]), (2, True))
        self.assertEqual(second["has_more"], False)
        self.assertNotEqual(first["results"][0]["company_id"], second["results"][0]["company_id"])

    def test_mine_lists_joined_forums_whatever_their_activity(self):
        from core.models import ForumMembership

        self.seed()
        ForumMembership.objects.create(user=self.u2, company=self.quiet)
        ForumMembership.objects.create(user=self.u2, company=self.alpha)
        page = fa.active_forums(window="7d", user=self.u2, mine=True)
        self.assertEqual({r["name"] for r in page.results}, {"Quiet Copper", "Alpha Gold Corp"})
        self.assertTrue(all(r["joined"] for r in page.results))
        self.assertEqual(page.suggestions, [])

    def test_archived_and_inactive_threads_do_not_count(self):
        # The forum tab shows the open discussion only (code review,
        # 2026-12-01): a busy archived or inactive thread neither ranks the
        # forum nor dates its last message.
        from core.models import ForumDiscussion, ForumMessage

        for flags in ({"is_archived": True}, {"is_active": False}):
            d = ForumDiscussion.objects.create(company=self.quiet, title="old", created_by=self.u1, **flags)
            for _ in range(3):
                m = ForumMessage.objects.create(discussion=d, user=self.u2, content="text")
                ForumMessage.objects.filter(id=m.id).update(created_at=self.now - timedelta(hours=1))
        self.assertEqual(fa.active_forums(window="24h").results, [])
        self.assertEqual(fa.last_active([self.quiet.id]), {})

    def test_exact_ticker_survives_a_small_candidate_cut(self):
        # Ranked in the database before the cut (code review, 2026-12-01):
        # by name alone the first two matches are Azz and Bzz, and the exact
        # ticker ZZ, named last, was cut before it could rank.
        from core.models import Company

        for name, ticker in (("Azz One", "AZ1"), ("Bzz Two", "BZ2"), ("Yzz Last", "ZZ")):
            Company.objects.create(name=name, ticker_symbol=ticker, exchange="tsxv", is_active=True, status="public")
        with mock.patch.object(fa, "SEARCH_CANDIDATES", 2):
            names = [r["name"] for r in fa.search_forums("zz")]
        self.assertEqual(names[0], "Yzz Last")

    def test_search_order_and_visibility(self):
        names = lambda q: [r["name"] for r in fa.search_forums(q)]  # noqa: E731
        self.assertEqual(names("nfg")[0], "New Found Gold")
        self.assertEqual(names("GOLD")[0], "Goldmining Inc.")
        self.assertIn("New Found Gold", names("found"))
        self.assertNotIn("Pending Gold", names("gold"))
        self.assertNotIn("Gone Silver", names("gone"))
        self.assertEqual(fa.search_forums("   "), [])
        self.assertLessEqual(len(fa.search_forums("o")), fa.SEARCH_LIMIT)


@override_settings(CACHES=LOCMEM)
class ForumApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from core.models import Company, User

        cls.user = User.objects.create_user(username="dee", email="dee@x.test", password="x" * 16)
        cls.company = Company.objects.create(
            name="Joinable Gold", ticker_symbol="JGD", exchange="tsxv", is_active=True, status="public"
        )
        cls.hidden = Company.objects.create(
            name="Hidden Gold", ticker_symbol="HGD", exchange="tsxv", is_active=True, status="public",
            approval_status="pending_approval",
        )

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.url = f"/api/forums/{self.company.id}/membership/"

    def test_join_and_leave_are_idempotent(self):
        self.client.force_authenticate(self.user)
        self.assertEqual(self.client.post(self.url).json(), {"company_id": self.company.id, "joined": True, "members": 1})
        self.assertEqual(self.client.post(self.url).json()["members"], 1)
        self.assertEqual(self.client.delete(self.url).json(), {"company_id": self.company.id, "joined": False, "members": 0})
        self.assertEqual(self.client.delete(self.url).status_code, 200)

    def test_join_needs_a_session(self):
        self.assertEqual(self.client.post(self.url).status_code, 401)

    def test_hidden_company_cannot_be_joined(self):
        self.client.force_authenticate(self.user)
        resp = self.client.post(f"/api/forums/{self.hidden.id}/membership/")
        self.assertEqual(resp.status_code, 404)

    def test_join_shows_in_search_and_mine(self):
        self.client.force_authenticate(self.user)
        self.client.post(self.url)
        found = self.client.get("/api/forums/search/", {"q": "jgd"}).json()
        self.assertEqual(found["results"][0]["joined"], True)
        self.assertEqual(found["results"][0]["members"], 1)
        mine = self.client.get("/api/forums/active/", {"mine": "1"}).json()
        self.assertEqual([r["name"] for r in mine["results"]], ["Joinable Gold"])

    def test_mine_needs_a_session(self):
        self.assertEqual(self.client.get("/api/forums/active/", {"mine": "1"}).status_code, 401)

    def test_public_list_and_search(self):
        resp = self.client.get("/api/forums/active/", {"window": "3d", "sort": "bogus"})
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual((body["window"], body["sort"]), ("3d", "active"))
        self.assertIn("suggestions", body)
        self.assertEqual(self.client.get("/api/forums/search/", {"q": "$JGD"}).json()["query"], "JGD")

    def test_member_count_in_the_list_follows_a_join(self):
        from core.models import ForumDiscussion, ForumMessage

        d = ForumDiscussion.objects.create(company=self.company, title="t", created_by=self.user)
        ForumMessage.objects.create(discussion=d, user=self.user, content="hello")
        before = self.client.get("/api/forums/active/").json()["results"][0]["members"]
        self.client.force_authenticate(self.user)
        self.client.post(self.url)
        after = self.client.get("/api/forums/active/").json()["results"][0]
        self.assertEqual((before, after["members"], after["joined"]), (0, 1, True))
