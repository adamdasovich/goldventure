"""LIFE rounds on file for the LIFE guide (core/life_stats.py, 2026-12-09)."""

from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core import life_stats

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
TODAY = date(2026, 12, 9)


def _company(name="Northern Bluff Resources", ticker="NBX", exchange="tsxv"):
    from core.models import Company
    return Company.objects.create(name=name, status="public", exchange=exchange, ticker_symbol=ticker,
                                  is_active=True)


def _round(company, announced, closed, classes, is_life=True, status="closed", **kw):
    """A round with one FinancingStructure per (kind, price, count)."""
    from core.models import Financing, FinancingStructure
    total = sum(Decimal(str(p)) * n for _k, p, n in classes)
    values = dict(company=company, financing_type="private_placement", status=status,
                  is_closed=status == "closed", is_life=is_life, announced_date=announced,
                  closing_date=closed, amount_raised_usd=total,
                  press_release_url=f"https://nbx.test/news/{announced.isoformat()}")
    values.update(kw)
    f = Financing.objects.create(**values)
    for i, (kind, price, count) in enumerate(classes):
        FinancingStructure.objects.create(financing=f, kind=kind, price=Decimal(str(price)), securities_count=count,
                                          amount=Decimal(str(price)) * count, sort_order=i)
    return f


class LifeSummaryTests(TestCase):
    def setUp(self):
        self.co = _company()
        self.cse = _company("Kestrel Ridge Mining", "KRM", "cse")

    def test_counts_sizes_classes_and_days(self):
        # Three LIFE rounds closed in the window: 20, 30 and 50 days after
        # their announcement; one more recorded from its closing release.
        _round(self.co, date(2026, 11, 1), date(2026, 11, 21), [("wc_units", "0.20", 10_000)])           # 2,000
        _round(self.co, date(2026, 9, 1), date(2026, 10, 1), [("wc_shares", "0.50", 8_000),
                                                             ("ft_shares", "0.60", 10_000)])            # 10,000
        _round(self.cse, date(2026, 6, 1), date(2026, 7, 21), [("ft_units", "0.40", 10_000)])            # 4,000
        _round(self.co, date(2026, 3, 2), date(2026, 3, 2), [("wc_units", "0.10", 10_000)])              # 1,000
        # A placement that is not LIFE: an equity round, not a LIFE round.
        _round(self.co, date(2026, 4, 1), date(2026, 4, 20), [("wc_units", "0.20", 10_000)], is_life=False)
        s = life_stats.summary(TODAY)
        self.assertEqual(s["equity_rounds"], 5)
        self.assertEqual(s["life_rounds"], 4)
        self.assertEqual(s["life_share_pct"], 80.0)
        self.assertEqual(s["life_dollars"], 2_000 + 10_000 + 4_000 + 1_000)
        self.assertEqual(s["median_amount"], 3_000)
        self.assertEqual(s["largest_amount"], 10_000)
        self.assertEqual(s["with_units"], 3)
        self.assertEqual(s["with_flow_through"], 2)
        # The round announced and closed on one day is not timed.
        self.assertEqual(s["timed_rounds"], 3)
        self.assertEqual(s["days_to_close_median"], 30)
        self.assertEqual(s["closed_within_limit"], 2)
        self.assertEqual(s["by_exchange"], {"tsxv": 3, "cse": 1})
        self.assertEqual([r["closing_date"] for r in s["recent"]],
                         ["2026-11-21", "2026-10-01", "2026-07-21", "2026-03-02"])
        first = s["recent"][0]
        self.assertEqual((first["kind"], first["price"], first["units"], first["flow_through"]),
                         ("wc_units", 0.20, True, False))
        self.assertEqual(first["company"]["ticker"], "NBX")
        second = s["recent"][1]
        self.assertEqual((second["kind"], second["units"], second["flow_through"]), ("wc_shares", False, True))

    def test_window_deleted_and_debt_left_out(self):
        _round(self.co, date(2025, 11, 1), date(2025, 12, 9), [("wc_units", "0.20", 1000)])   # a year and a day
        _round(self.co, date(2025, 11, 1), date(2025, 12, 10), [("wc_units", "0.20", 1000)])  # in
        _round(self.co, date(2026, 12, 1), date(2026, 12, 10), [("wc_units", "0.20", 1000)])  # after today
        _round(self.co, date(2026, 3, 1), date(2026, 3, 20), [("wc_units", "0.20", 1000)], is_deleted=True)
        _round(self.co, date(2026, 3, 1), date(2026, 3, 20), [("wc_units", "0.20", 1000)],
               financing_type="debt")
        s = life_stats.summary(TODAY)
        self.assertEqual(s["life_rounds"], 1)
        self.assertEqual(s["since"], "2025-12-10")

    def test_open_rounds_are_recent_and_not_cancelled(self):
        _round(self.co, date(2026, 12, 1), None, [("wc_units", "0.20", 1000)], status="announced")
        _round(self.cse, date(2026, 11, 20), date(2026, 12, 20), [("wc_units", "0.30", 1000)], status="closing")
        # Announced 70 days ago and never closed on file: past the 45 days
        # the exemption allows, so not an offer still standing.
        _round(self.co, date(2026, 9, 30), None, [("wc_units", "0.20", 1000)], status="announced")
        _round(self.co, date(2026, 12, 2), None, [("wc_units", "0.20", 1000)], status="cancelled")
        _round(self.co, date(2026, 12, 3), None, [("wc_units", "0.20", 1000)], status="announced", is_life=False)
        s = life_stats.summary(TODAY)
        self.assertEqual(s["open_count"], 2)
        self.assertEqual([r["announced_date"] for r in s["open"]], ["2026-12-01", "2026-11-20"])
        self.assertEqual(s["life_rounds"], 0)
        self.assertIsNone(s["median_amount"])
        self.assertIsNone(s["days_to_close_median"])
        self.assertIsNone(s["life_share_pct"])

    @override_settings(CACHES=LOCMEM)
    def test_endpoint_is_public(self):
        cache.clear()
        _round(self.co, date(2026, 11, 1), date(2026, 11, 21), [("wc_units", "0.20", 10_000)])
        r = APIClient().get("/api/financing-stats/life/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["life_rounds"], 1)
