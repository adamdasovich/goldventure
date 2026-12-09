"""LIFE marks read from the releases (core/life_flags.py, 2026-12-09)."""

import io
import tempfile
from datetime import date
from decimal import Decimal

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings

from core import life_flags

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

LIFE_TEXT = (
    "Northern Bluff Resources Inc. is pleased to announce that it has closed its previously announced "
    "private placement. The Units were issued to Canadian purchasers pursuant to the listed issuer "
    "financing exemption under Part 5A of National Instrument 45-106. The securities are not subject to a "
    "hold period."
)
PLAIN_TEXT = (
    "Northern Bluff Resources Inc. is pleased to announce that it has closed its non-brokered private "
    "placement of 5,000,000 units. All securities are subject to a hold period of four months and one day. "
    "The updated study gives a life of mine of eleven years."
)


def _company(name="Northern Bluff Resources", ticker="NBX"):
    from core.models import Company
    return Company.objects.create(name=name, status="public", exchange="tsxv", ticker_symbol=ticker,
                                  is_active=True)


def _release(company, title, text, day=date(2026, 11, 2), n=[0]):
    from core.models import NewsRelease
    n[0] += 1
    return NewsRelease.objects.create(company=company, title=title, release_type="financing", release_date=day,
                                      url=f"https://nbx.test/news/{n[0]}", full_text=text)


def _flag(release, extracted=None):
    from core.models import NewsReleaseFlag
    return NewsReleaseFlag.objects.create(news_release=release, detected_keywords=["private placement"],
                                          extracted_terms=extracted)


def _round(company, flag=None, is_life=False, kind="private_placement", notes="", url="", **kw):
    from core.models import Financing
    values = dict(company=company, financing_type=kind, status="closed", is_closed=True, is_life=is_life,
                  announced_date=date(2026, 11, 2), closing_date=date(2026, 11, 20),
                  amount_raised_usd=Decimal("1000000"), source_news_flag=flag, notes=notes,
                  press_release_url=url)
    values.update(kw)
    f = Financing.objects.create(**values)
    if flag is not None:
        flag.created_financing = f
        flag.save(update_fields=["created_financing"])
    return f


class NamesExemptionTests(SimpleTestCase):
    def test_the_forms_a_release_writes(self):
        for text in (
            "pursuant to the listed issuer financing exemption under Part 5A",
            "the “Listed Issuer Financing Exemption”",
            "Closes Fully-Subscribed C$9 Million Life Offering of Units",
            "the “LIFE Offering”",
            "each, a LIFE Unit",
            "sold in reliance of Part 5A.2 of National Instrument 45-106",
            "Form 45-106F19 Listed Issuer Financing Exemption Offering",
            "as amended by Coordinated Blanket Order 45-935",
        ):
            self.assertTrue(life_flags.names_exemption(text), text)

    def test_the_word_alone_is_not_the_exemption(self):
        for text in (
            "a life of mine of eleven years",
            "UPDATED STUDY EXTENDS LIFE OF MINE TO 14 YEARS",
            "the mine life was extended",
            "shelf life", "half-life", "Part 5 of the instrument", "", None,
        ):
            self.assertFalse(life_flags.names_exemption(text), text)

    def test_sentences_are_the_ones_that_name_it(self):
        got = life_flags.exemption_sentences(LIFE_TEXT)
        self.assertEqual(len(got), 1)
        self.assertIn("listed issuer financing exemption", got[0])
        self.assertEqual(life_flags.exemption_sentences(PLAIN_TEXT), [])

    def test_a_long_sentence_is_cut_around_the_name(self):
        text = ("word " * 200) + "pursuant to the listed issuer financing exemption " + ("word " * 200) + "."
        (got,) = life_flags.exemption_sentences(text, width=120)
        self.assertLessEqual(len(got), 120)
        self.assertIn("listed issuer financing", got)


class CandidateTests(TestCase):
    def setUp(self):
        self.co = _company()

    def ids(self):
        return [c["financing"].id for c in life_flags.candidates()]

    def test_a_round_whose_release_names_it_is_listed(self):
        f = _round(self.co, _flag(_release(self.co, "Northern Bluff Closes Private Placement", LIFE_TEXT)))
        (c,) = life_flags.candidates()
        self.assertEqual(c["financing"].id, f.id)
        self.assertEqual(len(c["releases"]), 1)
        self.assertIn("listed issuer financing exemption", c["releases"][0]["sentences"][0])
        self.assertEqual(c["flags_read_as_life"], [])

    def test_notes_alone_never_list_a_round(self):
        # The old command's fault: 81 of its 82 hits were notes like these.
        _round(self.co, _flag(_release(self.co, "Northern Bluff Closes Private Placement", PLAIN_TEXT)),
               notes="Four-month hold period; LIFE is not mentioned. Separate from the LIFE offering (#12).")
        self.assertEqual(self.ids(), [])

    def test_marked_settled_deleted_and_debt_rounds_are_not_listed(self):
        def flag():
            return _flag(_release(self.co, "Northern Bluff Closes LIFE Offering", LIFE_TEXT))
        _round(self.co, flag(), is_life=True)
        _round(self.co, flag(), notes="LIFE read 2026-12-09: not marked. The LIFE offering is round #7.")
        _round(self.co, flag(), is_deleted=True)
        _round(self.co, flag(), kind="debt")
        self.assertEqual(self.ids(), [])

    def test_a_title_in_title_case_counts(self):
        f = _round(self.co, _flag(_release(self.co, "Northern Bluff Announces Non-Brokered Life Offering", "")))
        (c,) = life_flags.candidates()
        self.assertEqual(c["financing"].id, f.id)
        self.assertEqual(c["releases"][0]["sentences"], [])

    def test_life_of_mine_in_capitals_is_not_a_hit(self):
        _round(self.co, _flag(_release(self.co, "NORTHERN BLUFF EXTENDS LIFE OF MINE AND CLOSES PLACEMENT",
                                       PLAIN_TEXT)))
        self.assertEqual(self.ids(), [])

    def test_a_flag_read_as_life_lists_the_round_without_a_text(self):
        flag = _flag(_release(self.co, "Northern Bluff Closes $5 Million Financing", ""),
                     extracted={"is_life": True, "stage": "final_closing"})
        f = _round(self.co, flag)
        (c,) = life_flags.candidates()
        self.assertEqual((c["financing"].id, c["flags_read_as_life"], c["releases"]), (f.id, [flag.id], []))

    def test_every_tie_is_read(self):
        from core.models import FinancingAmendment
        # the announcement's flag points at the round; the upsize is an amendment's flag;
        # the closing is only the round's press_release_url
        f = _round(self.co, _flag(_release(self.co, "Northern Bluff Announces Financing", PLAIN_TEXT)))
        self.assertEqual(self.ids(), [])
        upsize = _flag(_release(self.co, "Northern Bluff Upsizes Financing", LIFE_TEXT, day=date(2026, 11, 5)))
        FinancingAmendment.objects.create(financing=f, kind="upsize", previous_amount=Decimal("1"),
                                          new_amount=Decimal("2"), effective_date=date(2026, 11, 5),
                                          source_news_flag=upsize)
        self.assertEqual(self.ids(), [f.id])

        other = _company("Kestrel Ridge Mining", "KRM")
        closing = _release(other, "Kestrel Ridge Closes Financing", LIFE_TEXT, day=date(2026, 11, 20))
        g = _round(other, url=closing.url)
        self.assertEqual(sorted(self.ids()), sorted([f.id, g.id]))
        # the same address under another company is not this round's release
        h = _round(self.co, url=closing.url)
        self.assertNotIn(h.id, self.ids())

    def test_asking_for_ids_reads_only_those(self):
        a = _round(self.co, _flag(_release(self.co, "Northern Bluff Closes LIFE Offering", LIFE_TEXT)))
        b = _round(self.co, _flag(_release(self.co, "Northern Bluff Closes Second LIFE Offering", LIFE_TEXT)))
        self.assertEqual([c["financing"].id for c in life_flags.candidates([b.id])], [b.id])
        self.assertEqual(life_flags.waiting_count(), 2)
        self.assertEqual(a.is_life, False)

    def test_mark_and_settle(self):
        release = _release(self.co, "Northern Bluff Closes LIFE Offering", LIFE_TEXT)
        f = _round(self.co, _flag(release), notes="Created from news flag.")
        g = _round(self.co, _flag(_release(self.co, "Northern Bluff Closes Concurrent Placement", LIFE_TEXT)))
        life_flags.mark(f, release.id, date(2026, 12, 9))
        life_flags.settle(g, "The LIFE  offering is\nround #7.", date(2026, 12, 9))
        f.refresh_from_db()
        g.refresh_from_db()
        self.assertTrue(f.is_life)
        self.assertEqual(f.notes, "Created from news flag.\n"
                         f"is_life set 2026-12-09: its release (R{release.id}) says securities were sold "
                         "under the Listed Issuer Financing Exemption.")
        self.assertFalse(g.is_life)
        self.assertEqual(g.notes, "LIFE read 2026-12-09: not marked. The LIFE offering is round #7.")
        self.assertTrue(life_flags.is_settled(g.notes))
        self.assertEqual(self.ids(), [])

    def test_mail_line_only_when_something_waits(self):
        self.assertEqual(life_flags.mail_lines(), [])
        _round(self.co, _flag(_release(self.co, "Northern Bluff Closes LIFE Offering", LIFE_TEXT)))
        lines = life_flags.mail_lines()
        self.assertEqual(lines[0], "")
        self.assertIn("not marked and not read: 1", lines[1])


@override_settings(CACHES=LOCMEM)
class CommandTests(TestCase):
    def setUp(self):
        self.co = _company()
        self.release = _release(self.co, "Northern Bluff Closes LIFE Offering", LIFE_TEXT)
        self.life = _round(self.co, _flag(self.release))
        self.beside = _round(self.co, _flag(_release(self.co, "Northern Bluff Closes Concurrent Placement",
                                                     LIFE_TEXT)))

    def run_command(self, *args):
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, override_settings(BASE_DIR=tmp):
            call_command("backfill_life_flag", *args, stdout=out)
        return out.getvalue()

    def reload(self):
        self.life.refresh_from_db()
        self.beside.refresh_from_db()

    def test_the_list_shows_the_sentence_and_writes_nothing(self):
        out = self.run_command()
        self.assertIn(f"#{self.life.id}", out)
        self.assertIn(f"R{self.release.id}", out)
        self.assertIn("listed issuer financing exemption", out)
        self.assertIn("2 unmarked equity round(s) to read", out)
        self.reload()
        self.assertFalse(self.life.is_life)

    def test_a_bare_apply_is_refused(self):
        with self.assertRaises(CommandError) as ctx:
            self.run_command("--apply")
        self.assertIn("Nothing is marked without ids", str(ctx.exception))
        self.reload()
        self.assertFalse(self.life.is_life or self.beside.is_life)

    def test_ids_without_apply_is_a_dry_run(self):
        out = self.run_command("--ids", str(self.life.id))
        self.assertIn("Dry run", out)
        self.reload()
        self.assertFalse(self.life.is_life)

    def test_apply_marks_the_ids_and_settles_the_rest(self):
        out = self.run_command("--ids", str(self.life.id), "--not-life", str(self.beside.id),
                               "--reason", "The LIFE offering is the round beside it.", "--apply")
        self.assertIn("is_life set on 1 round(s); 1 read and left unmarked", out)
        self.assertIn("backup:", out)
        self.reload()
        self.assertTrue(self.life.is_life)
        self.assertIn(f"(R{self.release.id})", self.life.notes)
        self.assertFalse(self.beside.is_life)
        self.assertIn("LIFE read ", self.beside.notes)
        self.assertIn("The LIFE offering is the round beside it.", self.beside.notes)
        self.assertIn("0 unmarked equity round(s) to read", self.run_command())

    def test_refusals(self):
        with self.assertRaises(CommandError):
            self.run_command("--not-life", str(self.beside.id), "--apply")          # no reason
        with self.assertRaises(CommandError):
            self.run_command("--ids", f"{self.life.id}", "--not-life", f"{self.life.id}", "--reason", "x")
        with self.assertRaises(CommandError):
            self.run_command("--ids", "999999")
        with self.assertRaises(CommandError):
            self.run_command("--ids", "abc")
        marked = _round(self.co, is_life=True)
        with self.assertRaises(CommandError):
            self.run_command("--ids", str(marked.id))
        debt = _round(self.co, kind="debt")
        with self.assertRaises(CommandError):
            self.run_command("--ids", str(debt.id))


class HygieneCountTests(TestCase):
    def test_the_nightly_run_counts_the_rounds_to_read(self):
        from unittest.mock import patch
        from core import tasks_financing_hygiene as hygiene
        co = _company()
        _round(co, _flag(_release(co, "Northern Bluff Closes LIFE Offering", LIFE_TEXT)))
        with patch.object(hygiene, "call_command"):
            out = hygiene.financing_hygiene_task()
        self.assertEqual(out["life_marks_to_read"], 1)

    def test_a_failing_count_does_not_fail_the_run(self):
        from unittest.mock import patch
        from core import tasks_financing_hygiene as hygiene
        with patch.object(hygiene, "call_command"), \
                patch("core.life_flags.waiting_count", side_effect=RuntimeError("boom")):
            out = hygiene.financing_hygiene_task()
        self.assertIsNone(out["life_marks_to_read"])
        self.assertIn("rounds_with_gaps", out)
