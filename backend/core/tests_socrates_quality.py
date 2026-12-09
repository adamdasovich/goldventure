"""Turn metrics, the quality report and the nightly financing hygiene."""

from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils.timezone import now as timezone_now

from core.models import Company, Financing, FinancingAmendment, NewsRelease, NewsReleaseFlag
from core.models.socrates import SocratesTurn
from core.socrates_quality import is_negative, quality_stats, render_report
from core.tasks_financing_hygiene import reopen_recordless_confirmed_flags, rounds_with_gaps
from core.views.socrates import persist_turns


class PersistStatsTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="owner", email="o@x.com", password="x" * 12)

    def test_every_turn_records_its_metrics(self):
        brief = persist_turns(
            self.user, {'save': True}, None, "how many financings has David Harquail been involved with",
            "No SEDI insider filings turn up, so no record here.", sources=[], follow_up='',
            tools_called=['insiders_search_insider'],
            stats={'duration_ms': 8450, 'rounds': 2, 'usage': {'input_tokens': 43121, 'output_tokens': 484},
                   'tool_log': [{'tool': 'insiders_search_insider', 'seconds': 0.4, 'found': False, 'error': None}]},
        )
        turn = SocratesTurn.objects.get(dialogue_id=brief['id'], role='assistant')
        self.assertEqual(turn.duration_ms, 8450)
        self.assertEqual(turn.rounds, 2)
        self.assertEqual(turn.input_tokens, 43121)
        self.assertEqual(turn.tool_log[0]['found'], False)
        self.assertTrue(turn.negative)

    def test_negative_detection(self):
        self.assertTrue(is_negative("I don't have the deal terms — only the headline is indexed."))
        self.assertTrue(is_negative("The database does not hold the purchase price."))
        self.assertFalse(is_negative("Gold Terra closed a C$7.0M placement on Nov 28, 2025."))

    def test_report_summarises_the_week(self):
        for q, a, found in (("What did Discovery Silver just buy?", "Only the headline is indexed.", False),
                            ("What did Discovery Silver just buy?", "Only the headline is indexed.", False),
                            ("Compare YGT and DSV", "YGT rose 15% while DSV fell 3%.", True)):
            persist_turns(self.user, {'save': True}, None, q, a, tools_called=['news_search'],
                          stats={'duration_ms': 3000, 'rounds': 1, 'usage': {'input_tokens': 30000, 'output_tokens': 400},
                                 'tool_log': [{'tool': 'news_search', 'seconds': 0.5, 'found': found, 'error': None}]})
        stats = quality_stats(days=1)
        self.assertEqual(stats['answers'], 3)
        self.assertEqual(stats['negative_answers'], 2)
        self.assertEqual(stats['tools'][0], {'tool': 'news_search', 'calls': 3, 'empty': 2, 'not_on_file': 0,
                                             'ambiguous': 0, 'errors': 0, 'avg_seconds': 0.5})
        self.assertEqual(stats['repeated_questions'][0]['times'], 2)
        text = render_report(stats)
        self.assertIn("negative answers: 2", text)
        self.assertIn("2x what did discovery silver just buy?", text)

    def test_a_company_not_on_file_is_not_a_tool_error(self):
        # 2026-12-07's mail read company_dossier 16 / 7 / 7: seven look-ups
        # of companies not on file counted as errors.
        log = [{'tool': 'company_dossier', 'seconds': 0.1, 'found': False,
                'error': "No company matched 'Thesis Gold'."},
               {'tool': 'company_dossier', 'seconds': 0.1, 'found': False, 'error': 'Timeout reading the table'},
               {'tool': 'company_dossier', 'seconds': 0.1, 'found': True, 'error': None}]
        persist_turns(self.user, {'save': True}, None, "Thesis Gold?", "Not on file.", tools_called=['company_dossier'],
                      stats={'duration_ms': 1000, 'rounds': 1, 'usage': {'input_tokens': 1, 'output_tokens': 1},
                             'tool_log': log})
        tool = quality_stats(days=1)['tools'][0]
        self.assertEqual((tool['calls'], tool['empty'], tool['not_on_file'], tool['errors']), (3, 2, 1, 1))
        self.assertIn('company_dossier                     3    2    1    0    1', render_report(quality_stats(days=1)))

    def test_weekly_task_mails_the_configured_recipients(self):
        from core.socrates_quality import report_recipients
        from core.tasks_socrates import socrates_quality_report_task
        get_user_model().objects.create_superuser(username="root", email="root@example.com", password="x" * 12)
        get_user_model().objects.create_superuser(username="owner2", email="owner@x.com", password="x" * 12)
        with mock.patch.dict("os.environ", {"SOCRATES_REPORT_EMAILS": ""}),              self.settings(EDITOR_NOTIFICATION_EMAIL="admin@example.com"):
            self.assertEqual(report_recipients(), ["owner@x.com"])
        with mock.patch.dict("os.environ", {"SOCRATES_REPORT_EMAILS": ""}),              self.settings(EDITOR_NOTIFICATION_EMAIL="info@jmi.com"):
            self.assertEqual(report_recipients(), ["info@jmi.com"])
        with mock.patch.dict("os.environ", {"SOCRATES_REPORT_EMAILS": "a@x.com, b@x.com"}),              mock.patch("core.notifications._deliver") as deliver:
            out = socrates_quality_report_task.apply(kwargs={'days': 7}).get()
        self.assertEqual(out['sent'], ['a@x.com', 'b@x.com'])
        self.assertIn('Ask Socrates', deliver.call_args.args[0])


class HygieneTests(TestCase):
    def setUp(self):
        self.c = Company.objects.create(name="Gold Terra Resource Corp.", is_active=True, status="public")
        self.rel = NewsRelease.objects.create(company=self.c, title="Closing", release_type="financing",
                                              release_date=date(2026, 7, 24), url="https://x.com/c")
        self.rel2 = NewsRelease.objects.create(company=self.c, title="Upsize", release_type="financing",
                                               release_date=date(2026, 7, 7), url="https://x.com/u")

    def test_confirmed_flags_without_a_record_go_back_to_the_queue(self):
        orphan = NewsReleaseFlag.objects.create(news_release=self.rel, status="reviewed_financing", detected_keywords=[])
        fin = Financing.objects.create(company=self.c, financing_type="private_placement", status="closed", is_closed=True,
                                       announced_date=date(2026, 7, 6), closing_date=date(2026, 7, 24),
                                       amount_raised_usd=Decimal("10000000"))
        linked = NewsReleaseFlag.objects.create(news_release=self.rel2, status="reviewed_financing", detected_keywords=[])
        FinancingAmendment.objects.create(financing=fin, kind="upsize", effective_date=date(2026, 7, 7), source_news_flag=linked)
        ids = reopen_recordless_confirmed_flags(apply=True)
        self.assertEqual(ids, [orphan.id])
        orphan.refresh_from_db()
        linked.refresh_from_db()
        self.assertEqual(orphan.status, "pending")
        self.assertIn("Reopened", orphan.review_notes)
        self.assertEqual(linked.status, "reviewed_financing")

    def test_rounds_with_gaps_are_counted(self):
        from datetime import timedelta
        from django.utils import timezone
        # A round closed before the lifecycle refactor is out of scope.
        old = Financing.objects.create(company=self.c, financing_type="private_placement", status="closed", is_closed=True,
                                       announced_date=date(2026, 7, 6), closing_date=date(2026, 7, 24),
                                       amount_raised_usd=Decimal("10000000"))
        self.assertEqual(rounds_with_gaps(), {'no_close_amendment': [], 'no_source_flag': []})
        # A round entered already closed from its closing release (created on
        # or after the closing date) carries no close amendment by design.
        closing = timezone.localdate() - timedelta(days=1)
        historical = Financing.objects.create(company=self.c, financing_type="private_placement", status="closed",
                                              is_closed=True, announced_date=closing, closing_date=closing,
                                              amount_raised_usd=Decimal("1000000"))
        self.assertEqual(rounds_with_gaps()['no_close_amendment'], [])
        self.assertEqual(sorted(rounds_with_gaps()['no_source_flag']), [historical.id])
        historical.delete()
        old.delete()
        # A round on file while open, closed since the refactor, with no
        # close amendment: the gap the count is for.
        fin = Financing.objects.create(company=self.c, financing_type="private_placement", status="closed", is_closed=True,
                                       announced_date=closing - timedelta(days=20), closing_date=closing,
                                       amount_raised_usd=Decimal("10000000"))
        Financing.objects.filter(pk=fin.pk).update(created_at=timezone.now() - timedelta(days=15))
        gaps = rounds_with_gaps()
        self.assertEqual(gaps, {'no_close_amendment': [fin.id], 'no_source_flag': [fin.id]})
        flag = NewsReleaseFlag.objects.create(news_release=self.rel, status="reviewed_financing", detected_keywords=[],
                                              created_financing=fin)
        fin.source_news_flag = flag
        fin.save(update_fields=['source_news_flag'])
        FinancingAmendment.objects.create(financing=fin, kind="close", effective_date=date(2026, 7, 24), source_news_flag=flag)
        self.assertEqual(rounds_with_gaps(), {'no_close_amendment': [], 'no_source_flag': []})

    def test_nightly_task_runs_the_commands_and_reports(self):
        from core.tasks_financing_hygiene import financing_hygiene_task
        with mock.patch("core.tasks_financing_hygiene.call_command") as cmd:
            out = financing_hygiene_task.apply(kwargs={'closing_limit': 5}).get()
        names = [c.args[0] for c in cmd.call_args_list]
        self.assertEqual(names, ['supersede_recorded_flags', 'backfill_closing_flags'])
        self.assertEqual(cmd.call_args_list[1].args[1:], ('--apply', '--limit', '5'))
        self.assertEqual(out['reopened_flags'], [])
        self.assertEqual(out['rounds_with_gaps'], {'no_close_amendment': 0, 'no_source_flag': 0})


class PrivilegedAccountTests(TestCase):
    def test_flags_and_the_report_section(self):
        from io import StringIO
        from django.core.management import call_command
        from core.socrates_quality import privileged_accounts
        U = get_user_model()
        owner = U.objects.create_superuser(username="owner", email="owner@jmi.com", password="x" * 12)
        owner.last_login = timezone_now()
        owner.save(update_fields=["last_login"])
        U.objects.create_superuser(username="admin", email="admin@example.com", password="x" * 12)
        ceo = U.objects.create_user(username="ceo", email="ceo@issuer.com", password="x" * 12)
        ceo.is_superuser = True
        ceo.save(update_fields=["is_superuser"])
        with mock.patch.dict("os.environ", {"OWNER_EMAIL_DOMAINS": "jmi.com"}):
            rows = {r["username"]: r["flags"] for r in privileged_accounts()}
        self.assertEqual(rows["owner"], [])
        self.assertEqual(rows["admin"], ["placeholder email", "never logged in", "outside owner domains"])
        self.assertEqual(rows["ceo"], ["never logged in", "outside owner domains", "superuser without staff"])
        text = render_report(quality_stats(days=1))
        self.assertIn("Privileged accounts: 3", text)
        self.assertIn("<- never logged in", text)
        out = StringIO()
        with self.assertRaises(SystemExit):
            call_command("audit_superusers", "--strict", stdout=out)
        self.assertIn("2 flagged", out.getvalue())
