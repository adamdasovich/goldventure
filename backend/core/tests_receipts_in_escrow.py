"""Subscription receipts in escrow are not shares (Financing.receipts_in_escrow,
2026-12-10, the owner's choice: mark and leave out). Luca's C$211M of receipts
for its Cozamin purchase read as 76.4% of today's count on its Dilution
Receipt; every reader of the rounds' share counts leaves such a round out."""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core import tests_dilution_receipt as dr
from core import tests_socrates_wit as tw
from core import tests_terms_mark as mk

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}


@override_settings(CACHES=LOCMEM)
class ReceiptTests(TestCase):
    def test_a_round_in_escrow_is_printed_and_left_out_of_every_total(self):
        from core.dilution_receipt import ESCROW_NOTE, receipt_data
        c = dr._company()
        dr._round(c, date(2025, 2, 27), 5_980_000, [("wc_units", "0.65", 9_200_000, dr.UNIT)])
        dr._round(c, date(2026, 10, 14), 21_000_000, [("wc_shares", "1.00", 21_000_000, {})],
                  financing_type="bought_deal", receipts_in_escrow=True)
        r = receipt_data(c, today=dr.TODAY)
        escrow = [x for x in r["lines"] if x["kind"] == "round"][1]
        self.assertEqual((escrow["counted"], escrow["note"], escrow["excluded_text"]),
                         (False, "receipts in escrow", "receipts in escrow, not counted"))
        t = r["totals"]
        self.assertEqual((t["from_rounds"], t["rounds_counted"], t["rounds_listed"]), (9_200_000, 1, 2))
        self.assertEqual(t["gross_raised"], 5_980_000.0)
        self.assertIn(ESCROW_NOTE, r["notes"])
        self.assertIn("1 round printed and left out of the totals.", r["notes"])

    def test_a_company_whose_only_round_is_in_escrow_has_no_receipt(self):
        from core.dilution_receipt import receipt_data
        c = dr._company()
        f = dr._round(c, date(2026, 10, 14), 21_000_000, [("wc_shares", "1.00", 21_000_000, {})],
                      receipts_in_escrow=True)
        self.assertEqual(receipt_data(c, today=dr.TODAY)["reason"], "no_rounds")
        # Converted: the flag cleared, the round counts.
        f.receipts_in_escrow = False
        f.save(update_fields=["receipts_in_escrow"])
        self.assertEqual(receipt_data(c, today=dr.TODAY)["totals"]["from_rounds"], 21_000_000)


@override_settings(CACHES=LOCMEM)
class MarkTests(TestCase):
    def _marked_company(self):
        c = mk._company()
        mk._round(c, date(2025, 10, 1), date(2025, 10, 1), [("wc_shares", "0.10", 2_000_000, {})])
        mk._round(c, date(2026, 1, 15), date(2026, 1, 20), [("wc_shares", "0.10", 2_000_000, {})])
        f = mk._round(c, date(2026, 6, 1), date(2026, 6, 30), [("wc_shares", "0.10", 28_571_429, {})])
        return c, f

    def test_a_round_in_escrow_is_neither_read_nor_subtracted_for_the_count(self):
        c, f = self._marked_company()
        later = mk._round(c, date(2026, 8, 1), date(2026, 8, 1), [("wc_shares", "1.00", 20_000_000, {})],
                          receipts_in_escrow=True)
        count = [t for t in mk._marks()[f.id]["triggers"] if t["key"] == "count"][0]
        # The escrowed 20,000,000 are not in the exchange's count: not subtracted.
        self.assertEqual(count["detail"], (
            "28,571,429 shares issued, against at most 71,428,571 before the round: the latest count, "
            "100,000,000 (TMX, December 2026), less the 28,571,429 issued by this round."))
        self.assertNotIn("count", [t["key"] for t in (mk._marks()[later.id] or {}).get("triggers", [])])
        # The same round counted once its receipts convert.
        later.receipts_in_escrow = False
        later.save(update_fields=["receipts_in_escrow"])
        count = [t for t in mk._marks()[f.id]["triggers"] if t["key"] == "count"][0]
        self.assertIn("less the 48,571,429 issued by this round and 1 later round on file", count["detail"])

    def test_the_method_says_so(self):
        from core.terms_mark import METHOD
        self.assertTrue(any("in escrow are not shares yet" in line for line in METHOD))


@override_settings(CACHES=LOCMEM)
class OtherReaderTests(TestCase):
    def _company(self):
        from core.models import Company, Financing, FinancingStructure
        c = Company.objects.create(name='Escrow Corp', ticker_symbol='ESC', exchange='tsxv', is_active=True,
                                   status='public', shares_outstanding=100_000_000)
        for day, count, escrow in ((date(2026, 3, 2), 10_000_000, False), (date(2026, 10, 14), 50_000_000, True)):
            f = Financing.objects.create(company=c, financing_type='private_placement', status='closed',
                                         is_closed=True, announced_date=day, closing_date=day,
                                         amount_raised_usd=Decimal(count), receipts_in_escrow=escrow,
                                         press_release_url='https://esc.test/r')
            FinancingStructure.objects.create(financing=f, kind='wc_shares', price=Decimal('1'),
                                              securities_count=count, amount=Decimal(count), sort_order=0)
            f.sync_legacy_columns()
        return c

    def test_the_dilution_tracker_lists_it_and_leaves_it_out(self):
        cache.clear()
        c = self._company()
        get_user_model().objects.create_superuser(username='owner-esc', email='o@example.com',
                                                  password='a-long-password-1')
        data = APIClient().get(f"/api/tools/dilution-tracker/?company_id={c.id}").json()
        rows = data['financings']
        self.assertEqual([r['receipts_in_escrow'] for r in rows], [False, True])
        self.assertEqual([r['cumulative_shares'] for r in rows], [10_000_000, 10_000_000])
        s = data['summary']
        self.assertEqual((s['total_shares_issued'], s['issued_shares_pct_of_current'], s['rounds_in_escrow']),
                         (10_000_000, 10.0, 1))
        # The money still raised: the receipts' proceeds are on the round.
        self.assertEqual(s['total_capital_raised_usd'], 60_000_000)

    def test_socrates_dilution_history_leaves_it_out_and_says_why(self):
        from mcp_servers.insights_tools import InsightsToolsServer
        cache.clear()
        self._company()
        tool = InsightsToolsServer()._dilution_history({'company_name': 'Escrow Corp'})
        self.assertEqual([r['receipts_in_escrow'] for r in tool['financings']], [False, True])
        self.assertEqual((tool['total_shares_issued_via_financings'], tool['issued_shares_pct_of_current']),
                         (10_000_000, 10.0))
        self.assertIn("receipts_in_escrow", tool['note'])

    def test_the_sector_line_leaves_it_out(self):
        from core.tool_sector import dilution_sector
        cache.clear()
        self._company()
        line = dilution_sector(today=date(2026, 12, 10))
        self.assertEqual((line['rounds'], line['median_pct']), (1, 10.0))


@override_settings(CACHES=LOCMEM)
class CounterQuestionTests(TestCase):
    def test_warrants_on_receipts_in_escrow_are_not_asked_about(self):
        from core import socrates_wit as wit
        cache.clear()
        c = tw._company()
        tw._close(c, "0.20")
        tw._round(c, 200, 600_000, [("wc_units", "0.15", 4_000_000, tw._warrant("0.25"))])
        tw._round(c, 100, 2_000_000, [("wc_units", "0.20", 10_000_000, tw._warrant("0.30"))],
                  receipts_in_escrow=True)
        self.assertEqual(
            wit.warrant_question(c, tw.today_et()),
            "4M Northern Bluff Resources warrants sit at C$0.25, 25% above the last close. "
            "What happens to the share count if the price gets there?")
