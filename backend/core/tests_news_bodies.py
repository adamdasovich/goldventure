"""Release bodies: fetch at store time, outcomes on the row, retries."""

from datetime import date
from unittest import mock

from django.test import TestCase, override_settings

from core.models import Company, NewsRelease
from core.news_bodies import (
    FINAL, MAX_ATTEMPTS, RETRYABLE, fetch_and_store_body, missing_body_queryset,
)

LONG = ("Gold Terra is pleased to announce the closing of its offering. " * 20).strip()
# Reads like a release (news_bodies.reads_like_release): a dateline, the
# symbol in brackets, "(the "Company")", "is pleased to announce".
STRONG = ("Yellowknife, Northwest Territories, October 10, 2026 - Gold Terra Resource Corp. (TSXV: YGT) "
          '("Gold Terra" or the "Company") is pleased to announce the closing of its offering. ' * 6).strip()


def _release(company, title="Gold Terra Announces Closing", day=date(2026, 10, 10), **kw):
    return NewsRelease.objects.create(company=company, title=title, release_type="financing",
                                      release_date=day, url=f"https://x.com/{title[:12]}-{day}", **kw)


def page(text="", html=None, status=200, error="", kind="html", final_url=None):
    """What news_bodies._plain returns for one request."""
    def answer(url, proxy_url=""):
        if error:
            return {"text": None, "html": None, "final_url": url, "kind": "", "status": status if status != 200 else None,
                    "error": error}
        body = html if html is not None else (b"<html><body></body></html>" if kind == "html" else None)
        return {"text": text, "html": body if kind == "html" else None, "final_url": final_url or url,
                "kind": kind, "status": 200, "error": ""}
    return answer


def by_url(pages, default=None):
    """A _plain stand-in that answers per URL."""
    def answer(url, proxy_url=""):
        fn = pages.get(url, default)
        if fn is None:
            return {"text": None, "html": None, "final_url": url, "kind": "", "status": 404,
                    "error": "HTTPError: 404 Client Error: Not Found for url: " + url}
        return fn(url, proxy_url)
    return answer


class FetchAndStoreTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Gold Terra Resource Corp.", is_active=True, status="public")
        self.release = _release(self.company)

    def _run(self, plain, browser=None, allow_browser=False, process_result=1, **kw):
        """`plain`: a _plain stand-in. `browser`: the rendered page's HTML,
        or an exception to raise."""
        def render(url, proxy_url=""):
            if isinstance(browser, Exception):
                raise browser
            return url, browser

        with mock.patch("core.news_bodies._plain", side_effect=plain), \
             mock.patch("core.financing_extraction.fetch_release_page_browser", side_effect=render) as b, \
             mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._process_news_item",
                        return_value=process_result) as p:
            status = fetch_and_store_body(self.release, allow_browser=allow_browser, **kw)
        self.release.refresh_from_db()
        return status, b, p

    def test_a_readable_page_is_stored_and_embedded(self):
        status, browser, process = self._run(page(STRONG))
        self.assertEqual(status, "stored")
        self.assertEqual(self.release.body_status, "stored")
        self.assertEqual(self.release.body_source, "page")
        self.assertEqual(self.release.body_attempts, 1)
        self.assertIsNotNone(self.release.body_checked_at)
        self.assertEqual(process.call_count, 1)
        self.assertEqual(process.call_args.kwargs["existing_text"], STRONG)
        self.assertFalse(browser.called)

    def test_the_text_is_kept_when_embedding_fails(self):
        with mock.patch("core.news_bodies._plain", side_effect=page(STRONG)), \
             mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._process_news_item",
                        side_effect=RuntimeError("chroma down")):
            status = fetch_and_store_body(self.release, allow_browser=False)
        self.release.refresh_from_db()
        self.assertEqual(status, "stored")
        self.assertEqual(self.release.full_text, STRONG)

    def test_an_empty_shell_falls_back_to_the_browser(self):
        status, browser, process = self._run(page(""), browser=f"<html><body><p>{STRONG}</p></body></html>",
                                             allow_browser=True)
        self.assertEqual(status, "stored")
        self.assertTrue(browser.called)
        self.assertEqual(self.release.body_source, "browser")
        self.assertIn("pleased to announce", process.call_args.kwargs["existing_text"])

    def test_an_empty_shell_without_a_browser_is_short_and_retryable(self):
        status, browser, process = self._run(page(""), allow_browser=False)
        self.assertEqual(status, "short")
        self.assertIn("short", RETRYABLE)
        self.assertFalse(process.called)
        self.assertEqual(self.release.full_text, "")

    def test_a_not_found_page_is_not_in_the_daily_loop(self):
        from core.financing_extraction import ExtractionError
        status, _, _ = self._run(
            page(""), allow_browser=True,
            browser=ExtractionError("Page not found (the site answers the old address with its own 404 page)"))
        # The plain get gave an empty shell and the browser said 404: the
        # browser's verdict is the specific one.
        self.assertEqual(status, "not_found")
        self.assertIn("not_found", FINAL)

    def test_a_template_page_is_final(self):
        # The same body already stored under another headline of the company
        # is the site's template, not this release.
        _release(self.company, title="A different headline", day=date(2026, 9, 1), full_text=STRONG)
        status, _, process = self._run(page(STRONG))
        self.assertEqual(status, "duplicate")
        self.assertIn("duplicate", FINAL)
        self.assertFalse(process.called)

    def test_an_unsafe_url_is_final(self):
        status, _, _ = self._run(page(error="Refusing to fetch http://10.0.0.1: private"))
        self.assertEqual(status, "unsafe")

    # -- which text is the release ---------------------------------------

    def test_page_chrome_gives_way_to_the_rendered_release(self):
        # Nicola-style: 533 characters of ticker bar pass every old check.
        chrome = "Gold Terra Announces Closing " + "NASDAQ: X $3.79 TSX.V: Y C$0.46 Data by TradingView Learn more " * 9
        status, browser, process = self._run(page(chrome), browser=f"<html><body><p>{STRONG}</p></body></html>",
                                             allow_browser=True)
        self.assertEqual(status, "stored")
        self.assertTrue(browser.called)
        self.assertEqual(self.release.body_source, "browser")
        self.assertIn("pleased to announce", process.call_args.kwargs["existing_text"])

    def test_a_text_that_is_not_like_a_release_is_still_kept_when_nothing_is_better(self):
        # A short notice, a release in French: the test ranks, it does not refuse.
        status, browser, process = self._run(page(LONG), browser=f"<html><body><p>{LONG}</p></body></html>",
                                             allow_browser=True)
        self.assertEqual(status, "stored")
        self.assertEqual(self.release.body_source, "page")
        self.assertEqual(process.call_args.kwargs["existing_text"], LONG)

    def test_a_cookie_banner_is_not_a_body(self):
        banner = ("We use cookies This website uses cookies and other tracking technologies to improve your "
                  "browsing experience, to measure your interest and to personalise marketing. " * 4)
        self.release.title = "Gold Terra Reports New High Grade Results as Drilling Program Approaches Completion"
        self.release.save(update_fields=["title"])
        status, _, process = self._run(page(""), browser=f"<html><body><p>{banner}</p></body></html>",
                                       allow_browser=True)
        self.assertEqual(status, "short")
        self.assertFalse(process.called)

    def test_the_pdf_the_page_links_is_the_body(self):
        # Red Canyon: the page is a headline and a Download link.
        self.release.title = "Gold Terra Announces Closing of Private Placement Offering"
        self.release.save(update_fields=["title"])
        pdf_url = "https://cdn.example.net/files/closing.pdf"
        html = f'<html><body><h1>{self.release.title}</h1><a href="{pdf_url}">Download</a></body></html>'.encode()
        pdf_text = self.release.title + "\n\n" + STRONG
        plain = by_url({self.release.url: page("Gold Terra Announces Closing Download", html=html),
                        pdf_url: page(pdf_text, kind="pdf")})
        status, browser, process = self._run(plain)
        self.assertEqual(status, "stored")
        self.assertEqual(self.release.body_source, "pdf")
        self.assertEqual(process.call_args.kwargs["existing_text"], pdf_text)
        self.assertEqual(self.release.url, f"https://x.com/Gold Terra A-{date(2026, 10, 10)}")  # the page stays the URL

    def test_a_pdf_with_another_headline_is_left_alone(self):
        self.release.title = "Gold Terra Announces Closing of Private Placement Offering"
        self.release.save(update_fields=["title"])
        pdf_url = "https://x.com/files/presentation.pdf"
        html = f'<html><body><a href="{pdf_url}">Corporate Presentation</a></body></html>'.encode()
        plain = by_url({self.release.url: page("", html=html),
                        pdf_url: page("Corporate presentation November 2026 " + STRONG, kind="pdf")})
        status, _, process = self._run(plain)
        self.assertEqual(status, "short")
        self.assertFalse(process.called)

    def test_a_redirect_to_another_page_is_not_the_release(self):
        # discoverysilver.com's releases land on the new site's home page.
        self.release.url = "https://old.example.com/news/gold-terra-announces-closing-of-offering"
        self.release.save(update_fields=["url"])
        home = "Gold Terra Announces Closing " + LONG
        status, _, process = self._run(page(home, final_url="https://new.example.com/home"))
        self.assertEqual(status, "not_found")
        self.assertFalse(process.called)

    def test_the_same_path_on_the_new_host_is_read(self):
        old = "https://old.example.com/news/gold-terra-announces-closing-of-offering"
        new = "https://new.example.com/news/gold-terra-announces-closing-of-offering"
        self.release.url = old
        self.release.save(update_fields=["url"])
        plain = by_url({old: page("Welcome " + LONG, final_url="https://new.example.com/home"),
                        new: page(STRONG)})
        status, _, process = self._run(plain)
        self.assertEqual(status, "stored")
        self.assertEqual(self.release.url, new)
        self.assertEqual(process.call_args.kwargs["existing_text"], STRONG)

    def _moved_release(self):
        old = "https://x.com/news/news-2026/gold-terra-announces-closing-2026-10-10-050003"
        self.release.url = old
        self.release.save(update_fields=["url"])
        return old

    def test_a_home_page_that_reads_like_a_release_is_not_the_release(self):
        # Andina R31505 (2026-12-03): the release was posted again under a
        # new stamp and the old address redirects to the home page, whose
        # news list names the symbol, "Announces" and a contact line.
        old = self._moved_release()
        new = "https://x.com/news/news-2026/gold-terra-announces-closing-2026-10-10-051924"
        home_html = (f'<html><body><h2>Latest News</h2><a href="{new}">Gold Terra Announces Closing</a>'
                     '</body></html>').encode()
        home = "Latest News Gold Terra Announces Closing " + STRONG
        release_text = "Gold Terra Announces Closing\n" + STRONG
        plain = by_url({old: page(home, html=home_html, final_url="https://x.com/"),
                        new: page(release_text)})
        status, _, process = self._run(plain)
        self.assertEqual(status, "stored")
        self.assertEqual(self.release.url, new)
        self.assertEqual(process.call_args.kwargs["existing_text"], release_text)

    def test_a_home_page_with_no_link_to_the_release_stores_nothing(self):
        old = self._moved_release()
        home = "Latest News Gold Terra Announces Closing " + STRONG
        status, _, process = self._run(by_url({old: page(home, final_url="https://x.com/")}))
        self.assertEqual(status, "not_found")
        self.assertFalse(process.called)
        self.assertEqual(self.release.url, old)
        self.assertEqual(self.release.full_text, "")

    def test_a_listing_that_links_the_headline_is_followed_not_stored(self):
        old = self._moved_release()
        new = "https://x.com/press/gold-terra-closing"
        listing_html = f'<html><body><a href="{new}">Gold Terra Announces Closing</a></body></html>'.encode()
        listing = "News Releases Gold Terra Announces Closing " + STRONG
        release_text = "Gold Terra Announces Closing\n" + STRONG
        plain = by_url({old: page(listing, html=listing_html, final_url="https://x.com/news/"),
                        new: page(release_text)})
        status, _, process = self._run(plain)
        self.assertEqual(status, "stored")
        self.assertEqual(self.release.url, new)
        self.assertEqual(process.call_args.kwargs["existing_text"], release_text)

    def test_the_release_under_another_slug_is_still_read(self):
        # A redirect to the release's own page: not the root, the headline
        # stated, and no link under the headline to anywhere else.
        old = self._moved_release()
        renamed = "https://x.com/news/2026/closing-of-offering"
        release_text = "Gold Terra Announces Closing\n" + STRONG
        status, _, process = self._run(by_url({old: page(release_text, final_url=renamed)}))
        self.assertEqual(status, "stored")
        self.assertEqual(self.release.url, old)
        self.assertEqual(process.call_args.kwargs["existing_text"], release_text)

    def test_a_redirect_to_a_page_without_the_headline_is_not_the_release(self):
        old = self._moved_release()
        status, _, process = self._run(by_url({old: page(STRONG, final_url="https://x.com/news/another-release")}))
        self.assertEqual(status, "not_found")
        self.assertFalse(process.called)

    def test_without_the_browser_a_text_not_like_a_release_waits(self):
        status, _, process = self._run(page(LONG), allow_browser=False)
        self.assertEqual(status, "short")
        self.assertFalse(process.called)
        self.assertEqual(self.release.full_text, "")

    def test_a_pdf_release_needs_no_browser(self):
        status, _, process = self._run(page(LONG, kind="pdf"), allow_browser=False)
        self.assertEqual(status, "stored")

    def test_a_quick_read_asks_the_page_and_its_pdf_only(self):
        status, browser, _ = self._run(page(""), browser=f"<html><body><p>{STRONG}</p></body></html>",
                                       allow_browser=True, quick=True, count_attempt=False)
        self.assertEqual(status, "short")
        self.assertFalse(browser.called)

    def test_a_walled_pdf_the_page_links_is_asked_from_the_browser_session(self):
        # The page loads plain and links its PDF, which the host gives a
        # plain request as a captcha page. Until 2026-11-23 the pdf source
        # marked it tried, and browser_pdf never asked for it.
        self.release.title = "Gold Terra Announces Closing of Private Placement Offering"
        self.release.save(update_fields=["title"])
        pdf_url = "https://x.com/files/closing.pdf"
        html = f'<html><body><h1>{self.release.title}</h1><a href="{pdf_url}">Download</a></body></html>'
        pdf_text = self.release.title + "\n\n" + STRONG
        plain = by_url({self.release.url: page("Gold Terra Announces Closing Download", html=html.encode()),
                        pdf_url: page("Checking your browser", html=b"<html><body>captcha</body></html>")})
        with mock.patch("core.financing_extraction.fetch_bytes_browser",
                        return_value=(pdf_url, "application/pdf", b"%PDF-1.7 release")) as inside, \
             mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._extract_pdf_text",
                        return_value=pdf_text):
            status, _, process = self._run(plain, browser=html, allow_browser=True)
        self.assertEqual(status, "stored")
        self.assertEqual(self.release.body_source, "browser_pdf")
        inside.assert_called_once()
        self.assertEqual(process.call_args.kwargs["existing_text"], pdf_text)


class AnotherReleasesTextTests(TestCase):
    """A text that belongs to another row of the company under the same
    headline (2026-12-03: 23 such pairs on file, each text and its chunks
    twice): a release posted again weeks later, or an address that serves
    another release of the same name."""
    TEXT = ("Gold Terra Announces Closing\nToronto, Ontario, June 25, 2026 - Gold Terra Resource Corp. (TSXV: YGT) "
            '("Gold Terra" or the "Company") is pleased to announce the closing of its offering. ' + LONG)

    def setUp(self):
        self.company = Company.objects.create(name="Gold Terra Resource Corp.", is_active=True, status="public")
        self.original = _release(self.company, day=date(2026, 6, 25), full_text=self.TEXT, body_status="stored")

    def _fetch(self, release, text):
        with mock.patch("core.news_bodies._plain", side_effect=page(text)), \
             mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._process_news_item",
                        return_value=1) as process:
            status = fetch_and_store_body(release, allow_browser=False)
        release.refresh_from_db()
        return status, process

    def test_a_release_posted_again_weeks_later_is_not_stored_twice(self):
        # NexGold: the same post under a -2 slug, three weeks on, behind
        # another page top.
        copy = _release(self.company, day=date(2026, 7, 17))
        status, process = self._fetch(copy, "Menu Projects Investors News " + self.TEXT)
        self.assertEqual(status, "duplicate")
        self.assertEqual(copy.body_status, "duplicate")
        self.assertEqual(copy.full_text, "")
        self.assertFalse(process.called)

    def test_an_address_that_serves_a_later_release_of_the_same_name(self):
        # Starcore: /news/2025/<slug>/ gives the 2026 release.
        older = _release(self.company, day=date(2025, 6, 20))
        status, process = self._fetch(older, self.TEXT)
        self.assertEqual(status, "duplicate")
        self.assertEqual(older.full_text, "")
        self.assertFalse(process.called)

    def test_the_pdf_that_page_links_is_not_taken_either(self):
        # Sun Peak, Strikepoint: the page gave the other release and the
        # PDF it links, the same release in another layout, was stored.
        older = _release(self.company, day=date(2025, 6, 20))
        html = b'<html><body><a href="/files/closing.pdf">Gold Terra Announces Closing</a></body></html>'
        pdf_text = "NEWS RELEASE NR 2026-07 For immediate release " + self.TEXT
        plain = by_url({older.url: page(self.TEXT, html=html),
                        "https://x.com/files/closing.pdf": page(pdf_text, kind="pdf")})
        with mock.patch("core.news_bodies._plain", side_effect=plain), \
             mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._process_news_item",
                        return_value=1) as process:
            status = fetch_and_store_body(older, allow_browser=False)
        older.refresh_from_db()
        self.assertEqual(status, "duplicate")
        self.assertEqual(older.full_text, "")
        self.assertFalse(process.called)

    def test_a_pasted_text_meets_the_same_test(self):
        from core.news_bodies import store_pasted_body
        older = _release(self.company, day=date(2025, 6, 20))
        with mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._process_news_item",
                        return_value=1) as process:
            reason = store_pasted_body(older, self.TEXT)
            self.assertEqual(reason, f"the text of release {self.original.id}, datelined on its day")
            self.assertFalse(process.called)
            older.refresh_from_db()
            self.assertEqual(older.full_text, "")
            # The row's own text, datelined on its day, is stored.
            own = self.TEXT.replace("June 25, 2026", "June 20, 2025")
            self.assertEqual(store_pasted_body(older, own), "")
            self.assertTrue(process.called)

    def test_a_second_row_of_the_same_day_keeps_the_text(self):
        # The release's page and its PDF: two rows, one day, one text.
        twin = _release(self.company, day=date(2026, 6, 26))
        status, process = self._fetch(twin, self.TEXT)
        self.assertEqual(status, "stored")
        self.assertTrue(process.called)

    def test_another_text_under_the_same_headline_is_stored(self):
        later = _release(self.company, day=date(2026, 9, 30))
        text = self.TEXT.replace("June 25, 2026", "September 30, 2026").replace("the closing", "the final closing")
        status, process = self._fetch(later, text)
        self.assertEqual(status, "stored")
        self.assertTrue(process.called)

    def test_the_same_text_with_no_row_at_its_dateline_is_stored(self):
        # The only other row is itself far from the dateline: nothing says
        # whose text it is.
        self.original.release_date = date(2026, 3, 1)
        self.original.save(update_fields=["release_date"])
        other = _release(self.company, day=date(2026, 7, 17))
        status, _ = self._fetch(other, self.TEXT)
        self.assertEqual(status, "stored")

    UPDATE = "Gold Terra Announces Corporate Update and Outlook for the Year"
    UPDATE_TEXT = ("Home Projects Investors News\n" + UPDATE + "\nToronto, Ontario, April 22, 2026 - Gold Terra "
                   'Resource Corp. (TSXV: YGT) ("Gold Terra" or the "Company") is pleased to announce its plans. '
                   + LONG)

    def test_a_text_under_another_rows_headline_is_that_rows(self):
        # Greenheart: the addresses of its 2024 releases serve those of 2026.
        _release(self.company, title=self.UPDATE, day=date(2026, 4, 22))
        old = _release(self.company, title="Gold Terra Announces Closing of C$36 Million Bought Deal",
                       day=date(2024, 10, 17))
        status, process = self._fetch(old, self.UPDATE_TEXT)
        self.assertEqual(status, "duplicate")
        self.assertEqual(old.full_text, "")
        self.assertFalse(process.called)

    def test_a_text_that_states_this_rows_headline_is_kept(self):
        # The other headline is there too (a "latest news" box above the
        # release) and the first date read is that box's.
        _release(self.company, title=self.UPDATE, day=date(2026, 4, 22))
        mine = "Gold Terra Announces Closing of C$36 Million Bought Deal"
        row = _release(self.company, title=mine, day=date(2024, 10, 17))
        status, _ = self._fetch(row, self.UPDATE_TEXT + "\n" + mine + "\nOctober 17, 2024 - the offering closed.")
        self.assertEqual(status, "stored")

    def test_a_short_headline_in_a_text_proves_nothing(self):
        _release(self.company, title="Gold Terra Corporate Update", day=date(2026, 4, 22))
        row = _release(self.company, title="Gold Terra Files Its Annual Report on Form 40-F", day=date(2024, 10, 17))
        text = self.UPDATE_TEXT.replace(self.UPDATE, "Gold Terra Corporate Update")
        status, _ = self._fetch(row, text)
        self.assertEqual(status, "stored")

    def test_an_asx_document_is_left_alone(self):
        # A form's title is on every such form and its dates are no dateline.
        self.company.exchange = "asx"
        self.company.save(update_fields=["exchange"])
        _release(self.company, title=self.UPDATE, day=date(2026, 4, 22))
        row = _release(self.company, title="Change of Director's Interest Notices x 4", day=date(2026, 9, 5))
        status, _ = self._fetch(row, self.UPDATE_TEXT)
        self.assertEqual(status, "stored")

    def test_a_dual_listed_issuers_document_is_left_alone(self):
        # Stored under its TSX-V listing and marked as filing exchange forms.
        from core.news_bodies import files_exchange_forms
        self.assertFalse(files_exchange_forms(self.company))
        self.assertFalse(files_exchange_forms(None))
        self.company.files_exchange_forms = True
        self.company.save(update_fields=["files_exchange_forms"])
        self.assertTrue(files_exchange_forms(self.company))
        _release(self.company, title=self.UPDATE, day=date(2026, 4, 22))
        row = _release(self.company, title="Change of Director's Interest Notices x 4", day=date(2026, 9, 5))
        status, _ = self._fetch(row, self.UPDATE_TEXT)
        self.assertEqual(status, "stored")

    def test_another_headline_is_another_matter(self):
        from core.news_bodies import another_releases_text
        other = _release(self.company, title="Gold Terra Announces Drill Results", day=date(2026, 7, 17))
        self.assertIsNone(another_releases_text(other, self.TEXT))
        copy = _release(self.company, day=date(2026, 7, 18))
        self.assertEqual(another_releases_text(copy, self.TEXT), self.original.id)


class RejectedByHandTests(TestCase):
    """A row a person took off the lists (a deck link, a newsletter) is not
    read again by a forced fetch; only the admin's retry of that one release
    reads over the mark (2026-12-03)."""
    TEXT = ("Gold Terra Corporate Presentation\nYellowknife, October 10, 2026 - Gold Terra Resource Corp. (TSXV: YGT) "
            '("Gold Terra" or the "Company") is pleased to announce the closing of its offering. ' + LONG)

    def setUp(self):
        from core.models import NewsChunk
        from core.news_bodies import reject_by_hand
        self.company = Company.objects.create(name="Gold Terra Resource Corp.", is_active=True, status="public")
        self.row = _release(self.company, full_text=self.TEXT, body_status="stored", body_source="pdf",
                            summary="A deck.", summary_model="claude-haiku-5-5")
        NewsChunk.objects.create(news_release=self.row, company=self.company, content_type="news_release",
                                 chunk_index=0, text=self.TEXT[:200], token_count=40, chroma_id="c-1")
        with mock.patch("mcp_servers.news_content_processor.NewsContentProcessor.__init__", return_value=None), \
             mock.patch("mcp_servers.news_content_processor.NewsContentProcessor.collection", create=True) as col:
            self.removed = reject_by_hand(self.row)
            self.deleted_vectors = col.delete.call_args
        self.row.refresh_from_db()

    def _fetch(self, **kw):
        with mock.patch("core.news_bodies._plain", side_effect=page(self.TEXT)) as plain, \
             mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._process_news_item",
                        return_value=1):
            status = fetch_and_store_body(self.row, allow_browser=False, **kw)
        self.row.refresh_from_db()
        return status, plain

    def test_the_row_is_cleared_marked_and_off_the_lists(self):
        from core.models import NewsChunk, NewsRelease
        from core.news_summaries import BODY_REJECTED_MARKS, EDITOR_REJECTED_MARK
        self.assertEqual(self.removed, 1)
        self.assertEqual(self.deleted_vectors.kwargs["ids"], ["c-1"])
        self.assertEqual((self.row.full_text, self.row.summary, self.row.body_status, self.row.summary_model),
                         ("", "", "rejected", EDITOR_REJECTED_MARK))
        self.assertNotIn(EDITOR_REJECTED_MARK, BODY_REJECTED_MARKS)
        self.assertFalse(NewsChunk.objects.filter(news_release=self.row).exists())
        self.assertFalse(NewsRelease.objects.filter(NewsRelease.shown_q(), id=self.row.id).exists())

    def test_a_forced_fetch_reads_nothing_and_changes_nothing(self):
        checked = self.row.body_checked_at
        for kw in ({}, {"count_attempt": False, "quick": True, "embed": False}):
            status, plain = self._fetch(**kw)
            self.assertEqual(status, "rejected")
            self.assertFalse(plain.called)
        self.assertEqual((self.row.full_text, self.row.body_status, self.row.body_attempts, self.row.body_checked_at),
                         ("", "rejected", 0, checked))

    def test_the_admins_retry_of_that_release_reads_over_the_mark(self):
        status, plain = self._fetch(override_verdict=True)
        self.assertTrue(plain.called)
        self.assertEqual(status, "stored")
        self.assertEqual(self.row.summary_model, "")       # the mark went with the verdict

    def test_a_new_address_keeps_the_mark(self):
        from core.news_bodies import set_release_url
        from core.news_summaries import EDITOR_REJECTED_MARK
        set_release_url(self.row, "https://x.com/news/another-address")
        self.row.refresh_from_db()
        self.assertEqual((self.row.summary_model, self.row.body_status), (EDITOR_REJECTED_MARK, "rejected"))


class VerdictTests(TestCase):
    """The summariser's "not a release" is a verdict on the text it read."""

    def setUp(self):
        from core.news_summaries import NOT_A_RELEASE_MARK
        self.mark = NOT_A_RELEASE_MARK
        self.company = Company.objects.create(name="Gold Terra Resource Corp.", is_active=True, status="public")
        self.release = _release(self.company, summary_model=NOT_A_RELEASE_MARK)

    def _fetch(self, plain, browser_html=None, allow_browser=True, **kw):
        with mock.patch("core.news_bodies._plain", side_effect=plain), \
             mock.patch("core.financing_extraction.fetch_release_page_browser",
                        side_effect=lambda u, proxy_url="": (u, browser_html or "<html><body></body></html>")) as b, \
             mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._process_news_item", return_value=1) as p:
            status = fetch_and_store_body(self.release, allow_browser=allow_browser, **kw)
        self.release.refresh_from_db()
        return status, b, p

    def test_a_verdict_from_before_sources_were_recorded_is_read_again(self):
        # 220 September verdicts judged a listing teaser, never the page.
        status, _, process = self._fetch(page(STRONG))
        self.assertEqual(status, "stored")
        self.assertEqual(self.release.summary_model, "")       # the summariser reads the new text
        self.assertEqual(self.release.body_source, "page")

    def test_the_judged_source_is_not_asked_again(self):
        NewsRelease.objects.filter(id=self.release.id).update(body_source="page")
        self.release.refresh_from_db()
        status, browser, process = self._fetch(page(STRONG), browser_html=f"<html><body><p>{STRONG} More.</p></body></html>")
        self.assertEqual(status, "stored")
        self.assertEqual(self.release.body_source, "browser")
        self.assertTrue(browser.called)

    def test_after_a_verdict_only_a_text_that_reads_like_a_release_is_stored(self):
        NewsRelease.objects.filter(id=self.release.id).update(body_source="page")
        self.release.refresh_from_db()
        status, _, process = self._fetch(page(LONG), browser_html=f"<html><body><p>{LONG}</p></body></html>")
        self.assertEqual(status, "rejected")
        self.assertFalse(process.called)
        self.assertEqual(self.release.summary_model, self.mark)

    def test_without_a_browser_the_row_waits_for_one(self):
        NewsRelease.objects.filter(id=self.release.id).update(body_source="page")
        self.release.refresh_from_db()
        status, browser, _ = self._fetch(page(LONG), allow_browser=False)
        self.assertEqual(status, "reread")
        self.assertIn("reread", RETRYABLE)
        self.assertFalse(browser.called)

    def test_a_row_that_cannot_be_read_keeps_that_outcome(self):
        # A 403 says nothing about the release: not 'rejected'.
        status, _, _ = self._fetch(page(status=403, error="HTTPError: 403 Client Error: Forbidden for url: x"),
                                   allow_browser=False)
        self.assertEqual(status, "error")

    def test_every_source_judged_is_final_without_a_fetch(self):
        NewsRelease.objects.filter(id=self.release.id).update(body_source="browser_pdf")
        self.release.refresh_from_db()
        with mock.patch("core.news_bodies._plain") as plain:
            status = fetch_and_store_body(self.release, allow_browser=True)
        self.assertEqual(status, "rejected")
        self.assertFalse(plain.called)

    def test_an_admin_retry_starts_from_the_page(self):
        NewsRelease.objects.filter(id=self.release.id).update(body_source="browser_pdf")
        self.release.refresh_from_db()
        status, _, _ = self._fetch(page(STRONG), override_verdict=True, allow_browser=False)
        self.assertEqual(status, "stored")

    def test_the_summariser_queues_the_next_sources(self):
        from core.news_bodies import on_verdict
        NewsRelease.objects.filter(id=self.release.id).update(body_source="page", body_status="stored")
        with mock.patch("core.tasks_news_bodies.fetch_release_body_task.apply_async") as enqueue:
            self.assertEqual(on_verdict(self.release.id), "reread")
        self.assertEqual(enqueue.call_args.kwargs["args"], [self.release.id])
        self.assertEqual(enqueue.call_args.kwargs["kwargs"], {"force": True})
        NewsRelease.objects.filter(id=self.release.id).update(body_source="browser_pdf")
        with mock.patch("core.tasks_news_bodies.fetch_release_body_task.apply_async") as enqueue:
            self.assertEqual(on_verdict(self.release.id), "rejected")
        self.assertFalse(enqueue.called)


class RetryTests(TestCase):
    def test_daily_then_weekly_then_monthly_then_never(self):
        from datetime import timedelta
        from django.utils import timezone
        from core.news_bodies import GIVE_UP_AT, WEEKLY_UNTIL, retry_due
        now = timezone.now()
        self.assertTrue(retry_due("short", 2, now, now))
        self.assertFalse(retry_due("short", MAX_ATTEMPTS, now - timedelta(days=6), now))
        self.assertTrue(retry_due("error", MAX_ATTEMPTS, now - timedelta(days=8), now))
        self.assertFalse(retry_due("error", WEEKLY_UNTIL, now - timedelta(days=8), now))
        self.assertTrue(retry_due("challenge", WEEKLY_UNTIL, now - timedelta(days=31), now))
        self.assertFalse(retry_due("short", GIVE_UP_AT, now - timedelta(days=400), now))
        self.assertFalse(retry_due("short", MAX_ATTEMPTS, None, now))

    def test_a_missing_page_is_asked_again_on_the_slow_steps_only(self):
        from datetime import timedelta
        from django.utils import timezone
        from core.news_bodies import retry_due
        now = timezone.now()
        self.assertFalse(retry_due("not_found", 1, now - timedelta(days=2), now))
        self.assertTrue(retry_due("not_found", 1, now - timedelta(days=8), now))
        for final in ("duplicate", "unsafe", "rejected", "stored"):
            self.assertFalse(retry_due(final, 0, now - timedelta(days=90), now), final)

    def test_the_queryset_agrees_and_takes_stub_bodies(self):
        from datetime import timedelta
        from django.utils import timezone
        company = Company.objects.create(name="Gold Terra Resource Corp.", is_active=True, status="public")
        today, now = timezone.localtime().date(), timezone.now()
        due = _release(company, title="Weekly due", day=today, body_status="error", body_attempts=MAX_ATTEMPTS)
        not_due = _release(company, title="Tried yesterday", day=today, body_status="error", body_attempts=MAX_ATTEMPTS)
        gone = _release(company, title="Gone last week", day=today, body_status="not_found", body_attempts=1)
        stub = _release(company, title="A title stub", day=today, full_text="Gold Terra Announces Closing 2026-10-10")
        NewsRelease.objects.filter(id__in=[due.id, gone.id]).update(body_checked_at=now - timedelta(days=8))
        NewsRelease.objects.filter(id=not_due.id).update(body_checked_at=now - timedelta(days=1))
        ids = set(missing_body_queryset(days=7).values_list("id", flat=True))
        self.assertEqual(ids, {due.id, gone.id, stub.id})


class SourceHelperTests(TestCase):
    def test_reads_like_release(self):
        from core.news_bodies import reads_like_release
        self.assertTrue(reads_like_release(STRONG))
        self.assertFalse(reads_like_release(LONG))                     # one mark only
        self.assertFalse(reads_like_release(STRONG[:300]))             # too short
        disclaimer = ("Certain statements are forward-looking statements. The Company's qualified person has "
                      "reviewed this website. Silver Tiger announces nothing here. " * 12)
        self.assertFalse(reads_like_release(disclaimer))               # no mark naming the issuer
        barred = ("Press Release | Sudbury | November 26, 2026 | TSX.V:FL; FRA:HL2; OTCQB: LITOF\n\n"
                  + "Frontier Lithium is pleased to announce its results. Forward-looking statements apply. " * 8)
        self.assertTrue(reads_like_release(barred))                    # a bar after the dateline's date

    def test_the_headline_anchor_and_the_strict_headline_test(self):
        from core.news_bodies import _anchor_is_headline, carries_headline
        title = "Westhaven Reports New High Grade South Zone Results as Resource Drilling Program Approaches Completion"
        other = "Westhaven Reports New High-Grade South Zone Results Including 23m Grading 6.69 g/t Au"
        self.assertTrue(_anchor_is_headline(title, title))
        self.assertTrue(_anchor_is_headline(f"Sep 22, 2026 {title} Read more", title))       # a card
        self.assertTrue(_anchor_is_headline(title[:95], title))                               # cut short, barely
        self.assertFalse(_anchor_is_headline("Westhaven Reports New High Grade South Zone Results", title))
        self.assertFalse(_anchor_is_headline(other, title))
        self.assertTrue(carries_headline(title, "News\n" + title + "\nVancouver, B.C."))
        self.assertFalse(carries_headline(title, other + " and more about the South Zone results program"))

    def test_a_presentation_is_not_the_release(self):
        # 2026-12-03: three years of "Latin Metals Reports AGM Results" held
        # the corporate presentation each release page links; its first
        # pages have every word of the headline.
        from core.news_bodies import pdf_is_the_release
        title = "Latin Metals Reports AGM Results"
        deck = ("TSX.V: LMS OTCQB: LMSQF Prospect Generator Focused on Precious and Base Metals in South America "
                "Q4 2026 CORPORATE PRESENTATION Forward-Looking and Cautionary Statements. Latin Metals reports "
                "exploration results from its partners on each project. " * 3)
        release = ("Latin Metals Reports AGM Results. Vancouver, B.C., July 11, 2025 - Latin Metals Inc. (TSXV: LMS) "
                   "reports the results of its annual general meeting of shareholders held today. " * 3)
        self.assertFalse(pdf_is_the_release(title, deck))
        self.assertTrue(pdf_is_the_release(title, release))
        # A fact sheet's opening under a drill-result headline.
        sheet = ("TSX.V: STND Company Overview Capital Structure Shares Issued and Outstanding 160,225,607. Standard "
                 "Uranium is a Canadian explorer: drilling confirms high-grade uranium mineralization at surface "
                 "on its Davidson River project. " * 3)
        self.assertFalse(pdf_is_the_release(
            "Standard Uranium Confirms High-Grade Uranium Mineralization at Surface", sheet))
        # A headline that names the presentation gets it.
        self.assertTrue(pdf_is_the_release("Latin Metals Posts Updated Corporate Presentation and AGM Results",
                                           "Latin Metals updated " + deck + " posts"))
        # "This presentation" far into a release is not its opening.
        late = release + ("x " * 900) + "as shown in this presentation of results"
        self.assertTrue(pdf_is_the_release(title, late))
        # A release that points to its presentation in its first lines
        # states its own headline (NMG, 2023-06-19): the release.
        nmg = "NMG Provides Commercial Update & Discloses Annual General and Special Meeting Voting Results"
        text = ("PRESS RELEASE For immediate release NMG Provides Commercial Update and Discloses Annual General & "
                "Special Meeting Voting Results MONTREAL, June 19, 2023 - Nouveau Monde Graphite. The corporate "
                "presentation shown at the meeting is on the website. " * 2)
        self.assertTrue(pdf_is_the_release(nmg, text))

    def test_landed_elsewhere(self):
        from core.news_bodies import landed_elsewhere
        url = "https://discoverysilver.com/English/news/press-releases-details/2026/Discovery-Reports-Record/default.aspx"
        self.assertTrue(landed_elsewhere(url, "https://dsvmining.com/English/home/default.aspx"))
        self.assertFalse(landed_elsewhere(url, url))
        self.assertFalse(landed_elsewhere("https://a.com/news/some-release", "https://www.a.com/en/news/some-release/"))
        self.assertFalse(landed_elsewhere(url, ""))

    def test_an_asp_net_page_keeps_its_text_and_a_search_form_goes(self):
        from core.financing_extraction import html_to_text
        wrapped = f"<html><body><form id='form1'><div>{STRONG}</div><form><input name='q'>Search</form></form></body></html>"
        self.assertIn("pleased to announce", html_to_text(wrapped))
        small = f"<html><body><form>Subscribe to our newsletter</form><div>{STRONG}</div></body></html>"
        self.assertNotIn("Subscribe", html_to_text(small))
        self.assertIn("pleased to announce", html_to_text(small))

    def test_a_sentences_inline_markup_is_joined(self):
        from bs4 import BeautifulSoup

        from core.financing_extraction import page_text
        div = BeautifulSoup(
            '<div><p>Gladiator Metals Corp. ("<strong>Gladiator</strong>" or the "<strong>Company</strong>") '
            'returned 0.15% U<sub>3</sub>O<sub>8</sub> over 2 m and C<b>er</b>rado</p>'
            '<p>Projects.<strong>Regional Setting</strong>The Timok region</p>'
            '<p><span>Corporate</span>July 28, 2026 <a href="/x">Prev</a>Previous word<sup>1</sup></p>'
            '<div>Loose <strong>bold</strong> text</div></div>', 'html.parser').div
        self.assertEqual(page_text(div).split('\n'), [
            'Gladiator Metals Corp. ("Gladiator" or the "Company") returned 0.15% U3O8 over 2 m and Cerrado',
            'Projects.', 'Regional Setting', 'The Timok region',   # a heading run into its paragraph
            'Corporate', 'July 28, 2026 ', 'Prev', 'Previous word', '1',   # span, a, sup: as before
            'Loose ', 'bold', ' text'])                                    # not inside a <p> or <li>
        plain = BeautifulSoup('<div><p>One</p><p>Two <span>three</span></p></div>', 'html.parser').div
        self.assertEqual(page_text(plain), plain.get_text('\n'))

    def test_a_mailchimp_archive_bar_and_preheader_go(self):
        from core.financing_extraction import html_to_text
        page = ("<html><body id='archivebody'><div id='awesomewrap'><div id='awesomeshare'>Campaign URL Copy"
                "</div><ul><li>Subscribe</li><li>Past Issues</li><li>RSS</li><li>Translate</li>"
                "<li>Afrikaans</li></ul></div><span class='mcnPreviewText' style='display:none'>with a "
                "syndicate of underwriters</span><table><tr><td id='templatePreheader'>View this email in your "
                f"browser</td></tr><tr><td id='templateBody'>{STRONG}</td></tr></table></body></html>")
        text = html_to_text(page)
        self.assertTrue(text.startswith("Yellowknife, Northwest Territories"), text[:80])
        for word in ("Campaign URL", "Past Issues", "Afrikaans", "View this email", "syndicate"):
            self.assertNotIn(word, text)
        # The preheader's id alone, on a page with no archive bar, is kept.
        plain = f"<html><body><div id='templatePreheader'>Vancouver, B.C.</div><div>{STRONG}</div></body></html>"
        self.assertIn("Vancouver, B.C.", html_to_text(plain))

    def test_a_bot_wall_is_asked_again(self):
        from core.financing_extraction import _crawl_was_challenged
        wall = {"html": "<html><body>Performing security verification. This page verifies you are not a bot.</body></html>",
                "success": False, "error": "Blocked by anti-bot protection: Cloudflare JS challenge"}
        self.assertTrue(_crawl_was_challenged(wall))
        self.assertTrue(_crawl_was_challenged({"html": "", "success": False,
                                               "error": "Blocked by anti-bot protection: Cloudflare JS challenge"}))
        self.assertFalse(_crawl_was_challenged({"html": f"<html><body>{STRONG}</body></html>", "success": True, "error": ""}))
        self.assertFalse(_crawl_was_challenged({"html": "", "success": False, "error": "net::ERR_NAME_NOT_RESOLVED"}))

    def test_the_wordpress_api_gives_the_attached_pdf(self):
        from core import news_bodies
        title = "High-Grade Gold Near Surface at Duquesne West Including Seven Grams"
        api = {
            "https://g.com/wp-json/wp/v2/types": {"press-release": {"rest_base": "press-release"}, "post": {"rest_base": "posts"}},
            "https://g.com/wp-json/wp/v2/press-release?slug=high-grade-gold&_fields=id,title,content":
                [{"id": 7, "title": {"rendered": title}, "content": {"rendered": ""}}],
            "https://g.com/wp-json/wp/v2/media?parent=7&_fields=source_url,mime_type":
                [{"source_url": "https://g.com/wp-content/uploads/nr.pdf", "mime_type": "application/pdf"}],
        }
        pdf_text = "PRESS RELEASE " + title + " " + LONG
        with mock.patch("core.news_bodies._wp_json", side_effect=lambda url, proxy: api[url]), \
             mock.patch("core.news_bodies._plain", side_effect=page(pdf_text, kind="pdf")):
            text, note = news_bodies._wordpress("https://g.com/press-release/high-grade-gold/", title, "", False)
        self.assertEqual(text, pdf_text)
        self.assertIn("pdf attached to the post", note)


class MissingQuerysetTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Gold Terra Resource Corp.", is_active=True, status="public")
        today = date.today()
        self.fresh = _release(self.company, title="Fresh", day=today)
        self.tried = _release(self.company, title="Tried twice", day=today, body_status="short", body_attempts=2)
        self.exhausted = _release(self.company, title="Exhausted", day=today, body_status="error", body_attempts=MAX_ATTEMPTS)
        self.final = _release(self.company, title="Final", day=today, body_status="not_found", body_attempts=1)
        self.has_text = _release(self.company, title="Has text", day=today, full_text=LONG, body_status="stored")

    def test_only_retryable_rows_under_the_cap(self):
        # The exhausted row and the missing page have no check date: their
        # weekly step is not due (RetryTests covers the due case).
        ids = set(missing_body_queryset(days=7).values_list("id", flat=True))
        self.assertEqual(ids, {self.fresh.id, self.tried.id})

    def test_include_final_takes_everything_without_text(self):
        ids = set(missing_body_queryset(days=7, include_final=True).values_list("id", flat=True))
        self.assertEqual(ids, {self.fresh.id, self.tried.id, self.exhausted.id, self.final.id})


class TaskTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Gold Terra Resource Corp.", is_active=True, status="public")
        self.release = _release(self.company)

    def test_task_fetches_with_a_browser_slot_and_skips_rows_with_text(self):
        from core.tasks_news_bodies import fetch_release_body_task
        with mock.patch("core.tasks_news_bodies.fetch_and_store_body", return_value="stored") as f:
            out = fetch_release_body_task.apply(args=[self.release.id]).get()
        self.assertEqual(out["status"], "stored")
        self.assertTrue(out["browser"])
        self.assertTrue(f.call_args.kwargs["allow_browser"])
        self.release.full_text = LONG
        self.release.save(update_fields=["full_text"])
        with mock.patch("core.tasks_news_bodies.fetch_and_store_body") as f:
            out = fetch_release_body_task.apply(args=[self.release.id]).get()
        self.assertEqual(out["skipped"], "has body")
        self.assertFalse(f.called)

    def test_task_respects_final_outcomes_unless_forced(self):
        from core.tasks_news_bodies import fetch_release_body_task
        NewsRelease.objects.filter(id=self.release.id).update(body_status="not_found", body_attempts=1)
        with mock.patch("core.tasks_news_bodies.fetch_and_store_body", return_value="stored") as f:
            self.assertEqual(fetch_release_body_task.apply(args=[self.release.id]).get()["skipped"], "not_found")
            self.assertFalse(f.called)
            out = fetch_release_body_task.apply(args=[self.release.id], kwargs={"force": True}).get()
        self.assertEqual(out["status"], "stored")

    def test_a_second_delivery_of_the_same_fetch_is_skipped(self):
        # Redis redelivers a reserved task after visibility_timeout with the
        # same task id.
        import uuid
        from core.tasks_news_bodies import fetch_release_body_task
        task_id = str(uuid.uuid4())
        with mock.patch("core.tasks_news_bodies.fetch_and_store_body", return_value="short") as f:
            first = fetch_release_body_task.apply(args=[self.release.id], kwargs={"force": True},
                                                  task_id=task_id).get()
            again = fetch_release_body_task.apply(args=[self.release.id], kwargs={"force": True},
                                                  task_id=task_id).get()
        self.assertEqual(first["status"], "short")
        self.assertEqual(again["skipped"], "just checked")
        self.assertEqual(f.call_count, 1)

    def test_a_new_forced_fetch_of_a_row_just_checked_runs(self):
        # The admin's company retry minutes after the crawl's own fetch: a
        # new task, not a redelivery (until 2026-11-23 it was skipped).
        from django.utils import timezone
        from core.tasks_news_bodies import fetch_release_body_task
        NewsRelease.objects.filter(id=self.release.id).update(body_status="short", body_attempts=1,
                                                              body_checked_at=timezone.now())
        with mock.patch("core.tasks_news_bodies.fetch_and_store_body", return_value="stored") as f:
            out = fetch_release_body_task.apply(args=[self.release.id], kwargs={"force": True}).get()
        self.assertEqual(out["status"], "stored")
        self.assertEqual(f.call_count, 1)

    def test_the_attempt_is_counted_before_the_walk(self):
        # A walk the hard time limit kills writes no outcome; it is an
        # attempt all the same, and the retry clock moves.
        from core.tasks_news_bodies import fetch_release_body_task
        seen = {}

        def walk(release, **kw):
            row = NewsRelease.objects.get(id=release.id)
            seen.update(attempts=row.body_attempts, checked=row.body_checked_at, counted=kw["counted"])
            return "short"

        with mock.patch("core.tasks_news_bodies.fetch_and_store_body", side_effect=walk):
            fetch_release_body_task.apply(args=[self.release.id]).get()
        self.assertEqual(seen["attempts"], 1)
        self.assertIsNotNone(seen["checked"])
        self.assertTrue(seen["counted"])

    def test_a_walk_the_soft_time_limit_ends_is_an_error_attempt(self):
        from celery.exceptions import SoftTimeLimitExceeded
        from core.tasks_news_bodies import fetch_release_body_task
        with mock.patch("core.tasks_news_bodies.fetch_and_store_body", side_effect=SoftTimeLimitExceeded()):
            out = fetch_release_body_task.apply(args=[self.release.id]).get()
        self.assertEqual(out["status"], "error")
        self.release.refresh_from_db()
        self.assertEqual(self.release.body_status, "error")
        self.assertEqual(self.release.body_attempts, 1)

    def test_a_fetch_through_the_task_counts_one_attempt(self):
        from core.tasks_news_bodies import fetch_release_body_task
        with mock.patch("core.news_bodies._plain", side_effect=page("")), \
             mock.patch("core.financing_extraction.fetch_release_page_browser",
                        side_effect=lambda u, proxy_url="": (u, "<html><body></body></html>")):
            out = fetch_release_body_task.apply(args=[self.release.id]).get()
        self.assertEqual(out["status"], "short")
        self.release.refresh_from_db()
        self.assertEqual(self.release.body_status, "short")
        self.assertEqual(self.release.body_attempts, 1)

    def test_the_soft_time_limit_is_not_taken_for_a_failed_request(self):
        from celery.exceptions import SoftTimeLimitExceeded
        from core.news_bodies import _plain
        with mock.patch("core.financing_extraction.fetch_page", side_effect=SoftTimeLimitExceeded()):
            with self.assertRaises(SoftTimeLimitExceeded):
                _plain("https://x.com/release")

    def test_a_forced_fetch_never_reads_over_a_body(self):
        from core.tasks_news_bodies import fetch_release_body_task
        NewsRelease.objects.filter(id=self.release.id).update(full_text=LONG, body_status="stored")
        with mock.patch("core.tasks_news_bodies.fetch_and_store_body", return_value="stored") as f:
            out = fetch_release_body_task.apply(args=[self.release.id], kwargs={"force": True}).get()
            self.assertEqual(out["skipped"], "has body")
            fetch_release_body_task.apply(args=[self.release.id],
                                          kwargs={"force": True, "override_verdict": True}).get()
        self.assertEqual(f.call_count, 1)   # the admin's retry of one release does

    def test_the_older_years_can_be_taken_alone(self):
        from datetime import timedelta
        from django.utils import timezone
        today = timezone.localtime().date()
        old = _release(self.company, title="Two years old", day=today - timedelta(days=700))
        recent = _release(self.company, title="Last month", day=today - timedelta(days=30))
        ids = set(missing_body_queryset(days=3650, skip_days=365, include_final=True).values_list("id", flat=True))
        self.assertIn(old.id, ids)
        self.assertNotIn(recent.id, ids)

    def test_sweep_enqueues_the_window(self):
        from core.tasks_news_bodies import fetch_missing_release_bodies_task, fetch_release_body_task
        _release(self.company, title="Another", day=date.today())
        with mock.patch.object(fetch_release_body_task, "apply_async") as enqueue:
            out = fetch_missing_release_bodies_task.apply(kwargs={"days": 3650, "limit": 10}).get()
        self.assertEqual(out["enqueued"], 2)
        self.assertEqual(enqueue.call_count, 2)

    def test_storage_path_enqueues_a_fetch_for_a_created_row(self):
        from mcp_servers.news_release_storage import store_news_releases
        with mock.patch("core.tasks_news_bodies.fetch_release_body_task.apply_async") as enqueue, \
             mock.patch("mcp_servers.news_release_storage.classify_created_release"):
            store_news_releases(self.company.name, [
                {"title": "Gold Terra Starts Drilling", "url": "https://x.com/drilling", "date": "2026-10-12"},
            ])
        self.assertEqual(enqueue.call_count, 1)
        created = NewsRelease.objects.get(title="Gold Terra Starts Drilling")
        self.assertEqual(enqueue.call_args.kwargs["args"], [created.id])

    def test_the_switch_turns_the_enqueue_off(self):
        from core.tasks_news_bodies import enqueue_body_fetch, fetch_release_body_task
        with mock.patch.dict("os.environ", {"NEWS_BODY_FETCH_AUTO": "0"}), \
             mock.patch.object(fetch_release_body_task, "apply_async") as enqueue:
            enqueue_body_fetch(self.release.id)
        self.assertFalse(enqueue.called)


class OnDemandAttemptTests(TestCase):
    def test_a_tool_fetch_does_not_spend_the_attempt_budget(self):
        company = Company.objects.create(name="Discovery Silver Corp.", is_active=True, status="public")
        # Dated from today: the queryset's window is the last 30 days.
        from django.utils import timezone
        release = _release(company, title="Asset Purchase Agreement", day=timezone.localtime().date())
        with mock.patch("core.news_bodies._plain", side_effect=page("")):
            for _ in range(3):
                fetch_and_store_body(release, allow_browser=False, embed=False, count_attempt=False, quick=True)
        release.refresh_from_db()
        # Not an attempt, so no trace: the row is as the scrape left it.
        self.assertEqual(release.body_status, "")
        self.assertIsNone(release.body_checked_at)
        self.assertEqual(release.body_attempts, 0)
        self.assertIn(release.id, missing_body_queryset(days=30).values_list("id", flat=True))

    def test_a_tool_fetch_leaves_the_retry_clock_alone(self):
        # The weekly and monthly steps count from body_checked_at: a chat
        # read that stamped it put the next real retry back each time.
        from datetime import timedelta
        from django.utils import timezone
        from core.news_bodies import retry_due
        company = Company.objects.create(name="Discovery Silver Corp.", is_active=True, status="public")
        release = _release(company, title="Asset Purchase Agreement", day=timezone.localtime().date(),
                           body_status="not_found", body_attempts=4)
        checked = timezone.now() - timedelta(days=8)
        NewsRelease.objects.filter(id=release.id).update(body_checked_at=checked)
        release.refresh_from_db()
        with mock.patch("core.news_bodies._plain", side_effect=page("")):
            fetch_and_store_body(release, allow_browser=False, embed=False, count_attempt=False, quick=True)
        release.refresh_from_db()
        self.assertEqual(release.body_status, "not_found")
        self.assertEqual(release.body_checked_at, checked)
        self.assertTrue(retry_due(release.body_status, release.body_attempts, release.body_checked_at))

    def test_a_read_without_its_browser_slot_is_not_an_attempt(self):
        from core.tasks_news_bodies import fetch_release_body_task
        company = Company.objects.create(name="Discovery Silver Corp.", is_active=True, status="public")
        release = _release(company, title="Asset Purchase Agreement")
        with mock.patch("core.tasks_news_bodies._acquire_browser_slot", return_value=None), \
             mock.patch("core.tasks_news_bodies.fetch_release_body_task.max_retries", 0), \
             mock.patch("core.tasks_news_bodies.fetch_and_store_body", return_value="short") as f:
            fetch_release_body_task.apply(args=[release.id]).get()
        self.assertFalse(f.call_args.kwargs["allow_browser"])
        self.assertFalse(f.call_args.kwargs["count_attempt"])
        release.refresh_from_db()
        self.assertEqual(release.body_attempts, 0)
        self.assertIsNone(release.body_checked_at)


class RegistrationTests(TestCase):
    def test_the_worker_knows_every_new_task(self):
        """core.tasks imports the sibling modules; that is what registers them."""
        import core.tasks  # noqa: F401
        from config.celery import app
        for name in ("core.tasks_news_bodies.fetch_release_body_task",
                     "core.tasks_news_bodies.fetch_missing_release_bodies_task",
                     "core.tasks_financing_hygiene.financing_hygiene_task",
                     "core.tasks_socrates.socrates_quality_report_task"):
            self.assertIn(name, app.tasks, name)
        from django.conf import settings
        for entry in settings.CELERY_BEAT_SCHEDULE.values():
            self.assertIn(entry['task'], app.tasks, entry['task'])

    def test_the_test_run_needs_no_broker(self):
        # Without Redis an un-patched apply_async blocked ~100 s on retries
        # (config/settings.py, 2026-11-23).
        from config.celery import app
        self.assertEqual(app.conf.broker_url, "memory://")
        self.assertEqual(app.conf.result_backend, "cache+memory://")


class HttpErrorMappingTests(TestCase):
    def test_a_404_from_the_plain_fetch_is_not_found(self):
        company = Company.objects.create(name="Silverco Mining", is_active=True, status="public")
        release = _release(company, title="Intercepts")
        with mock.patch("core.news_bodies._plain", side_effect=by_url({})):
            status = fetch_and_store_body(release, allow_browser=False)
        self.assertEqual(status, "not_found")

    def test_a_refused_request_is_an_error(self):
        company = Company.objects.create(name="Silverco Mining", is_active=True, status="public")
        release = _release(company, title="Intercepts")
        with mock.patch("core.news_bodies._plain",
                        side_effect=page(status=403, error="HTTPError: 403 Client Error: Forbidden for url: x")):
            status = fetch_and_store_body(release, allow_browser=False)
        self.assertEqual(status, "error")


class UrlRepairTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Silverco Mining", is_active=True, status="public",
                                              last_working_news_url="https://www.silvercomining.com/news")
        self.release = _release(self.company, title="Silverco Intercepts Silver")
        self.release.url = "https://www.silvercomining.com/silverco-intercepts-silver"
        self.release.save(update_fields=["url"])

    def _fetch(self, pages):
        with mock.patch("core.news_bodies._plain", side_effect=by_url(pages)), \
             mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._process_news_item",
                        return_value=1):
            status = fetch_and_store_body(self.release, allow_browser=False)
        self.release.refresh_from_db()
        return status

    def test_alternates_prefer_the_cached_listing_and_stay_on_the_host(self):
        from core.news_bodies import alternate_urls
        alts = alternate_urls(self.release)
        self.assertEqual(alts[0], "https://www.silvercomining.com/news/silverco-intercepts-silver")
        self.assertIn("https://silvercomining.com/news/silverco-intercepts-silver", alts)
        self.assertIn("https://www.silvercomining.com/news-releases/silverco-intercepts-silver", alts)
        self.assertTrue(all("silvercomining.com" in a for a in alts))
        self.assertNotIn(self.release.url, alts)
        self.assertLessEqual(len(alts), 6)

    def test_a_not_found_page_is_repaired_from_an_alternate(self):
        good = "https://www.silvercomining.com/news/silverco-intercepts-silver"
        status = self._fetch({good: page(STRONG)})
        self.assertEqual(status, "stored")
        self.assertEqual(self.release.url, good)
        self.assertEqual(self.release.body_status, "stored")

    def test_without_the_browser_a_weak_text_at_another_address_waits(self):
        # The rule for the stored address holds at the others: a text that
        # does not read like a release, read without the browser, is not
        # stored and the row is not repointed to it.
        good = "https://www.silvercomining.com/news/silverco-intercepts-silver"
        status = self._fetch({good: page(LONG)})
        self.assertEqual(status, "not_found")
        self.assertEqual(self.release.url, "https://www.silvercomining.com/silverco-intercepts-silver")
        self.assertEqual(self.release.full_text, "")

    def test_no_alternate_answers_stays_not_found(self):
        status = self._fetch({})
        self.assertEqual(status, "not_found")
        self.assertEqual(self.release.url, "https://www.silvercomining.com/silverco-intercepts-silver")

    def test_a_rebuilt_site_is_followed_from_its_listing(self):
        moved = "https://www.silvercomining.com/press/2026/silver-intercepts-41"
        listing = (f'<html><body><a href="/press/2026/another">Silverco Closes Financing</a>'
                   f'<a href="{moved}">Silverco Intercepts Silver</a></body></html>').encode()
        text = "Silverco Intercepts Silver\n" + STRONG
        status = self._fetch({"https://www.silvercomining.com/news": page("listing", html=listing),
                              moved: page(text)})
        self.assertEqual(status, "stored")
        self.assertEqual(self.release.url, moved)

    def test_a_listing_link_to_another_release_is_refused(self):
        moved = "https://www.silvercomining.com/press/2026/silver-intercepts-41"
        listing = f'<html><body><a href="{moved}">Silverco Intercepts Silver</a></body></html>'.encode()
        status = self._fetch({"https://www.silvercomining.com/news": page("listing", html=listing),
                              moved: page("Silverco Closes Financing\n" + STRONG)})
        self.assertEqual(status, "not_found")
        self.assertEqual(self.release.url, "https://www.silvercomining.com/silverco-intercepts-silver")

    def _listing(self, *addresses):
        links = ''.join(f'<a href="{a}">Silverco Intercepts Silver</a>' for a in addresses)
        return page("listing", html=f"<html><body>{links}</body></html>".encode())

    def test_the_same_headline_on_another_day_is_another_release(self):
        # Grizzly 16337 (2026-02-27) was moved onto the release of
        # 2026-09-15 under the same words (2026-11-22).
        moved = "https://www.silvercomining.com/press/silver-intercepts"
        later = "Silverco Intercepts Silver\n" + STRONG.replace("October 10, 2026", "March 3, 2027")
        from core import news_bodies
        said = []
        real = news_bodies.dated_otherwise

        def spy(*args):
            said.append(real(*args))
            return said[-1]

        with mock.patch("core.news_bodies.dated_otherwise", side_effect=spy):
            status = self._fetch({"https://www.silvercomining.com/news": self._listing(moved), moved: page(later)})
        self.assertEqual(said, ["dated 2027-03-03 by its dateline"])
        self.assertEqual(status, "not_found")
        self.assertEqual(self.release.url, "https://www.silvercomining.com/silverco-intercepts-silver")
        self.assertEqual(self.release.full_text, "")

    def test_the_link_whose_address_states_the_rows_day_is_tried_first(self):
        # Lahontan's listing names each release's day in its address.
        newer = "https://www.silvercomining.com/press/silverco-intercepts-silver-2027-03-03"
        older = "https://www.silvercomining.com/press/silverco-intercepts-silver-2025-04-01"
        own = "https://www.silvercomining.com/press/silverco-intercepts-silver-2026-10-10"
        status = self._fetch({
            "https://www.silvercomining.com/news": self._listing(newer, older, own),
            newer: page("Silverco Intercepts Silver\n" + STRONG.replace("October 10, 2026", "March 3, 2027")),
            older: page("Silverco Intercepts Silver\n" + STRONG.replace("October 10, 2026", "April 1, 2025")),
            own: page("Silverco Intercepts Silver\n" + STRONG)})
        self.assertEqual(status, "stored")
        self.assertEqual(self.release.url, own)

    def test_a_page_a_few_days_off_waits_for_the_rows_own(self):
        # Goldgroup revised one placement's terms on August 22 and again on
        # August 28, 2025, under the same headline; 8314 (the 22nd) had been
        # moved onto the 28th, the first link under those words.
        later = "https://www.silvercomining.com/press/silverco-intercepts-silver-1-1-1"
        own = "https://www.silvercomining.com/press/silverco-intercepts-silver-1-1"
        status = self._fetch({
            "https://www.silvercomining.com/news": self._listing(later, own),
            later: page("Silverco Intercepts Silver\n" + STRONG.replace("October 10, 2026", "October 16, 2026")),
            own: page("Silverco Intercepts Silver\n" + STRONG)})
        self.assertEqual(status, "stored")
        self.assertEqual(self.release.url, own)

    def test_a_page_a_few_days_off_is_taken_when_nothing_closer_is_found(self):
        near = "https://www.silvercomining.com/press/silverco-intercepts-silver"
        status = self._fetch({
            "https://www.silvercomining.com/news": self._listing(near),
            near: page("Silverco Intercepts Silver\n" + STRONG.replace("October 10, 2026", "October 16, 2026"))})
        self.assertEqual(status, "stored")
        self.assertEqual(self.release.url, near)

    def test_a_misnamed_file_is_taken_on_its_dateline(self):
        # Gemdale's release of 2026-02-23 is the file 2023-02-23_NR-Gemdale-1.pdf.
        moved = "https://www.silvercomining.com/media/2023-10-10_silverco-intercepts-silver"
        status = self._fetch({"https://www.silvercomining.com/news": self._listing(moved),
                              moved: page("Silverco Intercepts Silver\n" + STRONG)})
        self.assertEqual(status, "stored")
        self.assertEqual(self.release.url, moved)


class MovedDayTests(TestCase):
    """address_date / text_dateline: the day a page found by a link states."""

    def test_the_day_an_address_states(self):
        from core.news_bodies import address_date
        cases = {
            "https://metaleromining.com/news/metalero-closes-placement-2026-03-18-doc-89401": date(2026, 3, 18),
            "https://www.grizzlydiscoveries.com/news/2026/rizzlynnouncesrivatelacement20260915060502": date(2026, 9, 15),
            "https://westpointgold.com/2026/11/17/": date(2026, 11, 17),
            "https://www.lahontangoldcorp.com/investors/announcements/x-2025-10-29-qm-5365726347678030/": date(2025, 10, 29),
            "https://www.standarduranium.ca/news-releases/closes-final-tranche-20260804": date(2026, 8, 4),
            "https://www.copperfoxmetals.com/news/151889": None,
            "https://lahontangoldcorp.com/wp-content/uploads/2025/04/PR-Announce-Placement-08APR2025-v2.pdf": None,
            "https://x.com/news/drills-20000-metres": None,
            "https://x.com/news/2025-01-02-update-2025-03-04": None,   # two days: no answer
        }
        for url, expected in cases.items():
            self.assertEqual(address_date(url), expected, url)

    def test_the_dateline_past_the_headline(self):
        from core.news_bodies import text_dateline
        title = "Kainantu Closes First Tranche"
        self.assertEqual(text_dateline(title, f"{title} Download PDF VANCOUVER, BC, Nov. 3, 2022 /CNW/ - Kainantu "
                                              "Resources Ltd. closed the offering originally announced on October 19, 2022."),
                         date(2022, 11, 3))
        self.assertEqual(text_dateline(title, f"February 13, 2025 Press Release {title} White Rock, British Columbia , "
                                              "February 13, 2025 – Honey Badger"), date(2025, 2, 13))
        self.assertEqual(text_dateline(title, f"{title} Perth, 13 February 2025 - the Company"), date(2025, 2, 13))
        self.assertEqual(text_dateline(title, f"{title} Vancouver, British Columbia (April 11, 2025) Goldgroup"),
                         date(2025, 4, 11))

    def test_a_date_the_release_refers_back_to_is_not_its_dateline(self):
        from core.news_bodies import text_dateline
        title = "Osisko Reports Fourth Quarter Results"
        self.assertIsNone(text_dateline(title, f"{title} HIGHLIGHTS Q4 2025 (at December 31, 2025) Financial: the "
                                               "suspension after the incident that occurred on January 22, 2026"))
        self.assertIsNone(text_dateline(title, f"{title} further to its news release of May 27, 2025, the Company"))
        self.assertIsNone(text_dateline(title, f"{title} for the year ended December 31, 2025"))


class PasteBoxTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient
        self.company = Company.objects.create(name="Discovery Silver Corp.", is_active=True, status="public")
        self.release = _release(self.company, title="Discovery Silver Reports Drill Results",
                                body_status="error", body_attempts=MAX_ATTEMPTS)
        self.admin = get_user_model().objects.create_user(username="adm", email="adm@x.test",
                                                           password="x" * 16, is_superuser=True)
        self.api = APIClient()
        self.api.force_authenticate(self.admin)

    def test_a_pasted_body_is_stored_and_embedded(self):
        with mock.patch("mcp_servers.news_content_processor.NewsContentProcessor._process_news_item",
                        return_value=3) as p:
            r = self.api.post("/api/admin/news-bodies/paste/",
                              {"release_id": self.release.id, "text": LONG,
                               "url": "https://discoverysilver.com/news/drill-results/default.aspx"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertTrue(r.data["stored"])
        self.release.refresh_from_db()
        self.assertEqual(self.release.body_status, "stored")
        self.assertEqual(self.release.url, "https://discoverysilver.com/news/drill-results/default.aspx")
        self.assertEqual(self.release.body_attempts, MAX_ATTEMPTS)  # a paste is not an attempt
        self.assertEqual(p.call_args.kwargs["existing_text"], LONG)

    def test_junk_is_refused_and_nothing_written(self):
        r = self.api.post("/api/admin/news-bodies/paste/",
                          {"release_id": self.release.id, "text": "Just a moment... Checking your browser before accessing." + " x" * 300},
                          format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("challenge page", r.data["error"])
        self.release.refresh_from_db()
        self.assertEqual(self.release.body_status, "error")
        self.assertEqual(self.release.full_text, "")

    def test_only_superusers(self):
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient
        user = get_user_model().objects.create_user(username="u", email="u@x.test", password="x" * 16)
        api = APIClient()
        api.force_authenticate(user)
        r = api.post("/api/admin/news-bodies/paste/", {"release_id": self.release.id, "text": LONG}, format="json")
        self.assertEqual(r.status_code, 403)



class BoardTests(TestCase):
    """GET /api/admin/news-bodies/: the coverage table."""

    def test_a_release_with_several_chunks_counts_once(self):
        from datetime import timedelta
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient
        from core.models import NewsChunk
        company = Company.objects.create(name="Gold Terra Resource Corp.", is_active=True, status="public")
        day = date.today() - timedelta(days=4)
        chunked = _release(company, title="Chunked", day=day, full_text=LONG, body_status="stored")
        _release(company, title="Not chunked", day=day)
        for i in range(3):
            NewsChunk.objects.create(news_release=chunked, company=company, content_type="news_release",
                                     chunk_index=i, text=LONG[:200], token_count=40)
        api = APIClient()
        api.force_authenticate(get_user_model().objects.create_user(
            username="board", email="board@x.test", password="x" * 16, is_superuser=True))
        r = api.get("/api/admin/news-bodies/?days=30")
        self.assertEqual(r.status_code, 200)
        bucket = next(b for b in r.data["coverage"] if b["bucket"] == "2-7 days")
        self.assertEqual((bucket["releases"], bucket["with_text"], bucket["with_chunks"]), (2, 1, 1))
