"""The Dilution Receipt (core/dilution_receipt.py, 2026-12-04)."""

from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.dilution_receipt import MAX_LINES, receipt_data

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
TODAY = date(2026, 12, 4)


def _company(**kw):
    from core.models import Company
    values = dict(name="Northern Bluff Resources", status="public", exchange="tsxv", ticker_symbol="NBX",
                  is_active=True, shares_outstanding=59_100_000, shares_outstanding_source="tmx",
                  shares_outstanding_as_of=date(2026, 11, 28))
    values.update(kw)
    return Company.objects.create(**values)


def _round(company, closed, amount, classes=(), url="https://nbx.test/news/r", **kw):
    """A closed round with one FinancingStructure per (kind, price, count, extra)."""
    from core.models import Financing, FinancingStructure
    values = dict(company=company, financing_type="private_placement", status="closed", is_closed=True,
                  announced_date=closed, closing_date=closed, amount_raised_usd=Decimal(str(amount)),
                  press_release_url=url)
    values.update(kw)
    f = Financing.objects.create(**values)
    for i, (kind, price, count, extra) in enumerate(classes):
        FinancingStructure.objects.create(financing=f, kind=kind, price=Decimal(str(price)), securities_count=count,
                                          amount=Decimal(str(price)) * count, sort_order=i, **extra)
    return f


UNIT = {"warrants_per_unit": Decimal("1"), "warrant_strike_price": Decimal("0.90"),
        "warrant_expiry_date": date(2028, 2, 27)}


@override_settings(CACHES=LOCMEM)
class ReceiptTests(TestCase):
    def test_the_receipt_itemises_closed_rounds_in_todays_shares(self):
        from core.models import ShareConsolidation
        c = _company()
        # Before a 5:1 consolidation: 12,500,000 units at 0.25 are 2,500,000 at 1.25 today.
        _round(c, date(2022, 3, 14), 3_125_000, [("wc_units", "0.25", 12_500_000, {
            "warrants_per_unit": Decimal("1"), "warrant_strike_price": Decimal("0.40"),
            "warrant_expiry_date": date(2024, 3, 14)})])
        ShareConsolidation.objects.create(company=c, old_shares=Decimal("5"), new_shares=Decimal("1"),
                                          last_old_day=date(2023, 9, 1), source="release")
        _round(c, date(2025, 2, 27), 5_980_000, [("wc_units", "0.65", 9_200_000, UNIT)],
               financing_type="bought_deal")
        # Two classes at two prices: one line, the price an average.
        _round(c, date(2026, 10, 30), 6_900_000, [
            ("wc_units", "0.45", 8_000_000, {"warrants_per_unit": Decimal("0.5"),
                                             "warrant_strike_price": Decimal("0.60"),
                                             "warrant_expiry_date": date(2028, 10, 30)}),
            ("ft_shares", "0.55", 6_000_000, {})])
        r = receipt_data(c, today=TODAY)
        self.assertEqual((r["company"]["listing"], r["from"], r["printed"]),
                         ("TSXV: NBX", "2022-03-14", "2026-12-04"))
        lines = [(x["kind"], x["label"], x.get("shares"), x.get("price")) for x in r["lines"]]
        self.assertEqual(lines, [
            ("round", "Units, 1 wt", 2_500_000, 1.25),
            ("consolidation", "CONSOLIDATION 5:1", None, None),
            ("round", "Units, 1 wt", 9_200_000, 0.65),
            ("round", "Units, 1/2 wt + FT shares", 14_000_000, 0.4929),
        ])
        self.assertTrue(r["lines"][0]["restated"])
        self.assertTrue(r["lines"][3]["price_average"])
        t = r["totals"]
        self.assertEqual((t["from_rounds"], t["rounds_counted"], t["shares_out"]), (25_700_000, 3, 59_100_000))
        self.assertEqual(t["pct_of_today"], 43.5)
        # Live classes only: 9,200,000 full warrants and half of 8,000,000; 2022's expired.
        self.assertEqual((t["warrants"], t["warrants_assumed"]), (13_200_000, False))
        self.assertEqual((t["gross_raised"], t["currency"]), (16_005_000.0, "C$"))
        self.assertEqual((t["shares_out_source"], t["shares_out_as_of"]), ("TMX", "2026-11-28"))
        self.assertIn("All counts and prices in today's shares.", r["notes"])

    def test_a_round_with_no_release_or_a_count_that_does_not_fit_is_printed_and_not_counted(self):
        c = _company()
        _round(c, date(2025, 2, 27), 5_980_000, [("wc_units", "0.65", 9_200_000, UNIT)])
        # Seeded with nothing behind it.
        _round(c, date(2025, 6, 1), 1_000_000, [("wc_shares", "0.50", 2_000_000, {})], url="")
        # The count contradicts amount over price (10x).
        bad = _round(c, date(2025, 9, 1), 1_000_000, [("wc_shares", "0.50", 2_000_000, {})])
        bad.structures.update(securities_count=20_000_000)
        # No count at all.
        _round(c, date(2025, 11, 1), 750_000)
        r = receipt_data(c, today=TODAY)
        self.assertEqual([(x["note"], x["counted"]) for x in r["lines"]], [
            ("", True), ("no release on file", False), ("count under review", False),
            ("count not on file", False)])
        self.assertEqual((r["totals"]["from_rounds"], r["totals"]["rounds_listed"], r["totals"]["rounds_counted"]),
                         (9_200_000, 4, 1))
        self.assertEqual(r["totals"]["gross_raised"], 5_980_000.0)
        self.assertIn("3 rounds printed and left out of the totals.", r["notes"])

    def test_a_source_flag_stands_for_a_release(self):
        from core.models import NewsRelease, NewsReleaseFlag
        c = _company()
        f = _round(c, date(2025, 2, 27), 5_980_000, [("wc_units", "0.65", 9_200_000, UNIT)], url="")
        self.assertEqual(receipt_data(c, today=TODAY)["reason"], "no_rounds")
        release = NewsRelease.objects.create(company=c, title="NBX closes placement", url="https://nbx.test/n/1",
                                             release_date=date(2025, 2, 27))
        NewsReleaseFlag.objects.create(news_release=release, created_financing=f)
        self.assertEqual(receipt_data(c, today=TODAY)["totals"]["rounds_counted"], 1)

    def test_open_debt_and_deleted_rounds_are_not_on_the_receipt(self):
        c = _company()
        _round(c, date(2025, 2, 27), 5_980_000, [("wc_units", "0.65", 9_200_000, UNIT)])
        _round(c, date(2026, 11, 20), 2_000_000, [("wc_units", "0.40", 5_000_000, UNIT)], status="announced",
               is_closed=False, closing_date=None)
        _round(c, date(2026, 5, 1), 70_000_000, financing_type="debt")
        _round(c, date(2026, 6, 1), 1_000_000, [("wc_shares", "0.50", 2_000_000, {})], is_deleted=True)
        r = receipt_data(c, today=TODAY)
        self.assertEqual(len(r["lines"]), 1)
        self.assertIn("1 open round not yet closed is not on this receipt.", r["notes"])

    def test_a_warrant_ratio_not_on_file_is_an_estimate(self):
        c = _company()
        _round(c, date(2025, 2, 27), 5_980_000, [("wc_units", "0.65", 9_200_000, {
            "warrant_strike_price": Decimal("0.90"), "warrant_expiry_date": date(2028, 2, 27)})])
        t = receipt_data(c, today=TODAY)["totals"]
        self.assertEqual((t["warrants"], t["warrants_assumed"]), (4_600_000, True))

    def test_older_rounds_fold_into_one_line_and_stay_in_the_totals(self):
        c = _company(shares_outstanding=400_000_000)
        for i in range(MAX_LINES + 3):
            _round(c, date(2024, 1, 1 + i), 500_000, [("wc_shares", "0.50", 1_000_000, {})])
        r = receipt_data(c, today=TODAY)
        self.assertEqual(len(r["lines"]), MAX_LINES + 1)
        first = r["lines"][0]
        self.assertEqual((first["kind"], first["label"], first["shares"], first["date"], first["date_to"]),
                         ("earlier", "3 earlier rounds", 3_000_000, "2024-01-01", "2024-01-03"))
        self.assertEqual(r["totals"]["from_rounds"], (MAX_LINES + 3) * 1_000_000)

    def test_held_when_something_is_missing(self):
        from core.models import NewsRelease
        c = _company(shares_outstanding=5_000_000)
        _round(c, date(2025, 2, 27), 5_980_000, [("wc_units", "0.65", 9_200_000, UNIT)])
        # More shares sold than exist today.
        self.assertEqual(receipt_data(c, today=TODAY)["reason"], "held_rounds_exceed_count")
        c.shares_outstanding = 59_100_000
        c.save(update_fields=["shares_outstanding"])
        self.assertNotIn("reason", receipt_data(c, today=TODAY))
        # A release names a consolidation that is not on record.
        NewsRelease.objects.create(company=c, title="NBX Announces Share Consolidation", url="https://nbx.test/n/c",
                                   release_date=date(2026, 3, 1))
        self.assertEqual(receipt_data(c, today=TODAY)["reason"], "held_unrecorded_consolidation")

    def test_no_rounds_or_no_count_is_no_receipt(self):
        c = _company()
        self.assertEqual(receipt_data(c, today=TODAY)["reason"], "no_rounds")
        _round(c, date(2025, 2, 27), 5_980_000, [("wc_units", "0.65", 9_200_000, UNIT)])
        c.shares_outstanding = None
        c.save(update_fields=["shares_outstanding"])
        self.assertEqual(receipt_data(c, today=TODAY)["reason"], "no_share_count")

    def test_every_printed_word_comes_with_the_data(self):
        """The picture and the page only draw: header, each line's texts, the
        totals block, the lead sentence and the share text are made here."""
        from core.models import ShareConsolidation
        c = _company()
        _round(c, date(2022, 3, 14), 3_125_000, [("wc_units", "0.25", 12_500_000, {
            "warrants_per_unit": Decimal("1"), "warrant_strike_price": Decimal("0.40"),
            "warrant_expiry_date": date(2024, 3, 14)})])
        ShareConsolidation.objects.create(company=c, old_shares=Decimal("5"), new_shares=Decimal("1"),
                                          last_old_day=date(2023, 9, 1), source="release")
        _round(c, date(2025, 2, 27), 5_980_000, [("wc_units", "0.65", 9_200_000, UNIT)])
        _round(c, date(2026, 10, 30), 6_900_000, [
            ("wc_units", "0.45", 8_000_000, {"warrants_per_unit": Decimal("0.5"),
                                             "warrant_strike_price": Decimal("0.60"),
                                             "warrant_expiry_date": date(2028, 10, 30)}),
            ("ft_shares", "0.55", 6_000_000, {})])
        # Seeded with nothing behind it: printed, with the reason in words.
        _round(c, date(2026, 11, 5), 1_000_000, [("wc_shares", "0.50", 2_000_000, {})], url="")
        r = receipt_data(c, today=TODAY)
        self.assertEqual(r["header"], {
            "brand": "JUNIOR MINING INTELLIGENCE", "title": "DILUTION RECEIPT",
            "company": "Northern Bluff Resources", "listing": "TSXV: NBX",
            "window": "Mar 2022 to Dec 2026", "printed": "printed Dec 4, 2026",
            "columns": ["DATE", "ROUND", "SHARES", "PRICE"]})
        rounds = [x for x in r["lines"] if x["kind"] == "round"]
        self.assertEqual([(x["date_text"], x["label_text"], x["shares_text"], x["price_text"], x["excluded_text"])
                          for x in rounds], [
            ("2022-03-14", "Units, 1 wt", "2,500,000", "1.25", ""),
            ("2025-02-27", "Units, 1 wt", "9,200,000", "0.65", ""),
            ("2026-10-30", "Units, 1/2 wt + FT shares", "14,000,000", "~0.4929", ""),
            ("2026-11-05", "Shares", "2,000,000", "0.50", "no release on file, not counted"),
        ])
        self.assertEqual([(x["label"], x["value"], x["note"]) for x in r["totals_lines"]], [
            ("FROM ROUNDS ON FILE", "25,700,000", "3 rounds"),
            ("SHARES OUT, NOV 2026", "59,100,000", "TMX"),
            ("ROUNDS AS A SHARE OF TODAY'S COUNT", "43.5%", ""),
            ("WARRANTS, NOT YET SHARES", "13,200,000", ""),
            ("GROSS RAISED", "C$16.0M", ""),
        ])
        self.assertEqual(r["summary"], "3 closed rounds counted since March 2022 issued 25,700,000 shares in "
                                       "today's terms, 43.5% of the 59,100,000 outstanding, for C$16.0M; "
                                       "1 more round on file is printed and left out.")
        self.assertEqual(r["caption"],
                         "Northern Bluff Resources: 4 financing rounds since 2022, itemised with the price paid.")
        self.assertEqual(r["card_line"], "4 rounds itemised by date and price at the link.")
        self.assertEqual(r["notes"], [
            "All counts and prices in today's shares.",
            "~ An average over the round's classes of security.",
            "1 round printed and left out of the totals.",
        ])

    def test_prices_and_amounts_as_printed(self):
        from core.dilution_receipt import money_text, price_text
        self.assertEqual([price_text(p) for p in (1.25, 0.6, 0.025, 0.0525, 2, None)],
                         ["1.25", "0.60", "0.025", "0.0525", "2.00", ""])
        self.assertEqual([money_text(a) for a in (735_000, 21_100_000, 1_204_280_000)],
                         ["C$735,000", "C$21.1M", "C$1.2B"])

    def test_one_round_and_no_live_warrants_read_in_the_singular(self):
        c = _company()
        _round(c, date(2025, 2, 27), 4_600_000, [("wc_shares", "0.50", 9_200_000, {})])
        r = receipt_data(c, today=TODAY)
        self.assertEqual(r["summary"], "1 closed round on file since February 2025 issued 9,200,000 shares in "
                                       "today's terms, 15.6% of the 59,100,000 outstanding, for C$4.6M.")
        self.assertEqual(r["caption"],
                         "Northern Bluff Resources: 1 financing round since 2025, itemised with the price paid.")
        lines = {x["label"]: (x["value"], x["note"]) for x in r["totals_lines"]}
        self.assertEqual(lines["FROM ROUNDS ON FILE"], ("9,200,000", "1 round"))
        self.assertEqual(lines["WARRANTS, NOT YET SHARES"], ("none live on file", ""))

    def test_a_round_sold_in_new_shares_before_the_consolidation_is_starred_not_restated(self):
        """Subscription receipts that convert into post-consolidation shares
        (Strike Point, September 2026): priced near the restated close of the
        day, so the count stands as issued, above the consolidation's line."""
        from core.dilution_receipt import NEW_SHARES_NOTE
        from core.models import ShareConsolidation, StockPrice
        c = _company(shares_outstanding=102_239_241)
        StockPrice.objects.create(company=c, date=date(2026, 9, 1), close_price=Decimal("1.70"), source="Stockwatch")
        _round(c, date(2026, 9, 4), 2_000_000, [("wc_units", "0.20", 10_000_000, {
            "warrants_per_unit": Decimal("1"), "warrant_strike_price": Decimal("0.30"),
            "warrant_expiry_date": date(2028, 9, 4)})], price_per_share=Decimal("0.20"))
        _round(c, date(2026, 9, 9), 190_000_000, [("wc_shares", "2.00", 95_000_000, {})],
               financing_type="bought_deal", price_per_share=Decimal("2.00"))
        ShareConsolidation.objects.create(company=c, old_shares=Decimal("10"), new_shares=Decimal("1"),
                                          last_old_day=date(2026, 10, 5), source="release")
        r = receipt_data(c, today=TODAY)
        self.assertEqual([(x["kind"], x.get("label_text"), x.get("shares"), x.get("restated"), x.get("new_shares"))
                          for x in r["lines"]], [
            ("round", "Units, 1 wt", 1_000_000, True, False),
            ("round", "Shares *", 95_000_000, False, True),
            ("consolidation", None, None, None, None),
        ])
        self.assertEqual(r["totals"]["from_rounds"], 96_000_000)
        self.assertIn(NEW_SHARES_NOTE, r["notes"])

    def test_the_tracker_says_whether_a_company_has_a_receipt(self):
        cache.clear()
        c = _company()
        _round(c, date(2025, 2, 27), 5_980_000, [("wc_units", "0.65", 9_200_000, UNIT)])
        self.assertIs(APIClient().get(f"/api/tools/dilution-tracker/?company_id={c.id}").json()["receipt"], True)
        # Held (more shares sold than exist today): the tracker links nothing.
        cache.clear()
        c.shares_outstanding = 5_000_000
        c.save(update_fields=["shares_outstanding"])
        self.assertIs(APIClient().get(f"/api/tools/dilution-tracker/?company_id={c.id}").json()["receipt"], False)

    def test_endpoint(self):
        cache.clear()
        c = _company()
        _round(c, date(2025, 2, 27), 5_980_000, [("wc_units", "0.65", 9_200_000, UNIT)])
        r = APIClient().get(f"/api/companies/{c.id}/dilution-receipt/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["totals"]["from_rounds"], 9_200_000)
        self.assertEqual(APIClient().get("/api/companies/999999/dilution-receipt/").status_code, 404)
