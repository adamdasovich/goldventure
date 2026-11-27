"""
JMI indexes (core/index_calc.py). The pure rules run without a database;
the daily chain runs on a six-company universe with 70 closes each.
"""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from unittest import mock

from django.db.models import F
from django.test import SimpleTestCase, TestCase

from core import index_calc as ic
from core.models import Company, IndexConstituent, IndexEvent, IndexValue, Project, ShareCountSnapshot, StockPrice


class CalendarTests(SimpleTestCase):
    def test_holidays_and_fridays(self):
        self.assertFalse(ic.is_trading_day(date(2026, 7, 1)))
        self.assertFalse(ic.is_trading_day(date(2026, 10, 10)))  # Saturday
        self.assertTrue(ic.is_trading_day(date(2026, 10, 9)))
        self.assertEqual(ic.nth_friday(2026, 3, 2), date(2026, 3, 13))
        self.assertEqual(ic.nth_friday(2026, 3, 3), date(2026, 3, 20))
        self.assertEqual(ic.nth_friday(2026, 12, 3), date(2026, 12, 18))
        self.assertEqual(ic.review_dates(date(2026, 3, 2), date(2026, 10, 12)),
                         [(date(2026, 3, 13), date(2026, 3, 20)), (date(2026, 6, 12), date(2026, 6, 19)),
                          (date(2026, 9, 11), date(2026, 9, 18))])
        self.assertEqual(ic.next_trading_day(date(2026, 10, 9)), date(2026, 10, 13))  # over Thanksgiving
        self.assertEqual(len(ic.last_trading_days(date(2026, 10, 9), 5)), 5)
        self.assertTrue(ic.is_month_end_trading_day(date(2026, 9, 30)))
        self.assertFalse(ic.is_month_end_trading_day(date(2026, 9, 29)))
        self.assertEqual(ic.trading_days_since(date(2026, 10, 2), date(2026, 10, 9)), 5)
        # A holiday third Friday rolls the review back to the trading day before it.
        from core import trading_calendar
        with mock.patch.object(trading_calendar, 'TSX_HOLIDAYS', ic.TSX_HOLIDAYS | {date(2026, 12, 18)}):
            self.assertEqual(ic.review_dates(date(2026, 12, 1), date(2026, 12, 31)),
                             [(date(2026, 12, 11), date(2026, 12, 17))])
        self.assertEqual(ic.history_required(date(2026, 10, 9)), 60)
        self.assertEqual(ic.history_required(date(2026, 3, 2)), int(len(ic.trading_days(ic.FEED_START, date(2026, 3, 2))) * 0.9))
        self.assertLess(ic.history_required(date(2026, 3, 2)), 60)
        self.assertEqual(ic.continuity_required(date(2026, 10, 9), False), 20)
        self.assertEqual(ic.continuity_required(date(2026, 10, 9), True), 10)
        self.assertEqual(ic.continuity_required(date(2026, 3, 2), False), 12)


class CapFactorTests(SimpleTestCase):
    def test_no_cap_binds(self):
        f = ic.cap_factors({1: Decimal(50), 2: Decimal(30), 3: Decimal(20)}, Decimal('0.6'))
        self.assertEqual(set(f.values()), {Decimal(1)})

    def test_dominant_name_sits_at_cap(self):
        mvs = {1: Decimal(80), 2: Decimal(10), 3: Decimal(10)}
        f = ic.cap_factors(mvs, Decimal('0.5'))
        total = sum(mvs[k] * f[k] for k in mvs)
        self.assertAlmostEqual(float(mvs[1] * f[1] / total), 0.5, places=9)
        self.assertAlmostEqual(float(mvs[2] * f[2] / total), 0.25, places=9)
        self.assertEqual(f[2], Decimal(1))

    def test_two_rounds(self):
        mvs = {1: Decimal(60), 2: Decimal(30), 3: Decimal(5), 4: Decimal(5)}
        f = ic.cap_factors(mvs, Decimal('0.3'))
        total = sum(mvs[k] * f[k] for k in mvs)
        w = {k: float(mvs[k] * f[k] / total) for k in mvs}
        self.assertAlmostEqual(w[1], 0.3, places=9)
        self.assertAlmostEqual(w[2], 0.3, places=9)
        self.assertAlmostEqual(w[3], 0.2, places=9)

    def test_infeasible_cap_leaves_everyone(self):
        f = ic.cap_factors({1: Decimal(5), 2: Decimal(5)}, Decimal('0.1'))
        self.assertEqual(set(f.values()), {Decimal(1)})

    def test_equal_factors(self):
        mvs = {1: Decimal(80), 2: Decimal(10), 3: Decimal(10)}
        f = ic.equal_factors(mvs)
        total = sum(mvs[k] * f[k] for k in mvs)
        for k in mvs:
            self.assertAlmostEqual(float(mvs[k] * f[k] / total), 1 / 3, places=9)


def _p(commodity, stage='early_exploration', flagship=False):
    return SimpleNamespace(primary_commodity=commodity, project_stage=stage, is_flagship=flagship)


class CommodityTests(SimpleTestCase):
    def test_order_of_rules(self):
        co = SimpleNamespace(index_commodity='')
        self.assertEqual(ic.assign_commodity(co, [_p('gold'), _p('gold'), _p('copper')]), ('gold', 'majority'))
        self.assertEqual(ic.assign_commodity(co, [_p('gold'), _p('copper', flagship=True)]), ('copper', 'flagship'))
        self.assertEqual(ic.assign_commodity(co, [_p('gold'), _p('copper', 'resource')]), ('copper', 'stage'))
        self.assertEqual(ic.assign_commodity(co, [_p('gold'), _p('copper')]), ('', 'tie'))
        self.assertEqual(ic.assign_commodity(co, [_p(''), _p('')]), ('', 'none'))
        self.assertEqual(ic.assign_commodity(SimpleNamespace(index_commodity='silver'), [_p('gold')]),
                         ('silver', 'override'))


class ScreenTests(SimpleTestCase):
    def cand(self, **kw):
        base = dict(company_id=1, name='A', ticker='A', exchange='tsxv', price=Decimal('0.50'),
                    price_date=date(2026, 10, 9), shares=100_000_000, closes_total=100, closes_window=25)
        base.update(kw)
        return ic.Candidate(**base)

    def test_entrant_thresholds(self):
        day = date(2026, 10, 9)
        self.assertTrue(ic.screen(self.cand(), day).eligible)
        self.assertEqual(ic.screen(self.cand(shares=5_000_000), day).reason, 'cap below floor')
        self.assertEqual(ic.screen(self.cand(shares=2_000_000_000), day).reason, 'cap above ceiling')
        self.assertEqual(ic.screen(self.cand(price=Decimal('0.04'), shares=500_000_000), day).reason,
                         'price below floor')
        self.assertEqual(ic.screen(self.cand(closes_total=59), day).reason, 'history')
        self.assertEqual(ic.screen(self.cand(closes_window=19), day).reason, 'continuity')
        self.assertEqual(ic.screen(self.cand(shares=None), day).reason, 'no share count')
        self.assertEqual(ic.screen(self.cand(price=None), day).reason, 'no close')
        self.assertEqual(ic.screen(self.cand(price=Decimal('5'), shares=2_000_000_000), day).reason,
                         'share count sanity')

    def test_frozen_name_is_judged_on_its_printed_close_too(self):
        day = date(2026, 10, 9)
        c = self.cand(price=Decimal('0.50'), actual_price=Decimal('7.00'), incumbent=True)   # 14x print, 700M at the print
        self.assertEqual(ic.screen(c, day).reason, 'cap above ceiling at the printed close')
        c = self.cand(price=Decimal('0.50'), actual_price=Decimal('0.60'), incumbent=True)
        self.assertTrue(ic.screen(c, day).eligible)

    def test_incumbent_buffer(self):
        day = date(2026, 10, 9)
        c = self.cand(shares=4_000_000_000, price=Decimal('0.15'), incumbent=True)  # C$600M
        self.assertTrue(ic.screen(c, day).eligible)
        c = self.cand(shares=4_000_000_000, price=Decimal('0.15'))
        self.assertEqual(ic.screen(c, day).reason, 'cap above ceiling')
        self.assertTrue(ic.screen(self.cand(closes_window=12, incumbent=True), day).eligible)

    def test_liquidity_from_2027(self):
        self.assertTrue(ic.screen(self.cand(liquidity=None), date(2026, 12, 11)).eligible)
        self.assertEqual(ic.screen(self.cand(liquidity=None), date(2027, 3, 12)).reason, 'liquidity')
        self.assertTrue(ic.screen(self.cand(liquidity=Decimal(12000)), date(2027, 3, 12)).eligible)
        self.assertTrue(ic.screen(self.cand(liquidity=Decimal(6000), incumbent=True), date(2027, 3, 12)).eligible)


BASE = date(2026, 3, 2)


class DailyChainTests(TestCase):
    """Six companies: five gold, one copper. Caps at the base: A 50M, B 20M,
    C 6M, D 30M, E 25M, F 40M = 171M. The master is uncapped (6 x 10% < 1),
    gold is equal-weighted (5 members under 15), copper is too small."""

    @classmethod
    def setUpTestData(cls):
        spec = [('A', 'gold', '1.00', 50_000_000), ('B', 'gold', '0.50', 40_000_000),
                ('C', 'gold', '0.12', 50_000_000), ('D', 'gold', '0.60', 50_000_000),
                ('E', 'gold', '0.25', 100_000_000), ('F', 'copper', '0.80', 50_000_000)]
        cls.companies = {}
        days = ic.last_trading_days(BASE, 70)
        for ticker, commodity, price, shares in spec:
            c = Company.objects.create(name=f'{ticker} Corp', status='public', exchange='tsxv',
                                       ticker_symbol=ticker, shares_outstanding=shares, is_active=True)
            Project.objects.create(company=c, name=f'{ticker} project', project_stage='early_exploration',
                                   primary_commodity=commodity, country='Canada')
            for d in days:
                StockPrice.objects.create(company=c, date=d, close_price=Decimal(price), volume=10000)
            # A holiday-stamped copy at a wild price: must be ignored.
            StockPrice.objects.create(company=c, date=date(2026, 2, 16), close_price=Decimal('9.99'))
            cls.companies[ticker] = c

    def close(self, ticker, day, price):
        StockPrice.objects.update_or_create(company=self.companies[ticker], date=day,
                                            defaults={'close_price': Decimal(price), 'volume': 10000})

    def test_base_day_two_deletion_and_hold(self):
        proposals = ic.set_base(BASE)
        self.assertEqual(len(proposals['jmi'].members), 6)
        self.assertEqual(len(proposals['jmi-gold'].members), 5)
        self.assertEqual(proposals['jmi-gold'].weighting, 'equal')
        self.assertTrue(proposals['jmi-copper'].too_small)
        master = IndexValue.objects.get(index__code='jmi', date=BASE)
        self.assertEqual(master.level, Decimal('1000'))
        self.assertEqual(master.divisor, Decimal('171000'))
        self.assertEqual(master.constituents, 6)
        self.assertEqual(master.fresh_weight, Decimal('1'))
        self.assertFalse(IndexValue.objects.filter(index__code='jmi-copper').exists())
        a_row = IndexConstituent.objects.get(index__code='jmi', company=self.companies['A'])
        self.assertAlmostEqual(float(a_row.weight), 50 / 171, places=5)
        gold_rows = IndexConstituent.objects.filter(index__code='jmi-gold')
        for r in gold_rows:
            self.assertAlmostEqual(float(r.weight), 0.2, places=5)

        # Day 2: A +10%, everyone else flat. 176/171 x 1000.
        d2 = ic.next_trading_day(BASE)
        for t, p in [('A', '1.10'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]:
            self.close(t, d2, p)
        values = ic.run_day(d2)
        v2 = values['jmi']
        self.assertEqual(v2.status, 'published')
        self.assertAlmostEqual(float(v2.level), 1000 * 176 / 171, places=3)
        self.assertAlmostEqual(float(v2.day_return), 5 / 171, places=6)
        self.assertEqual(v2.divisor, v2.divisor_after)
        gold2 = values['jmi-gold']
        self.assertAlmostEqual(float(gold2.level), 1000 * (1 + 0.1 / 5), places=3)

        # Day 3: B is deactivated before the close; the removal happens after
        # the day's calculation and rescales the divisor. C prints 10x its
        # previous close with no restated history: frozen at 0.12.
        d3 = ic.next_trading_day(d2)
        for t, p in [('A', '1.10'), ('B', '0.50'), ('C', '1.20'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]:
            self.close(t, d3, p)
        b = self.companies['B']
        b.is_active = False
        b.save(update_fields=['is_active'])
        values = ic.run_day(d3)
        v3 = values['jmi']
        self.assertEqual(len(v3.held_names), 1)
        self.assertEqual(v3.held_names[0]['name'], 'C Corp')
        self.assertAlmostEqual(float(v3.level), float(v2.level), places=3)   # frozen at the previous close
        self.assertEqual(v3.carried, 1)
        self.assertEqual(v3.status, 'published')
        self.assertNotEqual(v3.divisor, v3.divisor_after)
        ev = IndexEvent.objects.get(index__code='jmi', date=d3, kind='deletion')
        self.assertEqual(ev.detail['removed'][0]['name'], 'B Corp')
        row = IndexConstituent.objects.get(index__code='jmi', company=b)
        self.assertEqual(row.exit_reason, 'deactivated')
        self.assertEqual(row.effective_to, ic.next_trading_day(d3))
        c_row = IndexConstituent.objects.get(index__code='jmi', company=self.companies['C'])
        self.assertEqual(c_row.held_price, Decimal('0.1200'))
        self.assertEqual(c_row.held_since, d3)

        # Day 4: flat prices. C stays frozen, so the level is unchanged and
        # B's removal cost nothing.
        d4 = ic.next_trading_day(d3)
        for t, p in [('A', '1.10'), ('C', '1.18'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]:
            self.close(t, d4, p)
        v4 = ic.run_day(d4)['jmi']
        self.assertEqual(v4.constituents, 5)
        self.assertEqual(len(v4.held_names), 1)
        self.assertAlmostEqual(float(v4.level), float(v3.level), places=3)
        self.assertEqual(ic.verify(IndexValue.objects.get(index__code='jmi', date=d4).index), [])

    def test_split_adjustment_only_for_a_new_restatement(self):
        a = self.companies['A']
        # Restated before the spell opens: the spell records the marker and
        # the count it opened with stands.
        StockPrice.objects.filter(company=a, date__lt=BASE).update(
            source='Stockwatch (split-adj 10:1 to 2026-02-20)')
        ic.set_base(BASE)
        row = IndexConstituent.objects.get(index__code='jmi', company=a)
        self.assertEqual(row.split_markers, ['split-adj 10:1 to 2026-02-20'])
        self.assertEqual(ic.apply_split_adjustments(row.index, [row], BASE), [])
        self.assertEqual(IndexConstituent.objects.get(pk=row.pk).shares, 50_000_000)
        # A new restatement during the spell: the count is divided once.
        d2 = ic.next_trading_day(BASE)
        StockPrice.objects.filter(company=a).update(source=f'Stockwatch (split-adj 10:1 to {d2.isoformat()})')
        changed = ic.apply_split_adjustments(row.index, [row], d2)
        self.assertEqual(changed[0]['shares_after'], 5_000_000)
        self.assertEqual(ic.apply_split_adjustments(row.index, [row], d2), [])
        self.assertTrue(IndexEvent.objects.filter(index__code='jmi', kind='share_change', date=d2).exists())

    def _restated_before_the_spell(self, ticker, ratio):
        """Base the indexes, give day two flat closes, and mark `ticker`'s
        history as restated `ratio`:1 through a day a fortnight before the
        base: a consolidation that predates the spell, restated only now.
        The company's count was read from the exchange on day two, after
        the consolidation took effect."""
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        for t, p in [('A', '1.00'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]:
            self.close(t, d2, p)
        through = ic.last_trading_days(BASE, 12)[0]
        marker = f'split-adj {ratio}:1 to {through.isoformat()}'
        StockPrice.objects.filter(company=self.companies[ticker], date__lte=through).update(
            source=f'Stockwatch ({marker})')
        Company.objects.filter(pk=self.companies[ticker].pk).update(shares_outstanding_as_of=d2)
        return d2, marker

    def test_a_restatement_that_predates_an_open_spell_leaves_its_count(self):
        """Avalon, 2026-11-22: a 180:1 consolidation of July, restated in
        November, months after the spell opened on the post-consolidation
        count. The open path divided the count by any marker the spell had
        not recorded, whatever its `through`: 4,642,336 would have become
        25,790 at the next run. The count stands, the spell records the
        marker, nothing moves."""
        d2, marker = self._restated_before_the_spell('A', 180)
        v1 = IndexValue.objects.get(index__code='jmi', date=BASE)
        v2 = ic.run_day(d2)['jmi']
        for code in ('jmi', 'jmi-gold'):
            row = IndexConstituent.objects.get(index__code=code, company=self.companies['A'])
            self.assertEqual(row.shares, 50_000_000)
            self.assertEqual(row.split_markers, [marker])
        self.assertFalse(IndexEvent.objects.filter(kind__in=['share_change', 'restatement']).exists())
        self.assertEqual(v2.divisor, v1.divisor_after)
        self.assertAlmostEqual(float(v2.level), 1000.0, places=3)
        self.assertEqual(ic.verify(v2.index), [])
        self.assertEqual(ic.verify(IndexValue.objects.get(index__code='jmi-gold', date=d2).index), [])
        # And never later: the marker is on the ledger.
        row = IndexConstituent.objects.get(index__code='jmi', company=self.companies['A'])
        self.assertEqual(ic.apply_split_adjustments(row.index, [row], d2), [])

    def test_a_restatement_that_predates_the_spell_still_divides_a_stale_count(self):
        """The other case with the same dates: the consolidation fell just
        before the spell opened and the spell took the old count (the
        exchange's figure had not caught up). The exchange's count today is
        a tenth of the spell's, so the restatement applies as it always
        did, absorbed by the divisor."""
        d2, marker = self._restated_before_the_spell('A', 10)
        Company.objects.filter(pk=self.companies['A'].pk).update(shares_outstanding=5_000_000)
        v2 = ic.run_day(d2)['jmi']
        row = IndexConstituent.objects.get(index__code='jmi', company=self.companies['A'])
        self.assertEqual(row.shares, 5_000_000)
        self.assertEqual(row.split_markers, [marker])
        ev = IndexEvent.objects.get(index__code='jmi', kind='share_change', detail__company_id=self.companies['A'].id)
        self.assertEqual((ev.detail['shares_before'], ev.detail['shares_after']), (50_000_000, 5_000_000))
        self.assertAlmostEqual(float(v2.level), 1000.0, places=3)     # the divisor took it
        self.assertEqual(ic.verify(v2.index), [])

    def test_a_frozen_spell_is_released_on_the_count_it_has(self):
        """A freeze carried into a new spell is in old-share terms, but its
        count is the exchange's, read after the consolidation: only the price
        is to switch. The spell is released with its count unchanged; until
        2026-11-23 the count was divided too (50M to 5M while the company
        holds 50M) and the name sat at a tenth of its weight until the next
        review (code review of that day)."""
        d2, marker = self._restated_before_the_spell('A', 10)
        row = IndexConstituent.objects.get(index__code='jmi', company=self.companies['A'])
        row.held_price = Decimal('1.00')
        row.held_since = BASE
        row.save(update_fields=['held_price', 'held_since'])
        changed = ic.apply_split_adjustments(row.index, [row], d2)
        self.assertEqual((changed[0]['shares_before'], changed[0]['shares_after']), (50_000_000, 50_000_000))
        row.refresh_from_db()
        self.assertEqual(row.shares, 50_000_000)
        self.assertEqual(row.split_markers, [marker])
        self.assertFalse(IndexEvent.objects.filter(kind='share_change').exists())

    def test_a_frozen_spell_on_a_new_count_is_released_in_a_run(self):
        d2, marker = self._restated_before_the_spell('A', 10)
        for row in IndexConstituent.objects.filter(company=self.companies['A'], effective_to__isnull=True):
            row.held_price = Decimal('1.00')
            row.held_since = BASE
            row.save(update_fields=['held_price', 'held_since'])
        v2 = ic.run_day(d2)['jmi']
        row = IndexConstituent.objects.get(index__code='jmi', company=self.companies['A'])
        self.assertEqual(row.shares, 50_000_000)
        self.assertIsNone(row.held_price)
        self.assertEqual(row.split_markers, [marker])
        self.assertAlmostEqual(float(v2.level), 1000.0, places=3)
        self.assertEqual(ic.verify(v2.index), [])

    def test_a_company_count_read_before_the_consolidation_says_nothing(self):
        """The same dates, but the company's count was last read on or
        before `through` (the Saturday refresh had not run since the
        consolidation): it matching the spell's count says nothing about
        either's terms. The restatement applies as it always did, absorbed
        by the divisor (review of 2026-11-23)."""
        d2, marker = self._restated_before_the_spell('A', 10)
        through = date.fromisoformat(marker.rsplit(' ', 1)[-1])
        Company.objects.filter(pk=self.companies['A'].pk).update(shares_outstanding_as_of=through)
        v2 = ic.run_day(d2)['jmi']
        row = IndexConstituent.objects.get(index__code='jmi', company=self.companies['A'])
        self.assertEqual(row.shares, 5_000_000)
        self.assertEqual(row.split_markers, [marker])
        self.assertAlmostEqual(float(v2.level), 1000.0, places=3)
        self.assertEqual(ic.verify(v2.index), [])

    def test_a_count_snapshotted_on_or_before_through_is_divided(self):
        """The spell's count was snapshotted on or before `through`: the
        consolidation fell between the review's reference date and the
        spell's first day, so the spell took the old count. However recent
        the company's count, the spell's is divided (review of
        2026-11-23)."""
        d2, marker = self._restated_before_the_spell('A', 10)
        through = date.fromisoformat(marker.rsplit(' ', 1)[-1])
        a = self.companies['A']
        ShareCountSnapshot.objects.filter(company=a, date__gt=through).delete()
        ShareCountSnapshot.objects.create(company=a, date=through, shares=50_000_000, source='reference')
        v2 = ic.run_day(d2)['jmi']
        row = IndexConstituent.objects.get(index__code='jmi', company=a)
        self.assertEqual(row.shares, 5_000_000)
        self.assertAlmostEqual(float(v2.level), 1000.0, places=3)

    def test_a_spell_that_entered_on_a_close_the_restatement_rewrote_is_divided(self):
        """The consolidation predates the spell and the count is the
        exchange's, read after it, but A did not trade on the base date:
        the spell entered the divisor on the carried close of the day
        before, which is `through`, and the restatement has just multiplied
        that close by ten. Keeping the count would take A from C$50M to
        C$500M with nothing to absorb it and leave `verify` differences on
        the base date. The restatement applies as it always did: the
        restated close pairs with the restated count, and the level and
        `verify` hold (review of 2026-11-23)."""
        a = self.companies['A']
        StockPrice.objects.filter(company=a, date=BASE).delete()
        ic.set_base(BASE)
        through = ic.prev_trading_day(BASE)
        marker = f'split-adj 10:1 to {through.isoformat()}'
        StockPrice.objects.filter(company=a, date__lte=through).update(
            close_price=F('close_price') * 10, source=f'Stockwatch ({marker})')
        Company.objects.filter(pk=a.pk).update(shares_outstanding_as_of=BASE)
        d2 = ic.next_trading_day(BASE)
        for t, p in [('A', '10.00'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]:
            self.close(t, d2, p)
        values = ic.run_day(d2)
        v2 = values['jmi']
        for code in ('jmi', 'jmi-gold'):
            row = IndexConstituent.objects.get(index__code=code, company=a)
            self.assertEqual(row.shares, 5_000_000)
            self.assertEqual(row.split_markers, [marker])
        self.assertEqual(v2.status, 'published')
        self.assertAlmostEqual(float(v2.level), 1000.0, places=3)
        self.assertAlmostEqual(float(values['jmi-gold'].level), 1000.0, places=3)
        self.assertEqual(ic.verify(v2.index), [])
        self.assertEqual(ic.verify(values['jmi-gold'].index), [])

    def test_a_restatement_with_an_earlier_through_than_one_applied_is_applied(self):
        """Two consolidations found out of order: a 10:1 restated through
        d2 and applied, then a 2:1 restated through BASE (an earlier
        day) run later. adjust_price_history replaces the marker on the
        rows it touches, so the rows carry one marker each; the spell's
        ledger has the first, the second is new and is applied, and
        every published day still reproduces."""
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        d3 = ic.next_trading_day(d2)
        d4 = ic.next_trading_day(d3)
        flat = [('A', '1.00'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        for d in (d2, d3, d4):
            for t, p in flat:
                self.close(t, d, p)
        a = self.companies['A']
        ic.run_day(d2)
        # 10:1 through d2, applied on d3.
        StockPrice.objects.filter(company=a, date__lte=d2).update(
            close_price=Decimal('10.00'), source=f'Stockwatch (split-adj 10:1 to {d2.isoformat()})')
        ic.run_day(d3)
        row = IndexConstituent.objects.get(index__code='jmi', company=a)
        self.assertEqual(row.shares, 5_000_000)
        self.assertEqual(row.split_markers, [f'split-adj 10:1 to {d2.isoformat()}'])
        # 2:1 through BASE, run later: the BASE row's marker is replaced,
        # d2 keeps the 10:1 one.
        StockPrice.objects.filter(company=a, date__lte=BASE).update(
            close_price=Decimal('20.00'), source=f'Stockwatch (split-adj 2:1 to {BASE.isoformat()})')
        markers = ic.split_markers([a.id])[a.id]
        self.assertEqual([m[0] for m in markers],
                         [f'split-adj 2:1 to {BASE.isoformat()}', f'split-adj 10:1 to {d2.isoformat()}'])
        v4 = ic.run_day(d4)['jmi']
        row.refresh_from_db()
        self.assertEqual(row.shares, 2_500_000)
        self.assertEqual(row.split_markers, [f'split-adj 10:1 to {d2.isoformat()}',
                                             f'split-adj 2:1 to {BASE.isoformat()}'])
        events = list(IndexEvent.objects.filter(index__code='jmi', kind='share_change',
                                                detail__company_id=a.id).order_by('date', 'id'))
        self.assertEqual([(e.date, e.detail['shares_before'], e.detail['shares_after']) for e in events],
                         [(d3, 50_000_000, 5_000_000), (d4, 5_000_000, 2_500_000)])
        # BASE and d2 recompute on the restated closes and the count that
        # goes with each (d2's close is past the 2:1's `through`, so on
        # the 5M the second event recorded); d3's close, past both, on
        # the count of the time; the divisor absorbed the second change.
        self.assertEqual(ic.verify(v4.index), [])
        self.assertEqual(ic.verify(IndexValue.objects.get(index__code='jmi-gold', date=d4).index), [])
        self.assertEqual(ic.apply_split_adjustments(row.index, [row], d4), [])

    def test_a_frozen_name_with_two_markers_in_one_day_is_released_on_the_final_count(self):
        """Two restatements applied the same day to a frozen name: the
        release values it on the day's final count, since the restated
        previous close is in the terms of both; a release on the first
        marker's count would leave the level off by the second."""
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        d3 = ic.next_trading_day(d2)
        for t, p in [('A', '1.00'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]:
            self.close(t, d2, p)
        prev = ic.run_day(d2)['jmi']
        a = self.companies['A']
        rows = list(ic.basket_on(prev.index, d3))
        r = next(x for x in rows if x.company_id == a.id)
        r.held_price, r.held_since = Decimal('1.00'), d2
        r.save(update_fields=['held_price', 'held_since'])
        prev_closes = ic.closes_as_of([x.company_id for x in rows], d2)
        adjustments = [
            {'company_id': a.id, 'name': a.name, 'shares_before': 50_000_000, 'shares_after': 25_000_000,
             'through': BASE.isoformat(), 'marker': 'split-adj 2:1'},
            {'company_id': a.id, 'name': a.name, 'shares_before': 25_000_000, 'shares_after': 2_500_000,
             'through': d2.isoformat(), 'marker': 'split-adj 10:1'},
        ]
        d_old = Decimal(prev.divisor_after)
        mv_prev = Decimal(prev.level) * d_old
        f = Decimal(r.cap_factor)
        pp = Decimal(prev_closes[a.id][0])
        delta = pp * Decimal(2_500_000) * f - Decimal('1.00') * Decimal(50_000_000) * f
        ic._absorb_restatements(prev.index, prev, rows, prev_closes, adjustments, d3)
        prev.refresh_from_db()
        self.assertEqual(Decimal(prev.divisor_after), ic._q10(d_old * (mv_prev + delta) / mv_prev))
        self.assertIsNone(IndexConstituent.objects.get(pk=r.pk).held_price)
        ev = IndexEvent.objects.get(index=prev.index, date=d3, kind='restatement')
        self.assertEqual(len(ev.detail['released']), 1)
        self.assertEqual(ev.detail['released'][0]['shares_after'], 2_500_000)
        self.assertEqual(ev.detail['absorbed'], [])

    def test_restatement_after_a_spell_closed_restates_its_count(self):
        """Strike Point 2026-10-15: the feed restated the history the
        reconstructed spells were published on, after they had closed.
        Their counts follow, every day reproduces, no divisor moves."""
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        d3 = ic.next_trading_day(d2)
        d4 = ic.next_trading_day(d3)
        flat = [('A', '1.00'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        for d in (d2, d3, d4):
            for t, p in flat:
                self.close(t, d, p)
        ic.run_day(d2)
        c = self.companies['C']
        c.is_active = False
        c.save(update_fields=['is_active'])
        v3 = ic.run_day(d3)['jmi']          # C leaves after d3's close
        row = IndexConstituent.objects.get(index__code='jmi', company=c)
        self.assertEqual(row.effective_to, d4)
        # A 3:1 consolidation restated through d2, after the spell closed.
        StockPrice.objects.filter(company=c, date__lte=d2).update(
            close_price=Decimal('0.36'), source=f'Stockwatch (split-adj 3:1 to {d2.isoformat()})')
        v4 = ic.run_day(d4)['jmi']
        row.refresh_from_db()
        self.assertEqual(row.shares, 16_666_667)
        self.assertEqual(row.split_markers, [f'split-adj 3:1 to {d2.isoformat()}'])
        ev = IndexEvent.objects.get(index__code='jmi', kind='share_change', detail__company_id=c.id)
        self.assertEqual(ev.date, d4)
        self.assertEqual(ev.detail['spell_from'], BASE.isoformat())
        self.assertEqual(ev.detail['spell_to'], d4.isoformat())
        self.assertEqual(ev.detail['shares_before'], 50_000_000)
        self.assertEqual(v4.divisor, v3.divisor_after)      # nothing to absorb
        # BASE and d2 recompute on the restated close and count, d3 (its
        # close past `through`, in new-share terms) on the count of the time.
        self.assertEqual(ic.verify(v4.index), [])
        self.assertEqual(ic.verify(IndexValue.objects.get(index__code='jmi-gold', date=d4).index), [])
        self.assertEqual(ic.restate_closed_spells(v4.index, d4), [])

    def test_a_spell_opened_after_the_restated_period_keeps_its_count(self):
        """A closed spell whose every day was priced in new-share terms
        (it opened after `through`) carries the count of its time already;
        restating it would halve a value that was right."""
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        row = IndexConstituent.objects.get(index__code='jmi', company=self.companies['C'])
        row.effective_from = d2
        row.effective_to = ic.next_trading_day(d2)
        row.save(update_fields=['effective_from', 'effective_to'])
        StockPrice.objects.filter(company=self.companies['C'], date__lte=BASE).update(
            source=f'Stockwatch (split-adj 3:1 to {BASE.isoformat()})')
        self.assertEqual(ic.restate_closed_spells(row.index, d2), [])
        self.assertEqual(IndexConstituent.objects.get(pk=row.pk).shares, 50_000_000)

    def test_verify_pairs_a_stale_restated_close_with_the_restated_count(self):
        """Strike Point 2026-10-06..14: no print between the restatement's
        `through` date and the run that applied it. Those days were priced
        on the last close, which the restatement rewrote, so they recompute
        on the restated count, not on the count of the time."""
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        d3 = ic.next_trading_day(d2)
        d4 = ic.next_trading_day(d3)
        flat = [('A', '1.00'), ('B', '0.50'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        for d in (d2, d3, d4):
            for t, p in flat:
                self.close(t, d, p)
        self.close('C', d2, '0.12')         # C's last print before the change
        ic.run_day(d2)
        v3 = ic.run_day(d3)['jmi']          # C carried on its d2 close
        self.assertEqual(v3.carried, 1)
        StockPrice.objects.filter(company=self.companies['C'], date__lte=d2).update(
            close_price=Decimal('0.36'), source=f'Stockwatch (split-adj 3:1 to {d2.isoformat()})')
        v4 = ic.run_day(d4)['jmi']
        row = IndexConstituent.objects.get(index__code='jmi', company=self.companies['C'])
        self.assertEqual(row.shares, 16_666_667)
        self.assertAlmostEqual(float(v4.level), float(v3.level), places=3)   # the value is unchanged
        self.assertEqual(ic.verify(v4.index), [])

    def test_an_older_price_fix_takes_the_count_from_the_count_fix(self):
        """Power Metallic 2026-10-14: the price fix was written before a
        price-only correction recorded the count, and the count fix of the
        same day is the only record of the count the days were published on."""
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        d3 = ic.next_trading_day(d2)
        flat = [('A', '1.00'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        for d in (d2, d3):
            for t, p in flat:
                self.close(t, d, p)
        v2 = ic.run_day(d2)['jmi']
        c = self.companies['C']
        old = {sp.date: sp.close_price for sp in StockPrice.objects.filter(company=c)}
        StockPrice.objects.filter(company=c).delete()
        for d in sorted(old):
            StockPrice.objects.create(company=c, date=d, close_price=Decimal('0.40'), volume=10000)
        self.close('C', d3, '0.40')
        ic.correct_price(c.id, old, 'wrong listing')
        for ev in IndexEvent.objects.filter(kind='correction'):
            for key in ('shares_before', 'shares_after', 'spell_from'):
                ev.detail.pop(key, None)
            ev.save(update_fields=['detail'])
        ic._CORRECTIONS_CACHE.clear()
        ic.correct_price(c.id, {}, 'wrong count', shares=60_000_000)
        v3 = ic.run_day(d3)['jmi']
        self.assertAlmostEqual(float(v3.level), float(v2.level), places=3)
        self.assertEqual(ic.verify(v3.index), [])

    def test_unrestated_consolidation_is_frozen(self):
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        d3 = ic.next_trading_day(d2)
        flat = [('A', '1.00'), ('B', '0.50'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        for d in (d2, d3):
            for t, p in flat:
                self.close(t, d, p)
        self.close('C', d2, '1.20')   # 10x: a consolidation the feed never restated
        self.close('C', d3, '1.18')
        v2 = ic.run_day(d2)['jmi']
        self.assertEqual(v2.level, Decimal('1000'))
        self.assertIn('frozen', v2.held_names[0]['reason'])
        v3 = ic.run_day(d3)['jmi']   # still frozen: the second close confirms nothing
        self.assertEqual(v3.level, Decimal('1000'))
        self.assertEqual(v3.held_names[0]['previous'], 0.12)
        # The admin restates the history (old rows x10) and the count is
        # divided by 10: the name flows again at its real price.
        d4 = ic.next_trading_day(d3)
        StockPrice.objects.filter(company=self.companies['C'], date__lte=BASE).update(
            close_price=Decimal('1.20'), source=f'Stockwatch (split-adj 10:1 to {BASE.isoformat()})')
        for t, p in flat:
            self.close(t, d4, p)
        self.close('C', d4, '1.18')
        v4 = ic.run_day(d4)['jmi']
        self.assertEqual(v4.held_names, [])
        self.assertEqual(v4.status, 'published')
        row = IndexConstituent.objects.get(index__code='jmi', company=self.companies['C'])
        self.assertEqual(row.shares, 5_000_000)
        # The release is a non-market event: C's value in use switches from
        # 0.12 x 50M to its previous close 1.18 x 5M, absorbed by the
        # divisor, and C is flat on the day, so the level does not move.
        self.assertAlmostEqual(float(v4.level), 1000.0, places=3)
        self.assertTrue(IndexEvent.objects.filter(index__code='jmi', date=d4, kind='restatement').exists())
        self.assertEqual(ic.verify(v4.index), [])

    def test_a_real_run_up_flows(self):
        ic.set_base(BASE)
        flat = [('A', '1.00'), ('B', '0.50'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        days = []
        d = BASE
        for _ in range(4):
            d = ic.next_trading_day(d)
            days.append(d)
        # C: +80%, +76%, +71%, flat. Inside the 5x band every print flows.
        for d, p in zip(days, ['0.216', '0.38', '0.65', '0.65']):
            self.close('C', d, p)
            for t, pf in flat:
                self.close(t, d, pf)
        levels = []
        for d, p in zip(days, [0.216, 0.38, 0.65, 0.65]):
            v = ic.run_day(d)['jmi']
            self.assertEqual(v.held_names, [])
            self.assertAlmostEqual(float(v.level), 1000 * (165 + p * 50) / 171, places=3)
            levels.append(v)
        self.assertEqual(levels[0].status, 'published')
        self.assertEqual(ic.verify(levels[-1].index), [])

    def test_frozen_name_stays_frozen_without_a_fresh_close(self):
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        d3 = ic.next_trading_day(d2)
        flat = [('A', '1.00'), ('B', '0.50'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        for d in (d2, d3):
            for t, p in flat:
                self.close(t, d, p)
        self.close('C', d2, '1.20')   # 10x, frozen; no close at all on d3
        v2 = ic.run_day(d2)['jmi']
        self.assertEqual(v2.level, Decimal('1000'))
        v3 = ic.run_day(d3)['jmi']
        self.assertEqual(v3.level, Decimal('1000'))
        self.assertEqual(v3.held_names[0]['name'], 'C Corp')
        self.assertEqual(v3.carried, 1)
        # And a forced re-run of the release day reproduces it exactly.
        StockPrice.objects.filter(company=self.companies['C'], date__lte=BASE).update(
            close_price=Decimal('1.20'), source=f'Stockwatch (split-adj 10:1 to {BASE.isoformat()})')
        d4 = ic.next_trading_day(d3)
        for t, p in flat:
            self.close(t, d4, p)
        self.close('C', d4, '1.18')
        first = ic.run_day(d4)['jmi']
        self.assertEqual(first.held_names, [])
        again = ic.run_day(d4, force=True)['jmi']
        self.assertEqual(again.held_names, [])
        self.assertEqual(again.level, first.level)
        self.assertEqual(again.divisor_after, first.divisor_after)
        self.assertEqual(IndexEvent.objects.filter(index__code='jmi', date=d4, kind='restatement').count(), 1)
        self.assertEqual(ic.verify(again.index), [])

    def test_small_consolidation_flows_and_its_restatement_is_absorbed(self):
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        d3 = ic.next_trading_day(d2)
        d4 = ic.next_trading_day(d3)
        flat = [('A', '1.00'), ('B', '0.50'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        for d in (d2, d3, d4):
            for t, p in flat:
                self.close(t, d, p)
        # A 3:1 consolidation the feed accepted: 0.12 -> 0.36 flows as a move.
        self.close('C', d2, '0.36')
        self.close('C', d3, '0.35')
        self.close('C', d4, '0.35')
        v2 = ic.run_day(d2)['jmi']
        self.assertEqual(v2.held_names, [])
        self.assertAlmostEqual(float(v2.level), 1000 * (165 + 18) / 171, places=3)
        v3 = ic.run_day(d3)['jmi']
        # The admin restates the history through the base date (old rows x3)
        # and the count is divided by 3; the prints since were already in
        # new-share terms, so the count change is absorbed by the divisor.
        StockPrice.objects.filter(company=self.companies['C'], date__lte=BASE).update(
            close_price=Decimal('0.36'), source=f'Stockwatch (split-adj 3:1 to {BASE.isoformat()})')
        v4 = ic.run_day(d4)['jmi']
        self.assertEqual(v4.status, 'published')
        self.assertAlmostEqual(float(v4.level), float(v3.level), places=3)
        row = IndexConstituent.objects.get(index__code='jmi', company=self.companies['C'])
        self.assertEqual(row.shares, 16_666_667)
        ev = IndexEvent.objects.get(index__code='jmi', date=d4, kind='restatement')
        self.assertEqual(len(ev.detail['absorbed']), 1)
        self.assertEqual(ic.verify(v4.index), [])

    def test_accept_price_releases_a_frozen_name(self):
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        d3 = ic.next_trading_day(d2)
        flat = [('A', '1.00'), ('B', '0.50'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        for d in (d2, d3):
            for t, p in flat:
                self.close(t, d, p)
        self.close('C', d2, '1.20')
        self.close('C', d3, '1.20')
        v2 = ic.run_day(d2)['jmi']
        self.assertEqual(len(v2.held_names), 1)
        out = ic.accept_price(self.companies['C'].id, 'takeover bid')
        self.assertEqual([o['index'] for o in out], ['jmi', 'jmi-gold'])
        self.assertFalse(IndexConstituent.objects.filter(company=self.companies['C'], held_price__isnull=False).exists())
        self.assertTrue(IndexEvent.objects.filter(index__code='jmi', kind='accept').exists())
        v3 = ic.run_day(d3)['jmi']
        self.assertEqual(v3.held_names, [])
        self.assertEqual(v3.status, 'published')
        self.assertAlmostEqual(float(v3.level), float(v2.level), places=3)   # the release was neutral

    def test_forced_recompute_keeps_an_accepted_print(self):
        """The 6 PM retry recomputes the day with force after an accept made
        at 5 PM: the name must not freeze again, the day keeps the level it
        published, and the divisor in force after the close keeps the
        accept's adjustment so the next day is neutral."""
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        d3 = ic.next_trading_day(d2)
        flat = [('A', '1.00'), ('B', '0.50'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        for d in (d2, d3):
            for t, p in flat:
                self.close(t, d, p)
        self.close('C', d2, '1.20')
        self.close('C', d3, '1.20')
        v2 = ic.run_day(d2)['jmi']
        self.assertEqual(len(v2.held_names), 1)
        with mock.patch.object(ic, 'today_et', return_value=d2):
            ic.accept_price(self.companies['C'].id, 'takeover bid')
        accepted = IndexValue.objects.get(index__code='jmi', date=d2)
        divisor_after_accept = accepted.divisor_after
        ev = IndexEvent.objects.get(index__code='jmi', kind='accept')
        self.assertEqual(ev.date, d2)
        # The forced recompute of d2.
        v2b = ic.run_day(d2, force=True)['jmi']
        self.assertFalse(IndexConstituent.objects.filter(company=self.companies['C'], held_price__isnull=False).exists())
        self.assertEqual(v2b.level, v2.level)
        self.assertAlmostEqual(float(v2b.divisor_after), float(divisor_after_accept), places=6)
        self.assertIn('accepted', v2b.held_names[0]['reason'])
        v3 = ic.run_day(d3)['jmi']
        self.assertEqual(v3.held_names, [])
        self.assertEqual(v3.status, 'published')
        self.assertAlmostEqual(float(v3.level), float(v2.level), places=3)
        self.assertEqual(ic.verify(v3.index), [])

    def test_a_replaced_history_is_absorbed_and_replayed(self):
        """C's rows were another listing's prints (Power Metallic under CRE,
        2026-10-15). After the swap the level must not move on the fix, a
        forced recompute of the published day must reproduce it, and
        verify must stay clean."""
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        d3 = ic.next_trading_day(d2)
        flat = [('A', '1.00'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        for d in (d2, d3):
            for t, p in flat:
                self.close(t, d, p)
        v2 = ic.run_day(d2)['jmi']
        c = self.companies['C']
        old = {sp.date: sp.close_price for sp in StockPrice.objects.filter(company=c)}
        # The real listing: C$0.40 every day, a 3.3x re-pricing (inside the freeze band).
        StockPrice.objects.filter(company=c).delete()
        for d in sorted(old):
            StockPrice.objects.create(company=c, date=d, close_price=Decimal('0.40'), volume=10000)
        self.close('C', d3, '0.40')
        # The spell had snapshotted the other issuer's count too: 50M -> 60M.
        out = ic.correct_price(c.id, old, 'wrong listing', shares=60_000_000)
        self.assertEqual([o['index'] for o in out], ['jmi', 'jmi-gold'])
        v2 = IndexValue.objects.get(index__code='jmi', date=d2)
        ev = IndexEvent.objects.get(index__code='jmi', kind='correction')
        self.assertEqual((ev.date, ev.detail['old_close'], ev.detail['new_close']), (d2, '0.1200', '0.4000'))
        self.assertEqual((ev.detail['shares_before'], ev.detail['shares_after']), (50_000_000, 60_000_000))
        self.assertNotEqual(ev.divisor_before, ev.divisor_after)
        self.assertEqual(v2.divisor_after, ev.divisor_after)
        self.assertEqual(IndexConstituent.objects.get(company=c, index__code='jmi', effective_to__isnull=True).shares,
                         60_000_000)
        divisor_after_fix = v2.divisor_after
        # A forced recompute of d2 prices C on the old series and keeps the level.
        v2b = ic.run_day(d2, force=True)['jmi']
        self.assertEqual(v2b.level, v2.level)
        self.assertAlmostEqual(float(v2b.divisor_after), float(divisor_after_fix), places=6)
        # The next day, flat prices: the fix was neutral.
        v3 = ic.run_day(d3)['jmi']
        self.assertEqual(v3.status, 'published')
        self.assertAlmostEqual(float(v3.level), float(v2.level), places=3)
        self.assertEqual(ic.verify(v3.index), [])
        self.assertEqual(ic.verify(IndexValue.objects.get(index__code='jmi-gold', date=d3).index), [])
        # A day later the name moves for real: the move counts at the new count.
        d4 = ic.next_trading_day(d3)
        for t, p in flat:
            self.close(t, d4, p)
        self.close('C', d4, '0.44')
        v4 = ic.run_day(d4)['jmi']
        expected = float(v3.level) * (1 + 0.04 * 60_000_000 / float(Decimal(v3.level) * Decimal(v3.divisor_after)))
        self.assertAlmostEqual(float(v4.level), expected, places=2)
        self.assertEqual(ic.verify(v4.index), [])

    def test_corrections_compose_and_outlive_the_spell(self):
        """A price-only correction, then a count-only one, then the spell
        retires: every published day must still reproduce."""
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        d3 = ic.next_trading_day(d2)
        d4 = ic.next_trading_day(d3)
        flat = [('A', '1.00'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        for d in (d2, d3, d4):
            for t, p in flat:
                self.close(t, d, p)
        ic.run_day(d2)
        c = self.companies['C']
        # Day 2: the history was another listing's.
        old = {sp.date: sp.close_price for sp in StockPrice.objects.filter(company=c)}
        StockPrice.objects.filter(company=c).delete()
        for d in sorted(old):
            StockPrice.objects.create(company=c, date=d, close_price=Decimal('0.40'), volume=10000)
        ic.correct_price(c.id, old, 'wrong listing')
        v3 = ic.run_day(d3)['jmi']
        # Day 3: the count was the other issuer's too.
        ic.correct_price(c.id, {}, 'wrong count', shares=60_000_000)
        v4 = ic.run_day(d4)['jmi']
        self.assertAlmostEqual(float(v4.level), float(v3.level), places=3)
        self.assertEqual(ic.verify(v4.index), [])
        # A recompute of day 2 sees the old series and the old count; of day 3 the new series, old count.
        v2b = ic.run_day(d2, force=True)['jmi']
        self.assertEqual(v2b.level, IndexValue.objects.get(index__code='jmi', date=d2).level)
        v3b = ic.run_day(d3, force=True)['jmi']
        self.assertEqual(v3b.level, v3.level)
        self.assertEqual(ic.verify(v4.index), [])
        # The spell retires: the replay must not depend on it being open.
        spell = IndexConstituent.objects.get(company=c, index__code='jmi', effective_to__isnull=True)
        spell.effective_to = ic.next_trading_day(d4)
        spell.exit_reason = 'test'
        spell.save(update_fields=['effective_to', 'exit_reason'])
        ic._CORRECTIONS_CACHE.clear()
        self.assertEqual(ic.verify(v4.index), [])
        self.assertEqual(ic.run_day(d2, force=True)['jmi'].level, v2b.level)
        self.assertEqual(ic.run_day(d3, force=True)['jmi'].level, v3.level)
        self.assertEqual(ic.verify(v4.index), [])

    def test_two_corrections_the_same_day_replay_as_one(self):
        """Power Metallic 2026-10-14: the price fix, then the count fix,
        both dated to the latest published day. A forced recompute of that
        day must keep the divisor both of them set."""
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        d3 = ic.next_trading_day(d2)
        flat = [('A', '1.00'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        for d in (d2, d3):
            for t, p in flat:
                self.close(t, d, p)
        v2 = ic.run_day(d2)['jmi']
        c = self.companies['C']
        old = {sp.date: sp.close_price for sp in StockPrice.objects.filter(company=c)}
        StockPrice.objects.filter(company=c).delete()
        for d in sorted(old):
            StockPrice.objects.create(company=c, date=d, close_price=Decimal('0.40'), volume=10000)
        self.close('C', d3, '0.40')
        ic.correct_price(c.id, old, 'wrong listing')
        ic.correct_price(c.id, {}, 'wrong count', shares=60_000_000)
        fixed = IndexValue.objects.get(index__code='jmi', date=d2)
        self.assertEqual(IndexEvent.objects.filter(index__code='jmi', kind='correction', date=d2).count(), 2)
        v2b = ic.run_day(d2, force=True)['jmi']
        self.assertEqual(v2b.level, v2.level)
        self.assertAlmostEqual(float(v2b.divisor_after), float(fixed.divisor_after), places=6)
        v3 = ic.run_day(d3)['jmi']
        self.assertAlmostEqual(float(v3.level), float(v2.level), places=3)
        self.assertEqual(ic.verify(v3.index), [])

    def test_two_corrections_the_same_day_in_the_other_order(self):
        """The count fix written before the price fix: the replaced series
        must still be found for the replay."""
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        d3 = ic.next_trading_day(d2)
        flat = [('A', '1.00'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        for d in (d2, d3):
            for t, p in flat:
                self.close(t, d, p)
        v2 = ic.run_day(d2)['jmi']
        c = self.companies['C']
        ic.correct_price(c.id, {}, 'wrong count', shares=60_000_000)
        old = {sp.date: sp.close_price for sp in StockPrice.objects.filter(company=c)}
        StockPrice.objects.filter(company=c).delete()
        for d in sorted(old):
            StockPrice.objects.create(company=c, date=d, close_price=Decimal('0.40'), volume=10000)
        self.close('C', d3, '0.40')
        ic.correct_price(c.id, old, 'wrong listing')
        fixed = IndexValue.objects.get(index__code='jmi', date=d2)
        v2b = ic.run_day(d2, force=True)['jmi']
        self.assertEqual(v2b.level, v2.level)
        self.assertAlmostEqual(float(v2b.divisor_after), float(fixed.divisor_after), places=6)
        v3 = ic.run_day(d3)['jmi']
        self.assertAlmostEqual(float(v3.level), float(v2.level), places=3)
        self.assertEqual(ic.verify(v3.index), [])

    def test_correction_check_names_the_index_the_history_misses(self):
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        for t, p in [('A', '1.00'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]:
            self.close(t, d2, p)
        ic.run_day(d2)
        c = self.companies['C']
        self.assertEqual(ic.correction_check(c.id, BASE, d2), [])
        # A history whose last bar is a few sessions old is valued on that bar: fine.
        self.assertEqual(ic.correction_check(c.id, date(2026, 1, 5), date(2026, 1, 30)), [])
        # One that starts after the latest published day has nothing to value the switch on.
        late = ic.correction_check(c.id, ic.next_trading_day(d2), ic.next_trading_day(d2))
        self.assertEqual(sorted(p.split(':')[0] for p in late), ['jmi', 'jmi-gold'])
        self.assertEqual(len(ic.correction_check(c.id, None, None)), 2)
        self.assertEqual(sorted(ic.latest_published_day(c.id)), ['jmi', 'jmi-gold'])

    def test_the_earlier_event_knows_the_count(self):
        """verify picks the count a day was published on from the events
        after it, whichever came first."""
        from core.index_calc import _count_in_force
        z, x = date(2026, 9, 1), date(2026, 10, 15)
        # Split restated on Z (count before it 50M), correction on X after it (count found 25M):
        # a day between `through` and Z was published on 50M.
        self.assertEqual(_count_in_force(25_000_000, (x, Decimal(25_000_000)), (z, Decimal(50_000_000))),
                         Decimal(50_000_000))
        # Correction first, split later: the correction's record wins.
        self.assertEqual(_count_in_force(25_000_000, (z, Decimal(50_000_000)), (x, Decimal(25_000_000))),
                         Decimal(50_000_000))
        self.assertEqual(_count_in_force(25_000_000, None, (x, Decimal(40_000_000))), Decimal(40_000_000))
        self.assertEqual(_count_in_force(25_000_000, (x, Decimal(40_000_000)), None), Decimal(40_000_000))
        self.assertEqual(_count_in_force(25_000_000, None, None), Decimal(25_000_000))

    def test_a_frozen_name_corrected_survives_a_forced_recompute(self):
        """The 6 PM retry recomputes with force. A correction on a frozen
        name must replay like an accept: the day keeps its level and the
        divisor the correction set."""
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        d3 = ic.next_trading_day(d2)
        flat = [('A', '1.00'), ('B', '0.50'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        for d in (d2, d3):
            for t, p in flat:
                self.close(t, d, p)
        self.close('C', d2, '1.20')      # 10x: frozen at 0.12
        v2 = ic.run_day(d2)['jmi']
        self.assertEqual(len(v2.held_names), 1)
        c = self.companies['C']
        old = {sp.date: sp.close_price for sp in StockPrice.objects.filter(company=c)}
        StockPrice.objects.filter(company=c).delete()
        for d in sorted(old):
            StockPrice.objects.create(company=c, date=d, close_price=Decimal('0.40'), volume=10000)
        self.close('C', d3, '0.40')
        out = ic.correct_price(c.id, old, 'wrong listing')
        self.assertEqual(out[0]['old_close'], '0.1200')          # from the held price
        self.assertFalse(IndexConstituent.objects.filter(company=c, held_price__isnull=False).exists())
        fixed = IndexValue.objects.get(index__code='jmi', date=d2)
        v2b = ic.run_day(d2, force=True)['jmi']
        self.assertEqual(v2b.level, v2.level)
        self.assertAlmostEqual(float(v2b.divisor_after), float(fixed.divisor_after), places=6)
        self.assertFalse(IndexConstituent.objects.filter(company=c, held_price__isnull=False).exists())
        v3 = ic.run_day(d3)['jmi']
        self.assertEqual(v3.status, 'published')
        self.assertAlmostEqual(float(v3.level), float(v2.level), places=3)
        self.assertEqual(ic.verify(v3.index), [])

    def test_a_correction_refuses_a_history_that_stops_short(self):
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        for t, p in [('A', '1.00'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]:
            self.close(t, d2, p)
        ic.run_day(d2)
        c = self.companies['C']
        old = {sp.date: sp.close_price for sp in StockPrice.objects.filter(company=c)}
        StockPrice.objects.filter(company=c).delete()      # no new close on d2 at all
        with self.assertRaises(ValueError):
            ic.correct_price(c.id, old, 'wrong listing')
        self.assertFalse(IndexEvent.objects.filter(kind='correction').exists())

    def test_accept_count_clears_the_flag_where_the_review_looks(self):
        """A count flagged at the second Friday and accepted three days
        later: the apply a week on recomputes from the reference date and
        must not flag it, and the admin screen for today must not either."""
        ic.set_base(BASE)
        master = ic.ensure_definitions()[0]
        c = self.companies['C']
        c.shares_outstanding = 150_000_000   # 3x the base snapshot
        c.save(update_fields=['shares_outstanding'])
        ref = ic.next_trading_day(BASE)
        later = ic.next_trading_day(ic.next_trading_day(ref))
        IndexEvent.objects.create(index=master, date=ref, kind='proposal', detail={})
        flagged = [x for x in ic.build_candidates(ref) if x.company_id == c.id][0]
        self.assertTrue(flagged.flags)
        with mock.patch.object(ic, 'today_et', return_value=later):
            out = ic.accept_count(c.id, 'rights offering')
        self.assertEqual(out['date'], ref.isoformat())
        snap = ShareCountSnapshot.objects.get(company=c, date=ref)
        self.assertEqual((snap.shares, snap.source), (150_000_000, 'accepted'))
        at_ref = [x for x in ic.build_candidates(ref) if x.company_id == c.id][0]
        self.assertEqual(at_ref.flags, [])
        self.assertEqual(at_ref.shares, 150_000_000)
        at_later = [x for x in ic.build_candidates(later) if x.company_id == c.id][0]
        self.assertEqual(at_later.flags, [])
        # No proposal pending: dated today.
        IndexEvent.objects.create(index=master, date=later, kind='reconstitution', detail={})
        with mock.patch.object(ic, 'today_et', return_value=later):
            out = ic.accept_count(c.id)
        self.assertEqual(out['date'], later.isoformat())

    def test_accept_replays_every_frozen_day(self):
        ic.set_base(BASE)
        days = []
        d = BASE
        for _ in range(3):
            d = ic.next_trading_day(d)
            days.append(d)
        flat = [('A', '1.00'), ('B', '0.50'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        for d in days:
            for t, p in flat:
                self.close(t, d, p)
            self.close('C', d, '1.20')   # 10x on day 1, frozen through day 3
        levels = [ic.run_day(d)['jmi'] for d in days]
        self.assertTrue(all(v.level == Decimal('1000') for v in levels))
        ic.accept_price(self.companies['C'].id)
        # Recomputing the first frozen day reproduces it: the name at its
        # held price, the divisor after the close unchanged.
        v1 = ic.calculate_day(levels[0].index, days[0], force=True)
        self.assertEqual(v1.level, Decimal('1000'))
        self.assertEqual(v1.divisor_after, levels[0].divisor_after)
        self.assertEqual(v1.held_names[0]['name'], 'C Corp')
        # A second freeze later does not change how the accepted days replay.
        d4 = ic.next_trading_day(days[2])
        for t, p in flat:
            self.close(t, d4, p)
        self.close('C', d4, '12.00')   # 10x again: frozen at 1.20 from d4
        ic.run_day(d4)
        again = ic.calculate_day(levels[0].index, days[0], force=True)
        self.assertEqual(again.level, Decimal('1000'))
        self.assertEqual(again.held_names[0]['previous'], 0.12)
        self.assertEqual(again.divisor_after, levels[0].divisor_after)
        # And the accept's own day absorbs the switch exactly as before.
        v3 = ic.calculate_day(levels[2].index, days[2], force=True)
        self.assertEqual(v3.level, Decimal('1000'))
        self.assertEqual(v3.divisor_after, IndexValue.objects.get(index__code='jmi', date=days[2]).divisor_after)
        self.assertEqual(ic.verify(v3.index), [])

    def test_accept_count_keeps_a_reference_snapshot(self):
        from core import tasks_indexes
        ic.set_base(BASE)
        ref = date(2026, 3, 13)
        for d in ic.trading_days(ic.next_trading_day(BASE), ref):
            for t, p in [('A', '1.00'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]:
                self.close(t, d, p)
            ic.run_day(d)
        with mock.patch.object(tasks_indexes, '_today', return_value=ref):
            tasks_indexes.propose_reconstitution_task()
        a = self.companies['A']
        self.assertTrue(ShareCountSnapshot.objects.filter(company=a, date=ref, source='reference').exists())
        a.shares_outstanding = 150_000_000
        a.save(update_fields=['shares_outstanding'])
        with mock.patch.object(ic, 'today_et', return_value=date(2026, 3, 17)):
            out = ic.accept_count(a.id)
        self.assertEqual(ShareCountSnapshot.objects.get(company=a, date=ref).shares, 50_000_000)
        self.assertEqual(out['date'], '2026-03-17')
        self.assertEqual(ShareCountSnapshot.objects.get(company=a, date=date(2026, 3, 17)).source, 'accepted')

    def test_universe_rules(self):
        pending = Company.objects.create(name='Pending Corp', status='public', exchange='tsxv',
                                         ticker_symbol='PND', shares_outstanding=10_000_000,
                                         approval_status='pending_approval')
        self.assertNotIn(pending.id, [c.id for c in ic.universe_queryset()])
        a = self.companies['A']
        Project.objects.create(company=a, name='Sold copper mine', project_stage='production',
                               primary_commodity='copper', country='Canada', is_flagship=True, is_active=False)
        a = next(c for c in ic.universe_queryset() if c.id == a.id)
        self.assertEqual(ic.assign_commodity(a, a.projects.all()), ('gold', 'majority'))

    def test_cache_version_bumps(self):
        v = ic.cache_version()
        ic.bump_index_cache()
        self.assertEqual(ic.cache_version(), v + 1)

    def test_liquidity_counts_quiet_days_as_zero(self):
        a = self.companies['A']
        StockPrice.objects.filter(company=a).update(volume=0)
        window = ic.last_trading_days(BASE, ic.LIQUIDITY_DAYS)
        for d in window[-6:]:
            StockPrice.objects.filter(company=a, date=d).update(volume=40_000)
        self.assertEqual(ic.liquidity_as_of([a.id], BASE)[a.id], Decimal(0))
        for d in window:
            StockPrice.objects.filter(company=a, date=d).update(volume=40_000)
        self.assertEqual(ic.liquidity_as_of([a.id], BASE)[a.id], Decimal(40_000))

    def test_screen_flags_once(self):
        c = ic.Candidate(company_id=1, name='X', ticker='X', exchange='tsxv', price=Decimal('5'),
                         price_date=BASE, shares=2_000_000_000, closes_total=100, closes_window=25)
        ic.screen(c, BASE)
        ic.screen(c, BASE)
        self.assertEqual(len(c.flags), 1)

    def test_base_date_follows_the_backfill(self):
        later = ic.next_trading_day(ic.next_trading_day(BASE))
        for d in ic.trading_days(ic.next_trading_day(BASE), later):
            for t, p in [('A', '1.00'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]:
                self.close(t, d, p)
        ic.backfill(later, later)
        self.assertEqual(IndexValue.objects.get(index__code='jmi').index.base_date, later)

    def test_review_task_applies_once(self):
        from core import tasks_indexes
        ic.set_base(BASE)
        eff = date(2026, 3, 20)
        flat = [('A', '1.00'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        for d in ic.trading_days(ic.next_trading_day(BASE), eff):
            for t, p in flat:
                self.close(t, d, p)
        for d in ic.trading_days(ic.next_trading_day(BASE), ic.prev_trading_day(eff)):
            ic.run_day(d)
        # 4:30 PM failed: no value on the third Friday when the 6:45 task runs.
        with mock.patch.object(tasks_indexes, '_today', return_value=eff):
            result = tasks_indexes.apply_reconstitution_task()
        self.assertEqual(result, {'applied_by': 'the daily calculation'})
        self.assertEqual(IndexEvent.objects.filter(index__code='jmi', date=eff, kind='reconstitution').count(), 1)
        with mock.patch.object(tasks_indexes, '_today', return_value=eff):
            self.assertEqual(tasks_indexes.apply_reconstitution_task(), {'skipped': 'already applied'})

    def test_rerun_of_a_deletion_day_is_idempotent(self):
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        d3 = ic.next_trading_day(d2)
        flat = [('A', '1.00'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        for t, p in flat:
            self.close(t, d2, p)
        b = self.companies['B']
        b.is_active = False
        b.save(update_fields=['is_active'])
        v = ic.run_day(d2)['jmi']
        after_first = v.divisor_after
        self.assertNotEqual(v.divisor, after_first)
        # The 6 PM retry and a manual --force both run the day again.
        v = ic.run_day(d2, force=True)['jmi']
        self.assertEqual(v.divisor_after, after_first)
        self.assertEqual(IndexEvent.objects.filter(index__code='jmi', date=d2, kind='deletion').count(), 1)
        self.assertEqual(IndexConstituent.objects.get(index__code='jmi', company=b).exit_reason, 'deactivated')
        for t, p in flat:
            if t != 'B':
                self.close(t, d3, p)
        v3 = ic.run_day(d3)['jmi']
        self.assertAlmostEqual(float(v3.level), 1000.0, places=3)   # B's removal cost nothing
        self.assertEqual(ic.verify(v3.index), [])

    def test_deletion_and_review_on_the_same_day(self):
        ic.set_base(BASE)
        eff = date(2026, 3, 20)
        flat = [('A', '1.00'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        for d in ic.trading_days(ic.next_trading_day(BASE), eff):
            for t, p in flat:
                self.close(t, d, p)
        for d in ic.trading_days(ic.next_trading_day(BASE), ic.prev_trading_day(eff)):
            ic.run_day(d)
        c = self.companies['C']
        c.is_active = False
        c.save(update_fields=['is_active'])
        v = ic.run_day(eff)['jmi']
        row = IndexConstituent.objects.get(index__code='jmi', company=c, effective_from=BASE)
        self.assertEqual(row.exit_reason, 'deactivated')
        self.assertEqual(IndexEvent.objects.filter(index__code='jmi', date=eff, kind='deletion').count(), 1)
        self.assertTrue(IndexEvent.objects.filter(index__code='jmi', date=eff, kind='reconstitution').exists())
        nxt = ic.next_trading_day(eff)
        self.assertFalse(ic.basket_on(v.index, nxt).filter(company=c).exists())
        for t, p in flat:
            if t != 'C':
                self.close(t, nxt, p)
        v_next = ic.run_day(nxt)['jmi']
        self.assertAlmostEqual(float(v_next.level), float(v.level), places=3)
        self.assertEqual(ic.verify(v.index), [])

    def test_forced_recompute_refreshes_the_divisor_after_a_deletion(self):
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        d3 = ic.next_trading_day(d2)
        b = self.companies['B']
        b.is_active = False
        b.save(update_fields=['is_active'])
        # 4:30 PM: only A, B and D have fresh closes (100 of 171): carried.
        for t, p in [('A', '1.00'), ('B', '0.50'), ('D', '0.60')]:
            self.close(t, d2, p)
        v = ic.run_day(d2)['jmi']
        self.assertEqual(v.status, 'carried')
        partial_after = v.divisor_after
        # 6 PM: the rest arrive, F up 25%. The recompute must re-derive the
        # divisor in force from the full closes.
        for t, p in [('C', '0.12'), ('E', '0.25'), ('F', '1.00')]:
            self.close(t, d2, p)
        v = ic.run_day(d2, force=True)['jmi']
        self.assertEqual(v.status, 'published')
        self.assertNotEqual(v.divisor_after, partial_after)
        self.assertTrue(IndexEvent.objects.filter(index__code='jmi', date=d2, kind='restatement').exists())
        for t, p in [('A', '1.00'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '1.00')]:
            self.close(t, d3, p)
        v3 = ic.run_day(d3)['jmi']
        self.assertAlmostEqual(float(v3.level), float(v.level), places=3)
        self.assertEqual(ic.verify(v3.index), [])

    def test_backfill_snapshots_are_marked_reconstructed(self):
        eff = date(2026, 3, 20)
        flat = [('A', '1.00'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        for d in ic.trading_days(ic.next_trading_day(BASE), eff):
            for t, p in flat:
                self.close(t, d, p)
        ic.backfill(BASE, eff)
        self.assertEqual(set(ShareCountSnapshot.objects.values_list('source', flat=True)), {'reconstructed'})
        self.assertTrue(ShareCountSnapshot.objects.filter(date=date(2026, 3, 13)).exists())

    def test_weighting_is_read_from_the_spells(self):
        ic.set_base(BASE)
        gold = IndexValue.objects.get(index__code='jmi-gold').index
        master = IndexValue.objects.get(index__code='jmi').index
        self.assertEqual(ic.basket_weighting(ic.basket_on(gold, BASE)), 'equal')
        self.assertEqual(ic.basket_weighting(ic.basket_on(master, BASE)), 'cap')
        s = ic.index_summary(gold)
        self.assertTrue(s['small_sample'])
        self.assertEqual(s['members'], 5)
        top = ic.constituents_on(master, BASE)['rows'][0]
        self.assertEqual(top['company'].name, 'A Corp')
        self.assertAlmostEqual(float(top['weight']), 50 / 171, places=6)

    def test_equal_weighted_basket_fresh_window_and_feed_outage(self):
        """A silent member keeps an equal-weighted basket published for
        FRESH_WINDOW_DAYS trading days and carries it after; a day the
        master itself could not publish (no closes: the feed was down)
        falls back to the strict rule and carries the basket too."""
        ic.set_base(BASE)
        flat = [('A', '1.00'), ('B', '0.50'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        day = BASE
        statuses = []
        for _ in range(ic.FRESH_WINDOW_DAYS):
            day = ic.next_trading_day(day)
            for t, p in flat:
                self.close(t, day, p)
            values = ic.run_day(day)
            statuses.append((values['jmi'].status, values['jmi-gold'].status))
        # C's last close is the base day: inside the window on the first
        # four days after it, outside on the fifth.
        self.assertEqual(statuses[:-1], [('published', 'published')] * (ic.FRESH_WINDOW_DAYS - 1))
        self.assertEqual(statuses[-1], ('published', 'carried'))
        # The feed is down the next day: nobody has a close, the master is
        # carried, and the window does not rescue the basket.
        day = ic.next_trading_day(day)
        values = ic.run_day(day)
        self.assertEqual((values['jmi'].status, values['jmi-gold'].status), ('carried', 'carried'))
        self.assertEqual(ic.verify(values['jmi-gold'].index), [])

    def test_a_thin_member_with_no_trade_is_carried_at_its_last_close(self):
        """Since the feed stamps trade days (2026-10-31, review 3 C29) a
        name that did not trade has no row that day. It is priced at its
        last close and counted as carried; the master publishes while such
        names hold under 10% of the weight, and verify reproduces the day
        from the rows alone."""
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        # C (6 of 171) does not trade; A +10%, the rest flat.
        for t, p in [('A', '1.10'), ('B', '0.50'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]:
            self.close(t, d2, p)
        values = ic.run_day(d2)
        v = values['jmi']
        self.assertEqual(v.status, 'published')
        self.assertEqual(v.carried, 1)
        self.assertAlmostEqual(float(v.fresh_weight), 170 / 176, places=3)
        self.assertAlmostEqual(float(v.level), 1000 * 176 / 171, places=3)
        # The equal-weighted gold sub-index (5 members, 20% each) has 80%
        # of its weight dated today, but C's close is inside the
        # FRESH_WINDOW_DAYS window and the master published, so it
        # publishes too (owner's choice 2026-10-31, docs/INDEX_REVIEW_3.md C29).
        gold = values['jmi-gold']
        self.assertEqual(gold.status, 'published')
        self.assertEqual(float(gold.fresh_weight), 1.0)
        self.assertAlmostEqual(float(gold.level), 1000 * (1 + 0.1 / 5), places=3)
        # C trades the next day at the same print: nothing moves.
        d3 = ic.next_trading_day(d2)
        for t, p in [('A', '1.10'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]:
            self.close(t, d3, p)
        v3 = ic.run_day(d3)['jmi']
        self.assertEqual((v3.status, v3.carried), ('published', 0))
        self.assertAlmostEqual(float(v3.level), float(v.level), places=3)
        self.assertEqual(ic.verify(v.index), [])

    def test_continuity_counts_only_the_days_a_thin_name_traded(self):
        """A name with a row on every other trading day has 15 in the
        30-day window: out as an entrant (20 of 30), in as an incumbent
        (10 of 30). The rule is unchanged; the data now says it."""
        as_of = date(2026, 6, 12)
        flat = [('A', '1.00'), ('B', '0.50'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        for d in ic.trading_days(ic.next_trading_day(BASE), as_of):
            for t, p in flat:
                self.close(t, d, p)
        c = self.companies['C']
        window = ic.last_trading_days(as_of, ic.CONTINUITY_WINDOW)
        StockPrice.objects.filter(company=c, date__in=window[1::2]).delete()
        cands = {x.ticker: x for x in ic.build_candidates(as_of)}
        self.assertEqual(cands['C'].closes_window, 15)
        self.assertEqual(cands['A'].closes_window, 30)
        self.assertEqual(ic.screen(cands['C'], as_of).reason, 'continuity')
        self.assertTrue(ic.screen(cands['A'], as_of).eligible)
        # Priced at its last trade, the day before as_of.
        self.assertEqual(cands['C'].price_date, window[-2])
        cands = {x.ticker: x for x in ic.build_candidates(as_of, incumbent_ids=[c.id])}
        self.assertTrue(ic.screen(cands['C'], as_of).eligible)

    def test_coverage_hold(self):
        ic.set_base(BASE)
        d2 = ic.next_trading_day(BASE)
        self.close('C', d2, '0.12')   # only C (3.5% of weight) has a fresh close
        v = ic.calculate_day(IndexValue.objects.get(index__code='jmi').index, d2)
        self.assertEqual(v.status, 'carried')
        self.assertEqual(v.carried, 5)
        self.assertEqual(v.level, Decimal('1000'))
        self.assertTrue(IndexEvent.objects.filter(index__code='jmi', date=d2, kind='hold').exists())
        # A published day is not recomputed without force; a carried one is.
        self.close('A', d2, '1.00')
        self.close('B', d2, '0.50')
        self.close('D', d2, '0.60')
        self.close('E', d2, '0.25')
        self.close('F', d2, '0.80')
        v = ic.calculate_day(v.index, d2)
        self.assertEqual(v.status, 'published')

    def test_reconstitution_drops_shrunken_name_and_rescales(self):
        ic.set_base(BASE)
        ref, eff = date(2026, 3, 13), date(2026, 3, 20)
        flat = [('A', '1.00'), ('C', '0.12'), ('D', '0.60'), ('E', '0.25'), ('F', '0.80')]
        # B slides 30% a day to C$0.02 by the reference date: under the
        # C$3M incumbent floor, with no single day over the 50% hold.
        b_price = Decimal('0.50')
        for d in ic.trading_days(ic.next_trading_day(BASE), eff):
            if d <= ref:
                b_price = (b_price * Decimal('0.7')).quantize(Decimal('0.0001'))
            self.close('B', d, str(b_price))
            for t, p in flat:
                self.close(t, d, p)
        for d in ic.trading_days(ic.next_trading_day(BASE), eff):
            ic.run_day(d)
        ev = IndexEvent.objects.get(index__code='jmi', date=eff, kind='reconstitution')
        self.assertEqual([x['name'] for x in ev.detail['drops']], ['B Corp'])
        self.assertEqual(ev.detail['drops'][0]['reason'], 'cap below floor')
        v = IndexValue.objects.get(index__code='jmi', date=eff)
        self.assertNotEqual(v.divisor, v.divisor_after)
        nxt = ic.next_trading_day(eff)
        self.assertEqual(ic.basket_on(v.index, nxt).count(), 5)
        self.assertFalse(ic.basket_on(v.index, nxt).filter(company=self.companies['B']).exists())
        # Gold is left with four members, under min_members: no basket, and
        # the event says so.
        gold = IndexValue.objects.get(index__code='jmi-gold', date=eff).index
        self.assertEqual(ic.basket_on(gold, nxt).count(), 0)
        gold_ev = IndexEvent.objects.get(index=gold, date=eff, kind='reconstitution')
        self.assertTrue(gold_ev.detail['too_small'])
        # Continuity: flat prices the next day give the same level.
        for t, p in flat:
            self.close(t, nxt, p)
        v_next = ic.run_day(nxt)['jmi']
        self.assertAlmostEqual(float(v_next.level), float(v.level), places=3)
        self.assertEqual(ic.verify(v.index), [])


class IndexBriefingTests(TestCase):
    """core/index_briefing.py: the strip the daily briefing shows and a
    company's week against its own index."""

    @classmethod
    def setUpTestData(cls):
        from core.models import IndexDefinition
        from core.models.indexes import ensure_definitions
        ensure_definitions()
        cls.master = IndexDefinition.objects.get(code='jmi')
        cls.master.is_published = True
        cls.master.live_from = date(2026, 10, 13)
        cls.master.save()
        cls.gold = IndexDefinition.objects.get(code='jmi-gold')
        cls.gold.is_published = True
        cls.gold.save()
        cls.company = Company.objects.create(name='Strip Corp', status='public', exchange='tsxv',
                                             ticker_symbol='STRP', shares_outstanding=10_000_000, is_active=True)
        # Levels on 2026-10-08 (the week's start), 10-15 and 10-16; the
        # company sits in the master only.
        for d, level in [(date(2026, 10, 8), '1000'), (date(2026, 10, 15), '1040'), (date(2026, 10, 16), '1050')]:
            IndexValue.objects.create(index=cls.master, date=d, level=Decimal(level),
                                      divisor=Decimal('1'), divisor_after=Decimal('1'))
        IndexConstituent.objects.create(index=cls.master, company=cls.company, effective_from=date(2026, 3, 2),
                                        shares=10_000_000, weighting='cap')
        for d, price in [(date(2026, 10, 8), '1.00'), (date(2026, 10, 16), '1.10')]:
            StockPrice.objects.create(company=cls.company, date=d, close_price=Decimal(price), volume=1000)

    def test_strip_rows(self):
        from core.index_briefing import index_strip
        rows = index_strip(7, today=date(2026, 10, 16))
        # jmi-gold is published but has no value and no open spell: left out.
        self.assertEqual([r['code'] for r in rows], ['jmi'])
        row = rows[0]
        self.assertEqual(row['short_name'], 'JMI')
        self.assertEqual(row['base_label'], '1,000 on March 2, 2026')
        self.assertEqual(row['date'], '2026-10-16')
        self.assertEqual(row['level'], 1050.0)
        self.assertAlmostEqual(row['day_change_pct'], 0.96, places=2)
        self.assertAlmostEqual(row['week_change_pct'], 5.0, places=2)
        self.assertAlmostEqual(row['since_base_pct'], 5.0, places=2)
        self.assertEqual(row['members'], 1)
        self.assertTrue(row['is_new'])

    def test_the_assistant_tool_hands_percentages_not_ratios(self):
        """indexes_levels gave index_calc's ratios under names with no unit,
        and an answer of 2026-11-27 printed a month's -18.7% as "-0.19%"."""
        from mcp_servers.indexes_tools import IndexesToolsServer
        IndexValue.objects.create(index=self.master, date=date(2026, 9, 14), level=Decimal('1250'),
                                  divisor=Decimal('1'), divisor_after=Decimal('1'))
        out = IndexesToolsServer().execute_tool('indexes_levels', {})
        row = next(i for i in out['indexes'] if i['code'] == 'jmi')
        self.assertAlmostEqual(row['day_change_pct'], 0.96, places=2)
        # Seven days before the 16th is the 9th: the level of the 8th, as
        # the briefing strip reads the same window (test_strip_rows).
        self.assertAlmostEqual(row['change_7d_pct'], 5.0, places=2)
        self.assertAlmostEqual(row['month_change_pct'], -16.0, places=2)
        self.assertAlmostEqual(row['since_base_pct'], 5.0, places=2)
        for name in ('day_change', 'month_change', 'since_base'):
            self.assertNotIn(name, row)
        self.assertIn('percentages', out['note'])
        self.assertLess(len(out['note']), 400)
        # An index with no level yet carries no change at all.
        gold = next(i for i in out['indexes'] if i['code'] == 'jmi-gold')
        self.assertEqual(gold['status'], 'not yet calculated')

    def test_the_tool_gives_no_7_day_change_without_a_level_that_far_back(self):
        from mcp_servers.indexes_tools import IndexesToolsServer
        IndexValue.objects.filter(index=self.master, date=date(2026, 10, 8)).delete()
        out = IndexesToolsServer().execute_tool('indexes_levels', {})
        row = next(i for i in out['indexes'] if i['code'] == 'jmi')
        self.assertIsNone(row['change_7d_pct'])
        self.assertAlmostEqual(row['day_change_pct'], 0.96, places=2)

    def test_the_benchmark_tool_hands_percentages_too(self):
        from mcp_servers.indexes_tools import IndexesToolsServer
        IndexValue.objects.create(index=self.master, date=date(2026, 9, 14), level=Decimal('1250'),
                                  divisor=Decimal('1'), divisor_after=Decimal('1'))
        StockPrice.objects.create(company=self.company, date=date(2026, 9, 14), close_price=Decimal('2.00'),
                                  volume=1000)
        out = IndexesToolsServer().execute_tool('indexes_company_benchmark', {'company': 'STRP'})
        self.assertTrue(out['in_index'], out)
        self.assertEqual(out['as_of'], '2026-10-16')
        month = next(w for w in out['windows'] if w['label'] == '1m')
        self.assertEqual(set(month), {'label', 'from', 'company_pct', 'index_pct'})
        self.assertEqual(month['from'], '2026-09-14')
        self.assertAlmostEqual(month['company_pct'], -45.0, places=2)
        self.assertAlmostEqual(month['index_pct'], -16.0, places=2)

    def test_new_wears_off(self):
        from datetime import timedelta
        from core.index_briefing import NEW_FOR_DAYS, is_new
        live = date(2026, 10, 13)
        self.assertTrue(is_new(self.master, live))
        self.assertTrue(is_new(self.master, live + timedelta(days=NEW_FOR_DAYS)))
        self.assertFalse(is_new(self.master, live + timedelta(days=NEW_FOR_DAYS + 1)))
        self.assertFalse(is_new(self.master, live - timedelta(days=1)))   # before it went live
        self.assertFalse(is_new(self.gold, date(2026, 10, 16)))          # no live_from

    def test_unpublished_index_is_left_out(self):
        from core.index_briefing import index_strip
        self.master.is_published = False
        self.master.save()
        self.assertEqual(index_strip(7, today=date(2026, 10, 16)), [])

    def test_company_against_its_index(self):
        from core.index_briefing import company_vs_index, index_strip, short_name
        first = StockPrice.objects.get(company=self.company, date=date(2026, 10, 8))
        last = StockPrice.objects.get(company=self.company, date=date(2026, 10, 16))
        strip = {r['code']: r for r in index_strip(7, today=date(2026, 10, 16))}
        vs = company_vs_index(self.company, first, last, strip=strip)
        self.assertEqual(vs['code'], 'jmi')
        self.assertEqual(vs['short_name'], 'JMI')
        self.assertEqual((vs['from'], vs['to']), ('2026-10-08', '2026-10-16'))
        self.assertAlmostEqual(vs['company_pct'], 10.0, places=2)
        self.assertAlmostEqual(vs['index_pct'], 5.0, places=2)
        self.assertFalse(vs['small_sample'])
        # The index's side follows the card's two closes: a close on the 15th
        # against the 16th measures the index from 1040, not from the week's start.
        mid = StockPrice.objects.create(company=self.company, date=date(2026, 10, 15),
                                        close_price=Decimal('1.05'), volume=1000)
        vs = company_vs_index(self.company, mid, last)
        self.assertEqual(vs['from'], '2026-10-15')
        self.assertAlmostEqual(vs['index_pct'], 100 * (1050 / 1040 - 1), places=2)
        self.assertIsNone(company_vs_index(self.company, last, last))   # no span
        other = Company.objects.create(name='Outside Corp', status='public', exchange='tsxv',
                                       ticker_symbol='OUT', shares_outstanding=1, is_active=True)
        self.assertIsNone(company_vs_index(other, first, last))
        self.assertEqual(short_name(self.gold), 'JMI Gold')

    def test_the_builder_gives_no_vs_line_to_a_company_with_no_close_in_the_window(self):
        from unittest import mock
        from core.models import User, Watchlist
        from core.views import dashboard
        user = User.objects.create_user(username='strip', email='strip@x.test', password='x' * 16)
        watchlist = Watchlist.objects.create(user=user, name='Mine', is_default=True)
        watchlist.companies.add(self.company)

        def card(today):
            with mock.patch.object(dashboard, 'today_et', return_value=today), \
                    mock.patch.object(dashboard, '_generate_ai_briefing', return_value=None):
                return dashboard.build_briefing(user)['companies'][0]

        # Read on Saturday the 17th: the closes of the 8th and the 16th,
        # and the index over the same span.
        c = card(date(2026, 10, 17))
        self.assertEqual((c['price']['change_pct'], c['price']['week_from']), (10.0, '2026-10-08'))
        self.assertEqual((c['index']['company_pct'], c['index']['index_pct'], c['index']['to']),
                         (10.0, 5.0, '2026-10-16'))
        # Ten days on with no trade: the close of the 16th is carried, flat,
        # and "0.0% against the index's +4.8%" is not printed for it.
        IndexValue.objects.create(index=self.master, date=date(2026, 10, 26), level=Decimal('1100'),
                                  divisor=Decimal('1'), divisor_after=Decimal('1'))
        c = card(date(2026, 10, 27))
        self.assertEqual((c['price']['change_pct'], c['price']['as_of']), (0.0, '2026-10-16'))
        self.assertFalse(c['price']['traded_in_session'])
        self.assertIsNone(c['index'])


class BriefingHeadlineTests(SimpleTestCase):
    """The deterministic headline's index sentence (core/views/dashboard.py)."""

    def test_master_week_and_the_standout_against_its_sub_index(self):
        from core.views.dashboard import _index_headline
        indexes = [{'code': 'jmi-gold', 'week_change_pct': 0.5}, {'code': 'jmi', 'week_change_pct': 1.25}]
        stats = {'top_gainer': {'company_id': 7, 'ticker': 'ABC.TSXV', 'change_pct': 8.0}}
        blocks = [{'company_id': 7, 'ticker': 'ABC.TSXV',
                   'index': {'code': 'jmi-gold', 'short_name': 'JMI Gold', 'company_pct': 8.0, 'index_pct': 0.5}}]
        self.assertEqual(
            _index_headline(indexes, stats, blocks),
            'The JMI Junior Mining Index is up 1.2% on the week. '
            'ABC.TSXV finished 7.5 points ahead of JMI Gold (+0.5%).',
        )

    def test_a_standout_in_line_with_its_index(self):
        from core.views.dashboard import _index_headline
        indexes = [{'code': 'jmi', 'week_change_pct': 3.0}]
        stats = {'top_gainer': {'company_id': 7, 'ticker': 'ABC', 'change_pct': 3.14}}
        blocks = [{'company_id': 7, 'ticker': 'ABC',
                   'index': {'code': 'jmi-gold', 'short_name': 'JMI Gold', 'company_pct': 3.14, 'index_pct': 3.12}}]
        self.assertEqual(
            _index_headline(indexes, stats, blocks),
            'The JMI Junior Mining Index is up 3.0% on the week. ABC finished in line with JMI Gold (+3.1%).',
        )
        blocks[0]['index']['index_pct'] = 3.3
        self.assertTrue(_index_headline(indexes, stats, blocks).endswith('0.2 points behind JMI Gold (+3.3%).'))

    def test_master_only_when_the_standout_is_in_the_master(self):
        from core.views.dashboard import _index_headline
        indexes = [{'code': 'jmi', 'week_change_pct': -2.0}]
        stats = {'top_gainer': None, 'top_loser': {'company_id': 1, 'ticker': 'X', 'change_pct': -4.0}}
        blocks = [{'company_id': 1, 'ticker': 'X',
                   'index': {'code': 'jmi', 'short_name': 'JMI', 'company_pct': -4.0, 'index_pct': -2.0}}]
        self.assertEqual(_index_headline(indexes, stats, blocks), 'The JMI Junior Mining Index is down 2.0% on the week.')

    def test_nothing_without_a_master_level(self):
        from core.views.dashboard import _index_headline
        self.assertIsNone(_index_headline([], {}, []))
        self.assertIsNone(_index_headline([{'code': 'jmi-gold', 'week_change_pct': 1.0}], {}, []))
        self.assertIsNone(_index_headline([{'code': 'jmi', 'week_change_pct': None}], {}, []))


class PublicEventsEndpointTests(TestCase):
    """/indexes/<code>/events/ publishes corrections without the replay series."""

    def test_correction_is_public_without_old_closes(self):
        from rest_framework.test import APIClient
        ic.ensure_definitions()
        from core.models import IndexDefinition
        idx = IndexDefinition.objects.get(code='jmi')
        idx.is_published = True  # new definitions are hidden until the admin publishes them
        idx.save(update_fields=['is_published'])
        IndexEvent.objects.create(
            index=idx, date=date(2026, 10, 14), kind='correction',
            divisor_before=Decimal('1'), divisor_after=Decimal('1.01'), level=Decimal('700'),
            detail={'company_id': 304, 'name': 'Power Metallic', 'corrected_on': '2026-10-15',
                    'note': 'wrong listing', 'old_close': '0.3100', 'new_close': '0.9700',
                    'close_date': '2026-10-14', 'shares_before': 232039672, 'shares_after': 236945816,
                    'old_closes': {'2026-10-13': '0.30', '2026-10-14': '0.31'}},
        )
        r = APIClient().get('/api/indexes/jmi/events/')
        self.assertEqual(r.status_code, 200)
        ev = [e for e in r.data['events'] if e['kind'] == 'correction']
        self.assertEqual(len(ev), 1)
        d = ev[0]['detail']
        self.assertEqual((d['name'], d['old_close'], d['new_close'], d['shares_after']),
                         ('Power Metallic', '0.3100', '0.9700', 236945816))
        self.assertNotIn('old_closes', d)
        self.assertNotIn('company_id', d)



class MethodologyEndpointTests(TestCase):
    def test_rules_come_from_index_calc_constants(self):
        from rest_framework.test import APIClient
        from core.models.indexes import ensure_definitions
        for d in ensure_definitions():
            d.is_published = True
            d.live_from = date(2026, 10, 13)
            d.save()
        r = APIClient().get('/api/indexes/methodology/')
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body['market_cap'], {
            'entry_min': float(ic.CAP_MIN), 'entry_max': float(ic.CAP_MAX),
            'stay_min': float(ic.CAP_MIN_INCUMBENT), 'stay_max': float(ic.CAP_MAX_INCUMBENT)})
        self.assertEqual(body['price'], {'entry_min': float(ic.PRICE_MIN), 'stay_min': float(ic.PRICE_MIN_INCUMBENT)})
        self.assertEqual(body['history']['closes'], ic.MIN_HISTORY_CLOSES)
        self.assertEqual(body['history']['feed_start'], ic.FEED_START.isoformat())
        self.assertEqual(body['continuity'], {'window': ic.CONTINUITY_WINDOW, 'entry_min': ic.CONTINUITY_MIN,
                                              'stay_min': ic.CONTINUITY_MIN_INCUMBENT})
        self.assertEqual(body['liquidity']['from'], ic.LIQUIDITY_FROM.isoformat())
        self.assertEqual(body['liquidity']['entry_min'], float(ic.LIQUIDITY_MIN))
        self.assertEqual(body['weighting'], {'master_cap': 0.1, 'sub_index_cap': 0.15,
                                             'equal_weight_below': 15, 'min_members': 5})
        self.assertEqual(body['checks']['coverage_min'], float(ic.COVERAGE_MIN))
        self.assertEqual(body['checks']['freeze_ratio'], float(ic.FREEZE_RATIO))
        self.assertEqual(body['checks']['stale_remove_days'], ic.STALE_REMOVE_DAYS)
        self.assertEqual(body['base'], {'date': '2026-03-02', 'value': 1000.0})
        self.assertEqual(body['reviews']['months'], [3, 6, 9, 12])
        self.assertTrue(body['reviews']['next'])
        rec = body['reconstructed']
        self.assertEqual(rec['live_from'], '2026-10-13')
        # The feed-age scaling at the base date (history_required / continuity_required).
        self.assertEqual(rec['history_required_at_base'], ic.history_required(date(2026, 3, 2)))
        self.assertEqual(rec['continuity_required_at_base'], 12)
        self.assertEqual(rec['continuity_required_incumbent_at_base'], 6)
        self.assertEqual(rec['history_full_rule_from'], '2026-05-11')
        self.assertEqual(rec['continuity_full_rule_from'], '2026-03-18')
        self.assertEqual(rec['carried_days'], [])
        self.assertEqual(len(body['indexes']), 5)
        self.assertEqual(len(body['cap_bands']), len(ic.CAP_BANDS))

    def test_carried_days_before_live_from_are_listed(self):
        from rest_framework.test import APIClient
        from core.models import IndexDefinition
        from core.models.indexes import ensure_definitions
        ensure_definitions()
        master = IndexDefinition.objects.get(code='jmi')
        master.live_from = date(2026, 10, 13)
        master.save()
        for d, st in ((date(2026, 8, 11), 'carried'), (date(2026, 8, 12), 'carried'),
                      (date(2026, 8, 13), 'published'), (date(2026, 10, 20), 'carried')):
            IndexValue.objects.create(index=master, date=d, level=Decimal('1000'), divisor=Decimal('1'),
                                      divisor_after=Decimal('1'), status=st)
        ic.bump_index_cache()
        body = APIClient().get('/api/indexes/methodology/').json()
        self.assertEqual(body['reconstructed']['carried_days'], ['2026-08-11', '2026-08-12'])
