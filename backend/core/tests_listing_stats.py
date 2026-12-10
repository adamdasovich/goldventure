"""Where the companies on file trade (core/listing_stats.py, 2026-12-09)."""

from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core import listing_stats

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}


def _company(name, ticker, exchange="tsxv", us_symbol="", us_market="", cap=None, **kw):
    from core.models import Company
    values = dict(name=name, status="public", exchange=exchange, ticker_symbol=ticker, is_active=True,
                  approval_status="approved", us_symbol=us_symbol, us_market=us_market,
                  market_cap_usd=Decimal(cap) if cap else None)
    values.update(kw)
    return Company.objects.create(**values)


class UsSummaryTests(TestCase):
    def test_counts_by_market_and_largest(self):
        _company("Northern Bluff Resources", "NBX", us_symbol="NBXRF", us_market="otcqb", cap="5000000")
        _company("Kestrel Ridge Mining", "KRM", "cse", us_symbol="KRMGF", us_market="otcqx", cap="90000000")
        _company("Harrow Lake Gold", "HLG", "tsx", us_symbol="HLG", us_market="nyse_american", cap="400000000")
        _company("Tamarack Creek Copper", "TCC", us_symbol="TCCCF", us_market="otcqb")   # no market cap
        _company("Plain Listing Corp", "PLC")                                             # no US symbol
        # Out of the count: an ASX home listing, an inactive company, one
        # awaiting approval, and one with no ticker.
        _company("Southern Reef Minerals", "SRM", "asx", us_symbol="SRMMF", us_market="otcqb")
        _company("Dormant Hills", "DHL", us_symbol="DHLLF", us_market="otcqb", is_active=False)
        _company("Pending Peak", "PPK", us_symbol="PPKKF", us_market="otcqb", approval_status="pending")
        _company("Private Seam", "", us_symbol="", us_market="")
        s = listing_stats.us_summary()
        self.assertEqual(s["listed"], 5)
        self.assertEqual(s["with_us_symbol"], 4)
        self.assertEqual([(m["market"], m["label"], m["companies"]) for m in s["by_market"]],
                         [("otcqx", "OTCQX", 1), ("otcqb", "OTCQB", 2), ("nyse_american", "NYSE American", 1)])
        self.assertEqual([c["us_symbol"] for c in s["largest"]], ["HLG", "KRMGF", "NBXRF"])
        self.assertEqual(s["largest"][1]["us_market_label"], "OTCQX")
        self.assertEqual(s["largest"][1]["exchange"], "cse")

    def test_otcid_has_its_own_row(self):
        # 2026-12-10: the tier of 2025-07-01, between OTCQB and OTC Pink.
        _company("Northern Bluff Resources", "NBX", us_symbol="NBXRF", us_market="otcqb", cap="5000000")
        _company("Kestrel Ridge Mining", "KRM", us_symbol="KRMGF", us_market="otcid", cap="9000000")
        _company("Harrow Lake Gold", "HLG", us_symbol="HLGGF", us_market="pink")
        s = listing_stats.us_summary()
        self.assertEqual([(m["market"], m["label"], m["companies"]) for m in s["by_market"]],
                         [("otcqb", "OTCQB", 1), ("otcid", "OTCID", 1), ("pink", "OTC Pink", 1)])
        self.assertEqual(s["largest"][0]["us_market_label"], "OTCID")

    def test_asx_companies_by_name(self):
        _company("Zeta Reef", "ZRF", "asx")
        _company("Alpha Lode", "ALD", "asx")
        _company("Northern Bluff Resources", "NBX")
        s = listing_stats.asx_companies()
        self.assertEqual(s["count"], 2)
        self.assertEqual([c["name"] for c in s["companies"]], ["Alpha Lode", "Zeta Reef"])

    @override_settings(CACHES=LOCMEM)
    def test_endpoints_are_public(self):
        cache.clear()
        _company("Northern Bluff Resources", "NBX", us_symbol="NBXRF", us_market="otcqb", cap="5000000")
        _company("Alpha Lode", "ALD", "asx")
        client = APIClient()
        r = client.get("/api/listing-stats/us/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["with_us_symbol"], 1)
        r = client.get("/api/listing-stats/asx/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["count"], 1)
