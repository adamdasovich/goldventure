"""The index-member badge email (core/management/commands/send_badge_outreach.py, 2026-12-08).

Who is written to around a quarterly review, what the email says, and that its
badge HTML is the one the site gives (frontend/lib/indexEmbed.ts).
"""
import tempfile
from datetime import date
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase

from core.management.commands import send_badge_outreach as cmd
from core.models import Company, IndexConstituent, IndexDefinition, IndexEvent


class RenderTests(SimpleTestCase):
    c = SimpleNamespace(id=7, name="Alpha Gold Corp.", slug="alpha-gold", ticker_symbol="alp", exchange="tsxv")

    def test_joining(self):
        subject, body = cmd.render(self.c, "ir@alpha.test", "joining", "jmi-gold", "JMI Gold", 296,
                                   date(2026, 12, 21), None, "1 Main St, Toronto")
        self.assertEqual(subject, "Alpha Gold Corp. joins the Junior Mining Index on December 21")
        self.assertIn("Alpha Gold Corp. (TSXV: ALP) joins the Junior Mining Index (JMI) and its gold "
                      "sub-index, JMI Gold, at the open on Monday, December 21", body)
        self.assertIn("The JMI holds 296 juniors", body)
        self.assertIn("It shows from the morning of Monday, December 21.", body)
        self.assertIn("/embed/member/7", body)
        self.assertIn("/indexes/jmi-gold?utm_source=embed", body)
        self.assertIn("The Editor\nJunior Mining Intelligence", body)
        self.assertIn('Reply "no thanks"', body)
        self.assertIn("1 Main St, Toronto", body)

    def test_member_of_the_master_only(self):
        subject, body = cmd.render(self.c, "ir@alpha.test", "member", "jmi", "JMI Junior Mining Index", 295,
                                   date(2026, 12, 21), None, "1 Main St")
        self.assertEqual(subject, "Alpha Gold Corp.: a Junior Mining Index badge for your investor page")
        self.assertIn("Alpha Gold Corp. (TSXV: ALP) is a member of the Junior Mining Index (JMI). The JMI", body)
        self.assertNotIn("joins", body)
        self.assertNotIn("sub-index", body)
        self.assertNotIn("shows from the morning", body)

    def test_joined(self):
        subject, body = cmd.render(self.c, "ir@alpha.test", "joined", "jmi", "JMI Junior Mining Index", 295,
                                   None, date(2026, 12, 21), "1 Main St")
        self.assertIn("joined the Junior Mining Index", subject)
        self.assertIn("joined the Junior Mining Index (JMI) on Monday, December 21", body)

    def test_snippet_is_the_sites(self):
        """The same picture, size and link back as badgeSnippet on the site."""
        ts = (Path(settings.BASE_DIR).parent / "frontend" / "lib" / "indexEmbed.ts").read_text(encoding="utf-8")
        snippet = cmd.badge_snippet(7, 'A "Q" & Co', "jmi-gold", "JMI Gold")
        for piece in ('width="240" height="80" style="border:0" loading="lazy"',
                      "utm_source=embed&amp;utm_medium=referral&amp;utm_campaign=",
                      '"jmi_badge"', "/embed/member/", 'target="_blank" rel="noopener"'):
            self.assertIn(piece, ts, piece)
        self.assertIn('width="240" height="80" style="border:0" loading="lazy"', snippet)
        self.assertIn("/indexes/jmi-gold?utm_source=embed&amp;utm_medium=referral&amp;utm_campaign=jmi_badge",
                      snippet)
        self.assertIn('alt="A &quot;Q&quot; &amp; Co is a member of the JMI Gold index"', snippet)
        self.assertIn("indexPhrase(indexName)", ts)

    def test_master_index_name_is_not_doubled(self):
        """The master's name ends in "Index": no second "index" after it."""
        snippet = cmd.badge_snippet(7, "Co", "jmi", "JMI Junior Mining Index")
        self.assertIn('alt="Co is a member of the JMI Junior Mining Index"', snippet)
        self.assertEqual(cmd.index_phrase("JMI Silver"), "JMI Silver index")
        self.assertEqual(cmd.index_phrase("Reindex"), "Reindex index")


class DoNotContactTests(SimpleTestCase):
    def test_ids_and_addresses(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "dnc.csv"
            path.write_text("# replied no thanks\n12\nIR@Beta.test, replied 2026-10-02\n\n", encoding="utf-8")
            ids, emails = cmd.do_not_contact(path)
        self.assertEqual(ids, {12})
        self.assertEqual(emails, {"ir@beta.test"})

    def test_no_file(self):
        self.assertEqual(cmd.do_not_contact(Path("/no/such/file.csv")), (set(), set()))


class AroundTheReviewTests(TestCase):
    """Proposal of 2026-12-11, effective at the open on 2026-12-21."""

    @classmethod
    def setUpTestData(cls):
        defs = cmd.ensure_definitions()
        cls.master = next(d for d in defs if d.is_master)
        cls.gold = IndexDefinition.objects.get(code="jmi-gold")
        for d in (cls.master, cls.gold):
            d.is_published = True
            d.save()

        def company(name, email="ir@x.test"):
            return Company.objects.create(name=name, status="public", exchange="tsxv", ticker_symbol=name[:3].upper(),
                                          is_active=True, ir_contact_email=email)

        cls.stays = company("Stays Gold")
        cls.leaves = company("Leaves Corp")
        cls.joins = company("Joins Gold")
        cls.moves = company("Moves Metals")
        cls.no_email = company("Quiet Corp", email="")
        base = date(2026, 3, 2)
        for c in (cls.stays, cls.leaves, cls.moves, cls.no_email):
            IndexConstituent.objects.create(index=cls.master, company=c, effective_from=base, shares=1_000_000)
        IndexConstituent.objects.create(index=cls.gold, company=cls.stays, effective_from=base, shares=1_000_000)
        cls.ref = date(2026, 12, 11)

    def _propose(self):
        IndexEvent.objects.create(index=self.master, date=self.ref, kind="proposal", detail={
            "members": 296, "effective_date": "2026-12-18",
            "adds": [{"company_id": self.joins.id, "name": "Joins Gold", "ticker": "JOI", "weight": 0.01}],
            "drops": [{"company_id": self.leaves.id, "name": "Leaves Corp", "reason": "cap"}]})
        IndexEvent.objects.create(index=self.gold, date=self.ref, kind="proposal", detail={
            "members": 165, "effective_date": "2026-12-18", "drops": [],
            "adds": [{"company_id": self.joins.id, "name": "Joins Gold", "ticker": "JOI", "weight": 0.01},
                     {"company_id": self.moves.id, "name": "Moves Metals", "ticker": "MOV", "weight": 0.01}]})

    def _run(self, today, *args):
        out = StringIO()
        with mock.patch.object(cmd, "today_et", return_value=today), \
                mock.patch.object(cmd, "read_log", return_value={}), \
                mock.patch.object(cmd, "recently_written", return_value=set()), \
                mock.patch.object(cmd, "do_not_contact", return_value=(set(), set())):
            call_command("send_badge_outreach", *args, stdout=out)
        return out.getvalue()

    def test_after_the_proposal(self):
        self._propose()
        out = self._run(date(2026, 12, 14), "--status")
        self.assertIn("1 joining, 2 changing or leaving", out)
        self.assertIn("to write: 2 (joining 1, joined 0, member 1)", out)
        self.assertIn("changes_in_review: 2", out)
        self.assertIn("no_email: 1", out)

        out = self._run(date(2026, 12, 14), "--limit", "5")
        self.assertIn("Subject: Joins Gold joins the Junior Mining Index on December 21", out)
        # A joining company goes first, whatever its name.
        self.assertLess(out.index("Joins Gold joins"), out.index("Stays Gold:"))
        one = self._run(date(2026, 12, 14), "--limit", "1")
        self.assertIn("Joins Gold joins", one)
        self.assertNotIn("Stays Gold:", one)
        self.assertIn("its gold sub-index, JMI Gold, at the open on Monday, December 21", out)
        self.assertIn("Subject: Stays Gold: a Junior Mining Index badge", out)
        self.assertNotIn("Leaves Corp", out)
        self.assertNotIn("Moves Metals", out)

    def test_send_refused_just_before_the_proposal(self):
        with self.assertRaisesMessage(CommandError, "not stored yet"):
            self._run(date(2026, 12, 8), "--send")
        out = self._run(date(2026, 12, 8), "--status")
        self.assertIn("next proposal 2026-12-11", out)
        self.assertIn("to write: 3 (joining 0, joined 0, member 3)", out)


class IrOutreachDoNotContactTests(TestCase):
    """The IR email (still sent every weekday to new companies) reads the same list."""

    def test_skipped_by_id_and_by_address(self):
        from core.management.commands import send_ir_outreach as ir
        Company.objects.create(name="Kept Corp", status="public", exchange="tsxv", is_active=True,
                               ir_contact_email="ir@kept.test")
        by_id = Company.objects.create(name="Refused Corp", status="public", exchange="tsxv", is_active=True,
                                       ir_contact_email="ir@refused.test")
        Company.objects.create(name="Other Corp", status="public", exchange="tsxv", is_active=True,
                               ir_contact_email="ir@other.test")
        out = StringIO()
        with mock.patch.object(ir, "read_log", return_value={}), \
                mock.patch.object(ir, "do_not_contact", return_value=({by_id.id}, {"ir@other.test"})):
            call_command("send_ir_outreach", "--dry-run", "--limit", "5", stdout=out)
        text = out.getvalue()
        self.assertIn("remaining: 1", text)
        self.assertIn("do not contact: 2", text)
        self.assertIn("Kept Corp", text)
        self.assertNotIn("Refused Corp", text)
        self.assertNotIn("Other Corp", text)
