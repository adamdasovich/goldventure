"""Tests for core.financing_lifecycle and the endpoints that call it.

Run on the server (the local venv is broken):
    cd /var/www/goldventure/backend && source venv/bin/activate
    python manage.py test core.tests_financing_lifecycle --keepdb
"""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core import financing_lifecycle as lifecycle
from core.models import (
    Company, Financing, FinancingAmendment, FinancingStructure,
    NewsRelease, NewsReleaseFlag, User,
)


def S(kind, amount, price=None, **kw):
    return lifecycle.StructureInput(kind=kind, amount=Decimal(str(amount)),
                                    price=Decimal(str(price)) if price is not None else None, **kw)


UNITS = dict(warrants_per_unit=Decimal('0.5'), warrant_strike_price=Decimal('0.25'),
             warrant_expiry_date=date(2028, 1, 1))


class LifecycleBase(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(username='reviewer', email='r@example.com', password='x' * 12)
        self.company = Company.objects.create(name='Test Corp', is_active=True)
        # Every flag these tests create runs the post_save receiver, which
        # counts against the automatic-extraction daily cap in the SHARED
        # Redis cache. Count against a test key instead, and clear it.
        from unittest.mock import patch
        from django.core.cache import cache
        from django.utils import timezone
        from core import tasks_financing
        self._cap_key = f'test_financing_extraction_auto:{timezone.localdate().isoformat()}'
        cache.delete(self._cap_key)
        self._cap_patch = patch.object(tasks_financing, 'CAP_KEY_PREFIX', 'test_financing_extraction_auto')
        self._cap_patch.start()

    def tearDown(self):
        from django.core.cache import cache
        self._cap_patch.stop()
        cache.delete(self._cap_key)

    def flag(self, title, day=date(2026, 9, 20)):
        release = NewsRelease.objects.create(
            company=self.company, title=title, release_type='financing',
            release_date=day, url=f'https://example.com/{title[:20].replace(" ", "-")}',
        )
        return NewsReleaseFlag.objects.create(news_release=release, detected_keywords=['private placement'])

    def announce(self, amount='1000000', structures=None, flag=None, **fields):
        fields = {
            'financing_type': 'private_placement', 'amount_raised_usd': amount,
            'announced_date': date(2026, 9, 1), **fields,
        }
        if structures is None:
            structures = [S('wc_units', amount, '0.10', **UNITS)]
        return lifecycle.announce(self.company, fields, structures, self.user, source_flag=flag)


class ValidationTests(LifecycleBase):
    def test_structure_amounts_must_sum_to_total(self):
        with self.assertRaises(lifecycle.FinancingError) as ctx:
            self.announce('1000000', [S('wc_shares', 600000, '0.10'), S('ft_shares', 300000, '0.12')])
        self.assertIn('amount_raised_usd', ctx.exception.errors)

    def test_units_require_warrant_terms(self):
        with self.assertRaises(lifecycle.FinancingError) as ctx:
            self.announce('1000000', [S('wc_units', 1000000, '0.10')])
        self.assertIn('structures[0].warrants_per_unit', ctx.exception.errors)

    def test_shares_carry_no_warrant_terms(self):
        with self.assertRaises(lifecycle.FinancingError):
            self.announce('1000000', [S('wc_shares', 1000000, '0.10', warrants_per_unit=Decimal('1'))])

    def test_equity_type_needs_a_structure(self):
        with self.assertRaises(lifecycle.FinancingError) as ctx:
            self.announce('1000000', [])
        self.assertIn('structures', ctx.exception.errors)

    def test_debt_carries_no_structures(self):
        with self.assertRaises(lifecycle.FinancingError):
            self.announce('1000000', financing_type='debt')
        f = lifecycle.announce(
            self.company, {'financing_type': 'debt', 'amount_raised_usd': '1000000',
                           'announced_date': date(2026, 9, 1)}, [], self.user)
        self.assertEqual(f.structures.count(), 0)

    def test_life_only_on_equity(self):
        with self.assertRaises(lifecycle.FinancingError) as ctx:
            lifecycle.announce(
                self.company, {'financing_type': 'debt', 'amount_raised_usd': '1', 'is_life': True,
                               'announced_date': date(2026, 9, 1)}, [], self.user)
        self.assertIn('is_life', ctx.exception.errors)

    def test_same_kind_twice_rejected(self):
        with self.assertRaises(lifecycle.FinancingError):
            self.announce('1000000', [S('wc_shares', 500000, '0.10'), S('wc_shares', 500000, '0.12')])

    def test_closing_before_announced_rejected(self):
        with self.assertRaises(lifecycle.FinancingError) as ctx:
            self.announce('1000000', closing_date=date(2026, 8, 1))
        self.assertIn('closing_date', ctx.exception.errors)

    def test_removed_type_rejected(self):
        with self.assertRaises(lifecycle.FinancingError):
            self.announce('1000000', financing_type='flow_through')


class AnnounceTests(LifecycleBase):
    def test_multi_structure_round_and_legacy_columns(self):
        f = self.announce('1000000', [
            S('wc_units', 600000, '0.10', **UNITS),
            S('ft_shares', 400000, '0.125'),
        ], is_life=True)
        self.assertEqual(f.structures.count(), 2)
        self.assertTrue(f.is_life)
        self.assertEqual(f.original_amount, Decimal('1000000'))
        # Primary structure mirrored into the flat columns
        self.assertEqual(f.price_per_share, Decimal('0.10'))
        self.assertEqual(f.shares_issued, 6000000)
        self.assertTrue(f.has_warrants)
        self.assertEqual(f.warrant_strike_price, Decimal('0.25'))
        ft = f.structures.get(kind='ft_shares')
        self.assertEqual(ft.securities_count, 3200000)  # derived from amount / price

    def test_flag_linked_in_same_transaction(self):
        flag = self.flag('Test Corp Announces Private Placement')
        f = self.announce(flag=flag)
        flag.refresh_from_db()
        self.assertEqual(flag.status, 'reviewed_financing')
        self.assertEqual(flag.created_financing_id, f.id)
        self.assertEqual(f.source_news_flag_id, flag.id)

    def test_validation_failure_leaves_flag_pending(self):
        flag = self.flag('Test Corp Announces Private Placement')
        with self.assertRaises(lifecycle.FinancingError):
            self.announce('1000000', [S('wc_units', 1000000, '0.10')], flag=flag)
        flag.refresh_from_db()
        self.assertEqual(flag.status, 'pending')
        self.assertEqual(Financing.objects.count(), 0)


class UpsizeTests(LifecycleBase):
    def test_upsize_changes_amount_only(self):
        f = self.announce('1000000', lead_agent='Canaccord', closing_date=date(2026, 10, 1))
        flag = self.flag('Test Corp Increases Private Placement', date(2026, 9, 10))
        amendment = lifecycle.record_upsize(f, '1500000', date(2026, 9, 10), self.user, source_flag=flag)
        f.refresh_from_db()
        self.assertEqual(f.amount_raised_usd, Decimal('1500000'))
        self.assertEqual(f.original_amount, Decimal('1000000'))
        self.assertEqual(f.lead_agent, 'Canaccord')
        self.assertEqual(f.closing_date, date(2026, 10, 1))
        self.assertEqual(f.price_per_share, Decimal('0.10'))
        self.assertEqual(f.shares_issued, 15000000)  # re-derived, price unchanged
        self.assertEqual(f.status, 'announced')
        self.assertFalse(f.is_closed)
        self.assertEqual(amendment.kind, 'upsize')
        self.assertEqual(amendment.previous_amount, Decimal('1000000'))
        self.assertEqual(amendment.new_amount, Decimal('1500000'))
        flag.refresh_from_db()
        self.assertEqual(flag.created_financing_id, f.id)
        self.assertEqual(flag.status, 'reviewed_financing')

    def test_multi_structure_upsize_needs_a_split(self):
        f = self.announce('1000000', [S('wc_units', 600000, '0.10', **UNITS), S('ft_shares', 400000, '0.125')])
        with self.assertRaises(lifecycle.FinancingError) as ctx:
            lifecycle.record_upsize(f, '1400000', date(2026, 9, 10), self.user)
        self.assertIn('structure_amounts', ctx.exception.errors)
        lifecycle.record_upsize(f, '1400000', date(2026, 9, 10), self.user,
                                structure_amounts={'wc_units': '900000', 'ft_shares': '500000'})
        self.assertEqual(f.structures.get(kind='wc_units').amount, Decimal('900000'))
        self.assertEqual(f.structures.get(kind='ft_shares').securities_count, 4000000)

    def test_downsize_and_closed_round_rejected(self):
        f = self.announce('1000000')
        a = lifecycle.record_upsize(f, '800000', date(2026, 9, 10), self.user)
        self.assertEqual(a.kind, 'downsize')
        lifecycle.close(f, self.company, {'closing_date': date(2026, 9, 20)}, None, self.user)
        with self.assertRaises(lifecycle.FinancingError):
            lifecycle.record_upsize(f, '900000', date(2026, 9, 21), self.user)


class CloseTests(LifecycleBase):
    def test_close_in_place_keeps_id_and_records_comparison(self):
        f = self.announce('1000000')
        other = self.announce('5000000')  # a second open round: must be left alone
        flag = self.flag('Test Corp Closes Private Placement')
        closed, amendment, comparison = lifecycle.close(
            f, self.company,
            {'closing_date': date(2026, 9, 20), 'amount_raised_usd': '1200000'},
            [S('wc_units', 1200000, '0.10', **UNITS)], self.user, source_flag=flag,
        )
        self.assertEqual(closed.id, f.id)
        self.assertTrue(closed.is_closed)
        self.assertEqual(closed.status, 'closed')
        self.assertEqual(closed.closed_by, self.user)
        self.assertEqual(closed.amount_raised_usd, Decimal('1200000'))
        self.assertEqual(closed.original_amount, Decimal('1000000'))
        self.assertEqual(amendment.kind, 'close')
        self.assertEqual(comparison['announced']['amount'], '1000000.00')
        self.assertEqual(comparison['closed']['amount'], '1200000.00')
        self.assertEqual(comparison['superseded_ids'], [])
        other.refresh_from_db()
        self.assertTrue(other.is_open)
        self.assertEqual(Financing.objects.filter(is_deleted=False).count(), 2)
        flag.refresh_from_db()
        self.assertEqual(flag.created_financing_id, f.id)

    def test_close_with_date_only_keeps_terms(self):
        f = self.announce('1000000', [S('wc_units', 600000, '0.10', **UNITS), S('ft_shares', 400000, '0.125')])
        closed, _, _ = lifecycle.close(f, self.company, {'closing_date': date(2026, 9, 20)}, None, self.user)
        self.assertEqual(closed.structures.count(), 2)
        self.assertEqual(closed.amount_raised_usd, Decimal('1000000'))

    def test_close_note_is_added_to_the_rounds_notes(self):
        """2026-12-03: four rounds announced with their terms and exchange rate in the notes lost them when
        closed with a note. The closing form's box opens on its own line, not on the round's notes."""
        terms = 'US$1,200,000 at the Bank of Canada rate of 2026-09-01 (1.3768). Finder: Haywood.'
        f = self.announce('1000000', notes=terms)
        closing = 'Created from news flag: "Test Corp Closes Private Placement"'
        closed, amendment, _ = lifecycle.close(
            f, self.company, {'closing_date': date(2026, 9, 20), 'notes': closing}, None, self.user)
        closed.refresh_from_db()
        self.assertEqual(closed.notes, f'{terms}\n\n{closing}')
        # The amendment keeps the closing note by itself.
        self.assertEqual(amendment.notes, closing)

    def test_close_with_a_blank_note_keeps_the_rounds_notes(self):
        f = self.announce('1000000', notes='Terms from the announcement.')
        closed, amendment, _ = lifecycle.close(
            f, self.company, {'closing_date': date(2026, 9, 20), 'notes': ''}, None, self.user)
        closed.refresh_from_db()
        self.assertEqual(closed.notes, 'Terms from the announcement.')
        self.assertEqual(amendment.notes, '')

    def test_close_note_on_a_round_without_notes(self):
        f = self.announce('1000000')
        closed, _, _ = lifecycle.close(
            f, self.company, {'closing_date': date(2026, 9, 20), 'notes': '  Closed in one tranche. '},
            None, self.user)
        closed.refresh_from_db()
        self.assertEqual(closed.notes, 'Closed in one tranche.')

    def test_close_note_that_holds_the_rounds_notes_is_taken_whole(self):
        """A script that read the round's notes and sends them back with its addition must not double them."""
        f = self.announce('1000000', notes='Terms from the announcement.')
        whole = 'Terms from the announcement.\nClosed 2026-09-20: 10,000,000 units.'
        closed, _, _ = lifecycle.close(
            f, self.company, {'closing_date': date(2026, 9, 20), 'notes': whole}, None, self.user)
        closed.refresh_from_db()
        self.assertEqual(closed.notes, whole)

    def test_close_note_the_round_already_holds_is_not_repeated(self):
        f = self.announce('1000000', notes='Terms.\n\nClosed in one tranche.')
        closed, _, _ = lifecycle.close(
            f, self.company, {'closing_date': date(2026, 9, 20), 'notes': 'Closed in one tranche.'},
            None, self.user)
        closed.refresh_from_db()
        self.assertEqual(closed.notes, 'Terms.\n\nClosed in one tranche.')

    def test_merge_notes(self):
        self.assertEqual(lifecycle.merge_notes(None, None), '')
        self.assertEqual(lifecycle.merge_notes('', 'b'), 'b')
        self.assertEqual(lifecycle.merge_notes('a', None), 'a')
        self.assertEqual(lifecycle.merge_notes('a', 'b'), 'a\n\nb')

    def test_close_untracked_round_creates_closed_row(self):
        f, amendment, comparison = lifecycle.close(
            None, self.company,
            {'financing_type': 'bought_deal', 'amount_raised_usd': '3000000', 'closing_date': date(2026, 9, 20)},
            [S('wc_shares', 3000000, '0.50')], self.user,
        )
        self.assertTrue(f.is_closed)
        self.assertEqual(f.announced_date, date(2026, 9, 20))
        self.assertIsNone(amendment)
        self.assertIsNone(comparison['announced'])

    def test_supersede_only_named_rounds(self):
        stale = self.announce('1000000')
        keep = self.announce('2000000')
        f, _, comparison = lifecycle.close(
            None, self.company,
            {'financing_type': 'private_placement', 'amount_raised_usd': '1000000', 'closing_date': date(2026, 9, 20)},
            [S('wc_shares', 1000000, '0.10')], self.user, supersede_ids=[stale.id],
        )
        stale.refresh_from_db()
        keep.refresh_from_db()
        self.assertTrue(stale.is_deleted)
        self.assertFalse(keep.is_deleted)
        self.assertEqual(comparison['superseded_ids'], [stale.id])
        self.assertEqual(stale.amendments.get().kind, 'supersede')

    def test_cannot_close_twice_or_another_companys_round(self):
        f = self.announce('1000000')
        lifecycle.close(f, self.company, {'closing_date': date(2026, 9, 20)}, None, self.user)
        with self.assertRaises(lifecycle.FinancingError):
            lifecycle.close(f, self.company, {'closing_date': date(2026, 9, 21)}, None, self.user)
        other_co = Company.objects.create(name='Other Corp', is_active=True)
        g = self.announce('1000000')
        with self.assertRaises(lifecycle.FinancingError):
            lifecycle.close(g, other_co, {'closing_date': date(2026, 9, 21)}, None, self.user)


class EndpointTests(LifecycleBase):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_create_with_structures_and_flag(self):
        flag = self.flag('Test Corp Announces LIFE Offering')
        r = self.client.post('/api/financings/', {
            'company': self.company.id, 'financing_type': 'private_placement', 'is_life': True,
            'announced_date': '2026-09-20', 'amount_raised_usd': '2000000',
            'structures': [
                {'kind': 'wc_units', 'amount': '1500000', 'price': '0.20', 'warrants_per_unit': '1',
                 'warrant_strike_price': '0.30', 'warrant_expiry_date': '2028-09-20'},
                {'kind': 'ft_shares_s2', 'amount': '500000', 'price': '0.26'},
            ],
            'source_news_flag_id': flag.id,
        }, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(len(r.data['structures']), 2)
        self.assertTrue(r.data['is_life'])
        flag.refresh_from_db()
        self.assertEqual(flag.created_financing_id, r.data['id'])

    def test_create_with_four_classes(self):
        """A third flow-through series (2026-11-29): Cosa's June bought deal sold hard-dollar and flow-through
        shares beside two charity flow-through classes at C$0.99 and C$0.87."""
        r = self.client.post('/api/financings/', {
            'company': self.company.id, 'financing_type': 'bought_deal',
            'announced_date': '2026-06-02', 'amount_raised_usd': '10000000',
            'structures': [
                {'kind': 'wc_shares', 'amount': '4000000', 'price': '0.60'},
                {'kind': 'ft_shares', 'amount': '2000000', 'price': '0.70'},
                {'kind': 'ft_shares_s2', 'amount': '2000000', 'price': '0.99'},
                {'kind': 'ft_shares_s3', 'amount': '2000000', 'price': '0.87'},
            ],
        }, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        kinds = {s['kind']: s['price'] for s in r.data['structures']}
        self.assertEqual(len(kinds), 4)
        self.assertEqual(Decimal(kinds['ft_shares_s3']), Decimal('0.87'))
        s3 = FinancingStructure.objects.get(financing_id=r.data['id'], kind='ft_shares_s3')
        self.assertTrue(s3.is_flow_through)
        self.assertFalse(s3.is_units)
        self.assertTrue(FinancingStructure(kind='ft_units_s3').is_units)

    def test_create_validation_is_a_400(self):
        r = self.client.post('/api/financings/', {
            'company': self.company.id, 'financing_type': 'private_placement',
            'announced_date': '2026-09-20', 'amount_raised_usd': '2000000',
            'structures': [{'kind': 'wc_shares', 'amount': '1000000', 'price': '0.20'}],
        }, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('amount_raised_usd', r.data)

    def test_rep_cannot_link_flag(self):
        rep = User.objects.create_user(username='rep', email='rep@example.com', password='x' * 12)
        rep.company = self.company
        rep.save()
        client = APIClient()
        client.force_authenticate(rep)
        r = client.post('/api/financings/', {'company': self.company.id, 'source_news_flag_id': 1}, format='json')
        self.assertEqual(r.status_code, 403)

    def test_upsize_endpoint(self):
        f = self.announce('1000000')
        flag = self.flag('Test Corp Increases Private Placement')
        r = self.client.post(f'/api/financings/{f.id}/upsize/', {
            'new_amount': '1500000', 'effective_date': '2026-09-22', 'source_news_flag_id': flag.id,
        }, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data['amendment']['kind'], 'upsize')
        self.assertEqual(Decimal(r.data['financing']['amount_raised_usd']), Decimal('1500000'))

    def test_closed_create_in_place(self):
        f = self.announce('1000000')
        flag = self.flag('Test Corp Closes Private Placement')
        r = self.client.post('/api/closed-financings/create/', {
            'company_id': self.company.id, 'closes_financing_id': f.id, 'source_news_flag_id': flag.id,
            'closing_date': '2026-09-24', 'amount_raised_usd': '1100000',
            'structures': [{'kind': 'wc_units', 'amount': '1100000', 'price': '0.10', 'warrants_per_unit': '0.5',
                            'warrant_strike_price': '0.25'}],
        }, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertTrue(r.data['closed_in_place'])
        self.assertEqual(r.data['financing']['id'], f.id)
        self.assertEqual(r.data['comparison']['announced']['amount'], '1000000.00')
        self.assertEqual(Financing.objects.count(), 1)

    def test_closing_form_note_does_not_replace_the_rounds_notes(self):
        """The wizard in close mode sends its own note with every close."""
        f = self.announce('1000000', notes='Announced at US$0.08 a unit; C$ at 1.3959.')
        flag = self.flag('Test Corp Closes Private Placement')
        note = 'Created from news flag: "Test Corp Closes Private Placement"'
        r = self.client.post('/api/closed-financings/create/', {
            'company_id': self.company.id, 'closes_financing_id': f.id, 'source_news_flag_id': flag.id,
            'closing_date': '2026-09-24', 'notes': note,
        }, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        f.refresh_from_db()
        self.assertEqual(f.notes, f'Announced at US$0.08 a unit; C$ at 1.3959.\n\n{note}')
        self.assertEqual(f.amendments.get(kind='close').notes, note)

    def test_reviewed_tab_hides_superseded(self):
        flag = self.flag('Test Corp Announces Private Placement')
        f = self.announce('1000000', flag=flag)
        f.soft_delete(self.user)
        r = self.client.get('/api/news-flags/?status=reviewed_financing')
        self.assertEqual(r.status_code, 200)
        self.assertEqual([row['id'] for row in r.data], [])

    def test_open_and_closed_lists_share_keys(self):
        f = self.announce('1000000')
        open_row = self.client.get('/api/open-financings/').data['results'][0]
        lifecycle.close(f, self.company, {'closing_date': date(2026, 9, 20)}, None, self.user)
        closed_row = self.client.get('/api/closed-financings/').data['results'][0]
        self.assertEqual(set(open_row), set(closed_row))
        self.assertEqual(len(closed_row['structures']), 1)
        self.assertEqual(closed_row['amendments'][0]['kind'], 'close')


class TrancheTests(LifecycleBase):
    def test_tranche_keeps_round_open_and_accumulates(self):
        f = self.announce('3000000')
        flag1 = self.flag('Test Corp Closes First Tranche of Private Placement', date(2026, 9, 10))
        a1 = lifecycle.record_tranche(f, '1200000', date(2026, 9, 10), self.user, tranche_number=1, source_flag=flag1)
        f.refresh_from_db()
        self.assertTrue(f.is_open)
        self.assertEqual(f.status, 'closing')
        self.assertEqual(f.amount_closed_to_date, Decimal('1200000'))
        self.assertEqual(f.amount_raised_usd, Decimal('3000000'))  # the round's size is unchanged
        self.assertEqual(a1.kind, 'tranche')
        self.assertEqual(a1.previous_amount, Decimal('0'))
        self.assertEqual(a1.new_amount, Decimal('1200000'))
        flag1.refresh_from_db()
        self.assertEqual(flag1.created_financing_id, f.id)

        lifecycle.record_tranche(f, '800000', date(2026, 9, 20), self.user, tranche_number=2)
        f.refresh_from_db()
        self.assertEqual(f.amount_closed_to_date, Decimal('2000000'))

        # The final closing closes the round at the aggregate amount.
        closed, amendment, comparison = lifecycle.close(
            f, self.company, {'closing_date': date(2026, 9, 30), 'amount_raised_usd': '2900000'},
            [S('wc_units', 2900000, '0.10', **UNITS)], self.user,
        )
        self.assertTrue(closed.is_closed)
        self.assertEqual(closed.amount_raised_usd, Decimal('2900000'))
        self.assertEqual(comparison['announced']['amount_closed_to_date'], '2000000.00')
        # Closed, the whole amount has closed (the export's "Closed To Date").
        closed.refresh_from_db()
        self.assertEqual(closed.amount_closed_to_date, Decimal('2900000'))
        self.assertEqual([a.kind for a in closed.amendments.all()], ['tranche', 'tranche', 'close'])

    def test_tranche_rejected_on_closed_round(self):
        f = self.announce('1000000')
        lifecycle.close(f, self.company, {'closing_date': date(2026, 9, 20)}, None, self.user)
        with self.assertRaises(lifecycle.FinancingError):
            lifecycle.record_tranche(f, '100', date(2026, 9, 21), self.user)

    def test_tranche_endpoint(self):
        f = self.announce('3000000')
        client = APIClient()
        client.force_authenticate(self.user)
        r = client.post(f'/api/financings/{f.id}/tranche/', {
            'amount': '1000000', 'effective_date': '2026-09-22', 'tranche_number': 1,
        }, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(Decimal(r.data['financing']['amount_closed_to_date']), Decimal('1000000'))
        self.assertFalse(r.data['financing']['is_closed'])


class ExtractionNormaliseTests(TestCase):
    """normalise() is pure: what Claude returns -> what the wizard pre-fills."""

    def test_two_structures_with_derived_counts_and_warrant_expiry(self):
        from core.financing_extraction import normalise
        raw = {
            'stage': 'announcement', 'financing_type': 'private_placement', 'is_life': True,
            'currency': 'CAD', 'total_amount': 2500000,
            'structures': [
                {'kind': 'wc_units', 'amount': 1500000, 'price': 0.20, 'securities_count': None,
                 'warrants_per_unit': 0.5, 'warrant_strike_price': 0.30,
                 'warrant_expiry_date': None, 'warrant_term_months': 24},
                {'kind': 'ft_shares', 'amount': 1000000, 'price': 0.25, 'securities_count': 4000000,
                 'warrants_per_unit': None, 'warrant_strike_price': None,
                 'warrant_expiry_date': None, 'warrant_term_months': None},
            ],
            'announced_date': '2026-09-20', 'closing_date': '2026-10-15',
            'lead_agent': None, 'use_of_proceeds': 'Exploration at the Main Zone.',
            'upsize_previous_amount': None,
            'tranche': {'number': None, 'is_final': False, 'amount_this_tranche': None,
                        'amount_to_date': None, 'more_to_come': None},
            'confidence': 0.9, 'notes': '',
        }
        t = normalise(raw, date(2026, 9, 20))
        self.assertEqual(t['stage'], 'announcement')
        self.assertTrue(t['is_life'])
        self.assertEqual(t['total_amount'], '2500000.00')
        self.assertEqual(t['structures'][0]['securities_count'], 7500000)
        self.assertEqual(t['structures'][0]['warrant_expiry_date'], '2028-10-15')
        self.assertEqual(t['structures'][1]['securities_count'], 4000000)
        self.assertEqual(t['warnings'], [])

    def test_sum_mismatch_and_missing_price_are_warnings(self):
        from core.financing_extraction import normalise
        raw = {
            'stage': 'final_closing', 'financing_type': 'bought_deal', 'is_life': False,
            'currency': 'CAD', 'total_amount': 5000000,
            'structures': [{'kind': 'wc_shares', 'amount': 4000000, 'price': None, 'securities_count': None,
                            'warrants_per_unit': None, 'warrant_strike_price': None,
                            'warrant_expiry_date': None, 'warrant_term_months': None}],
            'announced_date': None, 'closing_date': '2026-09-24', 'lead_agent': 'Canaccord Genuity',
            'use_of_proceeds': None, 'upsize_previous_amount': None,
            'tranche': {'number': None, 'is_final': True, 'amount_this_tranche': None,
                        'amount_to_date': None, 'more_to_come': False},
            'confidence': 0.6, 'notes': 'Price not stated.',
        }
        t = normalise(raw, date(2026, 9, 24))
        self.assertEqual(t['announced_date'], '2026-09-24')
        self.assertEqual(len(t['warnings']), 2)
        self.assertIn('price not stated', t['warnings'][0])
        self.assertIn('structures add to', t['warnings'][1])

    def test_final_tranche_is_a_final_closing(self):
        from core.financing_extraction import normalise
        raw = {
            'stage': 'tranche_closing', 'financing_type': 'private_placement', 'is_life': False,
            'currency': 'CAD', 'total_amount': 700000, 'structures': [],
            'announced_date': None, 'closing_date': '2026-09-24', 'lead_agent': None,
            'use_of_proceeds': None, 'upsize_previous_amount': None,
            'tranche': {'number': 2, 'is_final': True, 'amount_this_tranche': 700000,
                        'amount_to_date': 1900000, 'more_to_come': False},
            'confidence': 0.8, 'notes': '',
        }
        t = normalise(raw, date(2026, 9, 24))
        self.assertEqual(t['stage'], 'final_closing')
        self.assertEqual(t['tranche']['amount_to_date'], '1900000.00')

    def test_month_arithmetic_clamps_day(self):
        from core.financing_extraction import _add_months
        self.assertEqual(_add_months(date(2026, 1, 31), 1), date(2026, 2, 28))
        self.assertEqual(_add_months(date(2026, 9, 24), 24), date(2028, 9, 24))
        self.assertEqual(_add_months(date(2026, 11, 30), 3), date(2027, 2, 28))


class ReviewFixTests(LifecycleBase):
    """Cases from the 2026-09-24 code review."""

    def test_untracked_close_defaults_announced_date_from_explicit_none(self):
        f, _, _ = lifecycle.close(
            None, self.company,
            {'financing_type': 'private_placement', 'amount_raised_usd': '500000',
             'closing_date': date(2026, 9, 24), 'announced_date': None},
            [S('wc_shares', 500000, '0.05')], self.user,
        )
        self.assertEqual(f.announced_date, date(2026, 9, 24))

    def test_amount_patch_refits_single_structure(self):
        f = self.announce('1000000')
        client = APIClient()
        client.force_authenticate(self.user)
        r = client.patch(f'/api/financings/{f.id}/', {'amount_raised_usd': '1500000'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        s = f.structures.get()
        self.assertEqual(s.amount, Decimal('1500000'))
        self.assertEqual(s.securities_count, 15000000)
        f.refresh_from_db()
        self.assertEqual(f.shares_issued, 15000000)
        # And the date-only close still works afterwards.
        closed, _, _ = lifecycle.close(f, self.company, {'closing_date': date(2026, 9, 24)}, None, self.user)
        self.assertEqual(closed.amount_raised_usd, Decimal('1500000'))

    def test_amount_patch_on_multi_structure_round_is_refused(self):
        f = self.announce('1000000', [S('wc_units', 600000, '0.10', **UNITS), S('ft_shares', 400000, '0.125')])
        client = APIClient()
        client.force_authenticate(self.user)
        r = client.patch(f'/api/financings/{f.id}/', {'amount_raised_usd': '1500000'}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('structures', r.data)
        f.refresh_from_db()
        self.assertEqual(f.amount_raised_usd, Decimal('1000000'))  # nothing written
        r = client.patch(f'/api/closed-financings/{f.id}/update/', {'amount_raised_usd': '1500000'}, format='json')
        self.assertEqual(r.status_code, 400)
        f.refresh_from_db()
        self.assertEqual(f.amount_raised_usd, Decimal('1000000'))

    def test_edit_endpoint_amount_change_refits_single_structure(self):
        f = self.announce('1000000')
        client = APIClient()
        client.force_authenticate(self.user)
        r = client.patch(f'/api/closed-financings/{f.id}/update/', {'amount_raised_usd': '800000'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(f.structures.get().amount, Decimal('800000'))

    def test_quick_close_error_names_the_full_form(self):
        f = self.announce('1000000')
        # Corrupt the announced terms the way a pre-0085 row could be.
        f.structures.update(warrant_strike_price=None)
        flag = self.flag('Test Corp Announces Private Placement')
        flag.mark_as_financing(self.user, f)
        client = APIClient()
        client.force_authenticate(self.user)
        r = client.post(f'/api/news-flags/{flag.id}/close-financing/', {'closing_date': '2026-09-24'}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('Add Closed Financing', r.data['error'])
        f.refresh_from_db()
        self.assertFalse(f.is_closed)


class ExtractionReviewFixTests(TestCase):
    def _raw(self, **over):
        raw = {
            'stage': 'announcement', 'financing_type': 'private_placement', 'is_life': False,
            'currency': 'CAD', 'total_amount': 2500000,
            'structures': [{'kind': 'wc_units', 'amount': None, 'price': 0, 'securities_count': None,
                            'warrants_per_unit': None, 'warrant_strike_price': None,
                            'warrant_expiry_date': '', 'warrant_term_months': None}],
            'announced_date': '', 'closing_date': '', 'lead_agent': '', 'use_of_proceeds': '',
            'upsize_previous_amount': None,
            'tranche': {'number': None, 'is_final': False, 'amount_this_tranche': None,
                        'amount_to_date': None, 'more_to_come': False},
            'confidence': 0.5, 'notes': '',
        }
        raw.update(over)
        return raw

    def test_zero_price_is_not_a_price_and_does_not_divide(self):
        from core.financing_extraction import normalise
        t = normalise(self._raw(), date(2026, 9, 24))
        s = t['structures'][0]
        self.assertIsNone(s['price'])
        self.assertEqual(s['amount'], '2500000.00')  # single structure follows the total
        self.assertIsNone(s['securities_count'])
        self.assertIn('wc_units: price not stated', t['warnings'])

    def test_missing_warrant_ratio_is_a_warning_not_a_default(self):
        from core.financing_extraction import normalise
        t = normalise(self._raw(), date(2026, 9, 24))
        s = t['structures'][0]
        self.assertIsNone(s['warrants_per_unit'])
        self.assertIn('wc_units: warrants per unit not stated', t['warnings'])
        self.assertIn('wc_units: warrant exercise price not stated', t['warnings'])

    def test_html_bytes_decoded_from_declared_charset(self):
        from core.financing_extraction import html_to_text
        html = '<html><head><meta charset="utf-8"></head><body><p>one-half (½) warrant – C$2.5 million</p></body></html>'.encode('utf-8')
        self.assertIn('½', html_to_text(html))
        self.assertIn('–', html_to_text(html))


class ReleaseTextTests(LifecycleBase):
    """release_text(): stored text, plain fetch, browser fallback, persistence."""

    def _flag(self, full_text=''):
        flag = self.flag('Test Corp Announces Private Placement')
        flag.news_release.full_text = full_text
        flag.news_release.save(update_fields=['full_text'])
        return flag

    def test_challenge_page_is_detected(self):
        from core.financing_extraction import looks_like_challenge
        self.assertTrue(looks_like_challenge('Please wait while your request is being verified...'))
        self.assertTrue(looks_like_challenge('Just a moment... Enable JavaScript and cookies to continue'))
        self.assertFalse(looks_like_challenge('Test Corp announces a $2.5 million private placement of units'))

    def test_plain_fetch_is_persisted_on_the_release(self):
        from unittest.mock import patch
        from core import financing_extraction as extraction
        flag = self._flag()
        body = 'Test Corp announces a private placement. ' * 30
        with patch.object(extraction, 'fetch_release_text', return_value=body):
            text, source = extraction.release_text(flag)
        self.assertEqual(source, 'fetched')
        flag.news_release.refresh_from_db()
        self.assertTrue(flag.news_release.full_text.startswith('Test Corp announces'))
        # Second read comes from the stored text without a fetch.
        with patch.object(extraction, 'fetch_release_text', side_effect=AssertionError('fetched again')):
            text, source = extraction.release_text(flag)
        self.assertEqual(source, 'full_text')

    def test_browser_fallback_only_when_allowed(self):
        from unittest.mock import patch
        from core import financing_extraction as extraction
        flag = self._flag()
        rendered = 'Test Corp closes final tranche of its private placement. ' * 20
        with patch.object(extraction, 'fetch_release_text', return_value='Just a moment...'), \
             patch.object(extraction, 'fetch_release_text_browser', return_value=rendered) as browser:
            text, source = extraction.release_text(flag)
            self.assertEqual(source, 'summary')
            browser.assert_not_called()
            text, source = extraction.release_text(flag, allow_browser=True)
            self.assertEqual(source, 'browser')
        flag.news_release.refresh_from_db()
        self.assertIn('final tranche', flag.news_release.full_text)

    def test_stored_challenge_text_is_not_trusted(self):
        from unittest.mock import patch
        from core import financing_extraction as extraction
        flag = self._flag('Please wait while your request is being verified... ' * 20)
        with patch.object(extraction, 'fetch_release_text', return_value=''):
            text, source = extraction.release_text(flag)
        self.assertEqual(source, 'summary')


class ExtractionTaskTests(LifecycleBase):
    def test_new_flag_enqueues_extraction_after_commit(self):
        from unittest.mock import patch
        from core import tasks_financing
        with patch.object(tasks_financing.extract_financing_terms_task, 'delay') as delay, \
             self.captureOnCommitCallbacks(execute=True):
            flag = self.flag('Test Corp Announces Private Placement')
        delay.assert_called_once_with(flag.id)

    def test_auto_switch_off(self):
        from unittest.mock import patch
        from core import tasks_financing
        with patch.dict('os.environ', {'FINANCING_EXTRACTION_AUTO': '0'}), \
             patch.object(tasks_financing.extract_financing_terms_task, 'delay') as delay, \
             self.captureOnCommitCallbacks(execute=True):
            self.flag('Test Corp Announces Private Placement')
        delay.assert_not_called()

    def test_a_flag_found_late_is_not_read_automatically(self):
        from unittest.mock import patch
        from core import tasks_financing
        release = NewsRelease.objects.create(company=self.company, title='Test Corp Closes Placement',
                                             release_type='financing', release_date=date(2025, 3, 1),
                                             url='https://example.com/late-closing')
        with patch.object(tasks_financing.extract_financing_terms_task, 'delay') as delay, \
             self.captureOnCommitCallbacks(execute=True):
            NewsReleaseFlag.objects.create(news_release=release, detected_keywords=['private placement'],
                                           review_notes=f'{tasks_financing.FOUND_LATE_PREFIX} stored 400 days ...')
        delay.assert_not_called()

    def test_task_returns_stage_and_gives_up_without_text(self):
        from unittest.mock import patch
        from core import tasks_financing
        from core import financing_extraction as extraction
        with patch.object(tasks_financing.extract_financing_terms_task, 'delay'):
            flag = self.flag('Test Corp Announces Private Placement')
        terms = {'stage': 'announcement', 'confidence': 0.9, 'source': 'fetched'}
        with patch.object(extraction, 'extract_for_flag', return_value=(terms, False)):
            out = tasks_financing.extract_financing_terms_task.apply(args=(flag.id,)).get()
        self.assertEqual(out['stage'], 'announcement')
        with patch.object(extraction, 'extract_for_flag', side_effect=extraction.ExtractionError('No release text available')):
            out = tasks_financing.extract_financing_terms_task.apply(args=(flag.id,)).get()
        self.assertIn('error', out)


class SecondReviewFixTests(LifecycleBase):
    def test_task_rereads_a_cached_title_only_result_when_browser_allowed(self):
        from unittest.mock import patch
        from core import tasks_financing
        from core import financing_extraction as extraction
        with patch.object(tasks_financing.extract_financing_terms_task, 'delay'):
            flag = self.flag('Test Corp Announces Private Placement')
        flag.extracted_terms = {'stage': 'other', 'confidence': 0.3, 'source': 'summary', 'raw': {}}
        flag.save(update_fields=['extracted_terms'])
        with patch.object(extraction, 'extract_for_flag', return_value=({'stage': 'announcement', 'confidence': 0.9, 'source': 'browser'}, False)) as ext:
            tasks_financing.extract_financing_terms_task.apply(args=(flag.id,)).get()
        self.assertTrue(ext.call_args.kwargs['refresh'])
        self.assertTrue(ext.call_args.kwargs['allow_browser'])

    def test_stored_challenge_text_is_replaced_by_a_real_fetch(self):
        from unittest.mock import patch
        from core import financing_extraction as extraction
        flag = self.flag('Test Corp Announces Private Placement')
        flag.news_release.full_text = 'Just a moment... checking your browser'
        flag.news_release.save(update_fields=['full_text'])
        body = 'Test Corp announces a private placement of units at $0.10. ' * 20
        with patch.object(extraction, 'fetch_release_text', return_value=body):
            text, source = extraction.release_text(flag)
        self.assertEqual(source, 'fetched')
        flag.news_release.refresh_from_db()
        self.assertTrue(flag.news_release.full_text.startswith('Test Corp'))

    def test_short_stored_body_survives_into_the_fallback(self):
        from unittest.mock import patch
        from core import financing_extraction as extraction
        flag = self.flag('Test Corp Closes Placement')
        flag.news_release.full_text = 'Closed 2,000,000 units at $0.10 with one-half warrant at $0.15.'
        flag.news_release.save(update_fields=['full_text'])
        with patch.object(extraction, 'fetch_release_text', side_effect=extraction.ExtractionError('404')):
            text, source = extraction.release_text(flag)
        self.assertEqual(source, 'summary')
        self.assertIn('2,000,000 units', text)

    def test_cookie_banner_is_not_a_challenge(self):
        from core.financing_extraction import looks_like_challenge
        page = 'This site uses cookies. Please enable cookies to continue. Security check passed.\n' + ('Test Corp announces a private placement. ' * 60)
        self.assertFalse(looks_like_challenge(page))
        self.assertTrue(looks_like_challenge('Just a moment...\nEnable JavaScript and cookies to continue'))

    def test_daily_cap_stops_automatic_enqueues(self):
        from unittest.mock import patch
        from django.core.cache import cache
        from core import tasks_financing
        # A test-only key: the shared Redis cache also holds production's counter.
        from django.utils import timezone
        key = f'test_financing_extraction_auto:{timezone.localdate().isoformat()}'
        cache.delete(key)
        try:
            with patch.object(tasks_financing, 'CAP_KEY_PREFIX', 'test_financing_extraction_auto'), \
                 patch.dict('os.environ', {'FINANCING_EXTRACTION_DAILY_CAP': '2'}), \
                 patch.object(tasks_financing.extract_financing_terms_task, 'delay') as delay, \
                 self.captureOnCommitCallbacks(execute=True):
                for i in range(4):
                    self.flag(f'Test Corp Announces Private Placement {i}')
            self.assertEqual(delay.call_count, 2)
        finally:
            cache.delete(key)


class BrowserFetchTests(TestCase):
    """fetch_release_text_browser checks the LANDING url and the status."""

    def _crawl(self, **over):
        packed = {'html': '<html><body><p>' + ('Test Corp closes its placement. ' * 40) + '</p></body></html>',
                  'final_url': None, 'status_code': 200, 'success': True, 'error': ''}
        packed.update(over)
        async def fake(url):
            return packed
        return fake

    def test_redirect_to_private_host_is_refused(self):
        from unittest.mock import patch
        from core import financing_extraction as extraction
        with patch.object(extraction, '_browser_crawl', self._crawl(final_url='http://169.254.169.254/latest/meta-data/')):
            with self.assertRaises(extraction.ExtractionError) as ctx:
                extraction.fetch_release_text_browser('https://example.com/news/1')
        self.assertIn('landed on', str(ctx.exception))

    def test_error_status_is_not_a_release(self):
        from unittest.mock import patch
        from core import financing_extraction as extraction
        with patch.object(extraction, '_browser_crawl', self._crawl(status_code=404)):
            with self.assertRaises(extraction.ExtractionError) as ctx:
                extraction.fetch_release_text_browser('https://example.com/news/gone')
        self.assertIn('404', str(ctx.exception))
        with patch.object(extraction, '_browser_crawl', self._crawl(success=False, error='timeout')):
            with self.assertRaises(extraction.ExtractionError):
                extraction.fetch_release_text_browser('https://example.com/news/slow')

    def test_good_page_returns_text(self):
        from unittest.mock import patch
        from core import financing_extraction as extraction
        with patch.object(extraction, '_browser_crawl', self._crawl(final_url='https://example.com/news/1/')):
            text = extraction.fetch_release_text_browser('https://example.com/news/1')
        self.assertIn('closes its placement', text)


class BrowserLockAndCommandTests(LifecycleBase):
    def test_second_browser_task_waits_for_the_lock(self):
        from unittest.mock import patch
        from django.core.cache import cache
        from core import tasks_financing
        from core import financing_extraction as extraction
        with patch.object(tasks_financing.extract_financing_terms_task, 'delay'):
            flag = self.flag('Test Corp Announces Private Placement')
        cache.delete(tasks_financing.BROWSER_LOCK_KEY)
        try:
            self.assertTrue(tasks_financing._acquire_browser_lock())  # someone else holds it
            # Contention re-dispatches instead of extracting; the scheduling
            # itself is asserted in BrowserLockSchedulingTests.
            with patch.object(extraction, 'extract_for_flag') as ext, \
                 patch.object(tasks_financing.extract_financing_terms_task, 'apply_async'):
                tasks_financing.extract_financing_terms_task.apply(args=(flag.id,)).get()
                ext.assert_not_called()
        finally:
            cache.delete(tasks_financing.BROWSER_LOCK_KEY)
        # Lock free: runs and releases it afterwards.
        with patch.object(extraction, 'extract_for_flag', return_value=({'stage': 'announcement', 'confidence': 0.9, 'source': 'browser'}, False)):
            tasks_financing.extract_financing_terms_task.apply(args=(flag.id,)).get()
        self.assertTrue(tasks_financing._acquire_browser_lock())
        cache.delete(tasks_financing.BROWSER_LOCK_KEY)

    def test_title_only_with_flag_ids_still_refreshes(self):
        from io import StringIO
        from unittest.mock import patch
        from django.core.management import call_command
        from core import tasks_financing
        from core import financing_extraction as extraction
        with patch.object(tasks_financing.extract_financing_terms_task, 'delay'):
            summary_flag = self.flag('Test Corp Announces Private Placement')
            good_flag = self.flag('Test Corp Closes Private Placement')
        summary_flag.extracted_terms = {'stage': 'other', 'confidence': 0.3, 'source': 'summary', 'raw': {}}
        summary_flag.save(update_fields=['extracted_terms'])
        good_flag.extracted_terms = {'stage': 'final_closing', 'confidence': 0.9, 'source': 'fetched', 'raw': {}}
        good_flag.save(update_fields=['extracted_terms'])
        terms = {'stage': 'announcement', 'confidence': 0.9, 'source': 'browser', 'total_amount': '1.00', 'warnings': []}
        with patch.object(extraction, 'extract_for_flag', return_value=(terms, False)) as ext:
            call_command('extract_financing_terms', '--apply', '--title-only', '--browser',
                         '--flag', str(summary_flag.id), '--flag', str(good_flag.id), stdout=StringIO())
        self.assertEqual(ext.call_count, 1)  # the good one is not a title-only read
        self.assertEqual(ext.call_args.args[0].id, summary_flag.id)
        self.assertTrue(ext.call_args.kwargs['refresh'])
        self.assertTrue(ext.call_args.kwargs['allow_browser'])


class BackfillClosingFlagsTests(LifecycleBase):
    """backfill_closing_flags: finds the unflagged closing of a queued announcement."""

    def _release(self, title, day, full_text=''):
        return NewsRelease.objects.create(
            company=self.company, title=title, release_type='financing', release_date=day,
            url=f'https://example.com/{day.isoformat()}-{abs(hash(title)) % 10000}', full_text=full_text,
        )

    def _run(self, *args):
        from io import StringIO
        from django.core.management import call_command
        out = StringIO()
        call_command('backfill_closing_flags', *args, stdout=out, stderr=out)
        return out.getvalue()

    def test_dry_run_lists_candidate_and_apply_flags_a_final_closing(self):
        from unittest.mock import patch
        from core import tasks_financing
        from core import financing_extraction as extraction
        with patch.object(tasks_financing.extract_financing_terms_task, 'delay'):
            ann = self.flag('Test Corp Announces $2 Million Private Placement', date(2026, 2, 1))
        ann.extracted_terms = {'stage': 'announcement', 'confidence': 0.9, 'source': 'fetched', 'raw': {}}
        ann.save(update_fields=['extracted_terms'])
        closing = self._release('Test Corp Closes $2.1 Million Private Placement', date(2026, 3, 15),
                                full_text='Test Corp closed its placement for gross proceeds of $2,100,000. ' * 20)
        self._release('Test Corp Closes Acquisition of the North Property', date(2026, 3, 20))  # not a round
        self._release('Test Corp Drill Results', date(2026, 4, 1))

        out = self._run()
        self.assertIn('1 candidate closing release', out)
        self.assertIn('Closes $2.1 Million', out)
        self.assertNotIn('Acquisition', out)
        self.assertEqual(NewsReleaseFlag.objects.count(), 1)

        terms = {'stage': 'final_closing', 'confidence': 0.9, 'source': 'full_text', 'total_amount': '2100000.00',
                 'model': 'claude-opus-5', 'warnings': [], 'raw': {}}
        with patch.object(extraction, 'extract_release', return_value=terms) as ext, \
             patch.object(tasks_financing.extract_financing_terms_task, 'delay') as delay:
            out = self._run('--apply')
        self.assertEqual(ext.call_count, 1)
        new = NewsReleaseFlag.objects.get(news_release=closing)
        self.assertEqual(new.status, 'pending')
        self.assertEqual(new.extracted_terms['stage'], 'final_closing')
        delay.assert_not_called()  # created with its terms: no second billable read
        self.assertIn('1 closing(s) flagged', out)

    def test_company_with_a_final_closing_already_queued_is_skipped(self):
        from unittest.mock import patch
        from core import tasks_financing
        with patch.object(tasks_financing.extract_financing_terms_task, 'delay'):
            ann = self.flag('Test Corp Announces Private Placement', date(2026, 2, 1))
            fin = self.flag('Test Corp Closes Private Placement', date(2026, 3, 1))
        ann.extracted_terms = {'stage': 'announcement', 'confidence': 0.9, 'source': 'fetched'}
        ann.save(update_fields=['extracted_terms'])
        fin.extracted_terms = {'stage': 'final_closing', 'confidence': 0.9, 'source': 'fetched'}
        fin.save(update_fields=['extracted_terms'])
        self._release('Test Corp Closes Second Private Placement', date(2026, 4, 1))
        out = self._run()
        self.assertIn('0 candidate', out)


class SupersedeRecordedFlagsTests(LifecycleBase):
    def _run(self, *args):
        from io import StringIO
        from django.core.management import call_command
        out = StringIO()
        call_command('supersede_recorded_flags', *args, stdout=out)
        return out.getvalue()

    def test_links_early_steps_to_the_recorded_round_and_leaves_closings_alone(self):
        from unittest.mock import patch
        from core import tasks_financing
        with patch.object(tasks_financing.extract_financing_terms_task, 'delay'):
            ann = self.flag('Test Corp Announces Private Placement', date(2026, 2, 1))
            ups = self.flag('Test Corp Upsizes Private Placement', date(2026, 2, 10))
            fin = self.flag('Test Corp Closes Private Placement', date(2026, 3, 1))
            late = self.flag('Test Corp Announces New Private Placement', date(2026, 8, 1))
            unread = self.flag('Test Corp Announces Bought Deal', date(2026, 2, 5))
        for f, s in ((ann, 'announcement'), (ups, 'upsize'), (fin, 'final_closing'), (late, 'announcement')):
            f.extracted_terms = {'stage': s, 'confidence': 0.9, 'source': 'fetched'}
            f.save(update_fields=['extracted_terms'])
        # The round was recorded from the closing months ago.
        recorded, _, _ = lifecycle.close(
            None, self.company,
            {'financing_type': 'private_placement', 'amount_raised_usd': '2000000',
             'announced_date': date(2026, 2, 1), 'closing_date': date(2026, 3, 1)},
            [S('wc_shares', 2000000, '0.10')], self.user, source_flag=fin,
        )
        fin.refresh_from_db()
        self.assertEqual(fin.status, 'reviewed_financing')

        out = self._run()
        self.assertIn('3 flag(s) belong', out)  # ann, ups and the unread bought-deal title
        # A dry run changes nothing: ann, ups, unread and late are still pending.
        self.assertEqual(NewsReleaseFlag.objects.filter(status='pending').count(), 4)

        self._run('--apply')
        for f in (ann, ups, unread):
            f.refresh_from_db()
            self.assertEqual(f.status, 'reviewed_financing')
            self.assertEqual(f.created_financing_id, recorded.id)
            self.assertIn(f'financing #{recorded.id}', f.review_notes)
        late.refresh_from_db()
        self.assertEqual(late.status, 'pending')  # outside the window: a new round
        # The reviewed tab hides them: their financing is closed.
        client = APIClient()
        client.force_authenticate(self.user)
        ids = [r['id'] for r in client.get('/api/news-flags/?status=reviewed_financing').data]
        self.assertNotIn(ann.id, ids)


class SupersedeRecordedClosingTests(LifecycleBase):
    def test_final_closing_already_on_file_is_linked_only_on_amount_match(self):
        from io import StringIO
        from unittest.mock import patch
        from django.core.management import call_command
        from core import tasks_financing
        recorded, _, _ = lifecycle.close(
            None, self.company,
            {'financing_type': 'private_placement', 'amount_raised_usd': '2000000',
             'announced_date': date(2026, 2, 1), 'closing_date': date(2026, 3, 1)},
            [S('wc_shares', 2000000, '0.10')], self.user,
        )
        with patch.object(tasks_financing.extract_financing_terms_task, 'delay'):
            dup = self.flag('Test Corp Closes $2 Million Private Placement', date(2026, 3, 2))
            near = self.flag('Test Corp Closes $1.2 Million Placement', date(2026, 3, 5))
        dup.extracted_terms = {'stage': 'final_closing', 'confidence': 0.9, 'source': 'fetched', 'total_amount': '2010000.00'}
        dup.save(update_fields=['extracted_terms'])
        near.extracted_terms = {'stage': 'final_closing', 'confidence': 0.9, 'source': 'fetched', 'total_amount': '1200000.00'}
        near.save(update_fields=['extracted_terms'])
        out = StringIO()
        call_command('supersede_recorded_flags', '--apply', stdout=out)
        dup.refresh_from_db(); near.refresh_from_db()
        self.assertEqual(dup.status, 'reviewed_financing')
        self.assertEqual(dup.created_financing_id, recorded.id)
        self.assertEqual(near.status, 'pending')  # different amount: the reviewer decides

    def test_final_closing_of_the_same_amount_at_another_price_is_held(self):
        """Athena, 2026-12-10: a C$2M unit round at C$0.20 closed 11-23, and a
        C$2M flow-through round at C$0.26 closed 12-09 while it was still open
        on file. The second closing is not a copy of the first round."""
        from io import StringIO
        from unittest.mock import patch
        from django.core.management import call_command
        from core import tasks_financing
        from core.management.commands.supersede_recorded_flags import recorded_round
        units, _, _ = lifecycle.close(
            None, self.company,
            {'financing_type': 'private_placement', 'amount_raised_usd': '2000000',
             'announced_date': date(2026, 2, 1), 'closing_date': date(2026, 3, 1)},
            [S('wc_units', 2000000, '0.20', **UNITS)], self.user,
        )
        with patch.object(tasks_financing.extract_financing_terms_task, 'delay'):
            ft = self.flag('Test Corp Closes $2 Million Flow-Through Placement', date(2026, 3, 17))
            same = self.flag('Test Corp Announces Closing of Unit Placement', date(2026, 3, 3))
        ft.extracted_terms = {'stage': 'final_closing', 'confidence': 0.9, 'source': 'fetched',
                              'total_amount': '2000000.00', 'structures': [{'kind': 'ft_shares', 'price': '0.26'}]}
        ft.save(update_fields=['extracted_terms'])
        same.extracted_terms = {'stage': 'final_closing', 'confidence': 0.9, 'source': 'fetched',
                                'total_amount': '2000000.00', 'structures': [{'kind': 'wc_units', 'price': '0.2'}]}
        same.save(update_fields=['extracted_terms'])
        found, why = recorded_round(ft, timedelta(days=240))
        self.assertIsNone(found)
        self.assertIn('price 0.26 vs 0.2', why)
        out = StringIO()
        call_command('supersede_recorded_flags', '--apply', stdout=out)
        ft.refresh_from_db(); same.refresh_from_db()
        self.assertEqual(ft.status, 'pending')
        self.assertEqual(same.status, 'reviewed_financing')  # the same price: its copy, linked as before
        self.assertEqual(same.created_financing_id, units.id)


class HtmlToTextTests(TestCase):
    def test_empty_article_wrapper_does_not_hide_the_release(self):
        from core.financing_extraction import html_to_text
        body = 'Test Corp closes its private placement for gross proceeds of $2,000,000. ' * 10
        html = ('<html><body><article class="wrapper"></article><main></main>'
                '<div class="content"><p>' + body + '</p></div></body></html>').encode()
        text = html_to_text(html)
        self.assertIn('gross proceeds', text)
        self.assertGreater(len(text), 500)

    def test_article_with_content_excludes_the_sidebar(self):
        """A neighbouring release's headline must not reach the model."""
        from core.financing_extraction import html_to_text
        release = 'Test Corp announces a $5 million bought deal of units at $0.50. ' * 12
        html = ('<html><body>'
                '<article><p>' + release + '</p></article>'
                '<aside><h3>Recent news</h3><a>Test Corp Closes $99 Million Placement</a></aside>'
                '</body></html>').encode()
        text = html_to_text(html)
        self.assertIn('bought deal', text)
        self.assertNotIn('$99 Million', text)

    def test_short_article_falls_back_to_body(self):
        """Too little text to be a release: take the page instead."""
        from core.financing_extraction import html_to_text
        rest = 'Test Corp closed its placement for gross proceeds of $2,000,000. ' * 12
        html = ('<html><body><article><p>Share this</p></article>'
                '<div>' + rest + '</div></body></html>').encode()
        text = html_to_text(html)
        self.assertIn('gross proceeds', text)


class SoftNotFoundTests(TestCase):
    def test_soft_404_and_siteground_captcha_are_unusable(self):
        from core.financing_extraction import looks_like_not_found, looks_like_challenge, unusable
        self.assertTrue(looks_like_not_found('Page not found This address is not a current Q-Gold page. Sign up for news.'))
        self.assertTrue(looks_like_challenge("Our system thinks you might be a robot! Please complete the captcha below."))
        self.assertFalse(looks_like_not_found('Test Corp announces a $2M placement. ' * 60))
        self.assertTrue(unusable('Page not found'))
        self.assertFalse(unusable('Test Corp closes a $2M placement of units at $0.10. ' * 20))


class BrowserRedirectStatusTests(BrowserFetchTests):
    def test_followed_redirect_status_is_accepted(self):
        from unittest.mock import patch
        from core import financing_extraction as extraction
        with patch.object(extraction, '_browser_crawl', self._crawl(status_code=301, final_url='https://example.com/news/1/')):
            text = extraction.fetch_release_text_browser('https://example.com/news/1')
        self.assertIn('closes its placement', text)


class NotFoundPrecisionTests(TestCase):
    def test_digits_404_in_a_release_are_not_a_missing_page(self):
        from core.financing_extraction import looks_like_not_found, unusable
        addr = 'Suite 404 - 999 Canada Place, Vancouver. Test Corp closes $404,000 placement.'
        self.assertFalse(looks_like_not_found(addr))
        self.assertTrue(looks_like_not_found('404 Not Found. The page you are looking for is gone.'))
        self.assertTrue(looks_like_not_found('Error 404 - page does not exist'))
        # Still unusable, but because it is under MIN_STORED_TEXT, not
        # because it was mistaken for a missing page.
        self.assertTrue(unusable(addr))


class BrowserLockSchedulingTests(LifecycleBase):
    def test_cached_read_answers_without_taking_the_lock(self):
        from unittest.mock import patch
        from django.core.cache import cache
        from core import tasks_financing
        from core import financing_extraction as extraction
        with patch.object(tasks_financing.extract_financing_terms_task, 'delay'):
            flag = self.flag('Test Corp Announces Private Placement')
        flag.extracted_terms = {'stage': 'announcement', 'confidence': 0.9, 'source': 'full_text', 'raw': {}}
        flag.save(update_fields=['extracted_terms'])
        cache.delete(tasks_financing.BROWSER_LOCK_KEY)
        try:
            self.assertTrue(tasks_financing._acquire_browser_lock())  # someone else holds it
            with patch.object(extraction, 'extract_for_flag') as ext:
                out = tasks_financing.extract_financing_terms_task.apply(args=(flag.id,)).get()
            self.assertTrue(out['cached'])
            self.assertEqual(out['stage'], 'announcement')
            ext.assert_not_called()
        finally:
            cache.delete(tasks_financing.BROWSER_LOCK_KEY)

    def test_lock_contention_redispatches_without_spending_retries(self):
        from unittest.mock import patch
        from django.core.cache import cache
        from core import tasks_financing
        from core import financing_extraction as extraction
        with patch.object(tasks_financing.extract_financing_terms_task, 'delay'):
            flag = self.flag('Test Corp Announces Private Placement')
        cache.delete(tasks_financing.BROWSER_LOCK_KEY)
        try:
            self.assertTrue(tasks_financing._acquire_browser_lock())
            with patch.object(extraction, 'extract_for_flag') as ext, \
                 patch.object(tasks_financing.extract_financing_terms_task, 'apply_async') as later:
                out = tasks_financing.extract_financing_terms_task.apply(args=(flag.id,)).get()
            self.assertIn('deferred', out)
            ext.assert_not_called()
            self.assertEqual(later.call_args.kwargs['countdown'], tasks_financing.LOCK_WAIT_SECONDS)
            self.assertEqual(later.call_args.args[1]['lock_waits'], 1)
        finally:
            cache.delete(tasks_financing.BROWSER_LOCK_KEY)

    def test_after_max_waits_it_reads_without_a_browser(self):
        from unittest.mock import patch
        from django.core.cache import cache
        from core import tasks_financing
        from core import financing_extraction as extraction
        with patch.object(tasks_financing.extract_financing_terms_task, 'delay'):
            flag = self.flag('Test Corp Announces Private Placement')
        cache.delete(tasks_financing.BROWSER_LOCK_KEY)
        try:
            self.assertTrue(tasks_financing._acquire_browser_lock())
            terms = {'stage': 'announcement', 'confidence': 0.7, 'source': 'fetched'}
            with patch.object(extraction, 'extract_for_flag', return_value=(terms, False)) as ext:
                out = tasks_financing.extract_financing_terms_task.apply(
                    args=(flag.id,), kwargs={'lock_waits': tasks_financing.MAX_LOCK_WAITS}).get()
            self.assertEqual(out['stage'], 'announcement')
            self.assertFalse(ext.call_args.kwargs['allow_browser'])
        finally:
            cache.delete(tasks_financing.BROWSER_LOCK_KEY)


class LeakedToolMarkupTests(TestCase):
    """The model sometimes writes the rest of its call into a string value."""

    # Built at runtime so this file never contains the literal markup.
    MARK = '</' + 'parameter><' + 'parameter name="%s">'

    def test_lead_agent_carrying_the_next_parameter_is_split(self):
        from core.financing_extraction import repair_leaked_params
        raw = {
            'lead_agent': 'Canaccord Genuity' + (self.MARK % 'use_of_proceeds') + 'Exploration at the Main Zone.',
            'use_of_proceeds': (self.MARK % 'upsize_previous_amount') + 'null',
            'total_amount': 2500000,
        }
        fixed, repaired = repair_leaked_params(raw)
        self.assertEqual(fixed['lead_agent'], 'Canaccord Genuity')
        self.assertEqual(fixed['use_of_proceeds'], 'Exploration at the Main Zone.')
        self.assertEqual(fixed['total_amount'], 2500000)
        self.assertIn('lead_agent', repaired)
        self.assertIn('use_of_proceeds', repaired)

    def test_a_good_value_is_not_overwritten_and_clean_input_is_untouched(self):
        from core.financing_extraction import repair_leaked_params
        raw = {
            'lead_agent': 'BMO' + (self.MARK % 'use_of_proceeds') + 'Drilling.',
            'use_of_proceeds': 'General working capital.',
        }
        fixed, _ = repair_leaked_params(raw)
        self.assertEqual(fixed['lead_agent'], 'BMO')
        self.assertEqual(fixed['use_of_proceeds'], 'General working capital.')
        clean = {'lead_agent': 'Canaccord', 'use_of_proceeds': 'Drilling.', 'notes': ''}
        self.assertEqual(repair_leaked_params(clean), (clean, []))

    def test_repair_command_cleans_stored_records(self):
        from io import StringIO
        from django.core.management import call_command
        company = Company.objects.create(name='Leak Corp', is_active=True)
        f = Financing.objects.create(
            company=company, financing_type='private_placement', status='closed',
            announced_date=date(2026, 1, 1), closing_date=date(2026, 1, 15),
            amount_raised_usd=Decimal('1000000'), is_closed=True,
            lead_agent='Canaccord' + (self.MARK % 'use_of_proceeds') + 'Exploration drilling.',
            use_of_proceeds=(self.MARK % 'upsize_previous_amount') + 'null',
        )
        out = StringIO()
        call_command('repair_extraction_leakage', stdout=out)
        self.assertIn('1 financing(s)', out.getvalue())
        f.refresh_from_db()
        self.assertIn('parameter', f.lead_agent)  # dry run changed nothing

        call_command('repair_extraction_leakage', '--apply', stdout=StringIO())
        f.refresh_from_db()
        self.assertEqual(f.lead_agent, 'Canaccord')
        self.assertEqual(f.use_of_proceeds, 'Exploration drilling.')

    def test_spaced_and_bare_closing_tags_are_cleaned(self):
        from core.financing_extraction import repair_leaked_params
        opener = '<' + 'parameter name="use_of_proceeds">'
        raw = {
            'lead_agent': '</' + 'antml de:parameter>' + opener + 'Drilling at Main Zone.',
            'notes': 'Real note.</' + 'antml>',
            'use_of_proceeds': '',
        }
        fixed, repaired = repair_leaked_params(raw)
        self.assertEqual(fixed['lead_agent'], '')
        self.assertEqual(fixed['use_of_proceeds'], 'Drilling at Main Zone.')
        self.assertEqual(fixed['notes'], 'Real note.')
