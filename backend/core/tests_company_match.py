"""The companies a short text in Socrates' question box names, or "No company
by that name is covered on this site" (core/company_match.py, 2026-12-08)."""

from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from core import company_match

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                      "LOCATION": "company-match"}}


def _company(name, ticker, exchange="tsxv", **kw):
    from core.models import Company
    return Company.objects.create(name=name, ticker_symbol=ticker, exchange=exchange, status="public",
                                  is_active=True, approval_status="approved", **kw)


class ReadsAsNameTests(SimpleTestCase):
    def test_names(self):
        for text in ("Thesis Gold", "thesis Gold", "White Hawk Ventures LLC", "NexGen Energy Ltd",
                     "Westgold", "MSV.TO", "Collective Mining (CNL)"):
            self.assertTrue(company_match.reads_as_name(text), text)

    def test_not_names(self):
        for text in ("uranium", "Uranium", "gold juniors in BC", "info on zng", "DNN", "NFG",
                     "SBCL-14-A", "Cheapest value gold corporation", "what is a PEA", "Is Thesis Gold?",
                     "heliostar"):
            self.assertFalse(company_match.reads_as_name(text), text)


@override_settings(CACHES=LOCMEM)
class MatchTests(TestCase):
    def setUp(self):
        cache.clear()
        self.aston = _company("Aston Bay Holdings Inc.", "BAY")
        self.star = _company("Star Copper Corp.", "STCU", exchange="cse")
        self.luca = _company("Luca Mining Corp.", "LUCA")
        self.laramide = _company("Laramide Resources Ltd.", "LAM", exchange="tsx")
        self.nfg = _company("New Found Gold Corp", "NFGC", exchange="tsx")
        self.uranium = _company("Blue Sky Uranium Corp.", "BSK")

    def _names(self, text, scope=None):
        return [m["name"] for m in company_match.match(text, scope)["matches"]]

    def test_prefix_as_typed(self):
        self.assertEqual(self._names("Aston"), ["Aston Bay Holdings Inc."])
        self.assertEqual(self._names("aston b"), ["Aston Bay Holdings Inc."])
        self.assertEqual(self._names("New Found Gold"), ["New Found Gold Corp"])

    def test_spaces_taken_out(self):
        self.assertEqual(self._names("Starcopper"), ["Star Copper Corp."])

    def test_ticker_and_suffix(self):
        self.assertEqual(self._names("LUCA"), ["Luca Mining Corp."])
        self.assertEqual(self._names("LAM.TO"), ["Laramide Resources Ltd."])
        self.assertEqual(self._names("Aston Bay Holdings (BAY)"), ["Aston Bay Holdings Inc."])

    def test_not_covered_with_the_closest_name(self):
        out = company_match.match("lucas mining")
        self.assertEqual(out["matches"], [])
        self.assertTrue(out["not_covered"])
        self.assertEqual(out["closest"]["name"], "Luca Mining Corp.")

    def test_not_covered_without_a_close_name(self):
        out = company_match.match("Thesis Gold")
        self.assertTrue(out["not_covered"])
        self.assertIsNone(out["closest"])

    def test_nothing_said_of_a_bare_ticker_or_a_topic(self):
        for text in ("DNN", "NFG", "uranium", "Uranium", "gold"):
            out = company_match.match(text)
            self.assertEqual((out["matches"], out["not_covered"]), ([], False), text)

    def test_questions_are_left_alone(self):
        for text in ("What is Aston Bay doing?", "How is aston bay doing", "gold juniors in BC",
                     "pull a full dossier on Aston Bay Holdings please"):
            out = company_match.match(text)
            self.assertEqual((out["matches"], out["not_covered"]), ([], False), text)

    def test_the_dock_company_is_not_offered(self):
        out = company_match.match("Aston Bay", self.aston.id)
        self.assertEqual((out["matches"], out["not_covered"]), ([], False))

    def test_a_company_the_directory_hides_is_not_linked_nor_called_missing(self):
        from core.models import Company
        Company.objects.filter(pk=self.luca.pk).update(approval_status="pending")
        cache.clear()
        out = company_match.match("Luca Mining")
        self.assertEqual((out["matches"], out["not_covered"]), ([], False))

    def test_endpoint(self):
        body = APIClient().get("/api/socrates/company-match/", {"q": "Aston Bay"}).json()
        self.assertEqual([m["id"] for m in body["matches"]], [self.aston.id])
        self.assertEqual(set(body["matches"][0]), {"id", "name", "slug", "ticker", "exchange"})
        body = APIClient().get("/api/socrates/company-match/", {"q": "Thesis Gold"}).json()
        self.assertTrue(body["not_covered"])

    def test_a_burst_is_refused_in_a_bucket_of_its_own(self):
        # 2026-12-09: the same limit as socrates/related/, but its own bucket,
        # so a reader's two look-ups at one pause do not share it; our own
        # server is not counted.
        from core.throttling import CompanyMatchThrottle, TypingLookupThrottle
        rates = {"socrates_company_match": "2/min", "socrates_typing": "2/min"}
        visitor = {"HTTP_X_FORWARDED_FOR": "203.0.113.9", "REMOTE_ADDR": "127.0.0.1"}
        client = APIClient()
        with (
            mock.patch.object(CompanyMatchThrottle, "THROTTLE_RATES", rates),
            mock.patch.object(TypingLookupThrottle, "THROTTLE_RATES", rates),
        ):
            for _ in range(3):
                self.assertEqual(client.get("/api/socrates/company-match/", {"q": "Aston Bay"}).status_code, 200)
            codes = [client.get("/api/socrates/company-match/", {"q": "Aston Bay"}, **visitor).status_code
                     for _ in range(3)]
            related = client.get("/api/socrates/related/", {"q": "which juniors drilled best"}, **visitor)
        self.assertEqual(codes, [200, 200, 429])
        self.assertEqual(related.status_code, 200)
