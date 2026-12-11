"""The JMI's year in review (core/index_year_review.py, the command
index_year_review, GET /api/indexes/year/<year>/; 2026-12-04)."""

from datetime import date
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.urls import reverse

from core.index_year_review import build

THROUGH = date(2026, 12, 3)
REVALIDATE = "core.frontend_cache.revalidate"
REVALIDATED = {"ok": True, "instances": ["0", "1"], "calls": 2, "error": ""}


class YearReviewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from core.models import (Company, Document, Financing, IndexConstituent, IndexDefinition, IndexValue,
                                 StockPrice)
        from core.models.indexes import ensure_definitions

        ensure_definitions()
        cls.master = IndexDefinition.objects.get(code="jmi")
        IndexDefinition.objects.filter(pk=cls.master.pk).update(is_published=True, live_from=date(2026, 10, 13))
        cls.master.refresh_from_db()
        cls.a = Company.objects.create(name="A Gold Corp", status="public", exchange="tsxv", ticker_symbol="AAA",
                                       is_active=True, index_commodity="gold")
        cls.b = Company.objects.create(name="B Copper Corp", status="public", exchange="tsxv", ticker_symbol="BBB",
                                       is_active=True, index_commodity="copper")
        for c, shares in ((cls.a, 1_000_000), (cls.b, 500_000)):
            IndexConstituent.objects.create(index=cls.master, company=c, effective_from=date(2026, 3, 2),
                                            shares=shares, weighting="cap")
        # Base 1,000 (reconstructed), 800 on the day it went live, a low of
        # 700, 760 at the last close.
        for d, level in ((date(2026, 3, 2), "1000"), (date(2026, 10, 13), "800"),
                         (date(2026, 11, 20), "700"), (THROUGH, "760")):
            IndexValue.objects.create(index=cls.master, date=d, level=Decimal(level), constituents=2,
                                      divisor=Decimal("1000"), divisor_after=Decimal("1000"))
        # Since going live: A 1.00 -> 1.20 (+200 points), B 2.00 -> 1.80 (-100).
        for c, p1, p2 in ((cls.a, "1.00", "1.20"), (cls.b, "2.00", "1.80")):
            StockPrice.objects.create(company=c, date=date(2026, 10, 13), close_price=Decimal(p1), volume=1000)
            StockPrice.objects.create(company=c, date=THROUGH, close_price=Decimal(p2), volume=1000)

        def fin(company, kind, status, closing, amount, **kw):
            return Financing.objects.create(company=company, financing_type=kind, status=status,
                                            announced_date=date(2025, 12, 1), closing_date=closing,
                                            amount_raised_usd=Decimal(amount), **kw)

        fin(cls.a, "private_placement", "closed", date(2026, 5, 1), "1000000")
        fin(cls.a, "debt", "closed", date(2026, 6, 1), "5000000")
        fin(cls.b, "bought_deal", "closed", date(2026, 7, 1), "2000000")
        fin(cls.b, "warrant_exercise", "closed", date(2026, 8, 1), "300000")
        # Left out: an open round's closing date is the day it expects to
        # close; a round closed last year or after the last close; a deleted one.
        fin(cls.b, "private_placement", "announced", date(2026, 11, 30), "9000000")
        fin(cls.a, "private_placement", "closed", date(2025, 12, 30), "7000000")
        fin(cls.a, "private_placement", "closed", date(2026, 12, 10), "7000000")
        fin(cls.a, "private_placement", "closed", date(2026, 8, 1), "7000000", is_deleted=True)

        def doc(company, kind, day):
            return Document.objects.create(company=company, document_type=kind, title=f"{company.name} {kind}",
                                           document_date=day, file_url="https://example.com/r.pdf")

        doc(cls.a, "ni43101", date(2026, 4, 1))
        doc(cls.a, "pea", date(2026, 9, 1))
        doc(cls.b, "ni43101", date(2026, 2, 1))
        doc(cls.b, "ni43101", date(2025, 12, 1))   # last year
        doc(cls.b, "presentation", date(2026, 5, 1))   # not a technical report
        doc(cls.b, "ni43101", None)   # undated

    def test_levels_say_the_live_change_apart_from_the_reconstructed_one(self):
        snap, checks = build(2026)
        self.assertEqual(snap["through"], "2026-12-03")
        [lv] = snap["levels"]   # the sub-indexes are not published
        self.assertEqual((lv["code"], lv["live_from"]), ("jmi", "2026-10-13"))
        self.assertEqual((lv["live"]["level"], lv["end"]["level"]), (800.0, 760.0))
        self.assertAlmostEqual(lv["change_live"], -0.05)
        self.assertAlmostEqual(lv["change_reconstructed"], -0.2)
        self.assertEqual((lv["low"]["date"], lv["low"]["level"]), ("2026-11-20", 700.0))
        self.assertEqual(lv["high"]["date"], "2026-10-13")   # the live window only, not the base
        self.assertEqual(checks["levels"][0]["end"]["read_again"], 760.0)
        self.assertEqual([v["date"] for v in snap["history"]["values"]],
                         ["2026-03-02", "2026-10-13", "2026-11-20", "2026-12-03"])

    def test_what_moved_it_since_it_went_live(self):
        m = build(2026)[0]["contributors"]
        self.assertEqual((m["from"], m["to"]), ("2026-10-13", "2026-12-03"))
        self.assertEqual([(i["ticker"], i["points"]) for i in m["up"]], [("AAA", 200.0)])
        self.assertEqual([(i["ticker"], i["points"]) for i in m["down"]], [("BBB", -100.0)])
        self.assertAlmostEqual(m["up"][0]["price_change"], 0.2)

    def test_a_member_held_for_review_is_not_named(self):
        from core.models import IndexConstituent
        IndexConstituent.objects.filter(index=self.master, company=self.b).update(held_price=Decimal("2.00"))
        m = build(2026)[0]["contributors"]
        self.assertEqual(m["down"], [])
        self.assertEqual(m["held_left_out"], 1)

    def test_financings_closed_in_the_year_equity_apart_by_the_index_metal(self):
        snap, checks = build(2026)
        f = snap["financings"]
        self.assertEqual(f["equity"], {"rounds": 2, "amount": 3_000_000.0, "companies": 2})
        self.assertEqual(f["other"], {"rounds": 2, "amount": 5_300_000.0, "companies": 2})
        self.assertEqual([(t["type"], t["rounds"], t["amount"]) for t in f["other_types"]],
                         [("debt", 1, 5_000_000.0), ("warrant_exercise", 1, 300_000.0)])
        by = {r["metal"]: r for r in f["by_metal"]}
        self.assertEqual((by["copper"]["equity_amount"], by["copper"]["other_amount"]), (2_000_000.0, 300_000.0))
        self.assertEqual((by["gold"]["equity_amount"], by["gold"]["other_amount"]), (1_000_000.0, 5_000_000.0))
        self.assertEqual(by["gold"]["label"], "Gold")
        self.assertEqual([r["metal"] for r in f["by_metal"]], ["copper", "gold"])   # by equity raised
        fc = checks["financings"]
        self.assertEqual(fc["sql_all"], fc["grouped_all"])
        self.assertEqual(fc["sql_equity"], fc["grouped_equity"])
        self.assertEqual(fc["left_out"]["not_closed_with_a_closing_date_in_window"], {"announced": 1})
        self.assertEqual(fc["left_out"]["deleted_in_window"], 1)
        self.assertEqual(fc["largest"][0]["amount"], 5_000_000.0)

    def test_reports_by_the_date_they_carry(self):
        snap, checks = build(2026)
        r = snap["reports"]
        self.assertEqual((r["reports"], r["companies"]), (3, 2))
        self.assertEqual(r["by_type"], {"ni43101": 2, "pea": 1})
        self.assertEqual(r["undated_on_file"], 1)
        self.assertEqual({m["metal"]: m["reports"] for m in r["by_metal"]}, {"gold": 2, "copper": 1})
        self.assertEqual(checks["reports"]["sql_count"], 3)

    def test_a_report_stored_twice_is_counted_once(self):
        from core.models import Document, DocumentChunk

        def report(chunks, url):
            d = Document.objects.create(company=self.b, document_type="ni43101", title="B Copper MRE",
                                        document_date=date(2026, 6, 10), file_url=url)
            for i in range(chunks):
                DocumentChunk.objects.create(document=d, chunk_index=i, text=f"chunk {i}", token_count=2)
            return d

        first = report(5, "https://b.example.com/mre.pdf")
        copy = report(4, "https://www.sedarplus.ca/document.html?id=1")   # the same report elsewhere
        other = report(9, "https://b.example.com/other.pdf")   # another report that day
        snap, checks = build(2026)
        self.assertEqual((snap["reports"]["reports"], snap["reports"]["companies"]), (5, 2))
        self.assertEqual(checks["reports"]["copies_counted_once"],
                         [{"counted": first.id, "copy": copy.id, "chunks": [5, 4]}])
        self.assertEqual(checks["reports"]["same_company_same_date_counted_apart"], [[first.id, other.id]])

    def test_an_earlier_close_and_a_date_outside_the_year(self):
        snap, _ = build(2026, date(2026, 11, 20))
        self.assertEqual(snap["levels"][0]["end"]["level"], 700.0)
        self.assertEqual(snap["financings"]["equity"]["rounds"], 2)
        with self.assertRaises(ValueError):
            build(2026, date(2027, 1, 4))

    def test_dry_run_apply_publish_and_the_api(self):
        from core.models import IndexYearReview

        url = reverse("index_year_review", args=[2026])
        self.assertEqual(self.client.get(url).status_code, 404)
        out = StringIO()
        with mock.patch(REVALIDATE, return_value=REVALIDATED) as reval:
            call_command("index_year_review", year=2026, stdout=out)
            self.assertFalse(IndexYearReview.objects.exists())
            self.assertIn("dry run", out.getvalue())
            reval.assert_not_called()

            call_command("index_year_review", year=2026, apply=True, stdout=StringIO())
            reval.assert_called_with(["/indexes/2026", "/indexes", "/sitemap.xml",
                                      "/sitemaps/sitemap/indexes.xml"])
        body = self.client.get(url).json()
        self.assertEqual((body["year"], body["through"], body["is_published"]), (2026, "2026-12-03", False))
        self.assertEqual(body["financings"]["equity"]["rounds"], 2)
        self.assertEqual(self.client.get(reverse("indexes_list")).json()["year_reviews"], [])

        with mock.patch(REVALIDATE, return_value=REVALIDATED):
            call_command("index_year_review", year=2026, publish=True, stdout=StringIO())
            self.assertTrue(self.client.get(url).json()["is_published"])
            self.assertEqual(self.client.get(reverse("indexes_list")).json()["year_reviews"],
                             [{"year": 2026, "through": "2026-12-03"}])
            # A published snapshot is not replaced without --force.
            with self.assertRaises(CommandError):
                call_command("index_year_review", year=2026, apply=True, stdout=StringIO())
            call_command("index_year_review", year=2026, unpublish=True, stdout=StringIO())
        self.assertFalse(IndexYearReview.objects.get(year=2026).is_published)
