"""Flow-through rounds on file for the flow-through guide (core/flow_through_stats.py, 2026-12-09)."""

from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core import flow_through_stats as fts

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
TODAY = date(2026, 12, 9)


def _company(name="Northern Bluff Resources", ticker="NBX"):
    from core.models import Company
    return Company.objects.create(name=name, status="public", exchange="tsxv", ticker_symbol=ticker,
                                  is_active=True)


def _round(company, closed, classes, financing_type="private_placement", **kw):
    """A closed round with one FinancingStructure per (kind, price, count)."""
    from core.models import Financing, FinancingStructure
    total = sum(Decimal(str(p)) * n for _k, p, n in classes)
    values = dict(company=company, financing_type=financing_type, status="closed", is_closed=True,
                  announced_date=closed, closing_date=closed, amount_raised_usd=total,
                  press_release_url=f"https://nbx.test/news/{closed.isoformat()}")
    values.update(kw)
    f = Financing.objects.create(**values)
    for i, (kind, price, count) in enumerate(classes):
        FinancingStructure.objects.create(financing=f, kind=kind, price=Decimal(str(price)), securities_count=count,
                                          amount=Decimal(str(price)) * count, sort_order=i)
    return f


class FlowThroughSummaryTests(TestCase):
    def setUp(self):
        self.co = _company()

    def test_counts_premium_and_year_end(self):
        # Like-for-like pairs: 0.30 / 0.25 = 20%, 0.12 / 0.10 = 20%, 0.50 / 0.40 = 25%.
        _round(self.co, date(2026, 12, 1), [("ft_shares", "0.30", 1000), ("wc_shares", "0.25", 1000)])
        _round(self.co, date(2026, 11, 20), [("ft_units", "0.12", 1000), ("wc_units", "0.10", 1000)])
        _round(self.co, date(2026, 6, 2), [("ft_shares", "0.50", 1000), ("wc_shares", "0.40", 1000)])
        # A flow-through share beside a hard-dollar unit: no premium counted.
        _round(self.co, date(2026, 5, 2), [("ft_shares", "0.30", 1000), ("wc_units", "0.20", 1000)])
        # A hard-dollar round alone: counted among equity rounds only.
        _round(self.co, date(2026, 4, 2), [("wc_units", "0.20", 1000)])
        s = fts.summary(TODAY)
        self.assertEqual(s["equity_rounds"], 5)
        self.assertEqual(s["flow_through_rounds"], 4)
        self.assertEqual(s["flow_through_share_pct"], 80.0)
        self.assertEqual(s["flow_through_dollars"], 300 + 120 + 500 + 300)
        self.assertEqual(s["premium_pairs"], 3)
        self.assertEqual(s["premium_median_pct"], 20.0)
        self.assertEqual(s["closed_nov_dec"], 2)
        self.assertEqual(s["closed_nov_dec_pct"], 50.0)
        self.assertEqual([r["closing_date"] for r in s["recent"]],
                         ["2026-12-01", "2026-11-20", "2026-06-02", "2026-05-02"])
        first = s["recent"][0]
        self.assertEqual(first["premium_pct"], 20.0)
        self.assertEqual(first["ft_price"], 0.30)
        self.assertEqual(first["hard_dollar_price"], 0.25)
        self.assertEqual(first["company"]["ticker"], "NBX")
        mixed = s["recent"][3]
        self.assertIsNone(mixed["premium_pct"])
        self.assertIsNone(mixed["hard_dollar_price"])

    def test_window_deleted_and_non_equity_left_out(self):
        _round(self.co, date(2025, 12, 9), [("ft_shares", "0.30", 1000)])  # a year and a day: out
        _round(self.co, date(2025, 12, 10), [("ft_shares", "0.30", 1000)])  # in
        _round(self.co, date(2026, 12, 10), [("ft_shares", "0.30", 1000)])  # after today: out
        _round(self.co, date(2026, 3, 1), [("ft_shares", "0.30", 1000)], is_deleted=True)
        _round(self.co, date(2026, 3, 1), [("ft_shares", "0.30", 1000)], financing_type="debt")
        s = fts.summary(TODAY)
        self.assertEqual(s["equity_rounds"], 1)
        self.assertEqual(s["flow_through_rounds"], 1)
        self.assertEqual(s["since"], "2025-12-10")
        self.assertIsNone(s["premium_median_pct"])
        self.assertIsNone(s["premium_quartiles_pct"])

    def test_second_series_counted_in_dollars(self):
        _round(self.co, date(2026, 10, 1),
               [("wc_shares", "0.80", 1000), ("ft_shares", "1.00", 1000), ("ft_shares_s2", "1.20", 500)])
        s = fts.summary(TODAY)
        self.assertEqual(s["flow_through_dollars"], 1000 + 600)
        self.assertEqual(s["recent"][0]["ft_series"], 2)
        self.assertEqual(s["recent"][0]["premium_pct"], 25.0)

    @override_settings(CACHES=LOCMEM)
    def test_endpoint_is_public(self):
        cache.clear()
        _round(self.co, date(2026, 12, 1), [("ft_shares", "0.30", 1000), ("wc_shares", "0.25", 1000)])
        r = APIClient().get("/api/financing-stats/flow-through/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("flow_through_rounds", r.json())
