"""2026-11-14 follow-ups to the release-body pipeline:

- a summariser verdict goes with the URL it judged (repointed rows were
  refused for good), and an admin's single-release retry overrides it;
- the soft-404 check reads past a cookie banner and knows a dead page whose
  error is a line of its own (Aztec Minerals' content_id pages);
- one news_chunks handle and one Voyage function per process.
"""

from datetime import date
from unittest import mock

from django.test import SimpleTestCase, TestCase

from core.models import Company, NewsRelease
from core.news_bodies import fetch_and_store_body, set_release_url, store_pasted_body
from core.news_summaries import NOT_A_RELEASE_MARK

LONG = ("Aztec Minerals is pleased to report drill results from the Tombstone project in Arizona. " * 12).strip()

# The three dead-page bodies stored on 2026-11-08 (data_backups/aztec_dead_urls_20261108_062221.json).
AZTEC_9108 = (
    "We use cookies\nThis website uses cookies and other tracking technologies to improve your browsing "
    "experience for the following purposes: \nto enable basic functionality of the website\n, \nto provide a "
    "better experience on the website\n, \nto measure your interest in our products and services and to "
    "personalize marketing interactions\n, \nto deliver ads that are more relevant to you\n.\n\nPrivacy Policy\n"
    "I agree\nI decline\nChange my preferences\n\nNews\n\nERROR: Content does not exist.\n\nCorporate Presentation (PDF)"
)
_SIDEBAR = (
    "Learn More\n\nLearn More\n\nStock Price\n\nTSX-V\n\nOTCQB\n\nAZT\n\n$0.35 \n(-4.11%)\n\nOpen:\n\n$0.36\n\n"
    "Day high:\n\n$0.36\n\nVolume:\n\n2,117,469\n\nDay Low:\n\n$0.35\n\nMarket Cap:\n\n$73,402,458\n\n"
    "15 minute delay\n\nView Stock Info\n\nLatest News\n\nSep\n\n22\n\n"
    "Aztec Minerals Announces Closing of Upsized C$6.4 Million...\n\nAll News\n\nEvents\n\n"
    "Next Project\n\nProjects\n\nTombstone Project\n\n"
    "Aztec owns an 85% interest in the Tombstone project, a silver-gold-copper-lead-zinc district in "
    "southeastern Arizona with historic production and modern exploration targets.\n\n"
)
AZTEC_18277 = ("Growing Silver-Gold Discovery In Arizona\n\nCorporate\nPresentation\n\nAbout Us\n\n"
               " ERROR: Content does not exist.\n\n" + _SIDEBAR * 6)
AZTEC_18599 = ("Free cookie consent management tool by\nTermsFeed\nGrowing Silver-Gold Discovery In Arizona\n"
               "Corporate\nPresentation\nAbout Us\nERROR: Content does not exist.\n" + _SIDEBAR * 6)


# Reads like a release (news_bodies.reads_like_release).
RELEASE = ("Vancouver, British Columbia, September 1, 2026 - Aztec Minerals Corp. (TSXV: AZT) "
           '("Aztec" or the "Company") is pleased to announce that it drilled 30 m of oxide gold. ' * 6).strip()


class VerdictFollowsTheUrlTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Aztec Minerals Corp.", is_active=True, status="public")
        self.release = NewsRelease.objects.create(
            company=self.company, title="Aztec Drills 30 m of Oxide Gold", release_type="other",
            release_date=date(2026, 9, 1), summary_model=NOT_A_RELEASE_MARK,
            url="https://www.aztecminerals.com/news/index.php?content_id=287")

    def _fetch(self, text=LONG, **kw):
        def plain(url, proxy_url=""):
            return {"text": text, "html": b"<html><body></body></html>", "final_url": url, "kind": "html",
                    "status": 200, "error": ""}

        with mock.patch("core.news_bodies._plain", side_effect=plain), \
                mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._process_news_item",
                           return_value=1) as process:
            status = fetch_and_store_body(self.release, allow_browser=False, **kw)
        self.release.refresh_from_db()
        return status, process

    def test_a_verdict_keeps_out_a_text_that_does_not_read_like_a_release(self):
        # Since 2026-11-22 a verdict no longer refuses the fetch: the page is
        # read, and after a verdict only a text that reads like a release is
        # stored. This one does not, and the browser has not been asked.
        status, process = self._fetch()
        self.assertEqual(status, "reread")
        self.assertFalse(process.called)
        self.assertEqual(self.release.summary_model, NOT_A_RELEASE_MARK)

    def test_a_new_url_drops_the_verdict(self):
        set_release_url(self.release, "https://www.aztecminerals.com/news/aztec-drills-30-m")
        self.release.refresh_from_db()
        self.assertEqual(self.release.url, "https://www.aztecminerals.com/news/aztec-drills-30-m")
        self.assertEqual(self.release.summary_model, "")
        status, _ = self._fetch(text=RELEASE)
        self.assertEqual(status, "stored")

    def test_the_same_url_keeps_the_verdict(self):
        set_release_url(self.release, self.release.url)
        self.release.refresh_from_db()
        self.assertEqual(self.release.summary_model, NOT_A_RELEASE_MARK)

    def test_an_override_with_a_usable_body_clears_the_verdict(self):
        status, process = self._fetch(text=RELEASE, override_verdict=True)
        self.assertEqual(status, "stored")
        self.assertTrue(process.called)
        self.assertEqual(self.release.summary_model, "")

    def test_an_override_that_finds_nothing_keeps_the_verdict(self):
        status, _ = self._fetch(text="", override_verdict=True)
        self.assertEqual(status, "short")
        self.assertEqual(self.release.summary_model, NOT_A_RELEASE_MARK)

    def test_a_pasted_body_clears_the_verdict(self):
        with mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._process_news_item", return_value=1):
            self.assertEqual(store_pasted_body(self.release, LONG), "")
        self.release.refresh_from_db()
        self.assertEqual(self.release.summary_model, "")

    def test_the_admin_retry_overrides_for_one_release_only(self):
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient
        admin = get_user_model().objects.create_user(username="adm2", email="adm2@x.test",
                                                     password="x" * 16, is_superuser=True)
        api = APIClient()
        api.force_authenticate(admin)
        with mock.patch("core.tasks_news_bodies.fetch_release_body_task.apply_async") as enqueue:
            r = api.post("/api/admin/news-bodies/fetch/", {"release_id": self.release.id}, format="json")
            self.assertEqual(r.status_code, 200, r.data)
            self.assertTrue(enqueue.call_args.kwargs["kwargs"]["override_verdict"])
            r = api.post("/api/admin/news-bodies/fetch/", {"company_id": self.company.id}, format="json")
            self.assertEqual(r.status_code, 200, r.data)
        for call in enqueue.call_args_list[1:]:
            self.assertNotIn("override_verdict", call.kwargs["kwargs"])


class SoftNotFoundTests(SimpleTestCase):
    def test_the_three_aztec_dead_pages(self):
        from core.financing_extraction import looks_like_not_found
        for name, text in (("9108", AZTEC_9108), ("18277", AZTEC_18277), ("18599", AZTEC_18599)):
            self.assertTrue(looks_like_not_found(text), name)
        self.assertGreater(len(AZTEC_18277), 1500)  # the case the old length rule let through

    def test_a_banner_is_skipped_only_up_to_its_buttons(self):
        from core.financing_extraction import after_consent_banner
        self.assertTrue(after_consent_banner(AZTEC_9108).startswith("News\n\nERROR"))
        self.assertEqual(after_consent_banner(LONG), LONG)
        no_buttons = "We use cookies on this site.\n" + LONG
        self.assertEqual(after_consent_banner(no_buttons), no_buttons)

    def test_tartisans_long_404_page(self):
        from core.financing_extraction import looks_like_not_found
        # Release 17327 as stored: the theme's 404, then the advisors' pop-up bios.
        stored = ("404\nOops! Page Not Found\nIt seems we can't find what you're looking for. Perhaps searching "
                  "can help.\n\n Bring me back home \n\n Shopping Basket\n\nDavid Burga\nAdvisor\n" + LONG * 6)
        self.assertGreater(len(stored), 1500)
        self.assertTrue(looks_like_not_found(stored))

    def test_a_real_release_is_not_a_missing_page(self):
        from core.financing_extraction import looks_like_not_found
        # A phrase inside a sentence near the top is the release's own words.
        release = ("TARTISAN NICKEL CORP. INTERSECTS 11.0 METRES OF 1.05% Ni\n"
                   "The historical estimate is not a current mineral resource and the Company is not treating "
                   "it as current, as a qualified person has not done sufficient work to classify it.\n" + LONG * 4)
        self.assertFalse(looks_like_not_found(release))
        self.assertFalse(looks_like_not_found("Suite 404 - 999 Canada Place. " + LONG))
        banner_then_release = AZTEC_9108.split("News\n\nERROR")[0] + LONG * 3
        self.assertFalse(looks_like_not_found(banner_then_release))

    def test_short_pages_still_count(self):
        from core.financing_extraction import looks_like_not_found
        self.assertTrue(looks_like_not_found("Page not found. The page you are looking for does not exist."))


class ProcessCachesTests(SimpleTestCase):
    def setUp(self):
        from mcp_servers import embeddings, news_content_processor as ncp
        self.ncp, self.embeddings = ncp, embeddings
        ncp._NEWS_COLLECTION.update(handle=None, at=0.0)
        embeddings._VOYAGE_BY_KEY.clear()
        self.addCleanup(ncp._NEWS_COLLECTION.update, handle=None, at=0.0)
        self.addCleanup(embeddings._VOYAGE_BY_KEY.clear)

    def _processor(self, client):
        proc = self.ncp.NewsContentProcessor.__new__(self.ncp.NewsContentProcessor)
        proc._chroma_client = client
        proc._embedding_function = object()
        proc._collection = None
        return proc

    def test_processors_share_one_handle_until_it_expires(self):
        client = mock.MagicMock()
        first, second = self._processor(client), self._processor(client)
        self.assertIs(first.collection, second.collection)
        self.assertEqual(client.get_or_create_collection.call_count, 1)
        with mock.patch("time.monotonic", return_value=10 ** 9):
            self._processor(client).collection
        self.assertEqual(client.get_or_create_collection.call_count, 2)

    def test_a_failed_refresh_caches_nothing(self):
        client = mock.MagicMock()
        client.get_or_create_collection.side_effect = [RuntimeError("chroma down"), mock.sentinel.handle]
        with self.assertRaises(RuntimeError):
            self._processor(client).collection
        self.assertIs(self._processor(client).collection, mock.sentinel.handle)

    def test_one_voyage_function_per_key(self):
        built = []

        class FakeVoyage:
            def __init__(self, api_key):
                built.append(api_key)

        with mock.patch.object(self.embeddings, "VOYAGE_AVAILABLE", True), \
                mock.patch.object(self.embeddings, "VoyageEmbeddingFunction", FakeVoyage), \
                mock.patch.object(self.embeddings, "_voyage_api_key", side_effect=["k1", "k1", "k2"]):
            a = self.embeddings.get_embedding_function()
            b = self.embeddings.get_embedding_function()
            c = self.embeddings.get_embedding_function()
        self.assertIs(a, b)
        self.assertIsNot(a, c)
        self.assertEqual(built, ["k1", "k2"])
