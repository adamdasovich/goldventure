"""A commodity page's figures (core/commodity_stats.py, 2026-12-09)."""

from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core import commodity_stats as cs

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
TODAY = date(2026, 12, 9)


class CommodityStatsTests(TestCase):
    def setUp(self):
        from core.models import Company, Financing, NewsRelease, Project, ResourceEstimate

        def co(name, exchange, **kw):
            values = dict(name=name, status="public", is_active=True, approval_status="approved",
                          exchange=exchange, ticker_symbol=name[:3].upper())
            values.update(kw)
            return Company.objects.create(**values)

        def pr(company, name, metal):
            return Project.objects.create(company=company, name=name, country="Canada", province_state="Ontario",
                                          project_stage="resource", primary_commodity=metal)

        self.a = co("Alpha Gold", "tsxv")
        self.b = co("Beta Gold", "cse")
        self.c = co("Copper Co", "tsxv")
        self.hidden = co("Hidden Gold", "tsxv", approval_status="pending")
        pa, pb = pr(self.a, "Alpha Mine", "gold"), pr(self.b, "Beta Project", "gold")
        pr(self.c, "Cu One", "copper")
        pr(self.hidden, "Hidden", "gold")
        ResourceEstimate.objects.create(project=pa, category="indicated", tonnes=Decimal("1000000"),
                                        gold_grade_gpt=Decimal("2.0"), gold_ounces=Decimal("64300"),
                                        report_date=date(2026, 5, 1), effective_date=date(2026, 5, 1))
        ResourceEstimate.objects.create(project=pa, category="inferred", tonnes=Decimal("500000"),
                                        gold_grade_gpt=Decimal("1.0"), gold_ounces=Decimal("16000"),
                                        report_date=date(2026, 5, 1), effective_date=date(2026, 5, 1))
        ResourceEstimate.objects.create(project=pa, category="inferred", tonnes=Decimal("9000000"),
                                        gold_grade_gpt=Decimal("1.0"), gold_ounces=Decimal("290000"),
                                        report_date=date(2020, 1, 1), effective_date=date(2020, 1, 1))  # an older vintage: not counted

        def fin(company, kind, closed, amount, **kw):
            return Financing.objects.create(company=company, financing_type=kind, status="closed", is_closed=True,
                                            announced_date=closed, closing_date=closed,
                                            amount_raised_usd=Decimal(amount), **kw)

        fin(self.a, "private_placement", date(2026, 11, 1), "1000000")
        fin(self.b, "bought_deal", date(2026, 10, 1), "5000000")
        fin(self.a, "debt", date(2026, 11, 2), "20000000")
        fin(self.a, "private_placement", date(2026, 8, 1), "999")    # over 90 days: out
        fin(self.c, "private_placement", date(2026, 11, 1), "777")   # copper company: out
        NewsRelease.objects.create(company=self.a, title="Alpha drills", release_date=date(2026, 12, 1),
                                   url="https://a.test/1")
        NewsRelease.objects.create(company=self.b, title="Beta rejected", release_date=date(2026, 12, 2),
                                   url="https://b.test/1", body_status="rejected")

    def test_gold_list_figures(self):
        s = cs.summary(["gold", "au"], "gold", TODAY)
        self.assertEqual(s["companies"], 2)
        self.assertEqual(s["by_exchange"], {"tsxv": 1, "cse": 1})
        self.assertEqual(s["with_resources"], 1)
        self.assertEqual((s["equity_rounds"], s["equity_total"]), (2, 6_000_000))
        self.assertEqual((s["debt_rounds"], s["debt_total"]), (1, 20_000_000))
        self.assertEqual([r["title"] for r in s["newest_releases"]], ["Alpha drills"])
        self.assertEqual([r["company"]["name"] for r in s["newest_rounds"]], ["Alpha Gold", "Beta Gold"])
        [big] = s["largest"]
        self.assertEqual((big["project"], big["contained"], big["unit"]), ("Alpha Mine", 80300, "oz Au"))

    def test_no_contained_metal_for_other_lists(self):
        s = cs.summary(["copper", "cu"], "", TODAY)
        self.assertEqual(s["companies"], 1)
        self.assertEqual(s["largest"], [])
        self.assertIsNone(s["largest_metal"])

    def test_one_exchange_of_the_list(self):
        s = cs.summary(["gold", "au"], "gold", TODAY, "tsxv")
        self.assertEqual(s["exchange"], "tsxv")
        self.assertEqual(s["companies"], 1)
        self.assertEqual(s["by_exchange"], {"tsxv": 1})
        # Alpha's placement and its debt; Beta's bought deal is a CSE company's.
        self.assertEqual((s["equity_rounds"], s["equity_total"]), (1, 1_000_000))
        self.assertEqual((s["debt_rounds"], s["debt_total"]), (1, 20_000_000))
        self.assertEqual([r["company"]["name"] for r in s["newest_rounds"]], ["Alpha Gold"])
        self.assertEqual([r["project"] for r in s["largest"]], ["Alpha Mine"])
        cse = cs.summary(["gold", "au"], "gold", TODAY, "cse")
        self.assertEqual((cse["companies"], cse["with_resources"], cse["largest"]), (1, 0, []))
        # An exchange the pages do not use is no filter.
        self.assertEqual(cs.summary(["gold", "au"], "gold", TODAY, "nyse")["companies"], 2)

    @override_settings(CACHES=LOCMEM)
    def test_endpoint(self):
        cache.clear()
        r = APIClient().get("/api/commodity-stats/?commodity=gold,au&metal=gold")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["companies"], 2)
        self.assertEqual(APIClient().get("/api/commodity-stats/").status_code, 400)
        r = APIClient().get("/api/commodity-stats/?commodity=gold,au&metal=gold&exchange=TSXV")
        self.assertEqual((r.status_code, r.json()["companies"], r.json()["exchange"]), (200, 1, "tsxv"))
        self.assertEqual(APIClient().get("/api/commodity-stats/?commodity=gold&exchange=moon").status_code, 400)
