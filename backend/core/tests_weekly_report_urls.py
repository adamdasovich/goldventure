"""
The weekly report's `pdf_url` and `html_url` are the site's own addresses
(core/views/reports.py `_public_url`, 2026-12-10).

Both were built from the host of the request that asked. The report pages
are rendered on the server, which asks the API at its loopback address, so
every "PDF" link on the Weekly Snapshot pages read
`http://localhost:8000/...` until 2026-12-09, and the address stayed in a
report page's data after the pages began building the path themselves.
"""

from datetime import date

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.models import WeeklyIndustryReport

SITE = "https://site.example"


@override_settings(SITE_URL=SITE + "/", ALLOWED_HOSTS=["*"])
class WeeklyReportUrlTests(TestCase):
    def setUp(self):
        self.with_pdf = WeeklyIndustryReport.objects.create(
            week_ending=date(2026, 12, 4), status="completed", html="<p>week</p>",
            pdf_file="reports/weekly/2026-12-04.pdf", data_snapshot={"week_ending": "2026-12-04"})
        self.without = WeeklyIndustryReport.objects.create(
            week_ending=date(2026, 11, 27), status="completed", html="<p>week</p>",
            data_snapshot={"week_ending": "2026-11-27"})
        # The page's own request: the API asked at its loopback address.
        self.client = APIClient(HTTP_HOST="localhost:8000")

    def test_the_list_gives_the_sites_addresses_whoever_asks(self):
        rows = {r["week_ending"]: r for r in self.client.get("/api/reports/weekly/").json()["reports"]}
        self.assertEqual(rows["2026-12-04"]["html_url"], f"{SITE}/api/reports/weekly/2026-12-04/")
        self.assertEqual(rows["2026-12-04"]["pdf_url"], f"{SITE}/api/reports/weekly/2026-12-04/pdf/")
        self.assertEqual(rows["2026-11-27"]["html_url"], f"{SITE}/api/reports/weekly/2026-11-27/")
        self.assertIsNone(rows["2026-11-27"]["pdf_url"])
        self.assertNotIn("localhost", str(rows))

    def test_a_reports_data_gives_the_sites_address(self):
        data = self.client.get("/api/reports/weekly/2026-12-04/data/").json()
        self.assertEqual(data["pdf_url"], f"{SITE}/api/reports/weekly/2026-12-04/pdf/")
        self.assertNotIn("localhost", str(data))
        self.assertIsNone(self.client.get("/api/reports/weekly/2026-11-27/data/").json()["pdf_url"])
