"""Phrase of the Week (core/phrase_of_the_week.py, 2026-12-05)."""

from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from core import phrase_of_the_week as pw

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
WEEK = date(2026, 12, 4)  # a Friday


class MeasureTests(SimpleTestCase):
    def test_weeks_are_named_by_their_friday(self):
        self.assertEqual(pw.friday_on_or_after(date(2026, 12, 5)), date(2026, 12, 11))
        self.assertEqual(pw.friday_on_or_after(WEEK), WEEK)
        self.assertEqual(pw.friday_on_or_before(date(2026, 12, 5)), WEEK)
        self.assertEqual(pw.week_window(WEEK), (date(2026, 11, 28), WEEK))
        self.assertEqual(pw.record_window(WEEK)[0], WEEK - timedelta(days=89))

    def test_a_grade_is_a_number_with_a_grade_unit(self):
        self.assertTrue(pw.gives_grade("Karus Hits 4.6 Metres of 8.2 g/t Gold Confirming High-Grade Controls"))
        self.assertTrue(pw.gives_grade("a high-grade vein returned 0.70 m of 12.05% Cu"))
        self.assertFalse(pw.gives_grade("Emperor Hits High-Grade Gold Near Surface"))
        # A share of ownership is no grade.
        self.assertFalse(pw.gives_grade("its 100% owned high-grade project"))

    def test_a_size_is_an_area_or_kilometres_of_strike_never_a_distance(self):
        self.assertTrue(pw.gives_size("a district-scale land package spanning 20,078 hectares"))
        self.assertTrue(pw.gives_size("the 2,149 km² district-scale Whale Cove Project"))
        self.assertTrue(pw.gives_size("covering more than 110 km of strike length"))
        self.assertTrue(pw.gives_size("land package that spans 110 kilometres along the shear zone"))
        self.assertFalse(pw.gives_size("Our district-scale project is approximately 26 km from Hammond Reef"))
        self.assertFalse(pw.gives_size("two gold systems approximately 30 km apart"))
        self.assertFalse(pw.gives_size("a district-scale property located 75 kilometres northeast of Timmins"))

    def test_a_depth_needs_a_length_and_a_word_of_depth(self):
        self.assertTrue(pw.gives_depth("1.47 g/t Au over 450.2 m from surface, near-surface high grade zone"))
        self.assertTrue(pw.gives_depth("near-surface mineralization to a vertical depth of 120 metres"))
        self.assertFalse(pw.gives_depth("returned 25 m of near-surface oxide mineralization"))
        self.assertFalse(pw.gives_depth("near-surface potential at depth"))

    def test_the_first_sentence_that_says_it_is_the_headline_when_the_headline_does(self):
        rx = pw.NEAR_SURFACE
        self.assertEqual(pw.first_sentence("Near-Surface Gold at Bluff", "Body.", rx), "Near-Surface Gold at Bluff")
        text = "The company drilled 12 holes. Mineralization is near-surface at 30 m depth. Assays pending."
        self.assertEqual(pw.first_sentence("Drill update", text, rx), "Mineralization is near-surface at 30 m depth.")

    def test_core_names_drop_the_legal_form_and_trade_words(self):
        self.assertEqual(pw._core_names("Kestrel Ridge Mining Corp."), ["Kestrel Ridge Mining", "Kestrel Ridge"])
        self.assertEqual(pw._core_names("Gold Corp"), [])  # one generic word is not looked for
        self.assertEqual(pw._core_names("The Arya Resources Ltd."), ["Arya Resources", "Arya"])

    def test_the_example_may_not_name_a_company_or_a_person(self):
        companies = [(1, "Kestrel Ridge Mining"), (1, "Kestrel Ridge")]
        people = ["Jane Holloway"]
        self.assertEqual(pw.example_problems("", companies, people), ["The example is empty."])
        self.assertEqual(pw.example_problems("Northern Bluff Resources announces C$5,000,000.", companies, people), [])
        self.assertIn("Names a company on file: Kestrel Ridge.",
                      pw.example_problems("Kestrel Ridge announces a placement.", companies, people))
        self.assertIn("Names a person on a management table: Jane Holloway.",
                      pw.example_problems("Its CEO, Jane Holloway, says demand is strong.", companies, people))

    def test_every_template_fills_from_its_own_figures(self):
        for key, practice in pw.PRACTICES.items():
            figs = {k: {"value": 3, "display": "3", "set": "week"}
                    for p in practice.paragraphs for k in pw._TOKEN.findall(p)}
            result = {"figures": figs, "sets": {"week": [], "record": []}}
            r = pw.render(key, result, practice.example)
            text = pw.plain_text(r)
            self.assertNotIn("{", text, key)
            self.assertNotIn("?", "".join(s["text"] for p in r["paragraphs"] for s in p if s.get("figure")), key)
            self.assertTrue(r["title"].startswith('Phrase of the week: "'), key)
            # Every figure written says what its rows are.
            self.assertTrue(r["figures"])
            for k, fig in r["figures"].items():
                self.assertTrue(fig["label"], (key, k))

            class E:
                pass
            e = E()
            e.practice, e.figures, e.week_ending = key, result, WEEK
            post = pw.x_text(e)
            url = pw.page_url(WEEK, pw.X_UTM)
            self.assertLessEqual(len(post) - len(url) + pw.X_LINK_CHARS, pw.X_MAX, key)
            self.assertIn("utm_source=x", post)

    def test_a_figure_points_at_its_rows(self):
        result = {"figures": {"closed": {"value": 3, "display": "3", "set": "record"},
                              "below": {"value": 1, "display": "1", "set": "record", "where": "below"}},
                  "sets": {"record": [{"verdict": "below"}, {"verdict": "at"}, {"verdict": "above"}]}}
        self.assertEqual(len(pw.rows_of(result, "closed")), 3)
        self.assertEqual(pw.rows_of(result, "below"), [{"verdict": "below"}])


_SEQ = iter(range(1, 10_000))


def _company(name, **kw):
    from core.models import Company
    return Company.objects.create(name=name, status="public", exchange="tsxv", ticker_symbol=f"T{next(_SEQ)}",
                                  is_active=True, **kw)


def _release(company, day, title, text="", url=None):
    from core.models import NewsRelease
    return NewsRelease.objects.create(company=company, title=title, release_type="financing", release_date=day,
                                      url=url or f"https://news.test/{next(_SEQ)}",
                                      full_text=text, body_status="stored")


def _round(company, announced, first, closed=None, closed_on=None):
    from core.models import Financing
    return Financing.objects.create(
        company=company, financing_type="private_placement",
        status="closed" if closed_on else "announced", is_closed=bool(closed_on),
        announced_date=announced, closing_date=closed_on, original_amount=Decimal(str(first)),
        amount_raised_usd=Decimal(str(closed if closed is not None else first)))


@override_settings(CACHES=LOCMEM)
class UpToTests(TestCase):
    def setUp(self):
        cache.clear()
        self.cos = [_company(f"Alpha{i} Explorers") for i in range(4)]

    def _up_to(self, company, day, amount, first, closed=None, closed_on=None):
        _release(company, day, f"{company.name} Announces Private Placement of up to ${amount:,}",
                 f"{company.name} announces a non-brokered private placement of up to ${amount:,}.")
        return _round(company, day, first, closed, closed_on)

    def test_the_week_counts_up_to_rounds_and_the_record_places_each_close(self):
        a, b, c, d = self.cos
        self._up_to(a, date(2026, 12, 1), 1_000_000, 1_000_000)
        self._up_to(b, date(2026, 12, 2), 2_000_000, 2_000_000)
        self._up_to(c, date(2026, 12, 3), 500_000, 500_000)
        # A round announced without "up to" is not counted.
        _release(d, date(2026, 12, 3), "Delta Announces Private Placement", "A placement of $750,000.")
        _round(d, date(2026, 12, 3), 750_000)
        # The record: closed in the 90 days, below / at / above the amount first announced.
        self._up_to(a, date(2026, 10, 1), 1_000_000, 1_000_000, 600_000, date(2026, 10, 20))
        self._up_to(b, date(2026, 10, 2), 2_000_000, 2_000_000, 2_000_000, date(2026, 10, 21))
        self._up_to(c, date(2026, 10, 3), 500_000, 500_000, 750_000, date(2026, 10, 22))
        # The same round on file twice is counted once.
        _round(c, date(2026, 10, 3), 500_000, 750_000, date(2026, 10, 22))
        res = pw.run("up_to", WEEK)
        f = {k: v["display"] for k, v in res["figures"].items()}
        self.assertEqual((f["week"], f["closed"], f["below"], f["at"], f["above"], f["median"]),
                         ("3", "3", "1", "1", "1", "100%"))
        self.assertTrue(pw.qualifies(res) is False)  # the record has 3 rows, under MIN_RECORD_ROWS
        with mock.patch.object(pw, "MIN_RECORD_ROWS", 3):
            self.assertTrue(pw.qualifies(res))
        self.assertEqual(len(pw.rows_of(res, "below")), 1)
        self.assertIn("first announced", pw.rows_of(res, "below")[0]["detail"])


class SaysUpToTests(SimpleTestCase):
    """The "up to" of the round itself, in a sentence about the offering
    (2026-12-11, the first draft's record read on production)."""

    @staticmethod
    def _rel(title, text=""):
        return type("R", (), {"title": title, "full_text": text})()

    def test_the_offerings_own_up_to(self):
        self.assertEqual(pw.says_up_to(self._rel("Sranan Gold Announces Up To C$2 Million Private Placement")),
                         "Up To C$2 Million")
        self.assertTrue(pw.says_up_to(self._rel(
            "Torr Metals Announces Financing",
            "a non-brokered private placement to raise aggregate gross proceeds of up to $1,000,000 (the Offering)")))

    def test_a_line_break_inside_the_sentence(self):
        text = ("The Offering will consist of up to 7,692,307 flow-through common shares (the\n"
                "FT Shares) at a price of $0.26 per FT Share, for total gross proceed of up to $2.0 Million.")
        self.assertEqual(pw.says_up_to(self._rel("Inventus announces $2.0 million financing", text)),
                         "up to $2.0 Million")

    def test_up_to_approximately(self):
        text = "a best efforts private placement for aggregate gross proceeds of up to approximately $14 million."
        self.assertEqual(pw.says_up_to(self._rel("Galway Metals Announces Placement", text)),
                         "up to approximately $14 million")

    def test_other_payments_and_options_are_not_the_round(self):
        for text in (
            "Nana is further entitled to receive up to US$21,000,000 in contingent milestone payments.",
            "Agnico Eagle may earn up to 70% interest by funding up to $60 million in exploration expenditures.",
            "Closing of the Offering includes the Underwriter's option to purchase an additional 15% of the "
            "Units for additional gross proceeds of up to approximately C$835,200.",
        ):
            self.assertIsNone(pw.says_up_to(self._rel("Company Closes Financing", text)), text)


@override_settings(CACHES=LOCMEM)
class PublishTests(TestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.editor = User.objects.create_user(username="ed", email="ed@x.test", password="x" * 14,
                                               is_superuser=True, is_staff=True)
        self.reader = User.objects.create_user(username="rd", email="rd@x.test", password="x" * 14)
        for i in range(3):
            co = _company(f"Bravo{i} Gold")
            _release(co, date(2026, 12, 2), f"Bravo{i} Hits High-Grade Gold", "Body.")
            for j in range(4):
                _release(co, date(2026, 11, 1) + timedelta(days=j),
                         f"Bravo{i} Reports High-Grade Results of {j + 1}.5 g/t Gold" if j % 2 else
                         f"Bravo{i} Expands High-Grade Zone {j}", "Body.")

    def _draft(self):
        with mock.patch.object(pw, "MIN_RECORD_ROWS", 10):
            return pw.make_draft(WEEK, "high_grade")

    def test_a_draft_carries_the_figures_and_the_default_example(self):
        e = self._draft()
        f = {k: v["display"] for k, v in e.figures["figures"].items()}
        self.assertEqual((f["week"], f["week_companies"], f["record"], f["with"]), ("3", "3", "15", "6"))
        self.assertEqual(e.example, pw.PRACTICES["high_grade"].example)
        self.assertEqual(e.status, "draft")
        self.assertTrue(all(g["ok"] for g in pw.guards(e)))

    def test_publish_refuses_a_figure_that_moved_and_a_failed_check(self):
        e = self._draft()
        seen = e.figures_hash
        co = _company("Charlie Metals")
        _release(co, date(2026, 12, 3), "Charlie Hits High-Grade Silver", "Body.")
        with self.assertRaises(pw.FiguresChanged):
            pw.publish(e, seen, self.editor)
        e.refresh_from_db()
        self.assertNotEqual(e.figures_hash, seen)
        self.assertEqual(e.status, "draft")
        e.example = "Bravo0 Gold says it is high-grade."
        e.save()
        with self.assertRaises(pw.Blocked) as b:
            pw.publish(e, e.figures_hash, self.editor)
        self.assertIn("Names a company on file", " ".join(b.exception.problems))
        e.example = pw.PRACTICES["high_grade"].example
        e.save()
        out = pw.publish(e, e.figures_hash, self.editor)
        self.assertEqual(out.status, "published")
        self.assertEqual(out.rendered["title"], 'Phrase of the week: "high-grade"')
        self.assertEqual(out.published_by, self.editor)

    def test_public_endpoints_show_only_what_is_published(self):
        client = APIClient()
        e = self._draft()
        self.assertEqual(client.get(f"/api/phrase-of-the-week/{WEEK}/").status_code, 404)
        pw.publish(e, e.figures_hash, self.editor)
        r = client.get(f"/api/phrase-of-the-week/{WEEK}/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["figures"]["week"], {
            "display": "3", "rows": 3, "label": 'headlines of the past 7 days that said "high-grade"'})
        rows = client.get(f"/api/phrase-of-the-week/{WEEK}/rows/with/").json()["rows"]
        self.assertEqual(len(rows), 6)
        self.assertTrue(all(row["verdict"] for row in rows))
        self.assertEqual(client.get(f"/api/phrase-of-the-week/{WEEK}/rows/nope/").status_code, 404)
        lst = client.get("/api/phrase-of-the-week/").json()
        self.assertEqual(lst["results"][0]["week_ending"], WEEK.isoformat())
        pw.add_correction(e, "The record figure counted one release twice.", self.editor)
        self.assertEqual(client.get(f"/api/phrase-of-the-week/{WEEK}/").json()["corrections"][0]["text"],
                         "The record figure counted one release twice.")
        pw.withdraw(e)
        self.assertEqual(client.get(f"/api/phrase-of-the-week/{WEEK}/").status_code, 404)
        self.assertEqual(client.get("/api/phrase-of-the-week/").json()["results"], [])

    def test_the_editor_pages_are_for_superusers_only(self):
        client = APIClient()
        client.force_authenticate(self.reader)
        self.assertEqual(client.get("/api/admin/phrase-of-the-week/").status_code, 403)
        client.force_authenticate(self.editor)
        with mock.patch.object(pw, "MIN_RECORD_ROWS", 10):
            r = client.post("/api/admin/phrase-of-the-week/draft/", {"week": WEEK.isoformat(),
                                                                    "practice": "high_grade"}, format="json")
            self.assertEqual(r.status_code, 200)
            entry = r.json()
            self.assertEqual(client.post("/api/admin/phrase-of-the-week/draft/", {"week": "2026-12-03"},
                                         format="json").status_code, 400)
            r = client.patch(f"/api/admin/phrase-of-the-week/{entry['id']}/", {"example": "Another example."},
                             format="json")
            self.assertEqual(r.json()["example"], "Another example.")
            r = client.post(f"/api/admin/phrase-of-the-week/{entry['id']}/publish/", {"seen_hash": "stale"},
                            format="json")
            self.assertEqual(r.status_code, 409)
            r = client.post(f"/api/admin/phrase-of-the-week/{entry['id']}/publish/",
                            {"seen_hash": r.json()["entry"]["figures_hash"]}, format="json")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["status"], "published")
            r = client.get(f"/api/admin/phrase-of-the-week/?week={WEEK}")
            self.assertEqual(r.json()["entry"]["status"], "published")
            self.assertEqual({c["key"] for c in r.json()["candidates"]}, set(pw.PRACTICES))

    def test_the_snapshot_email_carries_a_published_entry_only(self):
        e = self._draft()
        self.assertEqual(pw.email_block_html(WEEK), "")
        pw.publish(e, e.figures_hash, self.editor)
        html = pw.email_block_html(WEEK)
        self.assertIn("Phrase of the week: &quot;high-grade&quot;", html)
        self.assertIn(f"phrase-of-the-week/{WEEK}?utm_source=email", html)
        self.assertIn("#rows-week", html)
        self.assertIn("An example, fictional:", html)

    def test_the_reply_goes_under_the_friday_post_once(self):
        e = self._draft()
        self.assertIsNone(pw.post_reply_to_weekly(WEEK, "111"))  # nothing published
        pw.publish(e, e.figures_hash, self.editor)
        with mock.patch("core.social.x_client.post_to_x", return_value={"id": "222"}) as post:
            self.assertEqual(pw.post_reply_to_weekly(WEEK, "111"), "222")
            self.assertEqual(post.call_args.kwargs["reply_to"], "111")
            self.assertIsNone(pw.post_reply_to_weekly(WEEK, "111"))
            self.assertEqual(post.call_count, 1)

    def test_the_default_practice_rotates(self):
        from core.models import PhraseOfTheWeek
        cands = [{"key": k, "qualifies": True, "last_published": None, "week_companies": 5} for k in pw.PRACTICES]
        self.assertEqual(pw.choose(WEEK, cands)["key"], "up_to")
        cands[0]["last_published"] = "2026-11-27"
        self.assertEqual(pw.choose(WEEK, cands)["key"], "upsized")
        for c in cands:
            c["qualifies"] = False
        self.assertIsNone(pw.choose(WEEK, cands))
        self.assertEqual(PhraseOfTheWeek.objects.count(), 0)


@override_settings(CACHES=LOCMEM)
class DraftTaskTests(TestCase):
    def test_the_friday_task_drafts_and_tells_the_report_recipients(self):
        from core.models import PhraseOfTheWeek
        from core.tasks_phrase import draft_phrase_of_the_week_task
        for i in range(3):
            co = _company(f"Delta{i} Gold")
            for j in range(4):
                _release(co, WEEK - timedelta(days=j), f"Delta{i} Hits High-Grade Gold {j}", "Body.")
        with mock.patch("core.trading_calendar.today_et", return_value=WEEK), \
                mock.patch("core.socrates_quality.report_recipients", return_value=["editor@x.test"]), \
                mock.patch("core.email_service.EmailService._send_html", return_value=True) as send:
            out = draft_phrase_of_the_week_task.apply().get()
        self.assertEqual(out, {"week": WEEK.isoformat(), "practice": "high_grade", "status": "draft"})
        self.assertEqual(PhraseOfTheWeek.objects.get().practice, "high_grade")
        to, subject, _html, text = send.call_args.args[:4]
        self.assertEqual(to, "editor@x.test")
        self.assertIn("a draft for December 4 waits", subject)
        self.assertIn("Checks:", text)
        self.assertIn("/admin/phrase-of-the-week?week=2026-12-04", text)
