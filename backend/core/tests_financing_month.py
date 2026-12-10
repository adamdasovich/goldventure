"""
The monthly financing report (core/financing_month.py, 2026-12-09).

What these hold in place: "raised" is closed in the month and nothing else;
equity is never added to loans, royalties or warrant exercises; a round on
file twice counts once; flow-through dollars are the flow-through classes'
alone; the "up to" outcome is read against the amount first announced; the
snapshot is frozen until forced; the words (title, sentences, press note,
CSV) come from the figures.
"""

import csv
import io
from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from core import financing_month as fm


class WordsTests(SimpleTestCase):
    def test_months(self):
        self.assertEqual(fm.month_bounds(2026, 11), (date(2026, 11, 1), date(2026, 11, 30)))
        self.assertEqual(fm.month_bounds(2028, 2)[1], date(2028, 2, 29))
        self.assertEqual(fm.previous_month(2027, 1), (2026, 12))
        self.assertEqual(fm.parse_month('2026-11'), (2026, 11))
        self.assertEqual(fm.month_key(2027, 1), '2027-01')
        for bad in ('2026-13', '2026-1', '2026-11-27', 'latest', '', '26-11'):
            with self.assertRaises(ValueError):
                fm.parse_month(bad)

    def test_money(self):
        self.assertEqual(fm.fmt_money(1_050_240_408.95), 'C$1.05 billion')
        self.assertEqual(fm.fmt_money(338_405_165.38), 'C$338.4 million')
        self.assertEqual(fm.fmt_money(523_820), 'C$523,820')
        self.assertEqual(fm.fmt_short(338_405_165.38), 'C$338M')
        self.assertEqual(fm.fmt_short(58_495_405.86), 'C$58.5M')
        self.assertEqual(fm.fmt_short(523_820), 'C$524K')

    def test_other_labels(self):
        self.assertEqual(fm.other_label('debt', 1), 'loan facility')
        self.assertEqual(fm.other_label('debt', 3), 'loan facilities')
        self.assertEqual(fm.other_label('royalty_stream', 2), 'royalty or stream sales')
        self.assertEqual(fm.other_label('warrant_exercise', 1), 'warrant exercise')


def _mk(company, kind, status, amount, announced, closed=None, **extra):
    from core.models import Financing
    return Financing.objects.create(
        company=company, financing_type=kind, status=status,
        amount_raised_usd=Decimal(str(amount)), announced_date=announced, closing_date=closed,
        press_release_url=extra.pop('url', 'https://x.test/r'), **extra)


class BuildTests(TestCase):
    def setUp(self):
        from core.models import Company, FinancingStructure, Project
        self.gold = Company.objects.create(name='Aurum Mines', status='public', is_active=True,
                                           ticker_symbol='AUR', exchange='tsxv')
        self.copper = Company.objects.create(name='Cuprum Corp', status='public', is_active=True,
                                             ticker_symbol='CUP', exchange='cse')
        Project.objects.create(company=self.gold, name='Aurum', country='Canada', project_stage='exploration',
                               primary_commodity='gold', is_flagship=True)
        Project.objects.create(company=self.copper, name='Cuprum', country='Canada', project_stage='exploration',
                               primary_commodity='copper', is_flagship=True)
        nov = lambda d: date(2026, 11, d)  # noqa: E731
        # Two equity rounds closed in November; one with a flow-through class.
        self.a = _mk(self.gold, 'private_placement', 'closed', 3_000_000, nov(2), nov(20),
                     original_amount=Decimal('2000000'), is_life=True)
        FinancingStructure.objects.create(financing=self.a, kind='ft_shares', amount=Decimal('1200000'),
                                          price=Decimal('0.25'), sort_order=0)
        FinancingStructure.objects.create(financing=self.a, kind='wc_units', amount=Decimal('1800000'),
                                          price=Decimal('0.20'), sort_order=1)
        self.b = _mk(self.copper, 'bought_deal', 'closed', 30_000_000, nov(5), nov(27))
        # The same round on file twice: counted once.
        _mk(self.copper, 'bought_deal', 'closed', 30_000_000, nov(5), nov(27))
        # Not equity: counted apart.
        _mk(self.gold, 'debt', 'closed', 100_000_000, nov(10), nov(28))
        _mk(self.copper, 'warrant_exercise', 'closed', 500_000, nov(12), nov(12))
        # Not in the month's closings: open with an expected close in it,
        # closed the month before, deleted, cancelled.
        _mk(self.gold, 'private_placement', 'announced', 5_000_000, nov(15), nov(30))
        _mk(self.gold, 'private_placement', 'closed', 7_000_000, date(2026, 10, 1), date(2026, 10, 30))
        _mk(self.copper, 'private_placement', 'closed', 9_000_000, nov(1), nov(9), is_deleted=True)
        _mk(self.copper, 'private_placement', 'cancelled', 4_000_000, nov(3))

    def build(self):
        return fm.build(2026, 11, today=date(2026, 12, 1))

    def test_equity_is_closed_rounds_only_and_never_holds_a_loan(self):
        fig, checks = self.build()
        self.assertEqual(fig['equity']['rounds'], 2)
        self.assertEqual(fig['equity']['amount'], 33_000_000.0)
        self.assertEqual(fig['equity']['companies'], 2)
        self.assertEqual(fig['equity']['median'], 16_500_000.0)
        self.assertEqual(fig['equity']['largest'], 30_000_000.0)
        self.assertEqual(fig['other']['rounds'], 2)
        self.assertEqual(fig['other']['amount'], 100_500_000.0)
        self.assertEqual([(t['key'], t['rounds']) for t in fig['other']['types']],
                         [('debt', 1), ('warrant_exercise', 1)])
        self.assertEqual([r['type_label'] for r in fig['largest_other']], ['Loan facility', 'Warrant exercise'])
        self.assertEqual({r['type_label'] for r in fig['largest']}, {'Private Placement', 'Bought Deal'})
        self.assertEqual(checks['counted_twice_removed'], 1)
        self.assertEqual(checks['not_closed_with_a_closing_date_in_month'], {'announced': 1})
        self.assertTrue(checks['bands_add_up'])

    def test_groups(self):
        fig, _ = self.build()
        self.assertEqual([(r['label'], r['rounds'], r['amount']) for r in fig['by_metal']],
                         [('Copper', 1, 30_000_000.0), ('Gold', 1, 3_000_000.0)])
        self.assertEqual([(r['label'], r['rounds']) for r in fig['by_exchange']],
                         [('CSE', 1), ('TSX Venture', 1)])
        self.assertEqual([(r['key'], r['rounds']) for r in fig['by_type']],
                         [('bought_deal', 1), ('private_placement', 1)])
        self.assertEqual({b['key']: b['rounds'] for b in fig['size_bands']},
                         {'under_1m': 0, '1m_5m': 1, '5m_25m': 0, 'over_25m': 1})

    def test_a_company_with_no_metal_on_file_is_said_so_and_listed(self):
        from core.models import Company
        bare = Company.objects.create(name='Nometal Corp', status='public', is_active=True,
                                      ticker_symbol='NOM', exchange='tsxv')
        _mk(bare, 'private_placement', 'closed', 80_000_000, date(2026, 11, 3), date(2026, 11, 10))
        fig, checks = self.build()
        self.assertEqual(fig['by_metal'][0]['label'], 'Not classified')
        self.assertEqual(fig['largest'][0]['metal'], 'Not classified')
        self.assertEqual(checks['metal_not_assigned'], ['Nometal Corp'])

    def test_flow_through_dollars_are_the_flow_through_classes(self):
        fig, _ = self.build()
        self.assertEqual(fig['flow_through'], {'rounds': 1, 'amount': 1_200_000.0, 'share_of_rounds': 0.5})
        self.assertEqual((fig['life']['rounds'], fig['life']['amount']), (1, 3_000_000.0))

    def test_announced_is_first_announced_amounts_without_cancelled(self):
        fig, _ = self.build()
        # a (2.0M first announced), b (30M), the open round (5M); not the
        # duplicate, the deleted or the cancelled one.
        self.assertEqual(fig['announced']['rounds'], 3)
        self.assertEqual(fig['announced']['amount'], 37_000_000.0)

    def test_up_to_reads_the_announcing_release(self):
        from core.models import NewsRelease
        NewsRelease.objects.create(
            company=self.gold, title='Aurum Mines Announces Private Placement of up to $2,000,000',
            url='https://x.test/a', release_date=date(2026, 11, 2),
            full_text='Aurum Mines announces a non-brokered private placement of up to $2,000,000.')
        fig, _ = self.build()
        up = fig['up_to']
        self.assertEqual((up['rounds'], up['below'], up['at'], up['above']), (1, 0, 0, 1))
        self.assertEqual(up['rows'][0]['ratio'], 1.5)
        self.assertEqual(up['median_ratio'], 1.5)

    def test_series_and_previous_month(self):
        fig, _ = self.build()
        self.assertEqual(len(fig['series']), 12)
        self.assertEqual(fig['series'][0]['month'], '2025-12')
        self.assertEqual(fig['series'][-1]['month'], '2026-11')
        self.assertEqual(fig['series'][-1]['equity_amount'], 33_000_000.0)
        self.assertEqual(fig['series'][-1]['other_amount'], 100_500_000.0)
        self.assertEqual(fig['previous'], {'month': '2026-10', 'label': 'October 2026',
                                           'equity_rounds': 1, 'equity_amount': 7_000_000.0})

    def test_the_words_come_from_the_figures(self):
        fig, _ = self.build()
        self.assertEqual(fm.title(fig), 'Junior Mining Financings, November 2026: 2 Equity Rounds, C$33.0M')
        lines = fm.summary_lines(fig)
        self.assertEqual(lines[0], 'In November 2026, 2 junior mining companies on file closed 2 equity rounds '
                                   'for C$33.0 million.')
        self.assertIn('Counted separately and not in those totals: 1 loan facility (C$100.0 million); '
                      '1 warrant exercise (C$500,000).', lines)
        self.assertTrue(any(line.startswith('1 of the 2 equity rounds sold a flow-through class') for line in lines))
        note = fm.press_note(fig, 'https://example.test/reports/financings/2026-11')
        self.assertEqual(note['subject'], 'November junior mining financings: 2 equity rounds, C$33.0M')
        self.assertIn('2 equity rounds raised C$33.0 million; 1 loan facility (C$100.0 million) counted separately.',
                      note['body'])
        rows = fm.csv_rows(fig)
        self.assertEqual(rows[0], ['section', 'item', 'rounds', 'amount_cad'])
        self.assertEqual(rows[1], ['equity', 'all equity rounds closed', '2', '33000000.00'])
        self.assertTrue(all(len(r) == 4 for r in rows))

    def test_an_empty_month_builds(self):
        fig, _ = fm.build(2026, 3, today=date(2026, 12, 1))
        self.assertEqual(fig['equity'], {'rounds': 0, 'amount': 0.0, 'companies': 0, 'median': None, 'largest': None})
        self.assertEqual(fig['up_to']['rounds'], 0)
        self.assertEqual(fm.summary_lines(fig)[0],
                         'In March 2026, 0 junior mining companies on file closed 0 equity rounds for C$0.')


class StoreAndServeTests(BuildTests):
    def test_a_report_is_frozen_until_forced(self):
        from core.models import MonthlyFinancingReport
        report, created = fm.store(2026, 11, today=date(2026, 12, 1))
        self.assertTrue(created)
        self.assertEqual(report.data['equity']['rounds'], 2)
        self.assertIsNone(report.revised_at)
        # A round recorded late does not move the stored figures...
        _mk(self.gold, 'private_placement', 'closed', 1_000_000, date(2026, 11, 4), date(2026, 11, 25))
        again, created = fm.store(2026, 11, today=date(2026, 12, 5))
        self.assertFalse(created)
        self.assertEqual(again.data['equity']['rounds'], 2)
        # ...until the report is built again, which is dated.
        forced, created = fm.store(2026, 11, today=date(2026, 12, 5), force=True)
        self.assertFalse(created)
        self.assertEqual(forced.data['equity']['rounds'], 3)
        self.assertIsNotNone(forced.revised_at)
        self.assertEqual(MonthlyFinancingReport.objects.count(), 1)

    def test_the_day_a_report_was_revised_is_torontos(self):
        # 2026-12-09: revised at 7:24 PM Toronto, which is the 10th in UTC;
        # the page prints the day from the string's first ten characters and
        # said "revised December 10".
        from datetime import datetime, timezone as dt_timezone

        from core.models import MonthlyFinancingReport
        report, _ = fm.store(2026, 11, today=date(2026, 12, 1))
        late = datetime(2026, 12, 10, 0, 24, tzinfo=dt_timezone.utc)
        MonthlyFinancingReport.objects.filter(pk=report.pk).update(generated_at=late, revised_at=late)
        report.refresh_from_db()
        payload = fm.public_payload(report)
        self.assertTrue(payload['revised_at'].startswith('2026-12-09T19:24'), payload['revised_at'])
        self.assertTrue(payload['generated_at'].startswith('2026-12-09T19:24'))
        listing = self.client.get(reverse('monthly_financings_list')).json()
        self.assertTrue(listing['months'][0]['revised_at'].startswith('2026-12-09T19:24'))
        self.assertIsNone(fm.toronto_iso(None))

    def test_the_endpoints(self):
        self.assertEqual(self.client.get(reverse('monthly_financings_detail', args=['2026-11'])).status_code, 404)
        fm.store(2026, 11, today=date(2026, 12, 1))
        listing = self.client.get(reverse('monthly_financings_list')).json()
        self.assertEqual([(m['month'], m['equity_rounds']) for m in listing['months']], [('2026-11', 2)])
        detail = self.client.get(reverse('monthly_financings_detail', args=['2026-11'])).json()
        self.assertEqual(detail['title'], 'Junior Mining Financings, November 2026: 2 Equity Rounds, C$33.0M')
        self.assertEqual(detail['equity']['amount'], 33_000_000.0)
        self.assertEqual(len(detail['summary']), len(fm.summary_lines(detail)))
        self.assertIn('weeks', detail)
        latest = self.client.get(reverse('monthly_financings_detail', args=['latest'])).json()
        self.assertEqual(latest['month'], '2026-11')
        self.assertEqual(self.client.get(reverse('monthly_financings_detail', args=['2026-13'])).status_code, 400)
        # The weekly roundup's own route still answers for a date.
        self.assertEqual(self.client.get(reverse('weekly_financings_detail', args=['2026-11-27'])).status_code, 404)
        res = self.client.get(reverse('monthly_financings_csv', args=['2026-11']))
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res['Content-Type'].startswith('text/csv'))
        self.assertIn('junior-mining-financings-2026-11.csv', res['Content-Disposition'])
        body = res.content.decode('utf-8-sig')
        # Every note is a plain line that starts with #, commas or not.
        self.assertEqual(body.splitlines()[0], '# Junior Mining Financings, November 2026')
        self.assertEqual([line[:1] for line in body.splitlines()[:4]], ['#'] * 4)
        rows = list(csv.reader(io.StringIO(body)))
        self.assertIn(['equity', 'all equity rounds closed', '2', '33000000.00'], rows)


class DueTests(SimpleTestCase):
    def test_the_first_trading_day_of_the_month(self):
        # January 1, 2027 is a holiday (a Friday); the 4th is the first
        # trading day and the report covers December.
        self.assertIsNone(fm.month_due(date(2027, 1, 1)))
        self.assertIsNone(fm.month_due(date(2027, 1, 2)))
        self.assertEqual(fm.month_due(date(2027, 1, 4)), (2026, 12))
        self.assertIsNone(fm.month_due(date(2027, 1, 5)))
        # A month that opens on a weekday.
        self.assertEqual(fm.month_due(date(2026, 12, 1)), (2026, 11))
        self.assertIsNone(fm.month_due(date(2026, 12, 2)))


class TaskTests(BuildTests):
    """The beat's wrapper (core/tasks_financing_month.py): the month before
    is stored once, on the month's first trading day, and ADMIN_EMAIL is
    told once."""

    def run_task(self, today, **kw):
        from unittest.mock import patch
        from core import tasks_financing_month as tasks
        from core.email_service import EmailService
        with patch('core.trading_calendar.today_et', return_value=today), \
                patch('core.frontend_cache.revalidate') as revalidate, \
                patch.object(EmailService, 'send_admin_notice', return_value=True) as notice:
            out = tasks.monthly_financing_report_task(**kw)
        return out, revalidate, notice

    def test_nothing_on_a_day_that_is_not_the_first_trading_day(self):
        from core.models import MonthlyFinancingReport
        out, revalidate, notice = self.run_task(date(2026, 12, 2))
        self.assertEqual(out, {'due': None})
        self.assertEqual(MonthlyFinancingReport.objects.count(), 0)
        revalidate.assert_not_called()
        notice.assert_not_called()

    def test_the_due_day_stores_the_month_and_mails_once(self):
        from core.models import MonthlyFinancingReport
        out, revalidate, notice = self.run_task(date(2026, 12, 1))
        self.assertEqual(out, {'due': '2026-11', 'created': True})
        report = MonthlyFinancingReport.objects.get()
        self.assertEqual((report.month, report.data['equity']['rounds']), (date(2026, 11, 1), 2))
        revalidate.assert_called_once_with(['/reports/financings', '/reports/financings/2026-11'])
        subject, text = notice.call_args.args
        self.assertEqual(subject, 'Monthly financing report: November 2026')
        self.assertIn('https://juniorminingintelligence.com/reports/financings/2026-11', text)
        self.assertIn('In November 2026, 2 junior mining companies on file closed 2 equity rounds', text)
        self.assertIn('rounds on file twice, counted once: 1', text)
        self.assertIn('manage.py financing_month_report --month 2026-11 --apply --force', text)
        self.assertIn('The note for the trade press, as a draft (yours to send):', text)
        # A second run the same day (a redelivered task) stores and mails nothing more.
        out, revalidate, notice = self.run_task(date(2026, 12, 1))
        self.assertEqual(out, {'due': '2026-11', 'created': False})
        self.assertEqual(MonthlyFinancingReport.objects.count(), 1)
        revalidate.assert_not_called()
        notice.assert_not_called()

    def test_send_false_stores_without_mail(self):
        out, _revalidate, notice = self.run_task(date(2026, 12, 1), send=False)
        self.assertTrue(out['created'])
        notice.assert_not_called()

    def test_a_failing_notice_or_revalidation_does_not_lose_the_report(self):
        from unittest.mock import patch
        from core import tasks_financing_month as tasks
        from core.email_service import EmailService
        from core.models import MonthlyFinancingReport
        with patch('core.trading_calendar.today_et', return_value=date(2026, 12, 1)), \
                patch('core.frontend_cache.revalidate', side_effect=RuntimeError('down')), \
                patch.object(EmailService, 'send_admin_notice', side_effect=RuntimeError('smtp')):
            out = tasks.monthly_financing_report_task()
        self.assertEqual(out, {'due': '2026-11', 'created': True})
        self.assertEqual(MonthlyFinancingReport.objects.count(), 1)
