"""Group A2 fixes: supersede links, the flag email's round, LIFE in the Jev
instructions, bot-check markers, and the financing repair commands.

    DB_NAME=goldventure_fix_a2 python manage.py test core.tests_fix_a2 --noinput
"""
import json
import tempfile
from datetime import date
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase, override_settings

from core.models import (
    Company, Financing, FinancingAmendment, FinancingStructure, NewsRelease, NewsReleaseFlag,
)


class A2Base(TestCase):
    def setUp(self):
        # New flags must not queue an extraction or count against the
        # shared daily cap.
        self._auto = patch('core.tasks_financing.auto_extraction_enabled', return_value=False)
        self._auto.start()
        self.company = Company.objects.create(name='Test Corp', is_active=True)
        self._n = 0

    def tearDown(self):
        self._auto.stop()

    def flag(self, title, day, stage=None, total=None, prices=(), company=None, **fields):
        self._n += 1
        release = NewsRelease.objects.create(
            company=company or self.company, title=title, release_type='financing',
            release_date=day, url=f'https://example.com/r{self._n}',
        )
        terms = None
        if stage:
            terms = {'stage': stage, 'confidence': 0.9, 'source': 'fetched',
                     'total_amount': total, 'structures': [{'kind': 'wc_shares', 'price': p} for p in prices]}
        return NewsReleaseFlag.objects.create(news_release=release, detected_keywords=['private placement'],
                                              extracted_terms=terms, **fields)

    def round(self, amount, announced, closing=None, price=None, company=None, **fields):
        f = Financing.objects.create(
            company=company or self.company, financing_type=fields.pop('financing_type', 'private_placement'),
            status='closed' if closing else 'announced', announced_date=announced, closing_date=closing,
            amount_raised_usd=Decimal(amount), is_closed=bool(closing),
            price_per_share=Decimal(price) if price else None, **fields,
        )
        if price:
            FinancingStructure.objects.create(financing=f, kind='wc_shares', amount=Decimal(amount), price=Decimal(price))
        return f

    def run_cmd(self, name, *args):
        out = StringIO()
        call_command(name, *args, stdout=out)
        return out.getvalue()


class SupersedeCheckTests(A2Base):
    """b06: the first round to close is only a candidate."""

    def test_disjoint_price_and_amount_holds_the_flag_back(self):
        # Oroco: C$3.6M at $0.20 announced; the next round to close was a
        # C$23M bought deal at $0.38.
        flag = self.flag('Oroco Announces Private Placement', date(2025, 9, 25), 'announcement', '3600000', ['0.20'])
        self.round('23000000', date(2026, 1, 14), date(2026, 1, 14), '0.38')
        out = self.run_cmd('supersede_recorded_flags', '--apply')
        flag.refresh_from_db()
        self.assertEqual(flag.status, 'pending')
        self.assertIsNone(flag.created_financing_id)
        self.assertIn('held', out)
        self.assertIn('amount 6.39x', out)

    def test_a_repricing_with_a_similar_amount_is_still_linked(self):
        # Tudor Gold: $8M at $0.95 announced, closed $11.5M at $0.80.
        flag = self.flag('Tudor Announces Placement', date(2025, 11, 18), 'announcement', '8000000', ['0.95'])
        rnd = self.round('11500000', date(2025, 12, 15), date(2025, 12, 15), '0.80')
        self.run_cmd('supersede_recorded_flags', '--apply')
        flag.refresh_from_db()
        self.assertEqual(flag.status, 'reviewed_financing')
        self.assertEqual(flag.created_financing_id, rnd.id)

    def test_a_round_announced_in_between_holds_the_flag_back(self):
        flag = self.flag('Sonoro Increases Placement', date(2025, 10, 17), 'upsize', '4000000', ['0.20'])
        self.round('3000000', date(2025, 10, 22))  # announced in between, still open
        self.round('4900000', date(2025, 12, 31), date(2025, 12, 31), '0.20')
        out = self.run_cmd('supersede_recorded_flags', '--apply')
        flag.refresh_from_db()
        self.assertEqual(flag.status, 'pending')
        self.assertIn('announced 2025-10-22', out)

    def test_an_unread_flag_is_held_against_a_round_announced_months_later(self):
        # American Tungsten, a found-late flag (no read): its 2025-06-30
        # announcement went to #375, a round announced and closed 2025-10-31.
        flag = self.flag('American Tungsten Announces Non-Brokered Private Placement', date(2025, 6, 30),
                         review_notes='Found late: stored 2026-12-05')
        self.round('1189380', date(2025, 10, 31), date(2025, 10, 31), '0.20')
        out = self.run_cmd('supersede_recorded_flags', '--apply')
        flag.refresh_from_db()
        self.assertEqual(flag.status, 'pending')
        self.assertIsNone(flag.created_financing_id)
        self.assertIn('not read, and #', out)
        self.assertIn('123 days after this release', out)

    def test_an_unread_flag_is_linked_to_a_round_announced_within_30_days(self):
        # Pacific Ridge: the round on file was announced 22 days after the
        # release and closed six days later; the link stands.
        flag = self.flag('Pacific Ridge Announces C$7.2 Million Non-Brokered Private Placement', date(2026, 6, 4))
        rnd = self.round('7200000', date(2026, 6, 26), date(2026, 7, 2), '0.15')
        self.run_cmd('supersede_recorded_flags', '--apply')
        flag.refresh_from_db()
        self.assertEqual(flag.status, 'reviewed_financing')
        self.assertEqual(flag.created_financing_id, rnd.id)

    def test_a_read_announcement_is_not_held_by_the_unread_rule(self):
        # Silver Viper: the round was recorded from its closing release
        # (announced on its closing day, 31 days after this release); the
        # read terms agree, so the link stands.
        flag = self.flag('Silver Viper Announces $12 Million Private Placement', date(2025, 11, 18),
                         'announcement', '12000000', ['0.40'])
        rnd = self.round('12000000', date(2025, 12, 19), date(2025, 12, 19), '0.40')
        self.run_cmd('supersede_recorded_flags', '--apply')
        flag.refresh_from_db()
        self.assertEqual(flag.status, 'reviewed_financing')
        self.assertEqual(flag.created_financing_id, rnd.id)

    def test_a_loan_facility_is_not_a_step_of_an_equity_round(self):
        # Osisko Development's US$450M Appian facility (2025-07-21) went to a
        # bought deal announced ten days later by date alone.
        flag = self.flag('Osisko Development Secures US$450 Million Financing Facility', date(2025, 7, 21))
        self.round('280377668.93', date(2025, 7, 31), date(2025, 8, 15), '2.80', financing_type='bought_deal')
        out = self.run_cmd('supersede_recorded_flags', '--apply')
        flag.refresh_from_db()
        self.assertEqual(flag.status, 'pending')
        self.assertIn('a facility or notes headline', out)

    def test_a_facility_named_beside_a_placement_is_still_linked(self):
        flag = self.flag('Acme Announces Private Placement and Credit Facility', date(2025, 7, 21), 'announcement',
                         '1000000', ['0.10'])
        rnd = self.round('1000000', date(2025, 7, 21), date(2025, 8, 15), '0.10')
        self.run_cmd('supersede_recorded_flags', '--apply')
        flag.refresh_from_db()
        self.assertEqual(flag.created_financing_id, rnd.id)

    def test_a_rejected_first_round_is_not_replaced_by_a_later_one(self):
        flag = self.flag('Acme Announces Placement', date(2026, 1, 1), 'announcement', '1000000', ['0.10'])
        self.round('9000000', date(2025, 12, 1), date(2026, 1, 20), '0.50')
        self.round('1000000', date(2025, 12, 2), date(2026, 3, 1), '0.10')
        self.run_cmd('supersede_recorded_flags', '--apply')
        flag.refresh_from_db()
        self.assertEqual(flag.status, 'pending')


class AuditSupersededTests(A2Base):
    """b07: replay the links already made."""

    def superseded(self, flag, fin):
        flag.status = 'reviewed_financing'
        flag.created_financing = fin
        flag.review_notes = f'Superseded: this round is already recorded as financing #{fin.id}'
        flag.save()
        return flag

    def test_sorts_confirmed_relink_and_reopen_and_applies_with_a_backup(self):
        ok_round = self.round('2000000', date(2026, 2, 1), date(2026, 3, 1), '0.10')
        ok = self.superseded(self.flag('A Announces', date(2026, 2, 1), 'announcement', '2000000', ['0.10']), ok_round)

        wrong = self.round('23000000', date(2026, 6, 1), date(2026, 6, 1), '0.38')
        bad = self.superseded(self.flag('B Announces', date(2026, 4, 1), 'announcement', '3600000', ['0.20']), wrong)

        other = Company.objects.create(name='Silver Corp', is_active=True)
        late = self.round('57500000', date(2026, 2, 18), date(2026, 2, 18), '1.17', company=other)
        right = self.round('40004000', date(2025, 11, 5), date(2025, 11, 26), '0.73', company=other)
        moved = self.superseded(
            self.flag('C Announces Bought Deal', date(2025, 11, 12), 'announcement', '40000000', ['0.73'], company=other),
            late)

        out = self.run_cmd('audit_superseded_flags')
        self.assertIn('1 confirmed, 1 relink, 1 reopen', out)
        bad.refresh_from_db()
        self.assertEqual(bad.created_financing_id, wrong.id)  # dry run

        with tempfile.TemporaryDirectory() as tmp, override_settings(BASE_DIR=Path(tmp)):
            self.run_cmd('audit_superseded_flags', '--apply')
            backups = list((Path(tmp) / 'data_backups').glob('audit_superseded_flags-*.json'))
            self.assertEqual(len(backups), 1)
            saved = json.loads(backups[0].read_text(encoding='utf-8'))
            self.assertEqual({r['id'] for r in saved['flags']}, {bad.id, moved.id})
        for f in (ok, bad, moved):
            f.refresh_from_db()
        self.assertEqual(ok.created_financing_id, ok_round.id)
        self.assertEqual((bad.status, bad.created_financing_id), ('pending', None))
        self.assertIn(f'#{wrong.id}', bad.review_notes)
        self.assertEqual(moved.created_financing_id, right.id)
        self.assertTrue(Financing.objects.filter(id=wrong.id, is_deleted=False).exists())


class LifeInstructionTests(TestCase):
    """b21: the listed issuer financing exemption is named."""

    def test_instructions_name_life(self):
        from core.financing_decisions import IS_FINANCING_INSTRUCTIONS
        self.assertIn('listed issuer financing exemption (a LIFE offering)', IS_FINANCING_INSTRUCTIONS)


class ChallengeMarkerTests(TestCase):
    """b95: newsfile and Vimeo bot pages."""

    def test_newsfile_and_vimeo_pages_are_challenges(self):
        from core.financing_extraction import looks_like_challenge
        newsfile = ("Title: Sankamap Closes Oversubscribed Private Placement\nIn order to continue, we need to "
                    "verify that you're not a robot.\nThis requires JavaScript. Enable JavaScript and then reload the page.")
        vimeo = ("Verify to continue\nTo continue, please confirm that you're a human (and not a spambot).\n"
                 "Checking if the site connection is secure\nvimeo.com needs to review the security of your connection")
        self.assertTrue(looks_like_challenge(newsfile + ' ' + 'x' * 400))  # past MIN_STORED_TEXT
        self.assertTrue(looks_like_challenge(vimeo))

    def test_a_release_saying_in_order_to_continue_is_not(self):
        from core.financing_extraction import looks_like_challenge
        text = ('Kingfisher Metals Corp. announces a private placement. In order to continue its 2026 drill '
                'program at HWY 37, the Company will issue 5,000,000 units at $0.80. ') * 5
        self.assertFalse(looks_like_challenge(text))


class RecentFinancingTests(A2Base):
    """b100: the email names a round only when one fits."""

    def _email(self, flag):
        from core import notifications
        with patch.object(notifications, '_deliver') as deliver:
            notifications.send_financing_flag_notification(flag, self.company, flag.news_release)
        return deliver.call_args[0][2]

    def test_one_round_is_named_two_are_not(self):
        from core.financing_decisions import recent_financing
        flag = self.flag('Test Corp Upsizes Placement', date(2026, 6, 1),
                         jev_probability=0.9, jev_financing_type='private_placement', jev_stage='update')
        first = self.round('1000000', date(2026, 4, 1))
        self.assertEqual(recent_financing(self.company, date(2026, 6, 1)), first)
        self.assertIn('on file: 2026-04-01, $1,000,000', self._email(flag))

        self.round('5000000', date(2026, 5, 1))
        self.assertIsNone(recent_financing(self.company, date(2026, 6, 1)))
        html = self._email(flag)
        self.assertIn('2 rounds on file', html)
        self.assertNotIn('on file: 2026-05-01', html)


class LeadAgentBackfillTests(A2Base):
    """b101: blank lead agents from the extraction, never over a value."""

    def test_fills_blank_skips_finders_prefers_final_closing(self):
        fin = self.round('23000000', date(2026, 1, 14), date(2026, 1, 14), '0.38')
        a = self.flag('Announces', date(2026, 1, 5), 'announcement', '20000000', ['0.38'])
        c = self.flag('Closes', date(2026, 1, 14), 'final_closing', '23000000', ['0.38'])
        a.extracted_terms['lead_agent'] = 'Canaccord Genuity Corp. (lead underwriter and sole bookrunner)'
        c.extracted_terms['lead_agent'] = 'Canaccord Genuity Corp.'
        for f in (a, c):
            f.created_financing = fin
            f.save()
        finder_only = self.round('500000', date(2026, 2, 1), date(2026, 2, 1), '0.10')
        f2 = self.flag('Closes small', date(2026, 2, 1), 'final_closing', '500000', ['0.10'])
        f2.extracted_terms['lead_agent'] = 'Paradigm Capital Inc. (finder)'
        f2.created_financing = finder_only
        f2.save()
        filled = self.round('1000000', date(2026, 3, 1), date(2026, 3, 1), '0.10', lead_agent='Red Cloud')

        out = self.run_cmd('backfill_financing_lead_agent')
        self.assertIn('1 round(s)', out)
        fin.refresh_from_db()
        self.assertEqual(fin.lead_agent, '')  # dry run
        with tempfile.TemporaryDirectory() as tmp, override_settings(BASE_DIR=Path(tmp)):
            self.run_cmd('backfill_financing_lead_agent', '--apply')
        for f in (fin, finder_only, filled):
            f.refresh_from_db()
        self.assertEqual(fin.lead_agent, 'Canaccord Genuity Corp.')
        self.assertEqual(finder_only.lead_agent, '')
        self.assertEqual(filled.lead_agent, 'Red Cloud')

    def test_a_superseded_link_the_check_rejects_is_not_used(self):
        # Oroco 1409: its C$3.6M at $0.20 announcement sits on the C$23M
        # bought deal at $0.38 (#39), so its agent is another round's.
        wrong = self.round('23000000', date(2026, 1, 14), date(2026, 1, 14), '0.38')
        bad = self.flag('Oroco Announces Private Placement', date(2025, 9, 25), 'announcement', '3600000', ['0.20'])
        # Tudor: an announcement the checked rule still links to its round.
        right = self.round('11500000', date(2025, 12, 15), date(2025, 12, 15), '0.80')
        good = self.flag('Tudor Announces Placement', date(2025, 11, 18), 'announcement', '8000000', ['0.95'])
        for f, fin in ((bad, wrong), (good, right)):
            f.extracted_terms['lead_agent'] = 'Research Capital Corporation'
            f.status, f.created_financing = 'reviewed_financing', fin
            f.review_notes = f'Superseded: this round is already recorded as financing #{fin.id}'
            f.save()

        out = self.run_cmd('backfill_financing_lead_agent')
        self.assertIn(f'skipped flag #{bad.id} on #{wrong.id}', out)
        self.assertIn('1 round(s)', out)
        with tempfile.TemporaryDirectory() as tmp, override_settings(BASE_DIR=Path(tmp)):
            self.run_cmd('backfill_financing_lead_agent', '--apply')
        wrong.refresh_from_db()
        right.refresh_from_db()
        self.assertEqual(wrong.lead_agent, '')
        self.assertEqual(right.lead_agent, 'Research Capital Corporation')


class RepairFinancingRecordsTests(A2Base):
    """b12 / b27 / b28: named merges, moves, drops and relinks."""

    def test_merge_moves_links_and_soft_deletes_the_duplicate(self):
        keep = self.round('40000000', date(2026, 2, 5), date(2026, 2, 5), '3.25')
        drop = self.round('35000225', date(2026, 1, 27), date(2026, 1, 27), '3.25')
        f1 = self.flag('Aldebaran Upsizes', date(2026, 1, 27))
        f1.created_financing = drop
        f1.status = 'reviewed_financing'
        f1.save()
        drop.source_news_flag = f1
        drop.save()
        amendment = FinancingAmendment.objects.create(financing=drop, kind='upsize', effective_date=date(2026, 1, 27))

        self.run_cmd('repair_financing_records', '--merge', f'{keep.id}:{drop.id}')
        drop.refresh_from_db()
        self.assertFalse(drop.is_deleted)  # dry run

        with tempfile.TemporaryDirectory() as tmp, override_settings(BASE_DIR=Path(tmp)):
            self.run_cmd('repair_financing_records', '--merge', f'{keep.id}:{drop.id}', '--apply')
            saved = json.loads(next((Path(tmp) / 'data_backups').glob('*.json')).read_text(encoding='utf-8'))
        self.assertIn(str(drop.id), saved['financings'])
        for obj in (keep, drop, f1, amendment):
            obj.refresh_from_db()
        self.assertTrue(drop.is_deleted)
        self.assertEqual(f1.created_financing_id, keep.id)
        self.assertEqual(keep.source_news_flag_id, f1.id)
        self.assertEqual(amendment.financing_id, keep.id)
        self.assertTrue(FinancingAmendment.objects.filter(financing=drop, kind='supersede').exists())

    def test_find_duplicates_lists_and_changes_nothing(self):
        # Honey Badger: the same C$11.5M at $0.16 closed 22 days apart.
        a = self.round('11500000', date(2026, 3, 24), date(2026, 3, 24), '0.16')
        b = self.round('11500000', date(2026, 4, 15), date(2026, 4, 15), '0.16')
        out = self.run_cmd('repair_financing_records', '--find-duplicates')
        self.assertIn('1 candidate pair(s)', out)
        self.assertEqual(Financing.objects.filter(id__in=[a.id, b.id], is_deleted=False).count(), 2)

    def test_cross_company_needs_the_flag(self):
        from django.core.management.base import CommandError
        other = Company.objects.create(name='Sankamap', is_active=True)
        a = self.round('7409001', date(2026, 3, 19), date(2026, 3, 19), '0.35')
        b = self.round('7409001', date(2026, 3, 18), date(2026, 3, 18), '0.35', company=other)
        with self.assertRaises(CommandError):
            self.run_cmd('repair_financing_records', '--merge', f'{b.id}:{a.id}')
        self.run_cmd('repair_financing_records', '--merge', f'{b.id}:{a.id}', '--allow-cross-company')

    def test_drop_refuses_while_an_unnamed_flag_links_to_it(self):
        from django.core.management.base import CommandError
        geiger = self.round('7600000', date(2026, 5, 7), date(2026, 5, 7), '0.40')
        g = self.flag('Geiger Energy Closes Offering', date(2026, 5, 7))
        g.status, g.created_financing = 'reviewed_financing', geiger
        g.save()
        with self.assertRaises(CommandError):
            self.run_cmd('repair_financing_records', '--drop', str(geiger.id))
        with self.assertRaises(CommandError):  # nor may a flag be linked onto it
            self.run_cmd('repair_financing_records', '--drop', str(geiger.id), '--link', f'{g.id}:{geiger.id}')
        self.run_cmd('repair_financing_records', '--drop', str(geiger.id), '--dismiss', str(g.id))
        self.run_cmd('repair_financing_records', '--drop', str(geiger.id), '--leave-linked-flags')

    def test_interest_aggregate_refuses_only_while_it_counts_someone(self):
        from django.core.management.base import CommandError
        from core.models import InvestmentInterestAggregate
        keep = self.round('11500000', date(2026, 4, 15), date(2026, 4, 15), '0.16')
        drop = self.round('11500000', date(2026, 3, 24), date(2026, 3, 24), '0.16')
        agg = InvestmentInterestAggregate.objects.create(financing=drop)  # a visitor opened the page
        self.run_cmd('repair_financing_records', '--merge', f'{keep.id}:{drop.id}')
        agg.total_interest_count = 1
        agg.save()
        drop.refresh_from_db()
        with self.assertRaises(CommandError):
            self.run_cmd('repair_financing_records', '--merge', f'{keep.id}:{drop.id}')

    def test_link_reopen_dismiss_and_move(self):
        placement = self.round('21155000', date(2026, 3, 19), date(2026, 3, 19), '0.50')
        warrants = self.round('1036096', date(2026, 4, 2), date(2026, 4, 2), financing_type='warrant_exercise')
        w = self.flag('Fitzroy Raises Over C$1 Million Through Warrant Exercise', date(2026, 4, 2))
        p = self.flag('Pan Global Closes $7.2 Million Placement', date(2026, 6, 15))
        g = self.flag('Geiger Energy Closes Offering', date(2026, 5, 7))
        for f in (w, p, g):
            f.status, f.created_financing = 'reviewed_financing', placement
            f.save()
        placement.source_news_flag = p
        placement.save()
        issuer = Company.objects.create(name='Omega Pacific', is_active=True)
        with tempfile.TemporaryDirectory() as tmp, override_settings(BASE_DIR=Path(tmp)):
            self.run_cmd('repair_financing_records', '--link', f'{w.id}:{warrants.id}', '--reopen', str(p.id),
                         '--dismiss', str(g.id), '--move', f'{warrants.id}:{issuer.id}',
                         '--allow-cross-company', '--apply')
        for obj in (w, p, g, placement, warrants):
            obj.refresh_from_db()
        self.assertEqual((w.status, w.created_financing_id), ('reviewed_financing', warrants.id))
        self.assertEqual((p.status, p.created_financing_id), ('pending', None))
        self.assertEqual((g.status, g.created_financing_id), ('reviewed_false_positive', None))
        self.assertIsNone(placement.source_news_flag_id)  # its source flag was reopened
        self.assertEqual(warrants.company_id, issuer.id)
        self.assertEqual(warrants.source_news_flag_id, w.id)
        from core.models import DismissedNewsURL
        self.assertFalse(DismissedNewsURL.objects.exists())


class DirectClosedAuditTests(A2Base):
    """b117: read-only listing of rounds recorded closed from a non-closing."""

    def test_lists_announcements_recorded_closed_and_changes_nothing(self):
        fin = self.round('20000000', date(2026, 2, 5), date(2026, 2, 5), '0.80')
        ann = self.flag('Kingfisher Metals Announces C$20 Million Bought Deal', date(2026, 2, 5), 'announcement', '20000000', ['0.80'])
        unread = self.flag('Acme Announces Placement', date(2026, 2, 6))
        for f in (ann, unread):
            f.status, f.created_financing = 'reviewed_financing', fin
            f.review_notes = 'Closed financing created directly from flag (Amount: $20,000,000.00)'
            f.save()
        out = self.run_cmd('audit_direct_closed_financings')
        self.assertIn('earlier step (1)', out)
        self.assertIn('names no closing (1)', out)
        self.assertIn(f'--flag {unread.id}', self.run_cmd('audit_direct_closed_financings', '--ids'))
        fin.refresh_from_db()
        self.assertTrue(fin.is_closed)
