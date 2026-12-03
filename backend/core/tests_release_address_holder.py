"""One address, one row (2026-12-03): `set_release_url` leaves a row where it
is when another row of the company already holds the address, and the
fetch's moved-page branch, the admin paste and the repair commands follow
it. Before, the move was made and two rows shared the address (Honey
Badger, Highland Copper, Red Metal, Scout)."""

from datetime import date
from unittest import mock

from django.test import TestCase

from core.models import Company, NewsRelease
from core.news_bodies import address_holder, fetch_and_store_body, set_release_url, store_pasted_body

RELEASE = ("Toronto, Ontario, May 11, 2026 - Honey Badger Silver Inc. (TSX-V: TUF) (\"Honey Badger\" or the "
           "\"Company\") is pleased to announce promising high-grade germanium potential at the PC Silver Mine. " * 6
           ).strip()
OTHER_TEXT = ("Toronto, Ontario, April 15, 2026 - Honey Badger Silver Inc. (TSX-V: TUF) (\"Honey Badger\" or the "
              "\"Company\") announces the closing of its C$11.5 million financing with lead order. " * 6).strip()
HELD = "https://honeybadgersilver.com/honey-badger-silver-announces-promising-high-grade-germanium-potential/"


def gone(url, proxy_url=""):
    return {"text": None, "html": None, "final_url": url, "kind": "", "status": 404,
            "error": "404 Client Error: Not Found"}


class AddressHolderTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Honey Badger Silver Inc.", is_active=True, status="public")
        self.kept = NewsRelease.objects.create(
            company=self.company, title="Honey Badger Silver announces promising high-grade germanium potential",
            release_type="other", release_date=date(2026, 5, 11), url=HELD, full_text=RELEASE)
        self.copy = NewsRelease.objects.create(
            company=self.company, title="Honey Badger Silver announces promising high-grade germanium potential",
            release_type="other", release_date=date(2026, 5, 11),
            url="https://honeybadgersilver.com/news/germanium-potential-at-pc-silver-mine/")

    def test_another_rows_address_is_not_taken(self):
        old = self.copy.url
        self.assertEqual(address_holder(self.copy, HELD), self.kept.id)
        self.assertFalse(set_release_url(self.copy, HELD))
        self.copy.refresh_from_db()
        self.assertEqual(self.copy.url, old)

    def test_a_free_address_or_another_companys_is_taken(self):
        other = Company.objects.create(name="Other Silver Corp.", is_active=True, status="public")
        stranger = NewsRelease.objects.create(company=other, title="x" * 30, release_type="other",
                                              release_date=date(2026, 5, 11), url="https://y.com/a")
        self.assertIsNone(address_holder(self.copy, "https://y.com/a"))
        self.assertTrue(set_release_url(self.copy, "https://y.com/a"))
        self.assertTrue(set_release_url(stranger, "https://y.com/b"))
        self.copy.refresh_from_db()
        self.assertEqual(self.copy.url, "https://y.com/a")

    def test_its_own_address_is_no_move(self):
        self.assertIsNone(address_holder(self.kept, HELD))
        self.assertTrue(set_release_url(self.kept, HELD))

    def test_a_paste_at_another_rows_address_writes_nothing(self):
        with mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._process_news_item",
                        return_value=1) as process:
            reason = store_pasted_body(self.copy, OTHER_TEXT, url=HELD)
        self.assertEqual(reason, f"the address of release {self.kept.id}")
        self.assertFalse(process.called)
        self.copy.refresh_from_db()
        self.assertNotEqual(self.copy.url, HELD)
        self.assertEqual(self.copy.full_text, "")

    def _fetch(self, moved_to):
        found = (("page", RELEASE, "plain", True), moved_to, f"moved to {moved_to}")
        with mock.patch("core.news_bodies._plain", side_effect=gone), \
                mock.patch("core.news_bodies._moved", return_value=found), \
                mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._process_news_item",
                           return_value=1) as process:
            status = fetch_and_store_body(self.copy, allow_browser=False)
        self.copy.refresh_from_db()
        return status, process

    def test_the_fetch_leaves_a_copy_off_the_address_it_found(self):
        old = self.copy.url
        with self.assertLogs("core.news_bodies", level="INFO") as logs:
            status, process = self._fetch(HELD)
        self.assertEqual(status, "duplicate")
        self.assertFalse(process.called)
        self.assertEqual(self.copy.url, old)
        self.assertEqual(self.copy.full_text, "")
        self.assertTrue(any(f"is release {self.kept.id}'s address" in line for line in logs.output), logs.output)

    def test_the_fetch_still_moves_to_a_free_address(self):
        status, process = self._fetch("https://honeybadgersilver.com/news/germanium/")
        self.assertEqual(status, "stored")
        self.assertTrue(process.called)
        self.assertEqual(self.copy.url, "https://honeybadgersilver.com/news/germanium/")
