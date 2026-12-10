"""Drill results on file (core/drill_results.py, 2026-12-10), and the interval
reader it shares with The Release and the Record (release_record.intercepts)."""

import itertools
from datetime import date, timedelta

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from core import drill_results as dr
from core import release_record as rr

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
TODAY = date(2026, 12, 10)
_SEQ = itertools.count(1)


def ivs(text):
    return [(i["length"], i["grade"], i["unit"], i["metal"]) for i in rr.intercepts(text)]


class ReaderTests(SimpleTestCase):
    def test_a_run_of_grades_shares_its_width(self):
        # Metals Creek's Tillex release had been read as silver.
        self.assertEqual(ivs("Metals Creek Returns 1.36% Cu and 3.10 g/t Ag over 36.30m at Tillex"),
                         [(36.3, 1.36, "%", "Cu"), (36.3, 3.1, "g/t", "Ag")])
        self.assertEqual(ivs("Hole PIU09: 126 m at 0.46% Cu, 0.53 g/t Au, 2.14 g/t Ag from 529 m"),
                         [(126.0, 0.46, "%", "Cu"), (126.0, 0.53, "g/t", "Au"), (126.0, 2.14, "g/t", "Ag")])

    def test_a_grade_with_its_own_width_is_not_shared(self):
        self.assertEqual(ivs("returned 10 m of 2% Cu and 1 g/t Au over 5 m"),
                         [(10.0, 2.0, "%", "Cu"), (5.0, 1.0, "g/t", "Au")])
        self.assertEqual(ivs("Hole 12 returned 14.0 m of 0.62 g/t Au, and 9.00 g/t Gold Over 9.50 meters."),
                         [(14.0, 0.62, "g/t", "Au"), (9.5, 9.0, "g/t", "Au")])

    def test_an_equivalent_written_out_is_the_equivalent(self):
        # Prismo's "4,311 g/t Ag equivalent" had been read as silver.
        self.assertEqual(ivs("a wider interval with 4,311 g/t Ag equivalent over 1.35 meters"),
                         [(1.35, 4311.0, "g/t", "AgEq")])

    def test_intervals_come_in_the_order_written(self):
        found = rr.intercepts("9.00 g/t Au over 9.5 m; and 14.0 m of 0.62 g/t Au")
        self.assertEqual([i["grade"] for i in found], [9.0, 0.62])
        self.assertLess(found[0]["start"], found[1]["start"])


class _R:
    def __init__(self, title, text="The drill hole returned results.", jev="drill_results", p=0.9):
        self.title, self.full_text = title, text
        self.jev_release_type, self.jev_reports_result = jev, p


class ReasonTests(SimpleTestCase):
    def test_jev_decides_what_reports_drill_results(self):
        self.assertEqual(dr.reason(_R("Northern Bluff Intersects 5 g/t Au over 10 m"), 0.5), "")
        self.assertEqual(dr.reason(_R("Northern Bluff Reports Q3 Results", jev="corporate"), 0.5),
                         "not_drill_results")
        self.assertEqual(dr.reason(_R("Northern Bluff Commences 20,000 m Drill Program", p=0.2), 0.5),
                         "plan_or_notice")
        self.assertEqual(dr.reason(_R("Northern Bluff", jev=""), 0.5), "not_read")

    def test_surface_work_and_surveys_are_not_drill_results(self):
        self.assertEqual(dr.reason(_R("Trenching Returns 12 m of 5 g/t Au at Bluff"), 0.5), "surface_samples")
        self.assertEqual(dr.reason(_R("Red Pine discovers additional high-grade veins on surface"), 0.5),
                         "surface_samples")
        self.assertEqual(dr.reason(_R("Channel Sampling and Drilling Extend the Zone"), 0.5), "")
        self.assertEqual(dr.reason(_R("Airborne Geophysical Survey Outlines a Target"), 0.5), "survey")
        self.assertEqual(dr.reason(_R("Lower Antino Survey Target Hits 65.9 m of 1.16 g/t Gold"), 0.5), "")
        self.assertEqual(dr.reason(_R("New High-Grade Domain", text="Grab samples assayed 12 g/t."), 0.5),
                         "no_drilling_in_text")


class LeadIntervalTests(SimpleTestCase):
    def found(self, text):
        return rr.intercepts(text)

    def test_the_headlines_first_interval_sets_the_metal(self):
        text = "Torr intersects 0.97% Cu over 5.8 metres. Silver: 0.69 g/t Ag over 33.7 m, 0.5 g/t Ag over 12 m."
        best, why = dr.lead_interval(self.found(text), "Torr Intersects 0.97% Cu over 5.8 Metres", set())
        self.assertEqual((best["metal"], best["grade"], why), ("Cu", 0.97, ""))

    def test_highest_grade_times_width_within_the_metal(self):
        text = "121.00 g/t Au over 1.00 m within 59.29 g/t Au over 2.10 m"
        best, _ = dr.lead_interval(self.found(text), "Talisker Intersects 121.00 g/t Au over 1.00 m", set())
        self.assertEqual(dr.interval_text(best), "59.29 g/t Au over 2.1 m")

    def test_the_metal_the_headline_names_without_its_own_name(self):
        # "Athena Gold" is the company: the headline names no metal of its own
        # interval, so the metal word after the name decides.
        names = dr.name_forms(type("C", (), {"name": "GT Resources Inc.", "legal_name": "",
                                            "former_names_list": []})())
        text = "2.0% Ni over 33.5 m, 1.84% Cu over 6.1 m, 0.9% Ni over 20 m"
        best, _ = dr.lead_interval(self.found(text), "GT Resources Drilling Intersects 2.4% Copper and Gold", set(),
                                   names)
        self.assertEqual(best["metal"], "Cu")
        self.assertEqual(dr.headline_metal("Athena Gold Drills 1.02 Gold Over 51.8 Meters", ["Athena Gold"]),
                         ("Au", "AuEq"))
        self.assertEqual(dr.headline_metal("CORCEL DRILLS CU-AU SKARN", []), ("Cu", "CuEq"))
        self.assertIsNone(dr.headline_metal("Northern Bluff NI 43-101 Drill Update", []))

    def test_a_headline_metal_the_text_does_not_give_means_no_row(self):
        best, why = dr.lead_interval(self.found("12 g/t Ag over 92.05 m and 1.2% Cu over 4 m"),
                                     "Metals Creek Returns High-Grade Mineralization on the Ogden Gold Project",
                                     set(), ["Metals Creek"])
        self.assertEqual((best, why), (None, "headline_metal_unread"))

    def test_a_headline_interval_without_its_metal_gives_way_to_the_metal_it_names(self):
        # Globex's "Including 7.0 g/t over 24.8 m" names no metal; its headline says gold.
        text = ("High-Grade Gold Near Surface Including 7.0 g/t over 24.8 m. DQ26-61 returned 7.0 g/t gold over "
                "24.8 m. DQ26-57 returned 8.7 g/t gold over 8.40 m.")
        best, why = dr.lead_interval(self.found(text), "High-Grade Gold Near Surface at Duquesne West Including 7.0 g/t "
                                                       "over 24.8 m", set(), ["Globex Mining"])
        self.assertEqual((dr.interval_text(best), why), ("7 g/t Au over 24.8 m", ""))

    def test_a_later_metal_the_headline_names_only_when_no_grade_lacks_its_metal(self):
        # A2 Gold's antimony is in a bracket the reader does not take; its gold is read.
        text = ("TAR-008 intersected 1.28 g/t AuEq over 36.6 metres (0.26% antimony and 0.26 g/t gold), "
                "including 20.96 g/t AuEq over 1.5 metres.")
        best, _ = dr.lead_interval(self.found(text), "Two Holes Identify Shallow, High-Grade Antimony-Gold "
                                                     "Mineralization", set(), ["A2 Gold"])
        self.assertEqual(dr.interval_text(best), "1.28 g/t AuEq over 36.6 m")
        # Benton's gold is written with no metal: its copper is not its result.
        text = "Early assay results for gold returned 2.15 g/t over 7.70 m. A lower zone cut 0.89% Cu over 6.48 m."
        self.assertEqual(dr.lead_interval(self.found(text), "Benton Makes New Gold Discovery of 2.15g/t Over 7.70 m "
                                                            "and Cuts Copper-Rich Sulphides", set(), ["Benton"]),
                         (None, "headline_metal_unread"))

    def test_of_a_headline_run_the_metal_it_names_first(self):
        title = ("Equity Intersects High-Grade Silver, Including 0.3 Metres of 0.1g/t Au, 1,462g/t Ag, 2.8% Pb and "
                 "0.7% Zn")
        best, _ = dr.lead_interval(self.found(title), title, set(), ["Equity Metals"])
        self.assertEqual(dr.interval_text(best), "1,462 g/t Ag over 0.3 m")
        title = "Pacifica Silver Intersects 5.04 m of 8.72 g/t Au and 49 g/t Ag in 500 m Step-Out"
        best, _ = dr.lead_interval(self.found(title), title, set(), ["Pacifica Silver"])
        self.assertEqual(dr.interval_text(best), "8.72 g/t Au over 5.04 m")
        # Named in the run itself, or in a name the record lacks (Hercules
        # Metals was Hercules Silver): the run's first grade.
        title = "TARTISAN NICKEL CORP. INTERSECTS 3.0 METRES OF 2.17% Ni, 1.45% Cu AT THE KENBRIDGE"
        best, _ = dr.lead_interval(self.found(title), title, set(), ["Tartisan Nickel"])
        self.assertEqual(dr.interval_text(best), "2.17% Ni over 3 m")
        title = "Hercules Silver Drills 161 Meters of 0.45% Cu, 148 ppm Mo, 4.4 g/t Ag"
        best, _ = dr.lead_interval(self.found(title), title, set(), ["Hercules Metals"])
        self.assertEqual(dr.interval_text(best), "0.45% Cu over 161 m")

    def test_ni_beside_another_symbol_is_nickel(self):
        self.assertEqual(dr.headline_metal("Stillwater Reports Near-Surface Ni-Cu-Co-PGE-Au Sulphide Mineralization",
                                           ["Stillwater Critical Minerals"]), ("Ni", "NiEq"))
        self.assertEqual(dr.headline_metals("Northern Bluff NI 43-101 Update on the Cu/Ni Zone", []),
                         [("Cu", "CuEq"), ("Ni", "NiEq")])

    def test_an_interval_without_its_metal_is_no_row(self):
        best, why = dr.lead_interval(self.found("9 metres of 171 g/t from 20 m"), "Cantex Receives Results", set())
        self.assertEqual((best, why), (None, "no_metal"))

    def test_an_interval_stated_before_is_left_out(self):
        found = self.found("3.4 g/t Au over 69.6 m earlier; new: 4.9 g/t Au over 15.0 m")
        seen = {dr.interval_key(found[0])}
        best, _ = dr.lead_interval(found, "Onyx Drills 4.9 g/t Gold over 15.0 m", seen)
        self.assertEqual(best["grade"], 4.9)
        self.assertEqual(dr.lead_interval(found[:1], "Onyx", seen), (None, "restated_only"))


class OldWorkTests(SimpleTestCase):
    def at(self, text, figure):
        return dr.quoted_as_historical(text, text.index(figure))

    def test_historical_and_previously_released_intervals(self):
        self.assertTrue(self.at("A near-vertical, historical drill hole intersected 15.24 m of 0.25% copper.",
                                "15.24"))
        self.assertTrue(self.at("Historic drill hole 92-64 returned 4.30 m @ 4.89 g/t Au.", "4.30"))
        self.assertTrue(self.at("from previously released high-grade intercepts of 44.1 g/t gold over 9.5 metres",
                                "44.1"))
        self.assertTrue(self.at("A 2017 channel sample from the Root Vein grading 88.50 g/t gold over 1.00 m",
                                "88.50"))

    def test_a_name_or_an_earlier_sentence_is_not_old_work(self):
        self.assertFalse(self.at("Hole #22 Intersects Grade Next to Historic Chicago Mine, 56.4 g/t Au over 1.5m",
                                 "56.4"))
        self.assertFalse(self.at("Hole 7, which extends the previously reported zone, returned 12 m of 5 g/t Au.",
                                 "12 m"))
        self.assertFalse(self.at("Historical drilling was shallow. Hole BX-26-01 returned 12 m of 5 g/t Au.",
                                 "12 m"))

    def test_a_line_that_breaks_before_the_interval_is_its_sentence(self):
        # Honey Badger's "historic drill intercepts such as" ended its line.
        text = "Despite proven mineralization from historic drill intercepts such as \n77.7 g/t Ag over 6.99m (DDH 7)."
        self.assertTrue(self.at(text, "77.7"))

    def test_historical_once_is_historical_throughout_the_text(self):
        # South Pacific's 152 m @ 1.17% Cu is "historical results" in its
        # highlights and a plain "highlight intercept" further down.
        text = ("High-grade historical results include 152 m @ 1.17% Cu and 0.93 g/t Au. The resource model "
                "follows. Highlight intercepts include 152 m @ 1.17% Cu and 0.93 g/t Au (KTDD045), and hole "
                "KT-26-01 returned 20 m @ 0.80% Cu.")
        self.assertEqual([dr.interval_text(i) for i in dr.own_intervals(text)], ["0.8% Cu over 20 m"])

    def test_the_headlines_interval_is_not_spread_over(self):
        # A new hole described against historic drilling keeps the interval
        # its headline states (Gold X2's 40.4m of 2.05 g/t Au).
        text = ("Gold X2 Intersects 40.4m of 2.05 g/t Au at Span. Drilling east of the historical drilling found "
                "an intercept of: 40.4m of 2.05 g/t Au from 343.6m.")
        kept = dr.own_intervals(text, headline="Gold X2 Discovers Extension with Intersection of 40.4m of 2.05 g/t Au")
        self.assertEqual([dr.interval_text(i) for i in kept], ["2.05 g/t Au over 40.4 m"])
        self.assertEqual(dr.own_intervals(text), [])

    def test_historically_of_a_place_is_not_old_work(self):
        self.assertFalse(self.at("Third Zone – B2-Vein extension of Historically mined F Vein 233 gpt silver over "
                                 "41.2 meters core length", "233"))
        self.assertTrue(self.at("The vein historically returned 12 g/t Au over 2 m.", "12 g/t"))
        self.assertTrue(self.at("high-grade mineralization has been encountered historically in drilling, with "
                                "previous operators reporting 633.61 g/t Au over 4.08m", "633.61"))
        self.assertFalse(self.at("NAK25-41, collared south of the historically defined South Zone, returned 644 "
                                 "metres grading 0.50% CuEq", "644"))

    def test_a_text_that_contradicts_itself(self):
        found = rr.intercepts("122 g/t Ag over 9.0 m, including 553 g/t Ag over 1.0m. Later: including "
                              "553 g/t Au over 1.0m. And 1.2 g/t Au (1.2 g/t AuEq) over 10 m.")
        self.assertEqual(dr.contradicted(found), {(553.0, "g/t", 1.0)})


class FormatTests(SimpleTestCase):
    def test_figures_as_written(self):
        self.assertEqual(dr.interval_text({"grade": 0.081, "unit": "%", "metal": "Ni", "length": 118.0}),
                         "0.081% Ni over 118 m")
        self.assertEqual(dr.interval_text({"grade": 1029.0, "unit": "g/t", "metal": "Ag", "length": 1.4}),
                         "1,029 g/t Ag over 1.4 m")
        self.assertEqual(dr.date_text(date(2026, 3, 1)), "Mar 1, 2026")


def _company(name="Northern Bluff Resources Inc.", **kw):
    from core.models import Company
    return Company.objects.create(name=name, status="public", exchange="tsxv", ticker_symbol=f"D{next(_SEQ)}",
                                  is_active=True, **kw)


def _release(company, title, text, day, jev="drill_results", p=0.9, body_status="stored"):
    from core.models import NewsRelease
    return NewsRelease.objects.create(company=company, title=title, release_type="drill_results", release_date=day,
                                      url=f"https://nbx.test/{next(_SEQ)}", full_text=text, body_status=body_status,
                                      jev_release_type=jev, jev_reports_result=p)


@override_settings(CACHES=LOCMEM)
class SectionTests(TestCase):
    def setUp(self):
        cache.clear()
        self.c = _company()

    def test_rows_newest_first_with_restated_and_plans_left_out(self):
        _release(self.c, "Bluff Drills 3.4 g/t Au over 69.6 m", "Drill hole BX-1 returned 69.6 m of 3.4 g/t Au.",
                 TODAY - timedelta(days=5 * 365))  # before the window: read for its intervals only
        _release(self.c, "Bluff Intersects 4.9 g/t Au over 15.0 m",
                 "Drilling: hole BX-9 returned 4.9 g/t Au over 15.0 m, and BX-1 had 69.6 m of 3.4 g/t Au.",
                 TODAY - timedelta(days=40))
        _release(self.c, "Bluff Commences Phase 3 Drill Program",
                 "The drill program follows 4.9 g/t Au over 15.0 m.", TODAY - timedelta(days=20), p=0.2)
        _release(self.c, "Bluff Reports 2.1% Cu over 30 m", "Drill hole BX-12 cut 2.1% Cu over 30 m.",
                 TODAY - timedelta(days=10))
        _release(self.c, "Bluff Hits 9 g/t Au over 9 m", "Drill hole BX-13 cut 9 g/t Au over 9 m.",
                 TODAY - timedelta(days=3), body_status="rejected")
        rows, why = dr.rows_for(self.c, TODAY)
        self.assertEqual([r["interval"] for r in rows], ["2.1% Cu over 30 m", "4.9 g/t Au over 15 m"])
        self.assertEqual(rows[0]["date_text"], "Nov 30, 2026")
        self.assertEqual(why["plan_or_notice"], 1)

        sec = dr.section(self.c, TODAY)
        self.assertEqual(sec["heading"], "Drill results on file")
        self.assertTrue(sec["lead"].startswith("2 Northern Bluff Resources Inc. releases of the past four years"))
        self.assertEqual(sec["guide"]["href"], "/guides/how-to-interpret-mining-drill-results")
        self.assertEqual(sec["total"], 2)

    def test_twelve_rows_at_most(self):
        for k in range(14):
            _release(self.c, f"Bluff Drills {k + 1} g/t Au over 10 m", f"Drill hole BX-{k} cut {k + 1} g/t Au over 10 m.",
                     TODAY - timedelta(days=30 * k + 1))
        sec = dr.section(self.c, TODAY)
        self.assertEqual((len(sec["rows"]), sec["total"]), (12, 14))
        self.assertIn("the newest 12 are listed here", sec["lead"])
        self.assertEqual(sec["rows"][0]["interval"], "1 g/t Au over 10 m")

    def test_a_surface_sample_is_no_drill_row(self):
        _release(self.c, "Bluff Intersects 2.0 g/t Au over 20.0 m",
                 "Drill hole BX-7 returned 2.0 g/t Au over 20.0 m. A channel sample returned 30.0 g/t Au over 2.0 m.",
                 TODAY - timedelta(days=4))
        rows, _ = dr.rows_for(self.c, TODAY)
        self.assertEqual([r["interval"] for r in rows], ["2 g/t Au over 20 m"])

    def test_the_card_gives_the_rows_figure(self):
        # Gladiator's card had shown 0.69 g/t Au beside its copper row.
        title = "Bluff Intersects High-Grade Copper-Gold Including 24m @ 3.03% Cu + 1.08 g/t Au"
        r = _release(self.c, title, "Drill hole BX-3 cut 24m @ 3.03% Cu + 1.08 g/t Au from 190m, within 72 m @ "
                                    "1.14% Cu and 0.42 g/t Au.", TODAY - timedelta(days=2))
        rows, _ = dr.rows_for(self.c, TODAY)
        self.assertEqual(rows[0]["interval"], "1.14% Cu over 72 m")
        facts = [f["text"] for f in rr.results_facts(r, "High-Grade Copper-Gold") if f["text"].startswith("Highest")]
        self.assertEqual(facts[-1], "Highest grade times width among them: 1.14% Cu over 72 m (2 intervals of Cu).")

    def test_no_rows_no_section_words(self):
        sec = dr.section(self.c, TODAY)
        self.assertEqual(sec["rows"], [])
        self.assertNotIn("lead", sec)

    def test_endpoint_is_public_and_hides_inactive_companies(self):
        _release(self.c, "Bluff Drills 5 g/t Au over 10 m", "Drill hole BX-1 cut 5 g/t Au over 10 m.",
                 date.today() - timedelta(days=3))
        client = APIClient()
        res = client.get(f"/api/companies/{self.c.id}/drill-results/")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["rows"][0]["interval"], "5 g/t Au over 10 m")
        gone = _company(name="Gone Ltd.", is_deleted=True)
        self.assertEqual(client.get(f"/api/companies/{gone.id}/drill-results/").status_code, 404)
