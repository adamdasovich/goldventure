"""The index levels CSV (core/views/indexes.py index_levels_csv, 2026-12-09)."""

import csv
from datetime import date
from decimal import Decimal
from io import StringIO

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core import index_calc as ic
from core.models import IndexDefinition, IndexValue

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}


def _value(idx, day, level, status="published"):
    return IndexValue.objects.create(index=idx, date=day, level=Decimal(level), divisor=Decimal("1"),
                                     divisor_after=Decimal("1"), status=status)


@override_settings(CACHES=LOCMEM)
class IndexLevelsCsvTests(TestCase):
    def setUp(self):
        cache.clear()
        ic.ensure_definitions()
        self.idx = IndexDefinition.objects.get(code="jmi")
        self.idx.is_published = True
        self.idx.live_from = date(2026, 10, 13)
        self.idx.save(update_fields=["is_published", "live_from"])
        _value(self.idx, date(2026, 10, 12), "701.234567")
        _value(self.idx, date(2026, 10, 13), "705.5", status="carried")
        _value(self.idx, date(2026, 3, 2), "1000")

    def _rows(self, response):
        text = response.content.decode("utf-8")
        self.assertTrue(text.startswith("\ufeff"))
        body = text.lstrip("\ufeff")
        # Every note is a plain line that starts with #, commas or not.
        self.assertFalse([line for line in body.splitlines() if line.startswith('"')])
        return list(csv.reader(StringIO(body)))

    def test_levels_oldest_first_with_status_and_basis(self):
        r = APIClient().get("/api/indexes/jmi/csv/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn('filename="jmi-levels.csv"', r["Content-Disposition"])
        rows = self._rows(r)
        notes = [",".join(row) for row in rows if row[0].startswith("#")]
        data = [row for row in rows if not row[0].startswith("#")]
        self.assertEqual(data[0], ["date", "level", "status", "basis"])
        self.assertEqual(data[1:], [
            ["2026-03-02", "1000.00", "published", "reconstructed"],
            ["2026-10-12", "701.23", "published", "reconstructed"],
            ["2026-10-13", "705.50", "carried", "live"],
        ])
        joined = "\n".join(notes)
        self.assertIn("https://juniorminingintelligence.com/indexes/jmi", joined)
        self.assertIn("Base 1,000 on 2026-03-02", joined)
        self.assertIn("live from 2026-10-13", joined)
        self.assertIn("CC BY 4.0", joined)
        self.assertIn("https://juniorminingintelligence.com/indexes/methodology", joined)

    def test_an_unpublished_index_has_no_csv(self):
        self.idx.is_published = False
        self.idx.save(update_fields=["is_published"])
        self.assertEqual(APIClient().get("/api/indexes/jmi/csv/").status_code, 404)
        self.assertEqual(APIClient().get("/api/indexes/no-such-index/csv/").status_code, 404)

    def test_a_new_close_is_in_the_next_download(self):
        client = APIClient()
        self.assertEqual(len([r for r in self._rows(client.get("/api/indexes/jmi/csv/")) if r[0][:1] != "#"]), 4)
        _value(self.idx, date(2026, 10, 14), "710")
        ic.bump_index_cache()
        rows = [r for r in self._rows(client.get("/api/indexes/jmi/csv/")) if r[0][:1] != "#"]
        self.assertEqual(rows[-1], ["2026-10-14", "710.00", "published", "live"])
