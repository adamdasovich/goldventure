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

    def test_an_equivalent_before_a_bracket_of_its_components_takes_the_width(self):
        # Eloro, Volta R15796 (2026-12-11, part 3).
        self.assertEqual(ivs("returned 202.43g Ag eq/t (69.80g Ag/t, 1.21% Zn) over 325.48 m"),
                         [(325.48, 202.43, "g/t", "AgEq"), (325.48, 69.8, "g/t", "Ag"), (325.48, 1.21, "%", "Zn")])
        self.assertEqual(ivs("81g/t Ga O (plus 1.4% TREO) over 131.9m"),
                         [(131.9, 81.0, "g/t", "Ga2O3"), (131.9, 1.4, "%", "TREO")])
        self.assertEqual([i["follows"] for i in rr.intercepts("5.2 g/t AuEq (4.1 g/t Au and 80 g/t Ag) over 12 m")],
                         [False, True, True])
        # ATEX: a quoted abbreviation, a bracket without its commas.
        self.assertEqual(ivs("o 0.80% Copper Equivalent “CuEq” (0.50% Cu, 0.35 g/t Au, 29 ppm Mo) over 1,010 metres")[0],
                         (1010.0, 0.8, "%", "CuEq"))
        self.assertEqual(ivs("of 0.73% CuEq (0.46% Cu 0.31 g/t Au, 43 ppm Mo) over 1,342.5 metres")[0],
                         (1342.5, 0.73, "%", "CuEq"))
        # Troilus's "0 .85": no grade glued to a digit or a point.
        self.assertNotIn(85.0, [g for _, g, _, _ in ivs("returned 0 .85 g/t AuEq (0.81 g/t Au, 0.02 % Cu) over 6 metres")])
        # Not a lead with a width of its own.
        self.assertEqual(ivs("6 m of 0.72% CuEq (0.55% Cu, 0.10 g/t Au) over 4.6 m"),
                         [(6.0, 0.72, "%", "CuEq"), (4.6, 0.55, "%", "Cu"), (4.6, 0.1, "g/t", "Au")])

    def test_metals_before_a_bracketed_equivalent_take_its_width(self):
        # Selkirk (2026-12-11, part 4): the run's first grade leads.
        found = rr.intercepts("3.44% Cu, 1.80 g/t Au, and 25.5 g/t Ag (4.86% CuEq) over 3.3 m")
        self.assertEqual([(i["length"], i["grade"], i["unit"], i["metal"], i["follows"]) for i in found],
                         [(3.3, 3.44, "%", "Cu", False), (3.3, 1.8, "g/t", "Au", True),
                          (3.3, 25.5, "g/t", "Ag", True), (3.3, 4.86, "%", "CuEq", True)])
        self.assertEqual(ivs("Aztec Drills 1.08 gpt Au and 30.23 gpt Ag (1.63 gpt AuEq) over 155.4 meters"),
                         [(155.4, 1.08, "g/t", "Au"), (155.4, 30.23, "g/t", "Ag"), (155.4, 1.63, "g/t", "AuEq")])
        # Not when the run has a width of its own, nor when the bracket opens
        # with something else.
        self.assertEqual(ivs("returned 6 m of 2.1% Cu and 0.4 g/t Au (2.6% CuEq) over 4 m"),
                         [(6.0, 2.1, "%", "Cu"), (6.0, 0.4, "g/t", "Au"), (4.0, 2.6, "%", "CuEq")])
        self.assertEqual(ivs("2.1% Cu (hole 7, 2.6% CuEq) over 4 m"), [(4.0, 2.6, "%", "CuEq")])

    def test_a_grade_with_its_own_width_is_not_shared(self):
        self.assertEqual(ivs("returned 10 m of 2% Cu and 1 g/t Au over 5 m"),
                         [(10.0, 2.0, "%", "Cu"), (5.0, 1.0, "g/t", "Au")])
        self.assertEqual(ivs("Hole 12 returned 14.0 m of 0.62 g/t Au, and 9.00 g/t Gold Over 9.50 meters."),
                         [(14.0, 0.62, "g/t", "Au"), (9.5, 9.0, "g/t", "Au")])

    def test_an_equivalent_written_out_is_the_equivalent(self):
        # Prismo's "4,311 g/t Ag equivalent" had been read as silver.
        self.assertEqual(ivs("a wider interval with 4,311 g/t Ag equivalent over 1.35 meters"),
                         [(1.35, 4311.0, "g/t", "AgEq")])

    def test_a_metal_inside_the_unit(self):
        # Westward Gold's "g Au/t", Eloro's "g Ag eq/t" (2026-12-10).
        self.assertEqual(ivs("Intersects 13.4 Metres of 6.55 g Au/t within 34.8 Metres of 2.84 g Au/t"),
                         [(13.4, 6.55, "g/t", "Au"), (34.8, 2.84, "g/t", "Au")])
        self.assertEqual(ivs("grading 1.8 g Ag eq/t over 3 m, and 2.5g Ag/t over 1 m"),
                         [(3.0, 1.8, "g/t", "AgEq"), (1.0, 2.5, "g/t", "Ag")])
        self.assertEqual(ivs("12 m of 4\ng Au/t"), [(12.0, 4.0, "g/t", "Au")])

    def test_platinum_group_and_minor_metals(self):
        self.assertEqual(ivs("Intersects 41.0m Grading 13.2 g/t Pt.eq at the Current Project"),
                         [(41.0, 13.2, "g/t", "PtEq")])
        self.assertEqual(ivs("returned 4.52 g/t Pt, 4.38 g/t Pd over 2.1 m; 2.1 g/t 3E over 12 m"),
                         [(2.1, 4.52, "g/t", "Pt"), (2.1, 4.38, "g/t", "Pd"), (12.0, 2.1, "g/t", "3E")])
        self.assertEqual(ivs("236.6 g/t Ga\u2082O\u2083 over 5 m; 5.2 g/t gallium over 3 m"),
                         [(5.0, 236.6, "g/t", "Ga2O3"), (3.0, 5.2, "g/t", "Ga")])
        self.assertEqual(ivs("NioBay Intercepts up to 1.03% Nb2O5 Over 1 Metre and 0.16% Ta2O5 over 1 metre"),
                         [(1.0, 1.03, "%", "Nb2O5"), (1.0, 0.16, "%", "Ta2O5")])
        # Indium is not read: "% in" is a word.
        self.assertEqual(ivs("10 m of 2% in the zone"), [])
        # Volta's oxides written out; Libra's "Rare Earths" is a headline metal.
        self.assertEqual(ivs("Intersects 0.81% Total Rare Earth Oxide and 68.13 g/t Gallium Oxide over 688 m"),
                         [(688.0, 0.81, "%", "TREO"), (688.0, 68.13, "g/t", "Ga2O3")])
        self.assertEqual(dr.headline_metal("Libra Announces Rare Earths and Gallium Discovery at Penelope", []),
                         ("TREO",))

    def test_an_oxide_whose_subscripts_moved_or_split(self):
        # Volta's PDF layer sets the subscripts on the next line: "Ga O" is
        # Ga2O3, not gallium (2026-12-11); Azimut's "Li O" is Li2O.
        self.assertEqual(ivs("o 77g/t Ga O over 117m (from 59.0m to 175.8m)\n2 3\no Including 120 g/t Ga O over 11.1m"),
                         [(117.0, 77.0, "g/t", "Ga2O3"), (11.1, 120.0, "g/t", "Ga2O3")])
        self.assertEqual(ivs("1.22% Li O over 53.20 m, including 1.70% Li O over 22.30 m\n2 2"),
                         [(53.2, 1.22, "%", "Li2O"), (22.3, 1.7, "%", "Li2O")])
        self.assertEqual(ivs("an impressive 0.37% Ta O over 1m; 1 m at 0.29% U O , and"),
                         [(1.0, 0.37, "%", "Ta2O5"), (1.0, 0.29, "%", "U3O8")])
        # PMET's HTML puts each subscript on a line of its own.
        self.assertEqual(ivs("Highlights:\n33.4 m at 2.40% Li\n2\nO\n, including\n11.1 m at 4.33% Li\n2\nO\n(CV24-507)."),
                         [(33.4, 2.4, "%", "Li2O"), (11.1, 4.33, "%", "Li2O")])
        self.assertEqual(ivs("Intersects 18.34% U\n3\nO\n8\n Over 24.2 Meters; 3.63% WO\n3\n over 4.0 m"),
                         [(24.2, 18.34, "%", "U3O8"), (4.0, 3.63, "%", "WO3")])
        self.assertEqual(ivs("12 m of 148 ppm Ta\n2\nO\n5\n (Probable)"), [(12.0, 148.0, "ppm", "Ta2O5")])
        # Unicode subscripts.
        self.assertEqual(ivs("79.3 m at 2.00% Li₂O; 0.826% WO₃ over 12 m; 5.2% U₃O₈ over 3.5 m"),
                         [(79.3, 2.0, "%", "Li2O"), (12.0, 0.826, "%", "WO3"), (3.5, 5.2, "%", "U3O8")])
        # Brunswick's subscript set apart by spaces is Li2O, not lithium.
        self.assertEqual(ivs("holes AN-26-09 (36 metres at 1.08% Li\n₂\nO) and 9.9 metres at 0.58% Li 2 O"),
                         [(36.0, 1.08, "%", "Li2O"), (9.9, 0.58, "%", "Li2O")])
        # Apex's bracket closes on the line after its subscript; "W" alone is
        # not read.
        self.assertEqual(ivs("Drillhole J25-01 intersected 0.309% W (0.389% WO\n3\n) over 0.98 m (222.72-223.70 m)"),
                         [(0.98, 0.389, "%", "WO3")])
        # Europium oxide is no eU3O8: the moved forms are case-sensitive.
        self.assertEqual(ivs("44 g/t Eu O over 3 m"), [(3.0, 44.0, "g/t", "")])

    def test_a_width_in_feet(self):
        # North Peak, Legacy Gold, American Tungsten, Nevada Lithium (2026-12-11).
        found = rr.intercepts("Hole PM24-016 Intersects 1.9 g/t Au over 135ft (Includes 3.9 g/t Au over 60ft)")
        self.assertEqual([dr.interval_text(i) for i in found], ["1.9 g/t Au over 135 ft", "3.9 g/t Au over 60 ft"])
        self.assertAlmostEqual(found[0]["length"], 41.148)
        # The metres a bracket gives are taken, either way round.
        self.assertEqual(ivs("Including 1.0 g/t Gold Over 74.5ft (22.7m) at Baner"), [(22.7, 1.0, "g/t", "Au")])
        self.assertEqual(ivs("returned 10.2 feet (3 m) of 162 g/t Ag; and 11.2 m (36.8 ft) grading 312.7 g/t Ag"),
                         [(3.0, 162.0, "g/t", "Ag"), (11.2, 312.7, "g/t", "Ag")])
        self.assertEqual([dr.interval_text(i) for i in rr.intercepts("31 ft grading 0.48% WO\n3\n and 1.84 oz/t Ag")],
                         ["0.48% WO3 over 31 ft"])
        # A strike length in feet is no width; a hole depth no interval.
        self.assertEqual(ivs("2.0% WO3 over 900 ft of strike; drilled to 2,500 feet (762 m)"), [])

    def test_diamond_drilling_and_a_tables_metal(self):
        # "Diamond drilling" is the method (Dynasty, Mayfair, Talisker).
        self.assertEqual(dr.sole_metal("The diamond drill hole returned 15.06 g/t over 9 m of gold.", ""), "Au")
        self.assertEqual(dr.sole_metal("Kimberlite with diamonds and gold showings.", ""), "")
        # Discovery Mining names gold only in its tables' grade column.
        text = ("Hole 27684 returned 31.33 gpt over 1.6m. Silver credits are minor.\n"
                "Table 1\nHole ID\n\nCore length\n\nAu\n\nNotes\n\n(m)\n\n(m)\n\n(g/t)\n\n27684\n\n1.6\n\n31.33\n")
        self.assertEqual(dr.table_metal(text), "Au")
        self.assertEqual([i["metal"] for i in dr.release_intervals(text, "Discovery Reports Results")], ["Au"])
        # Two metals over grade columns: none.
        self.assertEqual(dr.table_metal("Au\nAg\n(g/t)\n(g/t)\n"), "")

    def test_lithium_in_ppm_is_the_element(self):
        self.assertEqual(ivs("intersects 4,154 ppm Lithium over 680 ft (207 m); 2,575 ppm Li over 1440 ft (439 m)"),
                         [(207.0, 4154.0, "ppm", "Li"), (439.0, 2575.0, "ppm", "Li")])
        self.assertEqual(dr.sole_metal("Hole 3 returned 1,500 ppm over 10 m.", "Lithium clays at Bonnie Claire"),
                         "Li")
        self.assertEqual(dr.headline_metal("Drills High-Grade Lithium", []), ("Li2O", "Li"))

    def test_intervals_come_in_the_order_written(self):
        found = rr.intercepts("9.00 g/t Au over 9.5 m; and 14.0 m of 0.62 g/t Au")
        self.assertEqual([i["grade"] for i in found], [9.0, 0.62])
        self.assertLess(found[0]["start"], found[1]["start"])


class _R:
    def __init__(self, title, text="The drill hole returned results.", jev="drill_results", p=0.9, signals=None):
        self.title, self.full_text = title, text
        self.jev_release_type, self.jev_reports_result, self.jev_signals = jev, p, signals


class ReasonTests(SimpleTestCase):
    def test_jev_decides_what_reports_drill_results(self):
        self.assertEqual(dr.reason(_R("Northern Bluff Intersects 5 g/t Au over 10 m"), 0.5), "")
        self.assertEqual(dr.reason(_R("Northern Bluff Reports Q3 Results", jev="corporate"), 0.5),
                         "not_drill_results")
        self.assertEqual(dr.reason(_R("Northern Bluff Commences 20,000 m Drill Program", p=0.2), 0.5),
                         "plan_or_notice")
        self.assertEqual(dr.reason(_R("Northern Bluff", jev=""), 0.5), "not_read")

    def test_trench_and_channel_headlines_are_surface_work(self):
        # Kobo R28350, Coppernico, Puma; not Inventus's geological channel.
        for title in ("Kobo Reports High-Grade Gold Intersections in Trenching, Including 6.42 g/t Au over 29 m",
                      "Coppernico Channel Samples Intersect 70.1 m of 0.92% Copper",
                      "Puma Reports up to 68.90 g/t Gold over 0.50 m in Channels at the Lynx Gold Zone"):
            self.assertEqual(dr.reason(_R(title), 0.5), "surface_samples", title)
        self.assertEqual(dr.reason(_R("Inventus Discovers New Gold-Bearing Channel with Thickest Intercept"), 0.5), "")
        self.assertEqual(dr.reason(_R("Bluff Drills 2 g/t Au over 30 m and Extends Trench Results"), 0.5), "")

    def test_the_companys_own_name_is_no_surface_word(self):
        # Outcrop Silver's drill releases read as surface work.
        title = "Outcrop Silver Extends Aguilar Vein 450 Metres South And Identifies New High-Grade Shoots"
        self.assertEqual(dr.reason(_R(title), 0.5), "surface_samples")
        self.assertEqual(dr.reason(_R(title), 0.5, names=["Outcrop Silver"]), "")

    def test_another_companys_news_is_not_its_drill_results(self):
        # Triple One's "congratulates Pirate Gold on major copper-gold discovery".
        unrelated = {"item_kind": {"choice": "unrelated", "p": {"unrelated": 0.58, "press_release": 0.4}}}
        self.assertEqual(dr.reason(_R("Triple One congratulates Pirate Gold on discovery", signals=unrelated), 0.5),
                         "another_company")
        leaning = {"item_kind": {"choice": "press_release", "p": {"unrelated": 0.5, "press_release": 0.5}}}
        self.assertEqual(dr.reason(_R("Bluff Drills 5 g/t Au over 10 m", signals=leaning), 0.5), "another_company")
        own = {"item_kind": {"choice": "press_release", "p": {"unrelated": 0.02, "press_release": 0.98}}}
        self.assertEqual(dr.reason(_R("Bluff Drills 5 g/t Au over 10 m", signals=own), 0.5), "")
        self.assertEqual(dr.results_gate(_R("Bluff Commences Drilling", p=0.2), 0.5), "plan_or_notice")

    def test_a_headline_that_calls_its_results_historical(self):
        self.assertEqual(dr.reason(_R("Corcel Reports Historical Drill Results"), 0.5), "historical_headline")
        self.assertEqual(dr.reason(_R("Apex Reports Historic Drill Hole E141 at Jersey"), 0.5), "historical_headline")
        self.assertEqual(dr.reason(_R("North Peak Drills Next to Historic Chicago Mine, 56.4 g/t Au over 1.5m"), 0.5),
                         "")
        # New drilling before the historic clause keeps the row.
        self.assertEqual(dr.reason(_R("Emperor Metals Unveils Bonanza-Grade Gold Discovery: 21.7m of 35.2 g/t Au, "
                                      "While Expanding Ounces by Testing Previously Unsampled Historical Core"), 0.5), "")
        self.assertEqual(dr.reason(_R("Gladiator Drills 36m of 1.23% Cu at Cowley Park and Returns 40.2m of 1.74% Cu "
                                      "from Unassayed Historic Core"), 0.5), "")
        self.assertEqual(dr.reason(_R("Gladiator Metals Announces Initial Drill Intercepts From Compilation of "
                                      "Historic Drilling"), 0.5), "historical_headline")
        self.assertEqual(dr.reason(_R("Initial Drilling at Coyote Basin Shows Radioactivity Correlating to "
                                      "Historical Drilling"), 0.5), "")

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

    def test_a_metal_before_mine_is_a_name(self):
        # Honey Badger R31843: the PC Silver Mine's germanium.
        title = ("Honey Badger Silver Confirms the PC Silver Mine Contains High-Grade Germanium; Highlighted by "
                 "3.6 Meters of 322 ppm Germanium, 202 g/t Silver, 31.7% Zinc, and 14.0% Lead")
        found = rr.intercepts(title + ". Hole PC-1 returned 13.7 m of 125 ppm Germanium and 90 g/t Silver.")
        self.assertEqual(dr.lead_group(found, title, ["Honey Badger Silver"]), (("ppm", "Ge"), ""))

    def test_ni_beside_another_symbol_is_nickel(self):
        self.assertEqual(dr.headline_metal("Stillwater Reports Near-Surface Ni-Cu-Co-PGE-Au Sulphide Mineralization",
                                           ["Stillwater Critical Minerals"]), ("Ni", "NiEq"))
        self.assertEqual(dr.headline_metals("Northern Bluff NI 43-101 Update on the Cu/Ni Zone", []),
                         [("Cu", "CuEq"), ("Ni", "NiEq")])

    def test_a_headline_interval_without_a_metal_that_the_text_states_with_one(self):
        # Fortune Bay's "9.9 g/t over 7.0 m" is the text's "9.89 g/t Au over 7.0 m".
        text = ("Hole BX returned 9.89 g/t Au over 7.0 m within 3.70 g/t Au over 21.0 m. Other holes: 1.1 g/t over "
                "2 m, 1.3 g/t over 2 m, 0.5 g/t over 1 m.")
        best, why = dr.lead_interval(self.found(text), "Fortune Bay Drills 9.9 g/t over 7.0 m within 3.7 g/t over "
                                                       "21.0 m in Large Step-Out", set(), ["Fortune Bay"])
        self.assertEqual((dr.interval_text(best), why), ("3.7 g/t Au over 21 m", ""))

    def test_a_grade_without_its_metal_takes_the_releases_only_metal(self):
        text = "Hole TC-22-01 returned 1.25 g/t over 10.5 m. Gold mineralization is hosted in quartz veins."
        found = dr.release_intervals(text, "Dynasty Gold Reports Thundercloud Results", ["Dynasty Gold"])
        self.assertEqual([(i["grade"], i["metal"]) for i in found], [(1.25, "Au")])
        best, why = dr.lead_interval(found, "Dynasty Gold Reports Thundercloud Results", set(), ["Dynasty Gold"])
        self.assertEqual((dr.interval_text(best), why), ("1.25 g/t Au over 10.5 m", ""))
        # Two metals, an equivalent, a metal the reader does not take: none.
        self.assertEqual(dr.sole_metal("1.2 g/t over 3 m; copper values were low.", "Reports Gold Results"), "")
        self.assertEqual(dr.sole_metal("1.2 g/t over 3 m of gold equivalent", "Reports Gold"), "")
        self.assertEqual(dr.sole_metal("9 metres of 171 g/t germanium", "Reports Silver Results"), "")
        self.assertEqual(dr.sole_metal("The hole cut 2 m of 1,250 ppm; eU3O8 by probe", "Reports Uranium"), "eU3O8")
        self.assertEqual(dr.sole_metal("The hole cut 2 m of 1,250 ppm U3O8 and 900 ppm", "Reports Uranium"), "U3O8")

    def test_earlier_texts_are_compared_as_written(self):
        # Revival's R3895 carries a "Next" link to R3894 whose grade names no
        # metal; R3894's own "1.4 g/T gold over 44.2 meters" is not restated.
        seen = {dr.interval_key(i) for i in rr.intercepts("Next: Revival Gold Intersects 1.4 g/T Oxide Gold Over "
                                                          "44.2 Meters")}
        text = "Revival Gold Intersects 1.4 g/T Oxide Gold Over 44.2 Meters. Hole RM25-117: 1.4 g/T gold over 44.2 meters."
        found = dr.release_intervals(text, "Revival Gold Intersects 1.4 g/T Oxide Gold Over 44.2 Meters",
                                     ["Revival Gold"])
        self.assertEqual([(i["metal"], i.get("filled", False), dr.stated_before(i, seen)) for i in found],
                         [("Au", True, True), ("Au", False, False)])
        best, why = dr.lead_interval(found, "Revival Gold Intersects 1.4 g/T Oxide Gold Over 44.2 Meters", seen,
                                     ["Revival Gold"])
        self.assertEqual((dr.interval_text(best), why), ("1.4 g/t Au over 44.2 m", ""))

    def test_a_platinum_headline_is_answered_by_the_group(self):
        self.assertEqual(dr.headline_metals("Prospector Drills New Pt-Pd Discovery at Roadcut", [])[0][:2],
                         ("Pt", "PtEq"))
        text = "WL003 intersected 0.49 g/t 3E over 21 m, including 2.1 g/t 3E over 2 m, and 0.3% Cu over 30 m."
        best, _ = dr.lead_interval(self.found(text), "Prospector Drills New Platinum Discovery at Roadcut", set())
        self.assertEqual(dr.interval_text(best), "0.49 g/t 3E over 21 m")

    def test_an_interval_without_its_metal_is_no_row(self):
        best, why = dr.lead_interval(self.found("9 metres of 171 g/t from 20 m"), "Cantex Receives Results", set())
        self.assertEqual((best, why), (None, "no_metal"))

    def test_an_interval_stated_before_is_left_out(self):
        found = self.found("3.4 g/t Au over 69.6 m earlier; new: 4.9 g/t Au over 15.0 m")
        seen = {dr.interval_key(found[0])}
        best, _ = dr.lead_interval(found, "Onyx Drills 4.9 g/t Gold over 15.0 m", seen)
        self.assertEqual(best["grade"], 4.9)
        self.assertEqual(dr.lead_interval(found[:1], "Onyx", seen), (None, "restated_only"))


class LaterHeadlineTests(SimpleTestCase):
    HEAD = "Revival Gold Intersects 1.4 g/T Oxide Gold Over 44.2 Meters"

    def heads(self, day):
        return [((day, 9), dr._fold(self.HEAD), dr.headline_pattern(self.HEAD))]

    def test_a_later_headline_is_blanked_line_breaks_kept(self):
        text = "Hole A cut 2 g/t Au over 5 m.\nNext:\nREVIVAL GOLD INTERSECTS 1.4 G/T OXIDE GOLD\nOVER 44.2 METERS\nEnd"
        out = dr.without_later_headlines(text, (date(2025, 10, 29), 3), "Revival Gold Drills", self.heads(date(2025, 11, 17)))
        self.assertEqual(len(out), len(text))
        self.assertEqual(out.count("\n"), text.count("\n"))
        self.assertEqual(ivs(out), [(5.0, 2.0, "g/t", "Au")])

    def test_an_earlier_headline_or_the_releases_own_stays(self):
        text = "Previous: Revival Gold Intersects 1.4 g/T Oxide Gold Over 44.2 Meters"
        earlier = self.heads(date(2025, 10, 1))
        self.assertEqual(dr.without_later_headlines(text, (date(2025, 10, 29), 3), "x", earlier), text)
        later = self.heads(date(2025, 11, 17))
        self.assertEqual(dr.without_later_headlines(text, (date(2025, 10, 29), 3), self.HEAD, later), text)
        # RPX's R31856, its headline cut short three days later; Lahontan's
        # "AuEq" beside its own "Au Eq": the same release again.
        own = "REVIVAL GOLD INTERSECTS 1.4 G/T OXIDE GOLD OVER 44.2 METERS, Extending The Zone"
        self.assertEqual(dr.without_later_headlines(text, (date(2025, 10, 29), 3), own, later), text)
        spaced = self.HEAD.replace("1.4 g/T", "1.4 g / T")
        self.assertEqual(dr.without_later_headlines(text, (date(2025, 10, 29), 3), spaced, later), text)

    def test_a_tie_goes_to_the_group_that_names_its_metal(self):
        found = rr.intercepts("GS-1 cut 1.43 g/t over 133.5 m and 2.12 g/t over 197.3 m; GS-2 cut 0.71 g/t Au "
                              "over 443.7 m and 1.06 g/t Au over 195.1 m.")
        self.assertEqual(dr.lead_group(found, "Freegold Continues to Intercept Higher Grade Mineralization"),
                         (("g/t", "Au"), ""))


class OldWorkTests(SimpleTestCase):
    def at(self, text, figure):
        return dr.quoted_as_historical(text, text.index(figure))

    def test_a_lead_in_that_dates_the_result_to_an_earlier_release(self):
        # Dynasty R25358, Laurion R31371, NorthIsle R17133 (2026-12-11).
        self.assertTrue(self.at("drilling followed up on last year's discovery holes reported in January, 2023, "
                                "including DP22-03: 8.42 g/t over 73.5 meters", "8.42"))
        self.assertTrue(self.at("Its best intercept was reported on May 14, 2014, to be 10.22 m grading 2.27 g/t Au",
                                "10.22"))
        self.assertTrue(self.at("previously identified in hole NW24-29 (see news release dated November 5, 2024), "
                                "which reported 132.8 metres at 1.49 g/t Au Eq.", "132.8"))
        self.assertFalse(self.at("Hole 26-04 returned 5.1 g/t Au over 12.0 m; assays will follow.", "5.1"))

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

    def test_a_list_goes_on_in_its_sentence_across_the_break(self):
        # Honey Badger's second historic intercept had read as new (R15733).
        text = ("Despite proven mineralization from historic drill intercepts such as \n77.7 g/t Ag over 2.1 m "
                "(DDH 70-18) and 70.7 g/t Ag over 6.82 m (DDH 70-21).\nThe new hole HB-26-01 returned 12 g/t Ag "
                "over 3 m.")
        self.assertEqual([dr.interval_text(i) for i in dr.own_intervals(text)], ["12 g/t Ag over 3 m"])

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

    def test_an_equivalent_repriced_at_spot_gives_way_to_the_studys(self):
        # Abitibi R8632 (2026-12-11, part 4).
        text = ("Hole 269W5 intersected 17.91% CuEq over 6.3 metres within 6.93% CuEq over 19.5 metres. Using "
                "spot CuEq pricing, the intercept equates to \n23.83% CuEq over 6.3 metres\n, within \n9.28% CuEq "
                "over 19.5 metres. Located east of hole 269W3 (4.46% CuEq over 21.1 metres).\n\nDiscussion:\n\n"
                "The 23.83% CuEq over 6.3 m in hole 269W5 represents material at today's metal prices.")
        self.assertEqual([dr.interval_text(i) for i in dr.own_intervals(text)],
                         ["17.91% CuEq over 6.3 m", "6.93% CuEq over 19.5 m", "4.46% CuEq over 21.1 m"])
        # A spot figure the text gives no other way stays.
        alone = "Using spot metal prices, the headline intercept increases to 5.89% CuEq over 21.1 metres."
        self.assertEqual([dr.interval_text(i) for i in dr.own_intervals(alone)], ["5.89% CuEq over 21.1 m"])


class CitedAndBrokenSentenceTests(SimpleTestCase):
    """2026-12-11, part 5: a figure the text cites as an earlier release's,
    'previously returned', and line breaks inside a sentence."""

    @staticmethod
    def own(text, headline=''):
        return [dr.interval_text(i) for i in dr.own_intervals(text, headline=headline)]

    def test_a_figure_a_citation_follows_is_old(self):
        # Radisson R2554.
        text = ("These have included pilot hole OB-24-324, which intersected 27.61 g/t Au over 6.0 metres at "
                "Trend #1 (see Radisson news release dated October 30, 2024) and OB-25-371W5, which intersected "
                "10.50 g/t Au over 6.5 metres.")
        self.assertEqual(self.own(text), ["10.5 g/t Au over 6.5 m"])

    def test_the_list_a_citation_closes_is_old(self):
        # Minaurum R18576, and Sitka R25747's list joined by "as well as".
        text = ("Drilling will target below the intersections reported in holes AL26-180 (5.30 m of 633 g/t AgEq) "
                "and hole AL26-188 (5.80 m of 658 g/t AgEq) (see news release dated March 31, 2026). Hole AL26-196 "
                "returned 3.20 m of 882 g/t AgEq.")
        self.assertEqual(self.own(text), ["882 g/t AgEq over 3.2 m"])
        text = ("Historical shallow drilling had returned broad zones such as 74.3 metres of 1.0 g/t Au as well as "
                "intervals of higher-grade mineralization such as 10.7 metres of 20.46 g/t Au and 1.52 metres of "
                "137.5 g/t Au (See Figure 3 and Sitka press release dated June 24, 2024).")
        self.assertEqual(self.own(text), [])

    def test_a_citation_of_another_hole_is_not_the_figures(self):
        # Emperor R21257 / Globex R21262: DQ26-52 is the release's own hole.
        text = ("Of particular significance, hole DQ26-52, of 24.1 m grading 2.6 g/t Au, is in close proximity to "
                "the previously reported DQ26-33, 34, 35 (see Press Release dated June 2, 2026).")
        self.assertEqual(self.own(text), ["2.6 g/t Au over 24.1 m"])
        # Cassiar R25319: the citation is the 22TA-180 intercept's.
        text = ("23.6 m of 4.19 g/t Au from 311.1 m downhole in the footwall block, 80 m down plunge of a broad "
                "high-grade intercept encountered in drill hole 22TA-180 from the 2022 program (see NEWS RELEASE, "
                "April 6, 2023).")
        self.assertEqual(self.own(text), ["4.19 g/t Au over 23.6 m"])

    def test_the_headlines_figure_stays_its_metal_aside(self):
        text = "Hole 23TA-187 returned 23.6 m of 4.19 g/t Au (see news release dated April 6, 2023)."
        self.assertEqual(self.own(text, headline="Drilling Results Include 23.6 m of 4.19 g/t in Taurus West"),
                         ["4.19 g/t Au over 23.6 m"])
        self.assertEqual(self.own(text), [])

    def test_a_figure_inside_a_citation_is_old(self):
        # Stillwater R25932.
        text = ("Elevated gold values are also demonstrated at Chrome Mountain (see May 3, 2022, news release "
                "reporting 13.2 meters of 2.31% Ni, 0.82 g/t Au, 0.43 g/t Pd), and hole CM-26-01 returned 3.1 m of "
                "1.4 g/t Au.")
        self.assertNotIn("0.82 g/t Au over 13.2 m", self.own(text))
        self.assertIn("1.4 g/t Au over 3.1 m", self.own(text))

    def test_previously_returned_is_old(self):
        # Emperor R22093.
        text = ("Visible gold was intersected 30 m up-dip from hole DQ26-20, which previously returned 15.0 m "
                "grading 61.0 g/t Au.")
        self.assertEqual(self.own(text), [])
        # Pinnacle R28946: the figure is the next hole's.
        text = ("Testing the down-dip continuation of mineralization previously intersected in holes EPUG26030, 31 "
                "and 32, hole EPUG26083 returned \n8.10 g/t Au over 4.39 metres, including 37.8 g/t Au over 0.80 "
                "metres")
        self.assertEqual(self.own(text), ["8.1 g/t Au over 4.39 m", "37.8 g/t Au over 0.8 m"])

    def test_a_break_after_a_word_that_cannot_end_a_sentence(self):
        # Brixton R31626: "As reported on \nNovember 16, 2026\n, discovery hole ... returned".
        text = ("As reported on \nNovember 16, 2026\n, discovery hole LM-26-477 returned 3.0 m of 14,558.9 g/t "
                "silver.\nLM-26-501 returned 6.50 m of 781.03 g/t silver.")
        self.assertEqual(self.own(text), ["781.03 g/t Ag over 6.5 m"])
        # Scorpio R18627: the break comes before the comma.
        text = ("Hole 26MN-085 is a step-out from hole 25MN-011, see news release dated August 25, 2025\n, of "
                "1.50 g/t gold over 25.15 m.")
        self.assertEqual(self.own(text), [])

    def test_a_break_that_ends_a_sentence(self):
        # Eloro R24086: a line opening with "within" gives the same hole's broader interval.
        text = ("DSB-72, collared southwest of previously reported drill hole DSB-69, returned 1.39% Sn over 33m "
                "from 339.80m to 372.80m \nwithin\n0.74% Sn over 87m.")
        self.assertIn("0.74% Sn over 87 m", self.own(text))
        # Gladiator R12310: a PDF bullet ("o ") is no lowercase word.
        text = ("Holes previously reported by the Company, and further historic intercepts including the "
                "following previously unreleased results:\no CP-040: 89.61m @ 1.89% Cu from 26.21m")
        self.assertEqual(self.own(text), ["1.89% Cu over 89.61 m"])
        # A heading on its own line still ends its sentence.
        self.assertEqual(self.own("Historical Drill Highlights\nHole 5 returned 2 m of 3 g/t Au."),
                         ["3 g/t Au over 2 m"])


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

    def test_a_later_headline_in_an_older_text_is_not_stated_before(self):
        # Radisson R22063: its headline sat in the sidebar of twenty older
        # texts fetched after it, and its row fell to another interval.
        later = "Bluff Continues to Expand High-Grade Gold, Intersects 68.24 g/t Au over 6.2 m"
        _release(self.c, "Bluff Intersects 4.9 g/t Au over 15.0 m",
                 "Drill hole BX-9 returned 4.9 g/t Au over 15.0 m.\n\nRecent news\n" + later.upper().replace(" ", "\n"),
                 TODAY - timedelta(days=40))
        r = _release(self.c, later, "Drill hole BX-20 returned 68.24 g/t Au over 6.2 m and 3.1 g/t Au over 20.0 m.",
                     TODAY - timedelta(days=10))
        rows, _ = dr.rows_for(self.c, TODAY)
        self.assertEqual([x["interval"] for x in rows], ["68.24 g/t Au over 6.2 m", "4.9 g/t Au over 15 m"])
        self.assertEqual([(i["grade"], i["length"]) for i in dr.new_intervals(r)], [(68.24, 6.2), (3.1, 20.0)])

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
