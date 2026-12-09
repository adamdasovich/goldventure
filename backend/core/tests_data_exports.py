"""Subscriber CSV exports (core/data_exports, docs/DATA_EXPORTS.md).

The gate (suspension, burst, daily / monthly / full-text maximums, one at a
time), the log rows it writes, the abuse alerts, the personal-data
exclusions, the staff-only lead list, the filter parser and the stream that
settles the log on close.
"""
import csv
import io
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import DatabaseError
from django.http import QueryDict
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core.data_exports import catalog, dashboard
from core.data_exports import limits as gate
from core.data_exports.filters import Filter, FilterError, parse
from core.data_exports.stream import BOM, CsvStream, cell
from core.models import (
    Company, CompanyPerson, ExportLog, ExportSuspension, FinancialDocument, FinancialDocumentSection, Financing,
    FinancingStructure, InsiderFiling, InvestmentInterest, NewsRelease, StockPrice, Watchlist,
)
from core.tasks_exports import send_export_alert_task
from core.trading_calendar import prev_trading_day, today_et, tsx_holidays
from core.views.exports import ERROR_DETAIL

User = get_user_model()

# Alerts go out from a Celery task. There is no broker here (apply_async
# would block for minutes), so every test runs the task inline instead.
_inline_alerts = mock.patch.object(send_export_alert_task, 'apply_async',
                                   side_effect=lambda args, **kw: send_export_alert_task.run(*args))


def setUpModule():
    _inline_alerts.start()


def tearDownModule():
    _inline_alerts.stop()

LIMITS = {
    'burst_per_minute': 50, 'daily_files': 20, 'monthly_files': 200, 'fulltext_daily': 3,
    'fulltext_max_rows': 1000, 'lock_seconds': 300,
    'alert_burst_refusals_per_hour': 3, 'alert_unfiltered_exports_per_day': 8,
    'alert_new_account_hours': 24, 'alert_new_account_files': 10, 'alert_shared_ip_accounts': 3,
}


def limits(**overrides):
    return {**LIMITS, **overrides}


def body(response):
    return b''.join(response.streaming_content).decode('utf-8')


def csv_rows(response):
    return list(csv.DictReader(io.StringIO(body(response).removeprefix(BOM))))


class FilterParseTests(TestCase):
    def test_defaults_and_filtered(self):
        filters = (Filter('kinds', 'Kinds', 'multi', (('a', 'A'), ('b', 'B')), default=('a',)),
                   Filter('view', 'View', 'choice', (('x', 'X'), ('y', 'Y')), default='x', narrows=False))
        self.assertEqual(parse(filters, QueryDict('')), ({'kinds': ('a',), 'view': 'x'}, False))
        self.assertEqual(parse(filters, QueryDict('view=y'))[1], False, 'a view does not narrow')
        self.assertEqual(parse(filters, QueryDict('kinds=b,a'))[0]['kinds'], ('a', 'b'))
        values, filtered = parse(filters, QueryDict('kinds=*'))
        self.assertIsNone(values['kinds'])
        self.assertFalse(filtered, 'clearing a filter widens the export; it must not hide a whole-database pull')

    def test_numbers_are_bounded(self):
        f = Filter('min_value', 'Minimum value', 'number')
        self.assertEqual(f.parse('2500000'), Decimal('2500000'))
        self.assertEqual(f.parse('-0.25'), Decimal('-0.25'))
        for raw in ('1e999999', '1e15', '0.0000001', 'nan', 'inf'):
            with self.assertRaises(FilterError, msg=raw):
                f.parse(raw)

    def test_bad_values_are_refused(self):
        f = Filter('d', 'From', 'date')
        with self.assertRaises(FilterError):
            f.parse('2026-13-01')
        self.assertIsNone(f.parse('*'))
        with self.assertRaises(FilterError):
            Filter('k', 'Kinds', 'multi', (('a', 'A'),)).parse('a,zz')
        with self.assertRaises(FilterError):
            Filter('c', 'Companies', 'companies').parse('1,x')


class StreamTests(TestCase):
    def test_bom_rows_and_one_finish(self):
        seen = []
        stream = CsvStream(['A', 'B'], iter([[1, None], [True, Decimal('1E+3')]]), seen.append)
        body = b''.join(iter(stream))
        stream.close()
        text = body.decode('utf-8')
        self.assertTrue(text.startswith(BOM + 'A,B'))
        self.assertIn('1,\r\nyes,1000\r\n', text)
        self.assertEqual(len(seen), 1)
        self.assertEqual((seen[0].outcome, seen[0].rows_out), ('ok', 2))
        self.assertEqual(seen[0].bytes_out, len(body))

    def test_closed_before_the_first_row_still_finishes(self):
        seen = []
        stream = CsvStream(['A'], iter([[1]]), seen.append)
        stream.close()
        self.assertEqual(len(seen), 1)
        self.assertIsNone(seen[0].outcome)

    def test_cells(self):
        self.assertEqual(cell(None), '')
        self.assertEqual(cell(False), '')
        self.assertEqual(cell(date(2026, 11, 4)), '2026-11-04')
        self.assertEqual(cell(56390654.0), '56390654')

    def test_text_that_excel_would_run_is_defused(self):
        for text in ('=HYPERLINK("https://x.test","Open")', '+1 416 555 0100', '-2+3', '@SUM(A1)', '\t=1'):
            self.assertEqual(cell(text), "'" + text, text)
        # Numbers, and strings that are only a number, stay as they are.
        self.assertEqual(cell(Decimal('-3.50')), '-3.50')
        self.assertEqual(cell(-1.5), '-1.5')
        self.assertEqual(cell('-5.20'), '-5.20')
        self.assertEqual(cell('Gold Terra = growth'), 'Gold Terra = growth')


@override_settings(BETA_FREE_ACCESS=True, EXPORT_LIMITS=LIMITS)
class GateTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username='reader', email='reader@x.test', password='x' * 16)
        self.user.date_joined = timezone.now() - timedelta(days=30)
        self.user.save(update_fields=['date_joined'])
        self.company = Company.objects.create(name='Example Gold', slug='example-gold', ticker_symbol='EXG',
                                              exchange='tsxv', status='public', approval_status='approved',
                                              is_active=True)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def get(self, path='/api/exports/companies/csv/'):
        return self.client.get(path)

    def test_catalog_is_public(self):
        res = APIClient().get('/api/exports/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.json()['exports']), 10)
        self.assertFalse(res.json()['access']['signed_in'])

    def test_catalog_carries_the_page_help(self):
        exports = {e['key']: e for e in APIClient().get('/api/exports/').json()['exports']}
        self.assertTrue(all(e['covers'] for e in exports.values()), 'every card has a Covers line')
        self.assertIn('Market Cap (USD)', exports['companies']['column_notes'])
        self.assertEqual(exports['metals']['column_notes'], {}, 'notes only for columns the export has')
        view = next(f for f in exports['financings']['filters'] if f['name'] == 'view')
        self.assertTrue(view['help'])
        since = next(f for f in exports['releases']['filters'] if f['name'] == 'since')
        self.assertIn('12 months', since['help'])

    def test_the_briefing_announces_exports_until_they_are_used(self):
        from core.views.dashboard import _announcements

        with mock.patch('core.views.dashboard.today_et', return_value=date(2026, 11, 20)):
            self.assertEqual([a['key'] for a in _announcements(self.user)], ['data_exports'])
            ExportLog.objects.create(user=self.user, export_key='tool:peer-comparison', status='ok')
            self.assertTrue(_announcements(self.user), 'a tool CSV is not the exports page')
            ExportLog.objects.create(user=self.user, export_key='companies', status='ok')
            self.assertEqual(_announcements(self.user), [], 'gone once the member has downloaded a file')
        ExportLog.objects.all().delete()
        with mock.patch('core.views.dashboard.today_et', return_value=date(2026, 12, 5)):
            self.assertEqual(_announcements(self.user), [], 'gone after the 30 days')

    def test_the_snapshot_email_announces_exports_until_they_are_used(self):
        from core.email_service import EmailService

        report = mock.Mock(html='<html><body><p>The week</p></body></html>',
                           week_ending=date(2026, 11, 13))

        def html_sent():
            with mock.patch.object(EmailService, 'is_configured', return_value=True), \
                    mock.patch.object(EmailService, '_send_html', return_value=True) as send, \
                    mock.patch.dict('os.environ', {'OUTREACH_POSTAL_ADDRESS': '1 Test St'}):
                self.assertTrue(EmailService.send_weekly_industry_report(
                    self.user, report, 'https://x.test/r/', 'https://x.test/u/'))
            return send.call_args[0][2]

        with mock.patch('core.views.dashboard.today_et', return_value=date(2026, 11, 13)):
            html = html_sent()
            self.assertIn('Open Data Exports', html)
            self.assertIn('juniorminingintelligence.com/data-exports?utm_source=email', html)
            self.assertLess(html.index('Open Data Exports'), html.index('The week'))
            ExportLog.objects.create(user=self.user, export_key='companies', status='ok')
            self.assertNotIn('Open Data Exports', html_sent(), 'not once the member has downloaded')
        with mock.patch('core.views.dashboard._announcements', side_effect=DatabaseError):
            self.assertIn('The week', html_sent(), 'a failed lookup still sends the report')

    def test_download_needs_an_account(self):
        self.assertEqual(APIClient().get('/api/exports/companies/csv/').status_code, 401)

    def test_download_streams_and_logs(self):
        res = self.get()
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res['Content-Type'], 'text/csv; charset=utf-8')
        text = body(res)
        self.assertTrue(text.startswith(BOM + 'Company,Ticker,Exchange'))
        self.assertIn('Example Gold,EXG,TSX Venture', text)
        log = ExportLog.objects.get()
        self.assertEqual((log.status, log.export_key, log.rows, log.filtered), ('ok', 'companies', 1, False))
        self.assertGreater(log.bytes, 0)
        self.assertIsNotNone(log.finished_at)

    def test_old_company_url_goes_through_the_gate(self):
        res = self.get('/api/companies/export/csv/')
        self.assertEqual(res.status_code, 200)
        body(res)
        self.assertEqual(ExportLog.objects.get().export_key, 'companies')

    def test_bad_filter_is_400(self):
        self.assertEqual(self.get('/api/exports/releases/csv/?since=nope').status_code, 400)

    @mock.patch('core.notifications.mail_recipients_once')
    def test_daily_maximum_refuses_logs_and_alerts(self, mail):
        with override_settings(EXPORT_LIMITS=limits(daily_files=2)):
            for _ in range(2):
                body(self.get())
            res = self.get()
        self.assertEqual(res.status_code, 429)
        self.assertEqual(res.json()['code'], 'export_daily_max')
        self.assertTrue(res.has_header('Retry-After'))
        self.assertEqual(ExportLog.objects.filter(status='capped').count(), 1)
        rules = [c.args[0] for c in mail.call_args_list]
        self.assertIn(f'export-alert:maximum:user:{self.user.pk}', rules)

    def test_burst_throttle(self):
        with override_settings(EXPORT_LIMITS=limits(burst_per_minute=1)):
            body(self.get())
            res = self.get()
        self.assertEqual(res.status_code, 429)
        self.assertEqual(res.json()['code'], 'export_burst')
        self.assertEqual(ExportLog.objects.filter(status='throttled').count(), 1)

    def test_suspension_blocks(self):
        ExportSuspension.objects.create(user=self.user, reason='test')
        res = self.get()
        self.assertEqual(res.status_code, 403)
        self.assertEqual(res.json()['code'], 'exports_suspended')
        self.assertEqual(ExportLog.objects.get().status, 'blocked')

    def test_lapsed_suspension_does_not_block(self):
        ExportSuspension.objects.create(user=self.user, until=timezone.now() - timedelta(minutes=1))
        res = self.get()
        self.assertEqual(res.status_code, 200)
        body(res)

    def test_one_export_at_a_time(self):
        first = self.get()  # not consumed: still holding the lock
        res = self.get()
        self.assertEqual(res.status_code, 429)
        self.assertEqual(res.json()['code'], 'export_busy')
        body(first)
        self.assertEqual(self.get().status_code, 200)

    def test_full_text_budget(self):
        with override_settings(EXPORT_LIMITS=limits(fulltext_daily=0)):
            res = self.get('/api/exports/releases/csv/?full_text=1')
            self.assertEqual(res.status_code, 429)
            self.assertEqual(res.json()['code'], 'export_fulltext_max')
            ok = self.get('/api/exports/releases/csv/')
            self.assertEqual(ok.status_code, 200)
            body(ok)

    def test_staff_are_logged_not_limited(self):
        staff = User.objects.create_user(username='staff', email='s@x.test', password='x' * 16, is_staff=True)
        self.client.force_authenticate(staff)
        with override_settings(EXPORT_LIMITS=limits(daily_files=0)):
            res = self.get()
        self.assertEqual(res.status_code, 200)
        body(res)
        self.assertEqual(ExportLog.objects.get().user, staff)

    def test_tool_ping_counts_and_keeps_the_lock(self):
        held = self.get()  # a server export in flight
        res = self.client.post('/api/exports/ping/', {'tool': 'peer-comparison', 'rows': 12}, format='json')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.get().status_code, 429, 'the ping must not free the export lock')
        body(held)
        self.assertEqual(ExportLog.objects.filter(export_key='tool:peer-comparison', rows=12).count(), 1)
        with override_settings(EXPORT_LIMITS=limits(daily_files=2)):
            refused = self.client.post('/api/exports/ping/', {'tool': 'peer-comparison'}, format='json')
        self.assertEqual(refused.status_code, 429)

    @mock.patch('core.notifications.mail_recipients_once')
    def test_whole_database_alert(self, mail):
        with override_settings(EXPORT_LIMITS=limits(alert_unfiltered_exports_per_day=2)):
            body(self.get('/api/exports/companies/csv/'))
            body(self.get('/api/exports/metals/csv/'))
        self.assertIn(f'export-alert:whole_database:user:{self.user.pk}',
                      [c.args[0] for c in mail.call_args_list])

    @mock.patch('core.notifications.mail_recipients_once')
    def test_new_account_alert(self, mail):
        self.user.date_joined = timezone.now()
        self.user.save(update_fields=['date_joined'])
        with override_settings(EXPORT_LIMITS=limits(alert_new_account_files=2)):
            body(self.get())
            body(self.get('/api/exports/metals/csv/?since=2026-01-01'))
        self.assertIn(f'export-alert:new_account:user:{self.user.pk}',
                      [c.args[0] for c in mail.call_args_list])

    def test_history_shows_refusals_without_the_ip(self):
        body(self.get())
        ExportSuspension.objects.create(user=self.user)
        self.get()
        rows = self.client.get('/api/exports/history/').json()['results']
        self.assertEqual([r['status'] for r in rows], ['blocked', 'ok'])
        self.assertNotIn('ip', rows[0])
        self.assertNotIn('user_agent', rows[0])

    def test_a_late_finish_does_not_free_the_next_exports_lock(self):
        request = RequestFactory().get('/')
        request.user = self.user
        self.assertIsNone(gate.admit(request, 'companies'))
        first = gate.record(request, 'companies')
        gate.hold(first)
        cache.delete(gate.lock_key(self.user))  # the first stream outlived the lock's expiry
        self.assertIsNone(gate.admit(request, 'metals'))
        second = gate.record(request, 'metals')
        gate.hold(second)
        gate.finish(first, status='ok')
        self.assertEqual(cache.get(gate.lock_key(self.user)), second.pk)
        self.assertEqual(gate.admit(request, 'prices').status_code, 429, 'one export at a time still holds')
        gate.finish(second, status='ok')
        self.assertIsNone(cache.get(gate.lock_key(self.user)))

    def test_retries_at_the_maximum_are_told_the_maximum(self):
        with override_settings(EXPORT_LIMITS=limits(daily_files=0, burst_per_minute=2)):
            codes = [self.get().json()['code'] for _ in range(4)]
        self.assertEqual(codes, ['export_daily_max'] * 4)
        self.assertFalse(ExportLog.objects.filter(status='throttled').exists())

    @mock.patch('core.notifications.mail_recipients_once')
    def test_staff_do_not_count_towards_a_shared_ip(self, mail):
        staff = User.objects.create_user(username='owner', email='o@x.test', password='x' * 16, is_superuser=True)
        other = User.objects.create_user(username='reader5', email='r5@x.test', password='x' * 16)
        with override_settings(EXPORT_LIMITS=limits(alert_shared_ip_accounts=3)):
            for u in (staff, other, self.user):
                self.client.force_authenticate(u)
                body(self.get())
        self.assertFalse([c for c in mail.call_args_list if 'shared_ip' in c.args[0]])

    def test_a_large_watchlist_keeps_the_full_text_cap(self):
        second = Company.objects.create(name='Example Gold Two', slug='example-gold-two', ticker_symbol='EXT',
                                        exchange='tsxv', status='public', approval_status='approved',
                                        is_active=True)
        for i, c in enumerate((self.company, second, self.company)):
            NewsRelease.objects.create(company=c, title=f'Release {i}', release_type='financing',
                                       release_date=date(2026, 10, 1 + i), url=f'https://x.test/{i}',
                                       full_text='Body')
        watchlist = Watchlist.objects.create(user=self.user, name='All', is_default=True)
        watchlist.companies.add(self.company, second)
        path = '/api/exports/releases/csv/?full_text=1&watchlist=1&since=*'
        with override_settings(EXPORT_LIMITS=limits(fulltext_max_rows=1)):
            self.assertEqual(len(body(self.get(path)).strip().splitlines()), 4, 'two companies: uncapped')
            with mock.patch('core.data_exports.catalog.MAX_COMPANIES', 1):
                self.assertEqual(len(body(self.get(path)).strip().splitlines()), 2, 'over the cap: one row')

    def test_alerts_are_queued_not_sent_on_the_request(self):
        with mock.patch.object(send_export_alert_task, 'apply_async') as queued, \
                mock.patch('core.notifications.mail_recipients_once') as mail, \
                override_settings(EXPORT_LIMITS=limits(daily_files=0)):
            self.get()
        self.assertEqual(queued.call_args.kwargs['args'][:2], ['maximum', f'user:{self.user.pk}'])
        mail.assert_not_called()


@override_settings(BETA_FREE_ACCESS=True, EXPORT_LIMITS=LIMITS)
class PersonalDataTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username='reader2', email='r2@x.test', password='x' * 16)
        self.company = Company.objects.create(name='Example Silver', slug='example-silver', ticker_symbol='EXS',
                                              exchange='cse', status='public', approval_status='approved',
                                              is_active=True)
        InsiderFiling.objects.create(
            company=self.company, tmx_transaction_id=1, insider_number='999111', insider_name='Jane Q. Insider',
            relationship='Director of Issuer', transaction_date=timezone.localdate(), category='open_market',
            security_designation='Common Shares', amount=Decimal('1000'), unit_price=Decimal('0.5'),
            market_value=Decimal('500'), balance_after=Decimal('123456'))
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_insider_file_has_no_names_numbers_or_holdings(self):
        text = body(self.client.get('/api/exports/insiders/csv/'))
        self.assertIn('Director of Issuer', text)
        self.assertNotIn('Jane Q. Insider', text)
        self.assertNotIn('999111', text)
        self.assertNotIn('123456', text)

    def test_no_export_declares_a_personal_column(self):
        # 'balance after' / 'holding' is the insider's post-trade position;
        # "Balance Sheet Date" is the company's and stays.
        banned = ('biography', 'linkedin', 'email', 'phone', 'insider name', 'balance after', 'holding')
        for export in catalog.EXPORTS:
            for header in export.columns.values():
                for column in header:
                    self.assertFalse(any(b in column.lower() for b in banned), (export.key, column))


@override_settings(BETA_FREE_ACCESS=False, EXPORT_LIMITS=LIMITS)
class StaffExportTests(TestCase):
    """The investment-interest lead list (catalog.STAFF_EXPORTS) and the
    requires_tier refusal's code, both with the beta off."""

    def setUp(self):
        cache.clear()
        self.staff = User.objects.create_user(username='desk', email='desk@x.test', password='x' * 16,
                                              is_staff=True)
        self.reader = User.objects.create_user(username='reader4', email='r4@x.test', password='x' * 16)
        company = Company.objects.create(name='Example Zinc', slug='example-zinc', ticker_symbol='EXZ',
                                         exchange='tsxv', status='public', approval_status='approved',
                                         is_active=True)
        self.financing = Financing.objects.create(company=company, financing_type='private_placement',
                                                  status='open', announced_date=date(2026, 10, 1),
                                                  amount_raised_usd=Decimal('1000000'))
        InvestmentInterest.objects.create(
            user=self.reader, financing=self.financing, company=company, is_accredited_investor=True,
            shares_requested=10000, price_per_share=Decimal('0.25'), investment_amount=Decimal('2500'),
            currency='CAD', contact_email='lead@x.test', contact_phone='555-0100')
        self.client = APIClient()

    def path(self, financing=None):
        return f'/api/exports/investment-interests/csv/?financing={financing or self.financing.pk}'

    def test_staff_get_the_lead_list_logged(self):
        self.client.force_authenticate(self.staff)
        res = self.client.get(self.path())
        self.assertEqual(res.status_code, 200)
        self.assertIn(f'jmi-investment-interests-financing-{self.financing.pk}-', res['Content-Disposition'])
        text = body(res)
        self.assertIn('lead@x.test,555-0100,yes,10000,2500.00,CAD,Pending Review', text)
        self.assertEqual(ExportLog.objects.get().export_key, 'investment-interests')

    def test_what_investors_typed_cannot_run_in_excel(self):
        InvestmentInterest.objects.update(contact_phone='=1+1', contact_email='@evil.test')
        self.client.force_authenticate(self.staff)
        text = body(self.client.get(self.path()))
        self.assertIn("'@evil.test,'=1+1,", text)

    def test_old_url_is_an_alias(self):
        self.client.force_authenticate(self.staff)
        res = self.client.get(f'/api/investment-interest/export/{self.financing.pk}/')
        self.assertEqual(res.status_code, 200)
        self.assertIn('lead@x.test', body(res))
        self.assertEqual(self.client.get('/api/investment-interest/export/999999/').status_code, 404)

    def test_hidden_from_everyone_else(self):
        self.client.force_authenticate(self.reader)
        self.assertEqual(self.client.get(self.path()).json()['code'], 'unknown_export')
        self.assertEqual(self.client.get(f'/api/investment-interest/export/{self.financing.pk}/').status_code, 403)
        keys = [e['key'] for e in APIClient().get('/api/exports/').json()['exports']]
        self.assertNotIn('investment-interests', keys)
        self.assertFalse(ExportLog.objects.exists())

    def test_financing_is_required(self):
        self.client.force_authenticate(self.staff)
        res = self.client.get('/api/exports/investment-interests/csv/')
        self.assertEqual((res.status_code, res.json()['code']), (400, 'bad_filter'))

    def test_tier_refusal_carries_the_code(self):
        self.client.force_authenticate(self.reader)
        res = self.client.get('/api/exports/companies/csv/')
        self.assertEqual(res.status_code, 403)
        self.assertEqual((res.json()['error'], res.json()['code']), ('upgrade_required', 'upgrade_required'))
        self.assertTrue(res.json()['detail'])


@override_settings(BETA_FREE_ACCESS=True, EXPORT_LIMITS=LIMITS)
class AdminDashboardTests(TestCase):
    """The superuser dashboard (core/views/exports_admin.py, data_exports/dashboard.py)."""

    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_user(username='boss', email='boss@x.test', password='x' * 16,
                                              is_superuser=True, is_staff=True)
        self.reader = User.objects.create_user(username='reader3', email='r3@x.test', password='x' * 16)
        self.reader.date_joined = timezone.now() - timedelta(days=30)
        self.reader.save(update_fields=['date_joined'])
        Company.objects.create(name='Example Copper', slug='example-copper', ticker_symbol='EXC',
                               exchange='tsx', status='public', approval_status='approved', is_active=True)
        self.client = APIClient()

    def as_reader_download(self, path='/api/exports/companies/csv/'):
        self.client.force_authenticate(self.reader)
        return self.client.get(path)

    def test_superusers_only(self):
        self.client.force_authenticate(self.reader)
        for path in ('/api/admin/exports/summary/', '/api/admin/exports/logs/'):
            res = self.client.get(path)
            self.assertEqual(res.status_code, 403)
            # `error` for the admin pages that read it, `detail` for DRF clients.
            self.assertEqual(res.json(), {'error': 'Superuser access required.',
                                          'detail': 'Superuser access required.'})
        self.assertEqual(self.client.post('/api/admin/exports/suspensions/', {'user_id': self.reader.pk},
                                          format='json').status_code, 403)

    def test_a_cleared_date_does_not_suspend_forever(self):
        self.client.force_authenticate(self.admin)
        for until in ('', '   ', '2026-13-45T00:00'):
            res = self.client.post('/api/admin/exports/suspensions/',
                                   {'user_id': self.reader.pk, 'until': until}, format='json')
            self.assertEqual(res.status_code, 400, repr(until))
        self.assertFalse(ExportSuspension.objects.exists())
        res = self.client.post('/api/admin/exports/suspensions/',
                               {'user_id': self.reader.pk, 'until': None}, format='json')
        self.assertEqual(res.status_code, 201)
        self.assertIsNone(ExportSuspension.objects.get().until, 'null is "until lifted"')

    def test_a_partial_ip_is_a_400_not_a_500(self):
        body(self.as_reader_download())
        self.client.force_authenticate(self.admin)
        res = self.client.get('/api/admin/exports/logs/?ip=192.168.')
        self.assertEqual(res.status_code, 400)
        self.assertIn('IP', res.json()['error'])
        self.assertEqual(self.client.get('/api/admin/exports/logs/?ip=127.0.0.1').json()['count'], 1)

    def test_the_window_is_cached_and_today_is_not(self):
        body(self.as_reader_download())
        first = dashboard.summary(30)
        body(self.as_reader_download('/api/exports/metals/csv/'))
        second = dashboard.summary(30)
        self.assertEqual(second['totals']['today']['served'], 2, 'today is read fresh')
        self.assertEqual(sum(e['served'] for e in second['exports']), 1, 'the window tables come from the cache')
        self.assertEqual(second['window_cached_at'], first['window_cached_at'])
        cache.clear()
        self.assertEqual(sum(e['served'] for e in dashboard.summary(30)['exports']), 2)

    def test_the_night_the_clocks_go_back_has_two_one_ams(self):
        # 2026-11-01: 01:30 EDT is 05:30 UTC, 01:30 EST is 06:30 UTC.
        for hour in (5, 6):
            log = ExportLog.objects.create(user=self.reader, export_key='companies', status='ok')
            ExportLog.objects.filter(pk=log.pk).update(
                started_at=datetime(2026, 11, 1, hour, 30, tzinfo=dt_timezone.utc))
        hours = dashboard._hourly(datetime(2026, 11, 1, 12, 0, tzinfo=dt_timezone.utc))
        one_ams = [h for h in hours if h['hour'].startswith('2026-11-01T01:00')]
        self.assertEqual([(h['hour'], h['served']) for h in one_ams],
                         [('2026-11-01T01:00-04:00', 1), ('2026-11-01T01:00-05:00', 1)])
        self.assertEqual(len({h['hour'] for h in hours}), 24)

    def test_summary_counts_served_and_refused(self):
        body(self.as_reader_download())
        ExportSuspension.objects.create(user=self.reader)
        self.as_reader_download()
        self.client.force_authenticate(self.admin)
        data = self.client.get('/api/admin/exports/summary/?days=7').json()
        self.assertEqual(data['totals']['today']['served'], 1)
        self.assertEqual(data['totals']['today']['refused'], 1)
        self.assertEqual(len(data['daily']), 7)
        self.assertEqual(len(data['hourly']), 24)
        self.assertEqual(data['exports'][0]['export_key'], 'companies')
        row = next(u for u in data['users'] if u['id'] == self.reader.pk)
        self.assertEqual((row['served'], row['refused'], row['suspended']), (1, 1, True))
        self.assertEqual(len(data['suspensions']), 1)
        self.assertIn('host', data['resources'])

    def test_log_search(self):
        body(self.as_reader_download())
        body(self.as_reader_download('/api/exports/metals/csv/'))
        self.client.force_authenticate(self.admin)
        page = self.client.get('/api/admin/exports/logs/?q=r3@&export=metals').json()
        self.assertEqual(page['count'], 1)
        self.assertEqual(page['results'][0]['export_key'], 'metals')
        self.assertIn('ip', page['results'][0])
        self.assertEqual(self.client.get('/api/admin/exports/logs/?status=blocked').json()['count'], 0)
        self.assertEqual(self.client.get(f'/api/admin/exports/logs/?user={self.reader.pk}').json()['count'], 2)
        self.assertEqual(self.client.get('/api/admin/exports/logs/?since=nope').status_code, 400)

    def test_suspend_and_lift(self):
        self.client.force_authenticate(self.admin)
        until = (timezone.localtime() + timedelta(days=1)).strftime('%Y-%m-%dT%H:%M')
        res = self.client.post('/api/admin/exports/suspensions/',
                               {'user_id': self.reader.pk, 'until': until, 'reason': 'scraping'}, format='json')
        self.assertEqual(res.status_code, 201)
        s = ExportSuspension.objects.get(user=self.reader)
        self.assertEqual((s.reason, s.created_by), ('scraping', self.admin))
        self.assertEqual(self.as_reader_download().status_code, 403)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.delete(f'/api/admin/exports/suspensions/{self.reader.pk}/').status_code, 204)
        self.assertEqual(self.as_reader_download().status_code, 200)

    def test_cannot_suspend_staff_or_the_past(self):
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.post('/api/admin/exports/suspensions/', {'user_id': self.admin.pk},
                                          format='json').status_code, 400)
        self.assertEqual(self.client.post('/api/admin/exports/suspensions/',
                                          {'user_id': self.reader.pk, 'until': '2020-01-01T00:00'},
                                          format='json').status_code, 400)

    def test_flags_shared_ip_and_hammering(self):
        from core.data_exports.dashboard import flags

        others = [User.objects.create_user(username=f'o{i}', email=f'o{i}@x.test', password='x' * 16)
                  for i in range(2)]
        for u in [self.reader, *others]:
            ExportLog.objects.create(user=u, export_key='companies', status='ok', ip='203.0.113.9')
        for _ in range(3):
            ExportLog.objects.create(user=self.reader, export_key='companies', status='throttled')
        rows = {f['rule']: f for f in flags()}
        self.assertEqual(len(rows['shared_ip']['users']), 3)
        self.assertEqual(rows['shared_ip']['ip'], '203.0.113.9')
        self.assertEqual(rows['hammering']['users'][0]['id'], self.reader.pk)

    def test_duration_covers_the_build(self):
        import dataclasses
        import time

        def slow_build(values, user):
            time.sleep(0.2)
            return ['A'], iter([[1]])

        slow = dataclasses.replace(catalog.BY_KEY['companies'], build=slow_build)
        with mock.patch.dict(catalog.BY_KEY, {'companies': slow}):
            body(self.as_reader_download())
        # Well under the 200 ms slept: Windows' monotonic clock ticks every ~15.6 ms
        # (a run measured 187). Without the build counted it reads ~0.
        self.assertGreaterEqual(ExportLog.objects.get().duration_ms, 150)


@override_settings(BETA_FREE_ACCESS=True, EXPORT_LIMITS=LIMITS)
class BuilderRuleTests(TestCase):
    """Columns that must follow the rule the rest of the site uses (second
    review, docs/DATA_EXPORTS.md §5.8)."""

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username='reader5', email='r5@x.test', password='x' * 16)
        self.company = Company.objects.create(name='Example Copper', slug='example-copper', ticker_symbol='EXC',
                                              exchange='tsxv', status='public', approval_status='approved',
                                              is_active=True)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def snapshot(self):
        return csv_rows(self.client.get('/api/exports/companies/csv/'))[0]

    def test_warrant_coverage_comes_from_the_first_units_structure(self):
        f = Financing.objects.create(company=self.company, financing_type='private_placement', status='open',
                                     announced_date=today_et() - timedelta(days=10),
                                     amount_raised_usd=Decimal('2000000'))
        FinancingStructure.objects.create(financing=f, kind='wc_shares', amount=Decimal('1000000'),
                                          price=Decimal('0.10'), securities_count=10_000_000, sort_order=0)
        FinancingStructure.objects.create(financing=f, kind='ft_units', amount=Decimal('1000000'),
                                          price=Decimal('0.12'), securities_count=8_333_333,
                                          warrants_per_unit=Decimal('0.5'), warrant_strike_price=Decimal('0.20'),
                                          warrant_expiry_date=date(2028, 11, 1), sort_order=1)
        f.sync_legacy_columns()
        row = csv_rows(self.client.get('/api/exports/financings/csv/'))[0]
        self.assertEqual(row['Warrants'], 'yes')
        self.assertEqual(Decimal(row['Warrants Per Unit']), Decimal('0.5'))
        self.assertEqual(Decimal(row['Warrant Strike']), Decimal('0.20'))
        self.assertEqual(row['Warrant Expiry'], '2028-11-01')
        # Both classes counted, not the first structure's 10,000,000 alone.
        self.assertEqual(int(row['Securities']), 18_333_333)

    def test_closed_to_date_for_a_round_closed_in_one_piece(self):
        announced = today_et() - timedelta(days=40)
        whole = Financing.objects.create(company=self.company, financing_type='private_placement',
                                         status='closed', is_closed=True, announced_date=announced,
                                         amount_raised_usd=Decimal('1500000'))
        tranches = Financing.objects.create(company=self.company, financing_type='private_placement',
                                            status='closing', is_closed=False,
                                            announced_date=announced - timedelta(days=1),
                                            amount_raised_usd=Decimal('3000000'),
                                            amount_closed_to_date=Decimal('1200000'))
        still_open = Financing.objects.create(company=self.company, financing_type='private_placement',
                                              status='announced', is_closed=False,
                                              announced_date=announced - timedelta(days=2),
                                              amount_raised_usd=Decimal('900000'))
        closed_col = f'Closed To Date {catalog.ROUND_CURRENCY}'
        by_amount = {Decimal(row[f'Amount {catalog.ROUND_CURRENCY}']): row[closed_col]
                     for row in csv_rows(self.client.get('/api/exports/financings/csv/'))}
        self.assertEqual(Decimal(by_amount[whole.amount_raised_usd]), Decimal('1500000'))
        self.assertEqual(Decimal(by_amount[tranches.amount_raised_usd]), Decimal('1200000'))
        self.assertEqual(by_amount[still_open.amount_raised_usd], '')

    def test_snapshot_skips_a_close_stamped_on_a_tsx_holiday(self):
        today = today_et()
        holiday = max(d for y in (today.year - 1, today.year) for d in tsx_holidays(y) if d < today)
        before = prev_trading_day(holiday)
        StockPrice.objects.create(company=self.company, date=before, close_price=Decimal('1.00'))
        StockPrice.objects.create(company=self.company, date=holiday, close_price=Decimal('2.00'))
        row = self.snapshot()
        self.assertEqual(Decimal(row['Last Close']), Decimal('1.00'))
        self.assertEqual(row['Close Date'], before.isoformat())

    def test_snapshot_balance_sheet_follows_the_profile_rule(self):
        def statement(n, period_end, cash, with_section):
            fd = FinancialDocument.objects.create(
                company=self.company, doc_kind='interim_fs', period_end=period_end, status='processed',
                source_url=f'https://x.test/{n}.pdf', canonical_url=f'https://x.test/{n}.pdf',
                statement_metrics={'cash': cash, 'working_capital': cash})
            if with_section:
                FinancialDocumentSection.objects.create(financial_document=fd, section_type='balance_sheet',
                                                        first_chunk_index=0, last_chunk_index=1)

        # Newer and with figures, but no balance-sheet section: the profile
        # never considers it, so neither may the snapshot.
        statement(1, date(2026, 9, 30), 999, with_section=False)
        statement(2, date(2026, 6, 30), 111, with_section=True)
        row = self.snapshot()
        self.assertEqual((row['Cash'], row['Balance Sheet Date']), ('111', '2026-06-30'))

    def test_last_verified_is_the_toronto_day(self):
        CompanyPerson.objects.create(
            company=self.company, full_name='Ann Example', role_type='executive', title='CEO', is_current=True,
            last_seen_at=timezone.now(),
            # 02:30 UTC on the 5th is 21:30 ET on the 4th.
            last_verified_at=datetime(2026, 11, 5, 2, 30, tzinfo=dt_timezone.utc))
        row = csv_rows(self.client.get('/api/exports/management/csv/'))[0]
        self.assertEqual(row['Last Verified'], '2026-11-04')

    def test_snapshot_names_the_us_symbol_in_its_last_columns(self):
        from core.data_exports import catalog
        self.assertEqual(catalog.COMPANY_HEADER[-2:], ['US Symbol', 'US Market'])
        self.assertEqual((self.snapshot()['US Symbol'], self.snapshot()['US Market']), ('', ''))
        Company.objects.filter(id=self.company.id).update(us_symbol='EXMPF', us_market='otcqb')
        row = self.snapshot()
        self.assertEqual((row['US Symbol'], row['US Market']), ('EXMPF', 'OTCQB'))

    def test_snapshot_screen_still_applies(self):
        Company.objects.create(name='Example Tin', slug='example-tin', ticker_symbol='EXT', exchange='tsxv',
                               status='public', approval_status='approved', is_active=True,
                               market_cap_usd=Decimal('50000000'))
        rows = csv_rows(self.client.get('/api/exports/companies/csv/?mcap_min=10'))
        self.assertEqual([r['Company'] for r in rows], ['Example Tin'])


@override_settings(BETA_FREE_ACCESS=True, EXPORT_LIMITS=LIMITS)
class ExportLifecycleTests(TestCase):
    """A row is 'running' until it settles; what happens when it never does,
    when the row cannot be written, and the countdown across DST."""

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username='reader6', email='r6@x.test', password='x' * 16)
        self.user.date_joined = timezone.now() - timedelta(days=30)
        self.user.save(update_fields=['date_joined'])
        Company.objects.create(name='Example Nickel', slug='example-nickel', ticker_symbol='EXN', exchange='tsxv',
                               status='public', approval_status='approved', is_active=True)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def get(self):
        return self.client.get('/api/exports/companies/csv/')

    def test_running_until_the_stream_settles_and_counted_meanwhile(self):
        res = self.get()
        log = ExportLog.objects.get()
        self.assertEqual(log.status, 'running')
        self.assertIsNone(log.finished_at)
        self.assertEqual(gate.usage(self.user)['today'], 1)
        self.assertEqual(self.client.get('/api/exports/history/').json()['results'][0]['detail'], '')
        body(res)
        log.refresh_from_db()
        self.assertEqual(log.status, 'ok')
        self.assertIsNotNone(log.finished_at)

    def test_a_row_left_running_is_closed_and_stops_counting(self):
        body(self.get())
        ExportLog.objects.update(status='running', finished_at=None)  # its worker died mid-stream
        self.assertEqual(gate.settle_stale(), 0, 'an hour has not passed')
        later = timezone.now() + timedelta(seconds=gate.STALE_SECONDS + 60)
        self.assertEqual(gate.settle_stale(later), 1)
        log = ExportLog.objects.get()
        self.assertEqual((log.status, log.detail), ('error', gate.STALE_DETAIL))
        self.assertEqual(gate.usage(self.user)['today'], 0)

    def test_dashboard_lists_running_exports_as_live(self):
        res = self.get()
        self.assertEqual([r['export_key'] for r in dashboard.summary(30)['live']], ['companies'])
        body(res)
        self.assertEqual(dashboard.summary(30)['live'], [])

    def test_members_see_a_plain_sentence_for_an_error(self):
        ExportLog.objects.create(user=self.user, export_key='companies', status='error',
                                 detail="OperationalError('server closed the connection unexpectedly')",
                                 finished_at=timezone.now())
        row = self.client.get('/api/exports/history/').json()['results'][0]
        self.assertEqual((row['status'], row['detail']), ('error', ERROR_DETAIL))

    def test_a_failed_log_write_gives_the_lock_back(self):
        with mock.patch.object(gate, 'record', side_effect=DatabaseError('database went away')):
            with self.assertRaises(DatabaseError):
                self.get()
        self.assertIsNone(cache.get(gate.lock_key(self.user)))
        self.assertEqual(self.get().status_code, 200, 'the next export is not refused as busy')

    def test_seconds_until_midnight_across_the_clock_changes(self):
        # 00:30 EDT on 2026-11-01, the night the clocks go back: 24.5 real hours.
        fall = datetime(2026, 11, 1, 4, 30, tzinfo=dt_timezone.utc)
        self.assertEqual(gate._seconds_until(gate.day_start(fall) + timedelta(days=1), fall), 88200)
        # 00:30 EST on 2027-03-14, the night they go forward: 22.5 real hours.
        spring = datetime(2027, 3, 14, 5, 30, tzinfo=dt_timezone.utc)
        self.assertEqual(gate._seconds_until(gate.day_start(spring) + timedelta(days=1), spring), 81000)
