"""The Release and the Record (core/release_record.py, 2026-12-05)."""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from core import release_record as rr

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}


class InterceptTests(SimpleTestCase):
    def test_both_orders_are_read_as_written(self):
        found = rr.intercepts("Hole 12 returned 14.0 m of 0.62 g/t Au, and 9.00 g/t Gold Over 9.50 meters.")
        self.assertEqual([(i["length"], i["grade"], i["unit"], i["metal"]) for i in found],
                         [(14.0, 0.62, "g/t", "Au"), (9.5, 9.0, "g/t", "Au")])

    def test_a_depth_is_not_a_width(self):
        # KLM26-030's photo caption: "at 361 m grading 121.75 g/t Au".
        self.assertEqual(rr.intercepts("Macro photo of KLM26-030 at 361 m grading 121.75 g/t Au."), [])

    def test_a_bracketed_equivalent_grade_is_read(self):
        found = rr.intercepts("9.3% Cu, 7.4 g/t Au and 54.9 g/t Ag (15.1% CuEq) over 5.4 metres")
        self.assertIn((5.4, 15.1, "%", "CuEq"), [(i["length"], i["grade"], i["unit"], i["metal"]) for i in found])

    def test_a_percentage_needs_its_metal(self):
        self.assertEqual(rr.intercepts("an intersection of 10.99 % over 14 m"), [])
        self.assertEqual(rr.intercepts("2.48% copper over 30.5 metres")[0]["metal"], "Cu")

    def test_the_headline_metal_wins(self):
        text = "Torr intersects 0.97% Cu over 5.8 metres. Silver: 0.69 g/t Ag over 33.7 m, 0.5 g/t Ag over 12 m."
        best = rr.best_intercept(text, "Torr Intersects 0.97% Cu over 5.8 Metres")
        self.assertEqual((best["metal"], best["grade"]), ("Cu", 0.97))


class QuoteTests(SimpleTestCase):
    class R:
        def __init__(self, title, text):
            self.title, self.full_text = title, text

    def test_claims_found_in_the_headline_and_opening_are_verbatim(self):
        r = self.R("Northern Bluff Reports Exceptional High-Grade Results at Bluff Creek",
                   "VANCOUVER, BC, Dec 2, 2026 - Northern Bluff Resources is pleased to report results.\n"
                   "The Company is fully funded through 2027 with C$9 million in treasury after the placement.")
        qs = rr.find_quotes(r)
        self.assertEqual([q["kind"] for q in qs], ["results", "funding"])
        self.assertEqual(qs[0]["quote"], "Northern Bluff Reports Exceptional High-Grade Results at Bluff Creek")
        self.assertTrue(all(rr.verbatim(q["quote"], r) for q in qs))

    def test_an_ellipsis_marks_only_words_left_out(self):
        # A whole headline has no full stop: it was printed with "…" after it.
        r = self.R("Northern Bluff Reports Exceptional High-Grade Results at Bluff Creek", "")
        q = rr.find_quotes(r)[0]
        self.assertEqual((q["cut_before"], q["cut_after"]), (False, False))
        # The clause before a semicolon: its sentence goes on after it.
        long_sentence = ("Drilling has returned exceptional high-grade results at the Main Zone across all eleven "
                         "holes completed during the summer program at the property; assays from the remaining "
                         "four holes drilled in the autumn are expected in January next year.")
        q = rr.find_quotes(self.R("Drill update", long_sentence))[0]
        self.assertTrue(q["quote"].endswith("at the property"))
        self.assertEqual((q["cut_before"], q["cut_after"]), (False, True))
        # The clause after it: the sentence began before it.
        long_sentence = ("The Company completed eleven holes at the Main Zone during the summer program at the "
                         "property; the program has returned exceptional high-grade results from every hole "
                         "drilled to date across the three zones.")
        q = rr.find_quotes(self.R("Drill update", long_sentence))[0]
        self.assertTrue(q["quote"].startswith("the program has returned"))
        self.assertEqual((q["cut_before"], q["cut_after"]), (True, False))

    def test_a_paragraph_line_is_whole_unless_the_next_line_goes_on(self):
        # A subtitle line under the headline, then the dateline: whole.
        q = rr.find_quotes(self.R("Drill update", "Drilling Extends High-Grade Zones at the Main Zone and Bluff Creek\n"
                                                  "VANCOUVER, BC, Dec 2, 2026 - Northern Bluff reports drilling."))[0]
        self.assertEqual((q["cut_before"], q["cut_after"]), (False, False))
        # A PDF's line wrapped mid-sentence: it goes on in the next line.
        for first, second in (("Northern Bluff is pleased to report high-grade silver drill results from the",
                               "Europa and Quintera veins at the property."),
                              ("Northern Bluff reports high-grade silver drill results across its property of",
                               "and the Europa vein at the property."),
                              ("NORTHERN BLUFF REPORTS HIGH-GRADE SILVER RESULTS AND DISTRICT-SCALE",
                               "STRUCTURAL CONTROLS AT BLUFF CREEK")):
            q = rr.find_quotes(self.R("Drill update", f"{first}\n{second}"))[0]
            self.assertTrue(q["cut_after"], first)
        # A bullet's dash opens its line whole.
        q = rr.find_quotes(self.R("Update", "– High-grade silver property with historic artisanal mining in Chihuahua\n"
                                            "– Road access and a camp on site"))[0]
        self.assertEqual((q["cut_before"], q["cut_after"]), (False, False))

    def test_a_program_scoped_funding_claim_is_left_out(self):
        r = self.R("Drill update", "The fully-funded for a minimum 20,000 m drilling program begins in spring "
                                   "at the Carmacks property with two rigs on site.")
        self.assertEqual(rr.find_quotes(r), [])

    def test_an_exchange_tier_is_no_scale_claim(self):
        r = self.R("Update", "The shares of the company are listed on Tier 1 of the TSX Venture Exchange today.")
        self.assertEqual(rr.find_quotes(r), [])

    def test_a_quote_not_in_the_text_is_not_verbatim(self):
        self.assertFalse(rr.verbatim("exceptional grades", self.R("Headline", "Nothing like it here.")))


_SEQ = iter(range(1, 10_000))


def _company(name="Northern Bluff Resources"):
    from core.models import Company
    return Company.objects.create(name=name, status="public", exchange="tsxv", ticker_symbol=f"N{next(_SEQ)}",
                                  is_active=True)


def _release(company, title, text, day=date(2026, 12, 2)):
    from core.models import NewsRelease
    return NewsRelease.objects.create(company=company, title=title, release_type="drill_results", release_date=day,
                                      url=f"https://nbx.test/{next(_SEQ)}", full_text=text, body_status="stored")


@override_settings(CACHES=LOCMEM)
class CardTests(TestCase):
    def setUp(self):
        cache.clear()
        from core.models import Project, ResourceEstimate
        self.co = _company()
        self.bluff = Project.objects.create(company=self.co, name="Bluff Creek Project", project_stage="resource",
                                            primary_commodity="gold", is_flagship=True)
        self.other = Project.objects.create(company=self.co, name="Haile Ridge", project_stage="resource",
                                            primary_commodity="gold")
        for p, grade in ((self.bluff, "0.71"), (self.other, "2.00")):
            ResourceEstimate.objects.create(project=p, category="indicated", tonnes=Decimal("1200000"),
                                            gold_grade_gpt=Decimal(grade), gold_ounces=Decimal("27400"),
                                            report_date=date(2025, 3, 1), effective_date=date(2025, 3, 1))
        self.text = ("VANCOUVER - Northern Bluff Resources is pleased to report results from Bluff Creek drilling.\n"
                     "Hole BC-12 returned 14.0 m of 0.62 g/t Au, including 1.0 m of 3.10 g/t Au.\n")
        self.release = _release(self.co, "Northern Bluff Reports Exceptional High-Grade Results at Bluff Creek",
                                self.text)

    def test_the_card_sets_the_release_figures_and_the_named_project_beside_the_quote(self):
        card = rr.build(self.release)
        self.assertEqual(card["label"], rr.HEADER_LABEL)
        self.assertEqual(card["footer"], rr.FOOTER)
        (pair,) = card["pairs"]
        facts = [f["text"] for f in pair["facts"]]
        self.assertEqual(facts[0], "Highest grade stated in the release: 3.1 g/t Au over 1 m.")
        self.assertEqual(facts[1], "Highest grade times width: 0.62 g/t Au over 14 m (2 intercepts stated).")
        # The resource of the project the release names, not the other one.
        self.assertTrue(facts[2].startswith("Resource on file, Bluff Creek Project (Mar 2025): M&I 1.2 Mt at 0.71"))
        self.assertNotIn("Haile", " ".join(facts))
        self.assertNotIn("verdict", str(card).lower())

    def test_nothing_is_said_of_what_is_not_on_file(self):
        r = _release(_company("Kestrel Ridge Mining"), "Kestrel Ridge Drills World-Class Target",
                     "VANCOUVER - Kestrel Ridge Mining reports that its district-scale property is drill ready now.")
        self.assertIsNone(rr.build(r))

    def test_funding_facts_stop_at_the_release_date(self):
        from core.models import Financing
        co = _company("Delta Gold")
        for d, amt in ((date(2026, 6, 1), 2_000_000), (date(2027, 1, 15), 9_000_000)):
            Financing.objects.create(company=co, financing_type="private_placement", status="closed",
                                     is_closed=True, announced_date=d, closing_date=d,
                                     amount_raised_usd=Decimal(amt))
        r = _release(co, "Delta Update", "VANCOUVER - Delta Gold says the Company is fully funded through 2027 and "
                                         "has begun work at the property this week.")
        (pair,) = rr.build(r)["pairs"]
        self.assertEqual(pair["kind"], "funding")
        self.assertIn("1, C$2.0M in all", pair["facts"][0]["text"])
        self.assertNotIn("9.0M", str(pair))

    def test_member_editor_and_public_endpoints(self):
        User = get_user_model()
        member = User.objects.create_user(username="m", email="m@x.test", password="x" * 14)
        editor = User.objects.create_user(username="e", email="e@x.test", password="x" * 14, is_superuser=True,
                                          is_staff=True)
        anon, c = APIClient(), APIClient()
        url = f"/api/news-releases/{self.release.id}/record/"
        self.assertEqual(anon.get(url).status_code, 401)
        c.force_authenticate(member)
        r = c.get(url)
        self.assertEqual((r.status_code, r.json()["status"]), (200, "private"))
        self.assertEqual(anon.get(f"/api/release-record/{self.release.id}/").status_code, 404)
        self.assertEqual(c.get("/api/admin/release-record/").status_code, 403)
        c.force_authenticate(editor)
        q = c.get("/api/admin/release-record/").json()
        self.assertEqual([row["release_id"] for row in q["requested"]], [self.release.id])
        seen = q["requested"][0]["card_hash"]
        pub = f"/api/admin/release-record/{self.release.id}/publish/"
        self.assertEqual(c.post(pub, {"seen_hash": "stale"}, format="json").status_code, 409)
        r = c.post(pub, {"seen_hash": seen}, format="json")
        self.assertEqual(r.json()["status"], "published")
        pub_card = anon.get(f"/api/release-record/{self.release.id}/").json()
        self.assertEqual(pub_card["card"]["pairs"][0]["quote"], self.release.title)
        self.assertEqual(len(anon.get("/api/release-record/").json()["results"]), 1)
        c.post(f"/api/admin/release-record/{self.release.id}/corrections/", {"text": "Hole BC-12, not BC-21."},
               format="json")
        self.assertEqual(anon.get(f"/api/release-record/{self.release.id}/").json()["corrections"][0]["text"],
                         "Hole BC-12, not BC-21.")
        c.post(f"/api/admin/release-record/{self.release.id}/withdraw/", format="json")
        self.assertEqual(anon.get(f"/api/release-record/{self.release.id}/").status_code, 404)

    def test_a_quote_gone_from_the_text_is_refused_at_publish(self):
        from core.models import ReleaseRecord
        editor = get_user_model().objects.create_user(username="e2", email="e2@x.test", password="x" * 14,
                                                      is_superuser=True, is_staff=True)
        c = APIClient()
        c.force_authenticate(editor)
        row = c.get(f"/api/admin/release-record/?release={self.release.id}").json()["one"]
        # The stored text is read again and no longer holds the paragraph quoted.
        card = dict(row["card"])
        card["pairs"] = [{**card["pairs"][0], "quote": "an exceptional discovery"}]
        with self.settings():
            from unittest import mock
            with mock.patch.object(rr, "build", return_value=card):
                r = c.post(f"/api/admin/release-record/{self.release.id}/publish/",
                           {"seen_hash": rr.card_hash(card)}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["quotes"], ["an exceptional discovery"])
        self.assertEqual(ReleaseRecord.objects.get().status, "private")
