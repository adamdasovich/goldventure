"""NI 43-101 reports on file for the NI 43-101 guide (core/technical_report_stats.py, 2026-12-09)."""

from datetime import date

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core import technical_report_stats as trs

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
TODAY = date(2026, 12, 9)


class TechnicalReportStatsTests(TestCase):
    def setUp(self):
        from core.models import Company
        self.a = Company.objects.create(name="Alpha Gold", status="public", exchange="tsxv",
                                        ticker_symbol="AGX", is_active=True)
        self.b = Company.objects.create(name="Beta Copper", status="public", exchange="cse",
                                        ticker_symbol="BCU", is_active=True)
        self.gone = Company.objects.create(name="Gone Ltd", status="public", is_active=False)

    def doc(self, company, kind, day, chunks=0, **kw):
        from core.models import Document, DocumentChunk
        d = Document.objects.create(company=company, document_type=kind, title=f"{company.name} {kind}",
                                    document_date=day, file_url=f"https://example.com/{kind}{day}.pdf", **kw)
        for i in range(chunks):
            DocumentChunk.objects.create(document=d, chunk_index=i, text=f"chunk {i}", token_count=2)
        return d

    def test_window_copies_and_newest(self):
        self.doc(self.a, "ni43101", date(2026, 11, 1), chunks=5)
        self.doc(self.a, "ni43101", date(2026, 11, 1), chunks=4)   # a copy: counted once
        self.doc(self.a, "pea", date(2026, 3, 1))
        self.doc(self.b, "ni43101", date(2025, 6, 1))             # on file, before the window
        self.doc(self.b, "technical_report", None)                # undated: on file only
        self.doc(self.b, "presentation", date(2026, 10, 1))       # not a technical report
        self.doc(self.a, "ni43101", date(2026, 12, 20))           # after today: left out
        self.doc(self.gone, "ni43101", date(2026, 5, 1))          # inactive company
        self.doc(self.b, "ni43101", date(2026, 7, 1), is_public=False)
        s = trs.summary(TODAY)
        self.assertEqual(s["reports_in_window"], 2)
        self.assertEqual(s["companies_in_window"], 1)
        self.assertEqual(s["reports_on_file"], 4)
        self.assertEqual(s["companies_on_file"], 2)
        self.assertEqual([(r["type"], r["reports"]) for r in s["in_window_by_type"]],
                         [("ni43101", 1), ("pea", 1)])
        self.assertEqual([r["date"] for r in s["recent"]], ["2026-11-01", "2026-03-01", "2025-06-01"])
        self.assertEqual(s["recent"][0]["company"]["ticker"], "AGX")
        self.assertEqual(s["recent"][1]["type_label"], "Preliminary economic assessment")
        self.assertIsNone(s["recent"][0]["project"])

    @override_settings(CACHES=LOCMEM)
    def test_endpoint_is_public(self):
        cache.clear()
        self.doc(self.a, "ni43101", date(2026, 11, 1))
        r = APIClient().get("/api/report-stats/technical-reports/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("reports_on_file", r.json())
