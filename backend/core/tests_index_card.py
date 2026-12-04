"""The "What moved the JMI" card (core/index_card.py, 2026-12-04)."""

from datetime import date, datetime
from decimal import Decimal

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core.index_card import DISCLAIMER, _notes, card_data, pick_note, signed

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
D1, D2 = date(2026, 11, 27), date(2026, 12, 4)


def _card(**kw):
    base = {
        "members": 118, "change_points": 22.4, "change_points_exact": 22.41, "explained_points": 22.3,
        "change_pct": 2.11, "metal": "Gold", "metal_change_pct": 1.4,
        "rows": [{"points": 6.8}, {"points": 4.1}, {"points": -3.2}],
        "breadth": {"up": 70, "down": 40, "flat": 6, "no_close": 2},
    }
    return {**base, **kw}


class NoteTests(SimpleTestCase):
    def test_signed(self):
        self.assertEqual([signed(2.14), signed(-2.15), signed(0), signed(-0.04)],
                         ["+2.1", "−2.1", "0.0", "0.0"])
        self.assertEqual(signed(7.504, 2), "+7.50")

    def test_the_three_notes_of_the_doc(self):
        notes = {n["key"]: n["text"] for n in _notes(_card(), clean=True)}
        self.assertEqual(notes, {
            # 6.8 + 4.1 - 3.2, the figures as printed.
            "three_of": "Three of 118 members: 7.7 of the 22.4 points.",
            "index_vs_metal": "The index moved +2.1%. Gold moved +1.4%. The arithmetic is above.",
            "breadth": "70 members up, 40 down, 6 unchanged, 2 with no close on file.",
        })

    def test_a_falling_week_prints_the_same_template(self):
        card = _card(change_points=-10.0, change_points_exact=-10.0, explained_points=-10.0, change_pct=-1.6,
                     metal_change_pct=-0.2, rows=[{"points": -4.0}, {"points": -3.0}, {"points": 1.5}])
        notes = {n["key"]: n["text"] for n in _notes(card, clean=True)}
        self.assertEqual(notes["three_of"], "Three of 118 members: 5.5 of the 10.0 points.")
        self.assertEqual(notes["index_vs_metal"],
                         "The index moved −1.6%. Gold moved −0.2%. The arithmetic is above.")

    def test_three_of_needs_three_rows_one_direction_and_no_more_than_the_change(self):
        def keys(**kw):
            return [n["key"] for n in _notes(_card(metal_change_pct=None, breadth=None, **kw), clean=True)]

        self.assertEqual(keys(), ["three_of"])
        self.assertEqual(keys(rows=[{"points": 6.8}, {"points": 4.1}]), [])
        # The three net out against the index's direction.
        self.assertEqual(keys(rows=[{"points": -6.8}, {"points": -4.1}, {"points": 3.2}]), [])
        # The three added more than the index gained: "30.1 of the 22.4" would read wrong.
        self.assertEqual(keys(rows=[{"points": 16.8}, {"points": 9.1}, {"points": 4.2}]), [])
        # A divisor event in the window: the change is not the members' sum.
        self.assertEqual(keys(explained_points=20.0), [])
        self.assertEqual(keys(change_points=0.0, change_points_exact=0.0, explained_points=0.0), [])

    def test_breadth_drops_its_empty_parts_and_needs_clean_members(self):
        card = _card(breadth={"up": 9, "down": 4, "flat": 0, "no_close": 0})
        texts = [n["text"] for n in _notes(card, clean=True) if n["key"] == "breadth"]
        self.assertEqual(texts, ["9 members up, 4 down."])
        self.assertNotIn("breadth", [n["key"] for n in _notes(card, clean=False)])
        self.assertNotIn("breadth", [n["key"] for n in _notes(_card(breadth=None), clean=True)])

    def test_the_pick_is_the_same_for_a_close_and_none_without_notes(self):
        notes = _notes(_card(), clean=True)
        first = pick_note(notes, "jmi", "2026-12-04")
        self.assertIn(first, notes)
        self.assertEqual([pick_note(notes, "jmi", "2026-12-04") for _ in range(3)], [first] * 3)
        self.assertIsNone(pick_note([], "jmi", "2026-12-04"))
        # Over a run of closes every eligible note gets a turn.
        seen = {pick_note(notes, "jmi", f"2026-12-{d:02d}")["key"] for d in range(1, 29)}
        self.assertEqual(seen, {"three_of", "index_vs_metal", "breadth"})


@override_settings(CACHES=LOCMEM)
class CardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from core.models import Company, IndexConstituent, IndexDefinition, IndexValue, StockPrice
        from core.models.indexes import ensure_definitions
        ensure_definitions()
        cls.master = IndexDefinition.objects.get(code="jmi")
        IndexDefinition.objects.filter(pk=cls.master.pk).update(is_published=True)
        # 2,400,000 of market value over a divisor of 2,000: level 1,200.
        # A +50.0 points, B -25.0, C +20.0, D +2.5, E unchanged: 1,247.5.
        spec = (("A Corp", "AAA", 1_000_000, "1.00", "1.10"), ("B Corp", "BBB", 500_000, "2.00", "1.90"),
                ("C Corp", "CCC", 200_000, "1.00", "1.20"), ("D Corp", "DDD", 100_000, "1.00", "1.05"),
                ("E Corp", "EEE", 100_000, "1.00", "1.00"))
        cls.co = {}
        for name, ticker, shares, p1, p2 in spec:
            c = Company.objects.create(name=name, status="public", exchange="tsxv", ticker_symbol=ticker,
                                       is_active=True)
            cls.co[ticker] = c
            IndexConstituent.objects.create(index=cls.master, company=c, effective_from=date(2026, 10, 1),
                                            shares=shares, weighting="cap")
            StockPrice.objects.create(company=c, date=D1, close_price=Decimal(p1), volume=1000)
            StockPrice.objects.create(company=c, date=D2, close_price=Decimal(p2), volume=1000)
        for d, level in ((D1, "1200"), (D2, "1247.5")):
            IndexValue.objects.create(index=cls.master, date=d, level=Decimal(level),
                                      divisor=Decimal("2000"), divisor_after=Decimal("2000"))

    def _gold(self, day, price):
        from core.models import MetalPrice
        MetalPrice.objects.create(metal="XAU", bid_price=Decimal(price), ask_price=Decimal(price),
                                  scraped_at=timezone.make_aware(datetime(day.year, day.month, day.day, 16)))

    def test_the_card_as_the_database_has_it(self):
        self._gold(D1, "2000")
        self._gold(D2, "2100")
        card = card_data("jmi")
        self.assertEqual((card["title"], card["label"], card["from"], card["to"]),
                         ("What moved the JMI", "JMI", "2026-11-27", "2026-12-04"))
        self.assertEqual((card["level"], card["change_points"], card["members"]), (1247.5, 47.5, 5))
        self.assertAlmostEqual(card["change_pct"], 3.96)
        self.assertEqual((card["metal"], card["metal_change_pct"]), ("Gold", 5.0))
        # By absolute points, whichever way each moved.
        self.assertEqual([(r["ticker"], r["points"], r["ret_pct"]) for r in card["rows"]],
                         [("AAA", 50.0, 10.0), ("BBB", -25.0, -5.0), ("CCC", 20.0, 20.0)])
        self.assertEqual(card["breadth"], {"up": 3, "down": 1, "flat": 1, "no_close": 0})
        self.assertEqual(card["footnotes"], [])
        self.assertEqual(card["disclaimer"], DISCLAIMER)
        self.assertIn(card["note"]["text"], {
            "Three of 5 members: 45.0 of the 47.5 points.",
            "The index moved +4.0%. Gold moved +5.0%. The arithmetic is above.",
            "3 members up, 1 down, 1 unchanged.",
        })

    def test_a_held_member_is_left_out_of_the_three_and_named(self):
        from core.models import IndexConstituent
        IndexConstituent.objects.filter(index=self.master, company=self.co["AAA"]).update(
            held_price=Decimal("1.00"), held_since=date(2026, 12, 5))
        card = card_data("jmi")
        self.assertEqual([r["ticker"] for r in card["rows"]], ["BBB", "CCC", "DDD"])
        self.assertEqual(card["footnotes"],
                         ["AAA: priced at a held close under review, so it is left out of the three."])
        # Its close is not to be counted up or down either.
        self.assertNotEqual((card["note"] or {}).get("key"), "breadth")

    def test_a_restated_member_is_left_out_only_when_it_would_have_been_one(self):
        from core.models import IndexEvent
        IndexEvent.objects.create(index=self.master, date=date(2026, 12, 2), kind="share_change",
                                  detail={"company_id": self.co["BBB"].id, "name": "B Corp"})
        card = card_data("jmi")
        self.assertEqual([r["ticker"] for r in card["rows"]], ["AAA", "CCC", "DDD"])
        self.assertEqual(card["footnotes"], [
            "BBB: count or prices restated in the window, so its points are approximate; "
            "left out of the three."])
        # A restatement before the window opened is no reason, nor one of a
        # member that would not have been among the three.
        IndexEvent.objects.all().delete()
        IndexEvent.objects.create(index=self.master, date=D1, kind="share_change",
                                  detail={"company_id": self.co["BBB"].id})
        IndexEvent.objects.create(index=self.master, date=date(2026, 12, 2), kind="correction",
                                  detail={"company_id": self.co["EEE"].id})
        card = card_data("jmi")
        self.assertEqual([r["ticker"] for r in card["rows"]], ["AAA", "BBB", "CCC"])
        self.assertEqual(card["footnotes"], [])

    def test_a_member_with_no_close_in_the_window_is_counted_so(self):
        from core.models import Company, IndexConstituent, StockPrice
        f = Company.objects.create(name="F Corp", status="public", exchange="tsxv", ticker_symbol="FFF",
                                   is_active=True)
        IndexConstituent.objects.create(index=self.master, company=f, effective_from=date(2026, 10, 1),
                                        shares=100_000, weighting="cap")
        StockPrice.objects.create(company=f, date=date(2026, 11, 20), close_price=Decimal("1.00"), volume=10)
        card = card_data("jmi")
        self.assertEqual(card["members"], 6)
        self.assertEqual(card["breadth"], {"up": 3, "down": 1, "flat": 1, "no_close": 1})

    def test_a_divisor_change_in_the_window_is_said(self):
        from core.models import IndexValue
        IndexValue.objects.filter(index=self.master, date=D2).update(level=Decimal("1250.5"))
        card = card_data("jmi")
        self.assertEqual(card["change_points"], 50.5)
        self.assertEqual(card["footnotes"], [
            "About +3.0 of the points are not any member's move: a divisor change or a share count "
            "restated since."])
        self.assertNotEqual((card["note"] or {}).get("key"), "three_of")

    def test_a_carried_day_gets_no_card_of_its_own(self):
        from core.models import IndexValue, StockPrice
        d3 = date(2026, 12, 7)
        IndexValue.objects.create(index=self.master, date=d3, level=Decimal("1300"), status="carried",
                                  divisor=Decimal("2000"), divisor_after=Decimal("2000"))
        StockPrice.objects.create(company=self.co["AAA"], date=d3, close_price=Decimal("1.50"), volume=10)
        card = card_data("jmi")
        self.assertEqual((card["to"], card["level"]), ("2026-12-04", 1247.5))
        IndexValue.objects.filter(index=self.master).update(status="held")
        self.assertEqual(card_data("jmi")["reason"], "no_value")

    def test_no_card_without_a_week_a_public_index_or_open_members(self):
        from core.models import IndexConstituent, IndexDefinition, IndexValue
        IndexValue.objects.filter(index=self.master, date=D1).delete()
        self.assertEqual(card_data("jmi")["reason"], "no_week")
        IndexConstituent.objects.filter(index=self.master).update(effective_to=date(2026, 12, 4))
        self.assertEqual(card_data("jmi")["reason"], "not_calculated")
        IndexDefinition.objects.filter(pk=self.master.pk).update(is_published=False)
        self.assertEqual(card_data("jmi")["reason"], "no_index")

    def test_endpoint(self):
        from core.models import IndexDefinition
        cache.clear()
        r = APIClient().get("/api/indexes/jmi/moved/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual([row["ticker"] for row in r.json()["rows"]], ["AAA", "BBB", "CCC"])
        IndexDefinition.objects.filter(pk=self.master.pk).update(is_published=False)
        self.assertEqual(APIClient().get("/api/indexes/jmi/moved/").status_code, 404)
