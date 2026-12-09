"""Project location check (core/project_locations.py, 2026-12-09)."""

from types import SimpleNamespace

from django.test import SimpleTestCase, TestCase

from core import project_locations as pl


def proj(name, province, description="", aliases=None, pid=1):
    return SimpleNamespace(id=pid, name=name, province_state=province, description=description,
                           aliases=aliases or [])


def rel(*texts):
    return [(f"release {i}", t) for i, t in enumerate(texts)]


class AuditRuleTests(SimpleTestCase):
    def test_nanisivik_stored_under_yukon_is_contradicted(self):
        # Honey Badger's own words, as on file.
        v = pl.audit_project(
            proj("Nanisivik Mine Area", "Yukon"),
            rel("The Company also has a significant land holding at the Nanisivik Mine Area located in "
                "Nunavut, Canada that produced over 20 Moz of silver.",
                "The Company holds a portfolio of projects across the Northwest Territories, Yukon, and "
                "Nunavut, including Sunrise Lake, Plata, Clear Lake, and the past-producing Nanisivik Mine area.",
                "Drilling at the Nanisivik Mine Area in Nunavut resumes."),
            "Honey Badger Silver")
        self.assertEqual(v.verdict, "contradicted")
        self.assertEqual(v.counts, {"Nunavut": 2})

    def test_confirmed_by_a_sentence_naming_the_project(self):
        v = pl.audit_project(proj("Plata", "Yukon"),
                             rel("The Plata Silver Property in the Yukon hosts 32 zones."), "Honey Badger Silver")
        self.assertEqual(v.verdict, "confirmed")

    def test_sentences_without_the_project_do_not_count(self):
        v = pl.audit_project(proj("Plata", "Yukon"),
                             rel("The company's office is in Ontario. Drilling in Ontario."), "X")
        self.assertEqual(v.verdict, "no_evidence")

    def test_names_are_not_places(self):
        # The project's, the company's and a sibling project's names are blanked.
        v = pl.audit_project(proj("Labrador Trough", "Quebec"),
                             rel("The Labrador Trough property, in Quebec, was staked."), "Labrador Metals")
        self.assertEqual(v.verdict, "confirmed")
        self.assertNotIn("Newfoundland and Labrador", v.counts)
        v = pl.audit_project(proj("Coneto", "Durango"),
                             rel("Coneto, in Durango, sits beside La Virginia.",
                                 "La Virginia and Coneto were optioned."),
                             "Silver Viper", sibling_names=["La Virginia"])
        self.assertEqual(v.verdict, "confirmed")
        self.assertNotIn("Virginia", v.counts)

    def test_a_list_of_places_places_no_project(self):
        v = pl.audit_project(
            proj("Sunrise Lake", "Yukon"),
            rel("Projects across the Northwest Territories, Yukon and Nunavut, including Sunrise Lake and Plata.",
                "Drill Results at Sunrise Lake, NWT."),
            "Honey Badger Silver")
        self.assertEqual(v.verdict, "no_evidence")   # one rival mention is not enough
        v = pl.audit_project(proj("Sunrise Lake", "Yukon"),
                             rel("Drill results at Sunrise Lake, NWT.", "Sunrise Lake, NWT, assays."),
                             "Honey Badger Silver")
        self.assertEqual(v.verdict, "contradicted")

    def test_one_rival_in_the_own_description_contradicts(self):
        v = pl.audit_project(proj("Eldorado", "Nevada", "Located northwest of Vale in Malheur County, Oregon."),
                             [], "Provenance Gold")
        self.assertEqual(v.verdict, "contradicted")

    def test_stored_spellings_and_abbreviations(self):
        self.assertEqual(pl.canonical("BC"), "British Columbia")
        self.assertEqual(pl.canonical("Québec"), "Quebec")
        self.assertEqual(pl.canonical("NWT"), "Northwest Territories")
        self.assertEqual(pl.canonical("Durango"), "Durango")
        v = pl.audit_project(proj("Willoughby", "BC"), rel("The Willoughby project near Stewart, B.C."), "X")
        self.assertEqual(v.verdict, "confirmed")
        # "on" is a word, never Ontario
        v = pl.audit_project(proj("Devon", "Ontario"), rel("Work on Devon continues on schedule."), "X")
        self.assertEqual(v.verdict, "no_evidence")

    def test_one_mention_counted_once(self):
        v = pl.audit_project(proj("Bullseye", "Newfoundland and Labrador"),
                             rel("Bullseye, in Newfoundland and Labrador, is drill-ready."), "X")
        self.assertEqual(v.counts, {"Newfoundland and Labrador": 1})

    def test_disputed_and_no_province(self):
        v = pl.audit_project(proj("Devon", "Yukon"),
                             rel("Devon, Ontario, drilled.", "Devon near Thunder Bay, Ontario.", "Devon, Yukon?"), "X")
        self.assertEqual(v.verdict, "disputed")
        self.assertEqual(pl.audit_project(proj("Devon", ""), [], "X").verdict, "no_province")


class VerifyWriteTests(TestCase):
    def setUp(self):
        from core.models import Company, NewsRelease, Project
        from datetime import date
        self.co = Company.objects.create(name="Honey Badger Silver", status="public", is_active=True)
        self.plata = Project.objects.create(company=self.co, name="Plata", country="Canada",
                                            province_state="Yukon", project_stage="exploration",
                                            primary_commodity="silver")
        self.nan = Project.objects.create(company=self.co, name="Nanisivik Mine Area", country="Canada",
                                          province_state="Yukon", project_stage="exploration",
                                          primary_commodity="silver")
        NewsRelease.objects.create(company=self.co, title="Plata update", release_date=date(2026, 1, 5),
                                   url="https://hb.test/1",
                                   full_text="The Plata project in the Yukon. Nanisivik Mine Area, Nunavut. "
                                             "The Nanisivik Mine Area in Nunavut again.")

    def test_apply_writes_the_flag_and_a_change_clears_it(self):
        from core.models import Project
        rows = pl.verify(apply=True)
        self.assertEqual({r["name"]: r["verdict"] for r in rows},
                         {"Plata": "confirmed", "Nanisivik Mine Area": "contradicted"})
        plata = Project.objects.get(pk=self.plata.pk)
        self.assertTrue(plata.location_verified)
        self.assertIn("Yukon named in 1 sentence", plata.location_note)
        self.assertFalse(Project.objects.get(pk=self.nan.pk).location_verified)
        plata.province_state = "Nunavut"
        plata.save()
        plata.refresh_from_db()
        self.assertFalse(plata.location_verified)
        # Saving with the location unchanged keeps the flag.
        Project.objects.filter(pk=plata.pk).update(location_verified=True)
        plata = Project.objects.get(pk=plata.pk)
        plata.description = "Silver."
        plata.save()
        plata.refresh_from_db()
        self.assertTrue(plata.location_verified)

    def test_dry_run_writes_nothing(self):
        from core.models import Project
        pl.verify(apply=False)
        self.assertFalse(Project.objects.get(pk=self.plata.pk).location_verified)


class NearbyProjectsTests(TestCase):
    def setUp(self):
        from core.models import Company, Project

        def co(name):
            return Company.objects.create(name=name, status="public", is_active=True,
                                          approval_status="approved", ticker_symbol=name[:3].upper(),
                                          exchange="tsxv")

        def pr(company, name, verified=True, commodity="silver", province="Yukon"):
            return Project.objects.create(company=company, name=name, country="Canada",
                                          province_state=province, project_stage="exploration",
                                          primary_commodity=commodity, location_verified=verified)

        a, b, c = co("Alpha"), co("Beta"), co("Gamma")
        self.plata = pr(a, "Plata")
        pr(a, "Alpha Two")                          # same company: left out
        self.keno = pr(b, "Keno")                   # listed
        pr(b, "Unverified", verified=False)         # unverified: left out
        pr(c, "Gold One", commodity="gold")         # another metal: left out
        pr(c, "Elsewhere", province="Nunavut")      # another province: left out
        self.lone = pr(c, "Lone", verified=False)

    def test_same_metal_same_verified_province_other_companies(self):
        from rest_framework.test import APIClient
        r = APIClient().get(f"/api/projects/{self.plata.id}/nearby/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual([p["name"] for p in r.json()["nearby"]], ["Keno"])
        self.assertEqual(r.json()["province"], "Yukon")

    def test_an_unverified_project_gets_none(self):
        from rest_framework.test import APIClient
        r = APIClient().get(f"/api/projects/{self.lone.id}/nearby/")
        self.assertEqual(r.json()["nearby"], [])
