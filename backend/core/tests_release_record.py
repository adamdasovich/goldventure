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

    def test_a_run_counts_its_first_grade_as_the_one_it_leads_with(self):
        found = rr.intercepts("52.8 m averaging 0.48% Cu, 0.05 g/t Au, 3.50 g/t Ag; 237.6 m averaging 0.25% Cu, "
                              "1.65 g/t Ag; and 30 m of 3.5 g/t Ag")
        self.assertEqual([i["follows"] for i in found], [False, True, True, False, True, False])
        counts = rr.stated_most(found)
        self.assertEqual(counts[("%", "Cu")], (2, 2))
        self.assertEqual(counts[("g/t", "Ag")], (1, 3))
        self.assertEqual(max(counts, key=counts.get), ("%", "Cu"))

    def test_tin_is_read(self):
        found = rr.intercepts("Eloro intersects 33m grading 1.39% Sn within 87m grading 0.74% tin")
        self.assertEqual([(i["grade"], i["metal"]) for i in found], [(1.39, "Sn"), (0.74, "Sn")])

    def iv(self, text):
        return [(i["length"], i["grade"], i["unit"], i["metal"]) for i in rr.intercepts(text)]

    def test_an_equivalent_after_a_word_or_a_dot(self):
        # American Eagle's "Gold Eq" had been read as gold, Silver Storm's
        # "Ag.Eq" not at all.
        self.assertEqual(self.iv("American Eagle Intercepts 275 m of 0.9 g/t Gold Eq"), [(275.0, 0.9, "g/t", "AuEq")])
        self.assertEqual(self.iv("Silver Storm Drills 516 g/t Ag.Eq Over 3 m"), [(3.0, 516.0, "g/t", "AgEq")])
        self.assertEqual(self.iv("a Gold Equity holding; 5 m of 2 g/t gold"), [(5.0, 2.0, "g/t", "Au")])

    def test_plus_and_with_join_a_run(self):
        self.assertEqual(self.iv("Massive Chalcopyrite Assaying 14% Copper + 216 g/t Silver over 0.55m"),
                         [(0.55, 14.0, "%", "Cu"), (0.55, 216.0, "g/t", "Ag")])
        self.assertEqual(self.iv("The best intercept returned 3,800 g/t silver with 0.97% copper over 0.35 m"),
                         [(0.35, 3800.0, "g/t", "Ag"), (0.35, 0.97, "%", "Cu")])
        found = rr.intercepts("24m @ 3.03% Cu+ 1.08g/t Au from 190m")
        self.assertEqual([(i["metal"], i["follows"]) for i in found], [("Cu", False), ("Au", True)])

    def test_a_threshold_grade_and_a_strike_length_are_no_interval(self):
        # Southern Cross's drill row had been "15 g/t Au over 400 m".
        self.assertEqual(rr.intercepts("seven >100 g/t Au intervals and 20 >15 g/t Au over 400 m of strike"), [])
        self.assertEqual(rr.intercepts("soil values averaging 0.5 g/t Au over 900 m along strike"), [])


class ClaimTests(SimpleTestCase):
    """The unit and metal the card sets beside a quote (`drill_results.claim_group`)."""

    def group(self, text, quote, headline, names=()):
        from core import drill_results as dr
        return dr.claim_group(rr.intercepts(text), quote, headline, list(names))

    def test_a_copper_gold_quote_is_copper(self):
        # The card took gold whenever the quote named it (Abitibi, Gladiator).
        text = "Hole 1 cut 38.95 m of 0.57% Cu and 0.57 g/t Au. Hole 2 cut 3.35 m of 4.68% Cu and 1.17 g/t Au."
        self.assertEqual(self.group(text, "new high-grade copper-gold results from recent drilling",
                                    "Abitibi Metals Reports Drilling at B26"), ("%", "Cu"))

    def test_the_companys_own_name_names_no_metal(self):
        text = "12 m of 1.5% Cu; 8 m of 2.1% Cu; 1 m of 0.2 g/t Au."
        self.assertEqual(self.group(text, "Northern Gold Reports High-Grade Results", "Northern Gold Drills Bluff Hill",
                                    ["Northern Gold"]), ("%", "Cu"))

    def test_a_quote_naming_the_headline_intervals_metal_takes_that_interval(self):
        # Panoro's quote names its "Cu/Au/Ag Project"; the headline and the
        # drill row give the copper equivalent.
        text = ("Panoro Minerals Intersects 221.5 m at 1.13% Cueq. 95.0 m grading 0.44% Cu, 0.45 g/t Au. "
                "44 m averaging 0.38% Cu, 0.38 g/t Au.")
        self.assertEqual(self.group(text, "the high-grade component of the Cotabambas Cu/Au/Ag Project",
                                    "Panoro Minerals Intersects 221.5 m at 1.13% Cueq, Cotabambas Project",
                                    ["Panoro Minerals"]), ("%", "CuEq"))

    def test_a_quote_whose_intervals_name_no_metal_gives_way_to_the_headline(self):
        text = ("Dynasty Gold Drills 163.5 m of 1.0 g/t Including 63 m of 2.1 g/t Gold. A broad zone of 163.5 "
                "meters of 1.0 g/t, a sub-zone of 63 meters at 2.1 g/t and 22.5 meters of 4.5 g/t.")
        self.assertEqual(self.group(text, "sub-zone of 63 meters at 2.1 g/t and high-grade intervals of 22.5 meters",
                                    "Dynasty Gold Drills 163.5 m of 1.0 g/t Including 63 m of 2.1 g/t Gold",
                                    ["Dynasty Gold"]), ("g/t", "Au"))

    def test_a_metal_the_quote_names_and_the_text_does_not_give_is_no_figure(self):
        text = "Hole 1 cut 234.0m of 0.57% CuEq within 582.44 m of 0.45% CuEq."
        self.assertIsNone(self.group(text, "High grade gold was intercepted above the porphyry",
                                     "Brixton Metals Drills 234.0m of 0.57% CuEq"))


class OtherHeadlineTests(SimpleTestCase):
    def test_another_releases_headline_is_no_quote(self):
        # West Point Gold R15479 quoted R15480's headline (2026-12-11).
        others = [rr._fold("West Point Gold Drills 32.0m of 2.01 g/t Au; Expands Defined High Grade Zone North "
                           "to 190 metres of Strike")]
        own = "West Point Gold Drills 32.05m of 3.51 g/t Au; Including 9.14m of 10.45 g/t Au"
        self.assertTrue(rr.is_other_headline("West Point Gold Drills 32.0m of 2.01 g/t Au; Expands Defined High "
                                             "Grade Zone North to 190 metres of Strike", own, others))
        self.assertTrue(rr.is_other_headline("Expands Defined High Grade Zone North to 190 metres of Strike", own,
                                             others))
        # The release's own headline, and a short phrase, stay.
        self.assertFalse(rr.is_other_headline("Including 9.14m of 10.45 g/t Au", own + " " + others[0], others))
        self.assertFalse(rr.is_other_headline("High Grade Zone", own, others))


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

    def test_a_claim_about_a_persons_past_work_is_left_out(self):
        # Alaska Silver's grant of options (2026-12-11).
        r = self.R("Alaska Silver Announces Grant of Options",
                   "Headquartered in Alaska and Arizona, Alaska Silver is led by a team with a proven track record "
                   "of large-scale mine discoveries.")
        self.assertEqual(rr.find_quotes(r), [])
        r = self.R("Northern Bluff Appoints VP Exploration",
                   "Ms. Wood brings a wealth of experience and expertise in large-scale exploration programs.\n"
                   "In that role he contributed to district-scale exploration programs across Nevada and Utah.\n"
                   "The appointment comes as drilling advances the district-scale Bluff Creek project in Nevada.")
        (q,) = rr.find_quotes(r)
        self.assertEqual((q["kind"], q["where"]), ("scale", "paragraph 3"))
        # A claim about the project, said by a person, stays.
        r = self.R("Drill update", "Drilling at Bluff Creek continues to deliver excellent results, says the "
                                   "President and CEO of Northern Bluff Resources.")
        self.assertEqual([q["kind"] for q in rr.find_quotes(r)], ["results"])

    def test_an_exchange_tier_is_no_scale_claim(self):
        r = self.R("Update", "The shares of the company are listed on Tier 1 of the TSX Venture Exchange today.")
        self.assertEqual(rr.find_quotes(r), [])

    def test_a_quote_does_not_end_on_what_opens_the_words_left_out(self):
        # Banyan R22527 (drawn 2026-12-10): the stored text broke a defined
        # term's bracket onto the next line, and the card printed
        # '... high-grade gold (“…”'.
        r = self.R("Drill update", "Northern Bluff is pleased to report results from six drillholes at the Main "
                                   "Zone (Table 1). Drillhole BC-21 intersected high-grade gold (“\n"
                                   "Au\n”) in four discrete zones.")
        q = rr.find_quotes(r)[0]
        self.assertEqual(q["quote"], "Drillhole BC-21 intersected high-grade gold")
        self.assertTrue(q["cut_after"])
        self.assertTrue(rr.verbatim(q["quote"], r))
        # A closing straight quotation mark stays.
        self.assertEqual(rr.without_open_end('The company calls it "world-class"'),
                         'The company calls it "world-class"')
        self.assertEqual(rr.without_open_end('described as "'), "described as")
        self.assertEqual(rr.without_open_end("(“"), "")
        self.assertEqual(rr.without_open_end("gold-silver project in Santa Cruz, Argentina (the “"),
                         "gold-silver project in Santa Cruz, Argentina")
        self.assertEqual(rr.without_open_end("the Theory (A"), "the Theory")
        self.assertEqual(rr.without_open_end("the Mani target"), "the Mani target")

    def test_a_quote_not_in_the_text_is_not_verbatim(self):
        self.assertFalse(rr.verbatim("exceptional grades", self.R("Headline", "Nothing like it here.")))


_SEQ = iter(range(1, 10_000))


def _company(name="Northern Bluff Resources"):
    from core.models import Company
    return Company.objects.create(name=name, status="public", exchange="tsxv", ticker_symbol=f"N{next(_SEQ)}",
                                  is_active=True)


def _release(company, title, text, day=date(2026, 12, 2), jev="drill_results", p=0.9, signals=None):
    from core.models import NewsRelease
    return NewsRelease.objects.create(company=company, title=title, release_type="drill_results", release_date=day,
                                      url=f"https://nbx.test/{next(_SEQ)}", full_text=text, body_status="stored",
                                      jev_release_type=jev, jev_reports_result=p, jev_signals=signals)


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
        self.assertEqual(facts[0], "Highest grade stated, historical and previously released intervals left out: "
                                   "3.1 g/t Au over 1 m.")
        self.assertEqual(facts[1], "Highest grade times width among them: 0.62 g/t Au over 14 m (2 intervals of Au).")
        # The resource of the project the release names, not the other one.
        self.assertTrue(facts[2].startswith("Resource on file, Bluff Creek Project (Mar 2025): M&I 1.2 Mt at 0.71"))
        self.assertNotIn("Haile", " ".join(facts))
        self.assertNotIn("verdict", str(card).lower())

    def facts(self, release, quote="high-grade gold"):
        return [f["text"] for f in rr.results_facts(release, quote) if f["text"].startswith("Highest")]

    def test_an_interval_an_earlier_release_stated_is_left_out(self):
        # ATEX's 852 m of 0.82% CuEq stood beside five later releases' claims.
        co = _company("Kestrel Ridge Mining")
        _release(co, "Kestrel Ridge Drills 5.0 g/t Au over 10.0 m", "Hole 1 returned 10.0 m of 5.0 g/t Au.",
                 day=date(2026, 11, 1))
        later = _release(co, "Kestrel Ridge Extends the Zone", "Hole 1 returned 10.0 m of 5.0 g/t Au. "
                                                               "Hole 2 returned 4.0 m of 2.0 g/t Au.")
        self.assertEqual(self.facts(later), ["Highest grade stated, historical and previously released intervals "
                                             "left out: 2 g/t Au over 4 m."])
        only_old = _release(co, "Kestrel Ridge Plans Phase 2", "Hole 1 returned 10.0 m of 5.0 g/t Au.",
                            day=date(2026, 12, 3))
        self.assertEqual(self.facts(only_old), [])

    def test_a_sampling_releases_own_samples_count(self):
        # Renegade's channel samples are its release's results; beside a drill
        # headline a sample is context.
        co = _company("Kestrel Ridge Mining")
        text = "Channel sampling returned 12.0 g/t Au over 3.0 m at the Main showing."
        sampling = _release(co, "Kestrel Ridge Samples High-Grade Gold at Surface", text)
        self.assertEqual(self.facts(sampling), ["Highest grade stated, historical and previously released intervals "
                                                "left out: 12 g/t Au over 3 m."])
        drilling = _release(co, "Kestrel Ridge Intersects 2.0 g/t Au over 20.0 m",
                            "Hole 7 returned 2.0 g/t Au over 20.0 m. A channel sample returned 30.0 g/t Au over 2.0 m.",
                            day=date(2026, 12, 3))
        self.assertEqual(self.facts(drilling), ["Highest grade stated, historical and previously released intervals "
                                                "left out: 2 g/t Au over 20 m."])

    def test_intervals_only_beside_a_release_jev_reads_as_its_own_results(self):
        # Northstar's "Commences Drilling at Historic High-Grade Cam Copper
        # Mine" set 23.1% Cu over 1.4 m beside its claim (2026-12-10).
        co = _company("Kestrel Ridge Mining")
        text = "Historic hole C-7 returned 1.4 m of 23.1% Cu, and the company now commences drilling."
        plan = _release(co, "Kestrel Ridge Commences Drilling at High-Grade Cam Copper Mine", text, p=0.2)
        self.assertEqual(self.facts(plan, "High-Grade Cam Copper Mine"), [])
        unread = _release(co, "Kestrel Ridge Drills High-Grade Copper", "Hole 2 returned 3.0 m of 2.0% Cu.",
                          day=date(2026, 12, 3), jev="")
        self.assertEqual(self.facts(unread, "High-Grade Copper"), [])
        other = _release(co, "Kestrel Ridge congratulates a neighbour on a high-grade discovery",
                         "The neighbour's hole returned 5.0 m of 4.0% Cu.", day=date(2026, 12, 4),
                         signals={"item_kind": {"choice": "unrelated", "p": {"unrelated": 0.58}}})
        self.assertEqual(self.facts(other, "high-grade discovery"), [])
        own = _release(co, "Kestrel Ridge Drills High-Grade Copper at Cam", "Hole 3 returned 6.0 m of 3.0% Cu.",
                       day=date(2026, 12, 5))
        self.assertEqual(self.facts(own, "High-Grade Copper"),
                         ["Highest grade stated, historical and previously released intervals left out: "
                          "3% Cu over 6 m."])

    def test_a_quote_with_two_kinds_of_claim_is_one_pair(self):
        # Epic Gold's headline stood twice, each time beside the same
        # resource (2026-12-11): one pair, the resource line with ounces.
        r = _release(self.co, "Northern Bluff Expands High-Grade Gold Corridor, Advances District-Scale Bluff Creek "
                              "Exploration Model", "VANCOUVER - Northern Bluff Resources reports a new model.",
                     p=0.2)
        (pair,) = rr.build(r)["pairs"]
        self.assertEqual(pair["kind"], "results")
        facts = [f["text"] for f in pair["facts"]]
        self.assertEqual(len(facts), 1)
        self.assertTrue(facts[0].startswith("Resource on file, Bluff Creek Project (Mar 2025): M&I 1.2 Mt at 0.71"))
        self.assertIn("27,400 oz", facts[0])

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

    def test_an_evening_publish_reads_as_its_toronto_day(self):
        # The editor's page prints published_at[:10] as the day: served in
        # UTC, a card published at 7:23 PM read as the next day's (drawn
        # 2026-12-10). So does a correction's date.
        from datetime import datetime, timezone as dt_timezone
        from unittest import mock

        from core.models import ReleaseRecord, ReleaseRecordCorrection
        editor = get_user_model().objects.create_user(username="e3", email="e3@x.test", password="x" * 14,
                                                      is_superuser=True, is_staff=True)
        evening = datetime(2026, 12, 11, 0, 23, tzinfo=dt_timezone.utc)  # 7:23 PM Toronto, Dec 10
        rec = ReleaseRecord.objects.create(release=self.release, status="published", card=rr.build(self.release),
                                           published_at=evening, built_at=evening, last_requested_at=evening)
        with mock.patch("django.utils.timezone.now", return_value=evening):
            ReleaseRecordCorrection.objects.create(record=rec, text="Hole BC-12.", created_by=editor)
        c = APIClient()
        c.force_authenticate(editor)
        row = c.get("/api/admin/release-record/").json()["published"][0]
        for key in ("published_at", "built_at", "last_requested_at"):
            self.assertEqual(row[key][:10], "2026-12-10", key)
        self.assertEqual(row["corrections"][0]["date"], "2026-12-10")
        self.assertEqual(APIClient().get("/api/release-record/").json()["results"][0]["published_at"][:10],
                         "2026-12-10")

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
