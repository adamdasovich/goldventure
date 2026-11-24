"""Socrates' cost ledger, the web-tool governor, the budget alerts, the
admin endpoints and the check against Anthropic's bill (2026-11-07)."""

import os
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'costs'}}


def usage(fresh=0, w5=0, w1=0, read=0, out=0, searches=0, fetches=0, split=True):
    u = SimpleNamespace(input_tokens=fresh, cache_creation_input_tokens=w5 + w1, cache_read_input_tokens=read,
                        output_tokens=out,
                        server_tool_use=SimpleNamespace(web_search_requests=searches, web_fetch_requests=fetches))
    if split:
        u.cache_creation = SimpleNamespace(ephemeral_5m_input_tokens=w5, ephemeral_1h_input_tokens=w1)
    return u


def spend(cost, web=True, when=None, **kw):
    from core.models import SocratesSpend
    row = SocratesSpend.objects.create(cost_usd=Decimal(str(cost)), web_used=web, model='claude-sonnet-5', **kw)
    if when is not None:
        SocratesSpend.objects.filter(pk=row.pk).update(created_at=when)
    return row


class SpendMeterTests(SimpleTestCase):
    def test_prices_every_token_kind_and_the_searches(self):
        from core.socrates_costs import SpendMeter
        m = SpendMeter()
        m.add(usage(fresh=1_000_000, w5=1_000_000, read=1_000_000, out=1_000_000, searches=2, fetches=1))
        m.add(usage(w1=1_000_000))
        tokens, search, priced = m.cost('claude-sonnet-5')
        # $2 fresh + $2.50 5-minute write + $4 1-hour write + $0.20 read + $10 output
        self.assertEqual(tokens, Decimal('18.700000'))
        self.assertEqual(search, Decimal('0.020000'))
        self.assertTrue(priced)
        self.assertEqual((m.calls, m.web_searches, m.web_fetches), (2, 2, 1))
        self.assertEqual(m.prompt_tokens, 4_000_000)

    def test_unsplit_writes_are_five_minute_writes_and_an_unknown_model_is_not_guessed(self):
        from core.socrates_costs import SpendMeter
        m = SpendMeter()
        m.add(usage(w5=400, split=False))
        self.assertEqual((m.cache_write_5m_tokens, m.cache_write_1h_tokens), (400, 0))
        tokens, _, priced = m.cost('claude-unknown-9')
        self.assertEqual((tokens, priced), (Decimal(0), False))

    def test_a_mock_or_missing_usage_adds_nothing_but_the_call(self):
        from core.socrates_costs import SpendMeter
        m = SpendMeter()
        m.add(None)
        m.add(mock.MagicMock())
        self.assertEqual((m.calls, m.prompt_tokens, m.output_tokens), (1, 0, 0))


class WebPolicyTests(TestCase):
    def setUp(self):
        from core.models import SocratesCostSettings
        self.cfg = SocratesCostSettings.load()
        User = get_user_model()
        self.reader = User.objects.create_user(username='r', email='r@x.test', password='x' * 16)
        self.staff = User.objects.create_user(username='s', email='s@x.test', password='x' * 16, is_staff=True)

    def policy(self, user=None):
        from core.socrates_costs import web_policy
        return web_policy(user or self.reader)

    def save(self, **kw):
        for k, v in kw.items():
            setattr(self.cfg, k, v)
        self.cfg.save()

    def test_defaults_give_everyone_three_and_three(self):
        p = self.policy()
        self.assertEqual((p.level, p.searches, p.fetches, p.enabled), ('full', 3, 3, True))

    def test_access_off_staff_and_paid(self):
        self.save(web_access='off')
        self.assertFalse(self.policy().enabled)
        self.save(web_access='staff')
        self.assertFalse(self.policy().enabled)
        self.assertTrue(self.policy(self.staff).enabled)
        self.save(web_access='paid')
        with override_settings(BETA_FREE_ACCESS=True):
            self.assertFalse(self.policy().enabled)  # beta Prospector is not paying
            self.assertTrue(self.policy(self.staff).enabled)

    def test_step_down_then_off_on_the_daily_budget(self):
        self.save(daily_budget_usd=Decimal('1.00'), monthly_budget_usd=Decimal('40'))
        spend('0.85')
        spend('5.00', web=False)  # an answer without the web does not count
        p = self.policy()
        self.assertEqual((p.level, p.searches, p.fetches), ('reduced', 1, 1))
        spend('0.20')
        p = self.policy()
        self.assertEqual(p.level, 'off')
        self.assertIn('midnight', p.reason)

    def test_monthly_budget_counts_earlier_days_of_the_month(self):
        from core.socrates_costs import period_starts
        day, month = period_starts()
        if day == month:
            self.skipTest('first day of the month: no earlier day to put spend on')
        self.save(daily_budget_usd=Decimal('5'), monthly_budget_usd=Decimal('10'))
        spend('10.00', when=month + timedelta(hours=1))
        p = self.policy()
        self.assertEqual(p.level, 'off')
        self.assertIn('1st', p.reason)

    def test_fails_closed_when_the_controls_cannot_be_read(self):
        with mock.patch('core.models.SocratesCostSettings.load', side_effect=RuntimeError('db down')):
            p = self.policy()
        self.assertFalse(p.enabled)


class ClientWiringTests(TestCase):
    def make_client(self, on=True):
        from claude_integration.client_optimized import OptimizedClaudeClient
        with mock.patch.dict(os.environ, {'SOCRATES_WEB_TOOLS': '1' if on else '0'}):
            c = OptimizedClaudeClient()
        c.client = mock.MagicMock()
        return c

    def web_tools(self, c):
        return {t['name']: t.get('max_uses') for t in c._get_chat_tools() if t['name'] in ('web_search', 'web_fetch')}

    def test_the_tools_carry_the_governors_allowance(self):
        from core.models import SocratesCostSettings
        self.assertEqual(self.web_tools(self.make_client()), {'web_search': 3, 'web_fetch': 3})
        SocratesCostSettings.objects.filter(pk=1).update(max_searches=2, max_fetches=0)
        self.assertEqual(self.web_tools(self.make_client()), {'web_search': 2})
        text = self.make_client()._system_text('S')  # the prompt names only the tool it sent
        self.assertIn('web_search reaches', text)
        self.assertNotIn('web_fetch', text)
        SocratesCostSettings.objects.filter(pk=1).update(web_access='off')
        c = self.make_client()
        self.assertEqual((self.web_tools(c), c.web_tools, c._system_text('S')), ({}, False, 'S'))

    def test_the_master_switch_skips_the_governor(self):
        with mock.patch('core.socrates_costs.web_policy') as policy:
            c = self.make_client(on=False)
        policy.assert_not_called()
        self.assertFalse(c.web_tools)

    def test_an_answer_writes_its_cost_row(self):
        from core.models import SocratesSpend
        c = self.make_client(on=False)
        c.client.messages.create.return_value = SimpleNamespace(
            stop_reason='end_turn', content=[SimpleNamespace(type='text', text='Answer.')],
            usage=usage(fresh=1000, w5=2000, read=13000, out=500, searches=2, fetches=1))
        c.chat('What did Gold Corp announce?', system_prompt='S', turn_context='')
        row = SocratesSpend.objects.get()
        self.assertEqual((row.outcome, row.calls, row.question), ('ok', 1, 'What did Gold Corp announce?'))
        self.assertEqual((row.uncached_input_tokens, row.cache_write_5m_tokens, row.cache_read_tokens,
                          row.output_tokens), (1000, 2000, 13000, 500))
        # 1000 x $2 + 2000 x $2.50 + 13000 x $0.20 + 500 x $10 per million, plus 2 searches
        self.assertEqual(row.token_cost_usd, Decimal('0.014600'))
        self.assertEqual(row.cost_usd, Decimal('0.034600'))
        self.assertTrue(row.web_used)
        self.assertEqual(row.web_level, 'off')

    def test_a_failure_after_a_billed_call_is_recorded_and_one_before_it_is_not(self):
        from core.models import SocratesSpend
        c = self.make_client(on=False)
        first = SimpleNamespace(stop_reason='tool_use', usage=usage(fresh=100, out=10), content=[
            SimpleNamespace(type='tool_use', id='t1', name='glossary_search', input={'term': 'PEA'})])
        c.client.messages.create.side_effect = [first, RuntimeError('overloaded')]
        with mock.patch.object(c, '_route_tool_call', return_value={'results': []}):
            with self.assertRaises(RuntimeError):
                c.chat('q', system_prompt='S', turn_context='')
        row = SocratesSpend.objects.get()
        self.assertEqual((row.outcome, row.calls, row.tools_called), ('error', 1, ['glossary_search']))
        c.client.messages.create.side_effect = RuntimeError('refused')
        with self.assertRaises(RuntimeError):
            c.chat('q', system_prompt='S', turn_context='')
        self.assertEqual(SocratesSpend.objects.count(), 1)

    def test_a_reader_who_leaves_mid_stream_is_still_billed(self):
        from core.models import SocratesSpend
        c = self.make_client(on=False)

        class _Stream:
            current_message_snapshot = SimpleNamespace(usage=usage(fresh=5000, out=40))

            def __iter__(self):
                return iter([SimpleNamespace(type='text', text=w) for w in ('Gold ', 'Corp ', 'closed it.')])

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        c.client.messages.stream.return_value = _Stream()
        gen = c.chat_stream('q', system_prompt='S', turn_context='')
        next(gen)
        gen.close()
        row = SocratesSpend.objects.get()
        self.assertEqual((row.outcome, row.uncached_input_tokens, row.output_tokens), ('closed', 5000, 40))

    def test_the_saturday_re_ask_is_labelled(self):
        from claude_integration.client_optimized import OptimizedClaudeClient
        from core.tasks_socrates import RECURRING_CLIENT_OPTIONS
        self.assertEqual(OptimizedClaudeClient(**RECURRING_CLIENT_OPTIONS).source, 'recurring')


@override_settings(CACHES=LOCMEM)
class BudgetAlertTests(TestCase):
    def setUp(self):
        from core.models import SocratesCostSettings
        cache.clear()
        cfg = SocratesCostSettings.load()
        cfg.daily_budget_usd, cfg.monthly_budget_usd = Decimal('1.00'), Decimal('40')
        cfg.save()

    def run_alerts(self):
        from core.socrates_costs import check_budget_alerts
        with mock.patch('core.socrates_quality.report_recipients', return_value=['owner@x.test']), \
                mock.patch('core.notifications._deliver') as deliver:
            sent = check_budget_alerts()
        return sent, [c.args[0] for c in deliver.call_args_list]

    def test_each_crossing_mails_once(self):
        spend('0.50')
        self.assertEqual(self.run_alerts(), ([], []))
        spend('0.35')
        sent, subjects = self.run_alerts()
        self.assertEqual(len(sent), 1)
        self.assertIn('80% of the daily budget', subjects[0])
        self.assertEqual(self.run_alerts(), ([], []))  # already told
        spend('0.20')
        sent, subjects = self.run_alerts()
        self.assertIn('off until midnight', subjects[0])

    def test_a_jump_past_both_thresholds_sends_only_the_100_mail(self):
        spend('1.50')
        sent, subjects = self.run_alerts()
        self.assertEqual(len(subjects), 1)
        self.assertIn('used up', subjects[0])
        self.assertEqual(self.run_alerts(), ([], []))

    def test_recording_a_web_answer_runs_the_check(self):
        from core.socrates_costs import SpendMeter, record_answer
        m = SpendMeter()
        m.add(usage(out=100_000, searches=1))  # $1.00 + $0.01
        with mock.patch('core.socrates_costs.check_budget_alerts') as check:
            record_answer(user=None, tier='', source='chat', company_id=None, question='q',
                          model='claude-sonnet-5', meter=m, web_level='full', outcome='ok',
                          duration_ms=10, tools_called=['web_search'])
        check.assert_called_once()


@override_settings(CACHES=LOCMEM, ANTHROPIC_ADMIN_API_KEY='')
class AdminEndpointTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_superuser(username='adm', email='adm@x.test', password='x' * 16)
        self.api = APIClient()
        self.api.force_authenticate(self.admin)

    def test_superusers_only(self):
        api = APIClient()
        api.force_authenticate(get_user_model().objects.create_user(
            username='u', email='u@x.test', password='x' * 16, is_staff=True))
        self.assertEqual(api.get('/api/admin/socrates-costs/').status_code, 403)

    def test_the_board(self):
        spend('0.40', web_searches=2, question='Why the halt?')
        spend('0.05', web=False)
        body = self.api.get('/api/admin/socrates-costs/').json()
        self.assertEqual(body['summary']['today']['answers'], 2)
        self.assertAlmostEqual(body['summary']['today']['web_cost'], 0.40)
        self.assertEqual(body['summary']['most_expensive'][0]['question'], 'Why the halt?')
        self.assertEqual(body['settings']['web_access'], 'everyone')
        self.assertFalse(body['anthropic']['available'])
        self.assertIn('ANTHROPIC_ADMIN_API_KEY', body['anthropic']['reason'])

    def test_settings_save_and_validate(self):
        from core.models import SocratesCostSettings
        ok = self.api.patch('/api/admin/socrates-costs/settings/',
                            {'web_access': 'staff', 'daily_budget_usd': '2.5', 'max_searches': 1,
                             'reduced_searches': 1}, format='json')
        self.assertEqual(ok.status_code, 200)
        cfg = SocratesCostSettings.load()
        self.assertEqual((cfg.web_access, cfg.daily_budget_usd, cfg.updated_by_id),
                         ('staff', Decimal('2.50'), self.admin.id))
        bad = self.api.patch('/api/admin/socrates-costs/settings/',
                             {'web_access': 'all', 'max_fetches': 9, 'reduced_searches': 2,
                              'daily_budget_usd': '50', 'monthly_budget_usd': '20'}, format='json')
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(set(bad.json()['errors']), {'web_access', 'max_fetches'})
        bad = self.api.patch('/api/admin/socrates-costs/settings/',
                             {'reduced_searches': 2, 'daily_budget_usd': '50', 'monthly_budget_usd': '20'},
                             format='json')
        self.assertEqual(set(bad.json()['errors']), {'reduced_searches', 'daily_budget_usd'})
        self.assertEqual(SocratesCostSettings.load().web_access, 'staff')


def _cost_row(day, model, cost_type, cents):
    return {'starting_at': f'{day}T00:00:00Z', 'ending_at': f'{day}T23:59:59Z',
            'group': {'model': model, 'cost_type': cost_type},
            'cost': {'currency': 'USD', 'amount': f'{cents:.6f}', 'list_amount': f'{cents:.6f}', 'requests': None}}


@override_settings(CACHES=LOCMEM, ANTHROPIC_ADMIN_API_KEY='sk-ant-admin01-test')
class ReconcileTests(TestCase):
    NOW = datetime(2026, 11, 12, 15, 0, tzinfo=dt_timezone.utc)

    def setUp(self):
        cache.clear()

    def response(self, body):
        return mock.Mock(status_code=200, json=mock.Mock(return_value=body))

    def test_compares_complete_days_after_the_first_partial_one(self):
        from core.anthropic_usage import reconcile
        # Ledger from Nov 7 (partial, skipped), Nov 8 and Nov 9.
        spend('9.99', when=datetime(2026, 11, 7, 20, 0, tzinfo=dt_timezone.utc))
        spend('1.00', when=datetime(2026, 11, 8, 12, 0, tzinfo=dt_timezone.utc))
        spend('2.10', when=datetime(2026, 11, 9, 12, 0, tzinfo=dt_timezone.utc))
        page1 = {'data': [_cost_row('2026-11-07', 'claude-sonnet-5', 'tokens', 900),
                          _cost_row('2026-11-08', 'claude-sonnet-5', 'tokens', 90),
                          _cost_row('2026-11-08', 'claude-sonnet-5', 'web_search', 10)],
                 'has_more': True, 'next_page': 'p2', 'data_refreshed_at': '2026-11-11T02:00:00Z'}
        page2 = {'data': [_cost_row('2026-11-09', 'claude-sonnet-5', 'tokens', 200),
                          _cost_row('2026-11-09', 'claude-haiku-5-5', 'tokens', 5000),
                          _cost_row('2026-11-11', 'claude-sonnet-5', 'tokens', 300)],
                 'has_more': False, 'next_page': None, 'data_refreshed_at': '2026-11-11T02:00:00Z'}
        with mock.patch('core.anthropic_usage.requests.get',
                        side_effect=[self.response(page1), self.response(page2)]) as get:
            out = reconcile(now=self.NOW)
            again = reconcile(now=self.NOW)
        self.assertEqual(get.call_count, 2)  # two pages once; the second read is cached
        headers = get.call_args_list[0].kwargs['headers']
        self.assertEqual(headers['anthropic-beta'], 'analytics-usage-cost-2026-08-24')
        self.assertEqual(headers['x-api-key'], 'sk-ant-admin01-test')
        self.assertIn(('page', 'p2'), get.call_args_list[1].kwargs['params'])
        # Nov 7 is the ledger's partial first day; Nov 11 is not complete at refresh time.
        self.assertEqual([c['date'] for c in out['compared']], ['2026-11-08', '2026-11-09'])
        self.assertEqual((out['anthropic_socrates'], out['ledger_socrates']), (3.0, 3.1))
        self.assertEqual(out['difference_pct'], 3.3)
        self.assertEqual(out['compared'][0]['anthropic_web_search'], 0.1)
        self.assertEqual(out['org_30d'], 65.0)
        self.assertEqual(out['by_model'][0]['model'], 'claude-haiku-5-5')
        self.assertEqual(again['compared'], out['compared'])

    def test_an_api_error_is_reported_not_raised(self):
        from core.anthropic_usage import reconcile
        err = mock.Mock(status_code=401, json=mock.Mock(return_value={'error': {'message': 'invalid x-api-key'}}))
        with mock.patch('core.anthropic_usage.requests.get', return_value=err):
            out = reconcile(now=self.NOW)
        self.assertFalse(out['available'])
        self.assertIn('401', out['error'])
        self.assertIn('invalid x-api-key', out['error'])


@override_settings(CACHES=LOCMEM, ANTHROPIC_ADMIN_API_KEY='')
class MondayMailTests(TestCase):
    def test_the_report_carries_the_cost_section(self):
        from core.socrates_quality import quality_stats, render_report
        spend('0.30', web_searches=1)
        text = render_report(quality_stats(days=7))
        self.assertIn('Cost (USD', text)
        self.assertIn('Last 7 days: $0.30 over 1 answers', text)
        self.assertIn("Anthropic's bill: not checked", text)
