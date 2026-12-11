"""
The company count the homepage and /about print is the directory's.

Until 2026-12-11 /api/platform-stats/ counted every company not deleted (432)
while /companies lists the active, approved ones (416): the homepage's "All
junior mining companies (432)" linked to a page that said 416. Both now read
core.company_scope.live_companies().
"""

from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from core.company_scope import live_companies
from core.models import Company


class PlatformStatsCompanyCountTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        def make(name, ticker, **fields):
            base = {"exchange": "tsxv", "is_active": True, "status": "public"}
            base.update(fields)
            return Company.objects.create(name=name, ticker_symbol=ticker, **base)

        make("Listed Gold", "LGD")
        make("Second Copper", "SCU")
        make("Gone Quiet Gold", "GQG", is_active=False)
        make("Waiting Silver", "WSV", approval_status="pending_approval")
        make("Deleted Nickel", "DNI", is_deleted=True)

    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def test_stats_count_is_the_directory_count(self):
        stats = self.client.get("/api/platform-stats/").json()
        directory = self.client.get("/api/companies/", {"page_size": 1}).json()
        self.assertEqual(stats["companies"], 2)
        self.assertEqual(directory["count"], 2)
        self.assertEqual(stats["companies"], live_companies().count())

    def test_inactive_unapproved_and_deleted_are_not_counted(self):
        self.assertEqual(Company.objects.filter(is_deleted=False).count(), 4)
        self.assertEqual(self.client.get("/api/platform-stats/").json()["companies"], 2)
