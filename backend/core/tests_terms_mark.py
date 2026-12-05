"""The Unimpressed mark (core/terms_mark.py, 2026-12-05)."""

from datetime import date, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core import terms_mark as tm

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
TODAY = date(2026, 12, 5)
FULL = {"warrants_per_unit": Decimal("1"), "warrant_strike_price": Decimal("0.40"),
        "warrant_expiry_date": date(2029, 5, 5)}


def _company(**kw):
    from core.models import Company
    values = dict(name="Northern Bluff Resources", status="public", exchange="tsxv", ticker_symbol="NBX",
                  is_active=True, shares_outstanding=100_000_000, shares_outstanding_source="tmx",
                  shares_outstanding_as_of=date(2026, 12, 5))
    values.update(kw)
    return Company.objects.create(**values)


def _round(company, announced, closed, classes, amount=None, url="https://nbx.test/news/r", **kw):
    """A round with one FinancingStructure per (kind, price, count, extra)."""
    from core.models import Financing, FinancingStructure
    total = amount if amount is not None else sum(Decimal(str(p)) * n for _k, p, n, _e in classes)
    values = dict(company=company, financing_type="private_placement",
                  status="closed" if closed else "announced", is_closed=bool(closed),
                  announced_date=announced, closing_date=closed, amount_raised_usd=Decimal(str(total)),
                  press_release_url=url)
    values.update(kw)
    f = Financing.objects.create(**values)
    for i, (kind, price, count, extra) in enumerate(classes):
        FinancingStructure.objects.create(financing=f, kind=kind, price=Decimal(str(price)), securities_count=count,
                                          amount=Decimal(str(price)) * count, sort_order=i, **extra)
    f.sync_legacy_columns()
    return f


def _close(company, day, price):
    from core.models import StockPrice
    StockPrice.objects.create(company=company, date=day, close_price=Decimal(str(price)), volume=1000)


def _marks():
    return tm.compute(today=TODAY)


@override_settings(CACHES=LOCMEM)
class DiscountTests(TestCase):
    def setUp(self):
        self.c = _company()
        _close(self.c, date(2026, 4, 13), "0.37")

    def _discount(self, fin):
        rounds = tm._rounds()
        fin = next(r for r in rounds if r.id == fin.id)
        hd = min((s.price for s in fin.structures.all() if s.kind in tm.HARD_DOLLAR), default=None)
        closes = tm._closes_before(rounds)
        return tm.discount_trigger(fin, fin.company.exchange, hd, closes.get(fin.id), False)

    def test_a_placement_at_the_bands_maximum_fires_with_its_figures(self):
        f = _round(self.c, date(2026, 4, 14), date(2026, 5, 5), [("wc_units", "0.28", 10_000_000, {})])
        t = self._discount(f)
        self.assertEqual(t["text"], "Priced at the maximum discount.")
        self.assertEqual(t["detail"], (
            "C$0.28 against C$0.37, the close of April 13, 2026, the last on file before the round was "
            "announced on April 14, 2026: 24.3% under. TSX Venture allows at most 25% under a close of "
            "C$0.50 or less (Policy 1.1)."))

    def test_not_read_where_the_rule_or_the_dates_do_not_hold(self):
        cases = {
            "a bought deal": dict(financing_type="bought_deal"),
            "announced on its closing day (the closing release)": dict(closed=date(2026, 4, 14)),
        }
        for label, kw in cases.items():
            closed = kw.pop("closed", date(2026, 5, 5))
            f = _round(self.c, date(2026, 4, 14), closed, [("wc_units", "0.28", 10_000_000, {})], **kw)
            self.assertIsNone(self._discount(f), label)
        f = _round(self.c, date(2026, 4, 14), date(2026, 5, 5), [("ft_shares", "0.28", 10_000_000, {})])
        self.assertIsNone(self._discount(f), "flow-through only: no hard-dollar price")
        f = _round(self.c, date(2026, 4, 14), date(2026, 5, 5), [("wc_units", "0.30", 10_000_000, {})])
        self.assertIsNone(self._discount(f), "18.9% under: not the maximum")
        f = _round(self.c, date(2026, 4, 14), date(2026, 5, 5), [("wc_units", "0.25", 10_000_000, {})])
        self.assertIsNone(self._discount(f), "32% under: past the maximum, not the close the exchange used")

    def test_rounded_up_to_the_cent_still_counts_and_other_exchanges_are_not_read(self):
        f = _round(self.c, date(2026, 4, 14), None, [("wc_units", "0.2780", 10_000_000, {})])
        self.assertIsNotNone(self._discount(f), "open round, the floor 0.2775 rounded up")
        tsx = _company(name="Senior Co", ticker_symbol="SNR", exchange="tsx")
        _close(tsx, date(2026, 4, 13), "0.37")
        f = _round(tsx, date(2026, 4, 14), date(2026, 5, 5), [("wc_units", "0.28", 10_000_000, {})])
        self.assertIsNone(self._discount(f), "TSX listing")
        cse = _company(name="Cse Co", ticker_symbol="CSEC", exchange="cse")
        _close(cse, date(2026, 4, 13), "0.37")
        f = _round(cse, date(2026, 4, 14), date(2026, 5, 5), [("wc_units", "0.28", 10_000_000, {})])
        self.assertIn("The CSE allows at most 25%", self._discount(f)["detail"])

    def test_the_c005_minimum_is_the_floor_not_the_maximum_discount(self):
        low = _company(name="Penny Co", ticker_symbol="PNY")
        _close(low, date(2026, 4, 13), "0.06")
        f = _round(low, date(2026, 4, 14), date(2026, 5, 5), [("wc_units", "0.05", 10_000_000, {})])
        self.assertIsNone(self._discount(f))
        self.assertEqual(tm.max_discount(Decimal("0.50")), Decimal("0.25"))
        self.assertEqual(tm.max_discount(Decimal("0.51")), Decimal("0.20"))
        self.assertEqual(tm.max_discount(Decimal("2.00")), Decimal("0.20"))
        self.assertEqual(tm.max_discount(Decimal("2.01")), Decimal("0.15"))


@override_settings(CACHES=LOCMEM)
class WarrantTests(TestCase):
    def test_a_full_warrant_under_25_percent_fires_and_25_percent_does_not(self):
        c = _company()
        f = _round(c, date(2026, 7, 30), date(2026, 7, 30), [("wc_units", "0.125", 32_006_000, {
            **FULL, "warrant_strike_price": Decimal("0.155")})])
        t = tm.warrant_trigger(f)
        self.assertEqual((t["text"], t["detail"]), ("Full warrant at 24% over the unit price.",
                                                    "Each C$0.125 unit carries one warrant at C$0.155."))
        f = _round(c, date(2026, 7, 30), date(2026, 7, 30), [("wc_units", "0.12", 1_000_000, {
            **FULL, "warrant_strike_price": Decimal("0.15")})])
        self.assertIsNone(tm.warrant_trigger(f), "exactly 25%")
        f = _round(c, date(2026, 7, 30), date(2026, 7, 30), [("wc_units", "0.12", 1_000_000, {
            **FULL, "warrants_per_unit": Decimal("0.5"), "warrant_strike_price": Decimal("0.13")})])
        self.assertIsNone(tm.warrant_trigger(f), "half a warrant")
        f = _round(c, date(2026, 7, 30), date(2026, 7, 30), [("wc_units", "0.14", 1_000_000, {
            **FULL, "warrant_strike_price": Decimal("0.02")})])
        self.assertIsNone(tm.warrant_trigger(f), "a strike under the unit price reads as an error")

    def test_a_flow_through_unit_is_measured_on_the_hard_dollar_price_beside_it(self):
        c = _company()
        f = _round(c, date(2026, 7, 30), date(2026, 7, 30), [
            ("wc_units", "0.14", 1_000_000, {**FULL, "warrant_strike_price": Decimal("0.20")}),
            ("ft_units", "0.16", 1_000_000, {**FULL, "warrant_strike_price": Decimal("0.16")})])
        t = tm.warrant_trigger(f)
        self.assertEqual(t["text"], "Full warrant at 14.3% over the unit price.")
        self.assertIn("flow-through unit carries one warrant at C$0.16, measured on the C$0.14 hard-dollar", t["detail"])
        alone = _round(c, date(2026, 7, 30), date(2026, 7, 30), [
            ("ft_units", "0.16", 1_000_000, {**FULL, "warrant_strike_price": Decimal("0.17")})])
        self.assertIsNone(tm.warrant_trigger(alone), "no hard-dollar class to measure on")


@override_settings(CACHES=LOCMEM)
class RaiseTests(TestCase):
    def test_the_third_raise_in_12_months_counts_concurrent_rounds_once(self):
        c = _company()
        a = _round(c, date(2025, 11, 12), date(2025, 11, 12), [("wc_shares", "0.10", 1_000_000, {})],
                   url="https://nbx.test/a")
        _round(c, date(2025, 11, 15), date(2025, 11, 15), [("ft_shares", "0.12", 1_000_000, {})])
        _round(c, date(2025, 12, 4), date(2025, 12, 4), [("wc_shares", "0.10", 1_000_000, {})])
        b = _round(c, date(2026, 2, 4), date(2026, 4, 14), [("wc_shares", "0.10", 1_000_000, {})],
                   url="https://nbx.test/b")
        f = _round(c, date(2026, 4, 14), date(2026, 5, 5), [("wc_shares", "0.10", 1_000_000, {})])
        rounds = tm._rounds()
        mine = [r for r in rounds if r.company_id == c.id]
        fin = next(r for r in mine if r.id == f.id)
        raises = tm.raises_before(mine, fin)
        self.assertEqual([[r.id for r in g] for g in raises][0][0], a.id)
        # 2025-12-04 is inside 365 days of 2026-04-14 too: four raises, the
        # 2025-11-12 / 2025-11-15 pair counted once.
        self.assertEqual(len(raises), 4)
        t = tm.raises_trigger(fin, raises, tm._release_of_factory(), TODAY)
        self.assertEqual(t["text"], "Fourth raise in 12 months.")
        self.assertTrue(t["detail"].endswith("and April 14, 2026 (this one)."))
        self.assertIn({"label": "Release, Feb 4", "url": "https://nbx.test/b"}, t["links"])
        self.assertIn({"label": "Release, Nov 12, 2025", "url": "https://nbx.test/a"}, t["links"])

    def test_two_raises_are_not_a_trigger(self):
        c = _company()
        _round(c, date(2026, 1, 1), date(2026, 1, 1), [("wc_shares", "0.10", 1_000_000, {})])
        f = _round(c, date(2026, 4, 14), date(2026, 5, 5), [("wc_shares", "0.10", 1_000_000, {})])
        rounds = [r for r in tm._rounds() if r.company_id == c.id]
        fin = next(r for r in rounds if r.id == f.id)
        self.assertIsNone(tm.raises_trigger(fin, tm.raises_before(rounds, fin), tm._release_of_factory(), TODAY))


@override_settings(CACHES=LOCMEM)
class MarkTests(TestCase):
    def _marked_company(self, **kw):
        """Three raises in 12 months and the last adds 40% to the count before it."""
        c = _company(**kw)
        _round(c, date(2025, 10, 1), date(2025, 10, 1), [("wc_shares", "0.10", 2_000_000, {})])
        _round(c, date(2026, 1, 15), date(2026, 1, 20), [("wc_shares", "0.10", 2_000_000, {})])
        f = _round(c, date(2026, 6, 1), date(2026, 6, 30), [("wc_shares", "0.10", 28_571_429, {})])
        return c, f

    def test_two_triggers_make_a_mark_with_the_label_the_facts_and_the_release(self):
        c, f = self._marked_company()
        m = _marks()[f.id]
        self.assertEqual(m["label"], "Socrates has read these terms before.")
        self.assertEqual(m["round"], "Northern Bluff Resources: Private placement, announced June 1, 2026, "
                                     "closed June 30, 2026")
        self.assertEqual([t["key"] for t in m["triggers"]], ["raises", "count"])
        count = m["triggers"][1]
        self.assertEqual(count["text"], "Adds 40% or more to the share count.")
        self.assertEqual(count["detail"], (
            "28,571,429 shares issued, against at most 71,428,571 before the round: the latest count, "
            "100,000,000 (TMX, December 2026), less the 28,571,429 issued by this round."))
        self.assertEqual(m["release"], {"url": "https://nbx.test/news/r", "date": "2026-06-01",
                                        "text": "Release, Jun 1"})
        self.assertEqual(m["tooltip"], "Socrates has read these terms before. Third raise in 12 months. "
                                       "Adds 40% or more to the share count. [Release, Jun 1]")
        self.assertTrue(any("same triggers apply to every company" in line for line in m["method"]))

    def test_one_trigger_no_release_or_counts_that_disagree_make_no_mark(self):
        c = _company()
        f = _round(c, date(2026, 6, 1), date(2026, 6, 30), [("wc_shares", "0.10", 28_571_429, {})])
        self.assertIsNone(_marks()[f.id], "the count trigger alone")
        c2, f2 = self._marked_company(name="No Release Co", ticker_symbol="NRC")
        f2.press_release_url = ""
        f2.save(update_fields=["press_release_url"])
        self.assertIsNone(_marks()[f2.id], "no release behind it")
        c3, f3 = self._marked_company(name="Bad Count Co", ticker_symbol="BCC")
        f3.structures.update(securities_count=285_714_290)
        self.assertIsNone(_marks()[f3.id], "count ten times amount over price")

    def test_the_count_is_not_read_within_30_days_of_the_exchanges_count(self):
        c, f = self._marked_company(shares_outstanding_as_of=date(2026, 7, 20))
        self.assertIsNone(_marks()[f.id], "closed 20 days before the count's date")
        c.shares_outstanding_as_of = date(2026, 7, 31)
        c.save(update_fields=["shares_outstanding_as_of"])
        self.assertIsNotNone(_marks()[f.id])
        c.shares_outstanding_as_of = None
        c.save(update_fields=["shares_outstanding_as_of"])
        self.assertIsNone(_marks()[f.id], "no date on the count")

    def test_a_consolidation_a_release_names_and_no_record_holds_stops_the_count(self):
        from core.models import NewsRelease
        c, f = self._marked_company()
        NewsRelease.objects.create(company=c, title="NBX Announces Share Consolidation", url="https://nbx.test/c",
                                   release_date=date(2026, 8, 1))
        self.assertIsNone(_marks()[f.id])

    def test_a_paid_company_is_read_like_any_other(self):
        from core.models import CoreShackFeature
        c, f = self._marked_company()
        CoreShackFeature.objects.create(company=c, headline="Drilling at Bluff", pitch="Three rigs turning.",
                                        start_date=date(2026, 12, 1), end_date=date(2026, 12, 7))
        self.assertIsNotNone(_marks()[f.id])


@override_settings(CACHES=LOCMEM)
class StoreTests(TestCase):
    def setUp(self):
        cache.clear()
        self.c = _company()
        _round(self.c, date(2025, 10, 1), date(2025, 10, 1), [("wc_shares", "0.10", 2_000_000, {})])
        _round(self.c, date(2026, 1, 15), date(2026, 1, 20), [("wc_shares", "0.10", 2_000_000, {})])
        self.f = _round(self.c, date(2026, 6, 1), date(2026, 6, 30), [("wc_shares", "0.10", 28_571_429, {})])

    def test_refresh_stores_serves_keeps_its_first_day_and_clears_a_deleted_round(self):
        from core.models import Financing
        counts = tm.refresh(apply=False)
        self.assertEqual((counts["marked"], counts["changed"]), (1, 3))
        self.assertIsNone(Financing.objects.get(id=self.f.id).terms_mark)
        tm.refresh(apply=True)
        f = Financing.objects.get(id=self.f.id)
        self.assertEqual(tm.served(f)["label"], tm.LABEL)
        since = f.terms_mark["since"]
        self.assertEqual(tm.refresh(apply=True)["changed"], 0, "nothing new, nothing written")
        f.terms_mark = dict(f.terms_mark, since="2026-01-01")
        f.save(update_fields=["terms_mark"])
        tm.refresh(apply=True)
        self.assertEqual(Financing.objects.get(id=self.f.id).terms_mark["since"], "2026-01-01")
        self.assertTrue(since)
        f.terms_mark_version = tm.VERSION + 1
        self.assertIsNone(tm.served(f), "another version is not served")
        Financing.objects.get(id=self.f.id).soft_delete()
        self.assertEqual(tm.refresh(apply=True)["cleared"], 1)
        self.assertIsNone(Financing.objects.get(id=self.f.id).terms_mark)

    def test_the_api_serves_the_mark_on_a_full_row_and_never_on_a_locked_one(self):
        from core.serializers import FinancingRowSerializer
        from core.views.open_financings import _full_row
        tm.refresh(apply=True)
        from core.models import Financing
        f = Financing.objects.select_related("company").get(id=self.f.id)
        row = _full_row(f)
        self.assertEqual(row["terms_mark"]["tooltip"][:37], "Socrates has read these terms before.")
        self.assertIsNone(FinancingRowSerializer.locked(row)["terms_mark"])
        res = APIClient().get(f"/api/financings/?company={self.c.id}")
        self.assertEqual(res.status_code, 200)
        rows = res.json()["results"] if isinstance(res.json(), dict) else res.json()
        marked = [r for r in rows if r["terms_mark"]]
        self.assertEqual([r["id"] for r in marked], [self.f.id])

    def test_new_marks_lists_the_marks_first_shown_in_the_period(self):
        tm.refresh(apply=True)
        from core.models import Financing
        listed = tm.new_marks(days=7)
        self.assertEqual([m["financing_id"] for m in listed], [self.f.id])
        f = Financing.objects.get(id=self.f.id)
        f.terms_mark = dict(f.terms_mark, since="2025-01-01")
        f.save(update_fields=["terms_mark"])
        self.assertEqual(tm.new_marks(days=7), [])
        from core.socrates_quality import render_terms_mark_lines
        lines = render_terms_mark_lines(7)
        self.assertIn("Unimpressed marks on financing terms: 1 on file, 0 new in the period", lines[1])
