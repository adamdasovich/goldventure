"""A round recorded from its closing release takes its closing day as its
announced date; a flag of an earlier release of the offering, once linked
to it, dates it (core.financing_lifecycle.date_from_linked_announcement).
63 rounds carried the closing day on 2026-12-10."""
from datetime import date
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command

from core import financing_lifecycle as lifecycle
from core import tasks_financing
from core.models import FinancingAmendment
from core.tests_financing_lifecycle import LifecycleBase, S


class DateFromLinkedAnnouncementTests(LifecycleBase):
    def _flag(self, title, day, stage, total=None, currency='CAD'):
        with patch.object(tasks_financing.extract_financing_terms_task, 'delay'):
            f = self.flag(title, day)
        if stage is not False:
            f.extracted_terms = {'stage': stage, 'confidence': 0.9, 'source': 'fetched', 'currency': currency,
                                 'total_amount': None if total is None else f'{total:.2f}'}
            f.save(update_fields=['extracted_terms'])
        return f

    def _recorded(self, closing=date(2026, 3, 1), amount=2000000, **fields):
        closing_flag = self._flag('Test Corp Closes Private Placement', closing, 'final_closing', amount)
        fin, _, _ = lifecycle.close(
            None, self.company,
            {'financing_type': 'private_placement', 'amount_raised_usd': str(amount),
             'closing_date': closing, **fields},
            [S('wc_shares', amount, '0.10')], self.user, source_flag=closing_flag,
        )
        fin.refresh_from_db()
        return fin

    def test_recorded_at_closing_is_dated_by_its_closing(self):
        fin = self._recorded()
        self.assertEqual(fin.announced_date, date(2026, 3, 1))
        self.assertEqual(fin.original_amount, Decimal('2000000.00'))

    def test_announcement_linked_later_dates_the_round_and_its_first_amount(self):
        fin = self._recorded()
        ann = self._flag('Test Corp Announces Private Placement', date(2026, 2, 10), 'announcement', 1500000)
        lifecycle._link_flag(ann, fin, self.user, 'step')
        fin.refresh_from_db()
        self.assertEqual(fin.announced_date, date(2026, 2, 10))
        self.assertEqual(fin.original_amount, Decimal('1500000.00'))
        self.assertEqual(fin.amount_raised_usd, Decimal('2000000.00'))
        self.assertIn(f'from flag {ann.id}', fin.notes)

    def test_upsize_dates_the_round_but_keeps_the_first_amount(self):
        fin = self._recorded()
        ups = self._flag('Test Corp Upsizes Private Placement', date(2026, 2, 15), 'upsize', 1900000)
        lifecycle._link_flag(ups, fin, self.user, 'step')
        fin.refresh_from_db()
        self.assertEqual(fin.announced_date, date(2026, 2, 15))
        self.assertEqual(fin.original_amount, Decimal('2000000.00'))

    def test_a_round_dated_by_one_link_is_not_moved_by_the_next(self):
        fin = self._recorded()
        ups = self._flag('Test Corp Upsizes Private Placement', date(2026, 2, 15), 'upsize', 1900000)
        lifecycle._link_flag(ups, fin, self.user, 'step')
        ann = self._flag('Test Corp Announces Private Placement', date(2026, 2, 10), 'announcement', 1500000)
        # The round is no longer at its closing default once the upsize dated it.
        lifecycle._link_flag(ann, fin, self.user, 'step')
        fin.refresh_from_db()
        self.assertEqual(fin.announced_date, date(2026, 2, 15))
        self.assertEqual(lifecycle.date_from_linked_announcement(fin), None)

    def test_an_earlier_closing_release_does_not_date_it(self):
        fin = self._recorded()
        dup = self._flag('Test Corp Announces Closing of Private Placement', date(2026, 2, 27), 'final_closing', 2000000)
        lifecycle._link_flag(dup, fin, self.user, 'step')
        fin.refresh_from_db()
        self.assertEqual(fin.announced_date, date(2026, 3, 1))

    def test_a_date_set_by_hand_stays(self):
        fin = self._recorded(announced_date=date(2026, 2, 20))
        ann = self._flag('Test Corp Announces Private Placement', date(2026, 2, 10), 'announcement', 1500000)
        lifecycle._link_flag(ann, fin, self.user, 'step')
        fin.refresh_from_db()
        self.assertEqual(fin.announced_date, date(2026, 2, 20))
        self.assertEqual(fin.original_amount, Decimal('2000000.00'))

    def test_a_flag_too_far_back_is_not_the_announcement(self):
        fin = self._recorded()
        old = self._flag('Test Corp Announces Private Placement', date(2025, 10, 1), 'announcement', 1500000)
        lifecycle._link_flag(old, fin, self.user, 'step')
        fin.refresh_from_db()
        self.assertEqual(fin.announced_date, date(2026, 3, 1))

    def test_an_unread_flag_dates_it_without_an_amount(self):
        fin = self._recorded()
        unread = self._flag('Test Corp Announces Private Placement', date(2026, 2, 12), False)
        lifecycle._link_flag(unread, fin, self.user, 'step')
        fin.refresh_from_db()
        self.assertEqual(fin.announced_date, date(2026, 2, 12))
        self.assertEqual(fin.original_amount, Decimal('2000000.00'))

    def test_no_first_amount_over_an_amendment_or_another_currency(self):
        fin = self._recorded()
        FinancingAmendment.objects.create(financing=fin, kind='upsize', previous_amount=Decimal('1000000'),
                                          new_amount=Decimal('2000000'), effective_date=date(2026, 2, 20),
                                          created_by=self.user)
        ann = self._flag('Test Corp Announces Private Placement', date(2026, 2, 10), 'announcement', 1500000)
        lifecycle._link_flag(ann, fin, self.user, 'step')
        fin.refresh_from_db()
        self.assertEqual(fin.announced_date, date(2026, 2, 10))
        self.assertEqual(fin.original_amount, Decimal('2000000.00'))

        other = self._recorded(closing=date(2026, 6, 1), amount=3000000)
        usd = self._flag('Test Corp Announces US$ Placement', date(2026, 5, 20), 'announcement', 2000000, 'USD')
        lifecycle._link_flag(usd, other, self.user, 'step')
        other.refresh_from_db()
        self.assertEqual(other.announced_date, date(2026, 5, 20))
        self.assertEqual(other.original_amount, Decimal('3000000.00'))

    def test_an_open_round_is_left_alone(self):
        ann_flag = self._flag('Test Corp Announces Private Placement', date(2026, 2, 10), 'announcement', 1000000)
        fin = self.announce('1000000', [S('wc_shares', 1000000, '0.10')], flag=ann_flag,
                            announced_date=date(2026, 2, 10))
        self.assertIsNone(lifecycle.date_from_linked_announcement(fin))

    def test_the_nightly_supersede_pass_dates_the_round(self):
        fin = self._recorded()
        ann = self._flag('Test Corp Announces Private Placement', date(2026, 2, 10), 'announcement', 1500000)
        out = StringIO()
        call_command('supersede_recorded_flags', '--apply', stdout=out)
        ann.refresh_from_db()
        fin.refresh_from_db()
        self.assertEqual(ann.created_financing_id, fin.id)
        self.assertEqual(fin.announced_date, date(2026, 2, 10))
        self.assertEqual(fin.original_amount, Decimal('1500000.00'))
        self.assertIn(f'financing #{fin.id} announced 2026-02-10', out.getvalue())

    def test_the_nightly_pass_dates_by_the_earliest_of_its_links(self):
        fin = self._recorded()
        self._flag('Test Corp Upsizes Private Placement', date(2026, 2, 15), 'upsize', 1900000)
        self._flag('Test Corp Announces Private Placement', date(2026, 2, 10), 'announcement', 1500000)
        call_command('supersede_recorded_flags', '--apply', stdout=StringIO())
        fin.refresh_from_db()
        self.assertEqual(fin.announced_date, date(2026, 2, 10))
        self.assertEqual(fin.original_amount, Decimal('1500000.00'))

    def test_on_one_day_the_announcement_comes_before_the_upsize(self):
        fin = self._recorded()
        self._flag('Test Corp Upsizes Private Placement', date(2026, 2, 10), 'upsize', 1900000)
        self._flag('Test Corp Announces Private Placement', date(2026, 2, 10), 'announcement', 1500000)
        call_command('supersede_recorded_flags', '--apply', stdout=StringIO())
        fin.refresh_from_db()
        self.assertEqual(fin.announced_date, date(2026, 2, 10))
        self.assertEqual(fin.original_amount, Decimal('1500000.00'))

    def test_a_failure_does_not_break_the_link(self):
        fin = self._recorded()
        ann = self._flag('Test Corp Announces Private Placement', date(2026, 2, 10), 'announcement', 1500000)
        with patch.object(lifecycle, '_date_from_linked_announcement', side_effect=RuntimeError('boom')):
            lifecycle._link_flag(ann, fin, self.user, 'step')
        ann.refresh_from_db()
        self.assertEqual(ann.created_financing_id, fin.id)
