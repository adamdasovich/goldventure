"""Tests for core.reports.ga4: the request the weekly report sends GA4 and
how the rows it gets back become attention rows.

    ./venv/bin/python manage.py test core.tests_ga4 --noinput

The GA4 client and the service-account loader are mocked, so no test reaches
Google; the request itself is the library's real proto, which is the point:
a misspelt field or a filter GA4 would refuse fails here instead of inside
the module's broad except, where it reads as "no traffic". SimpleTestCase
with Company.objects mocked, so no test database is created. Skipped where
google-analytics-data is not installed (the local Windows venv).
"""
import os
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from core.models import Company
from core.reports import ga4

try:
    from google.analytics.data_v1beta.types import Filter
    HAVE_GA4 = True
except ImportError:
    HAVE_GA4 = False


GA4_ENV = {'GA4_PROPERTY_ID': '123', 'GA4_CREDENTIALS_PATH': '/nonexistent.json'}


def _row(path, views, engaged=1):
    return SimpleNamespace(
        dimension_values=[SimpleNamespace(value=path)],
        metric_values=[SimpleNamespace(value=str(views)), SimpleNamespace(value=str(engaged))],
    )


def _company(cid, name, ticker):
    return SimpleNamespace(id=cid, name=name, ticker_symbol=ticker)


@unittest.skipUnless(HAVE_GA4, 'google-analytics-data not installed')
@patch.dict(os.environ, GA4_ENV)
class FetchTopCompanyPageviewsTests(SimpleTestCase):

    def _fetch(self, rows=(), companies=(), run_report=None):
        client = MagicMock()
        if run_report is not None:
            client.run_report.side_effect = run_report
        else:
            client.run_report.return_value = SimpleNamespace(rows=list(rows))
        manager = MagicMock()
        manager.filter.return_value = list(companies)
        with patch('google.oauth2.service_account.Credentials.from_service_account_file'), \
                patch('google.analytics.data_v1beta.BetaAnalyticsDataClient', return_value=client), \
                patch.object(Company, 'objects', manager):
            out = ga4.fetch_top_company_pageviews(date(2026, 10, 27), date(2026, 11, 2), top_n=5)
        return out, client, manager

    def test_request_matches_profiles_only_and_excludes_countries(self):
        _, client, _ = self._fetch()
        client.run_report.assert_called_once()
        request = client.run_report.call_args.args[0]
        path, country = request.dimension_filter.and_group.expressions
        self.assertEqual(path.filter.field_name, 'pagePath')
        self.assertEqual(path.filter.string_filter.match_type,
                         Filter.StringFilter.MatchType.FULL_REGEXP)
        self.assertEqual(path.filter.string_filter.value, ga4.COMPANY_PATH_GA4_REGEX)
        self.assertEqual(country.not_expression.filter.field_name, 'country')
        self.assertEqual(list(country.not_expression.filter.in_list_filter.values),
                         list(ga4.EXCLUDED_COUNTRIES))
        self.assertEqual([m.name for m in request.metrics], ['screenPageViews', 'engagedSessions'])
        self.assertEqual(request.order_bys[0].metric.metric_name, 'engagedSessions')
        self.assertTrue(request.order_bys[0].desc)
        self.assertGreater(request.limit, 1000)

    def test_empty_exclusion_sends_the_path_filter_alone(self):
        with patch.object(ga4, 'EXCLUDED_COUNTRIES', ()):
            _, client, _ = self._fetch()
        request = client.run_report.call_args.args[0]
        self.assertNotIn('and_group', request.dimension_filter)
        self.assertEqual(request.dimension_filter.filter.field_name, 'pagePath')

    def test_slug_variants_aggregate_and_unlisted_companies_drop(self):
        rows = [
            _row('/companies/5-alpha-gold', 3),
            _row('/companies/5', 2),
            _row('/companies/7-beta/', 1),
            _row('/companies/9-deactivated', 4),
            _row('/companies/5-alpha-gold/news', 8),
        ]
        out, _, manager = self._fetch(
            rows, companies=[_company(5, 'Alpha Gold', 'ALP'), _company(7, 'Beta', 'BET')],
        )
        kwargs = manager.filter.call_args.kwargs
        self.assertEqual(set(kwargs['id__in']), {5, 7, 9})
        self.assertIs(kwargs['is_active'], True)
        self.assertIs(kwargs['is_deleted'], False)
        self.assertEqual(out, [
            {'company_id': 5, 'company_name': 'Alpha Gold', 'ticker': 'ALP', 'pageviews': 5,
             'engaged_sessions': 2},
            {'company_id': 7, 'company_name': 'Beta', 'ticker': 'BET', 'pageviews': 1,
             'engaged_sessions': 1},
        ])

    def test_ranked_by_engaged_sessions_and_unengaged_profiles_drop(self):
        rows = [
            _row('/companies/5-farmed', 40, engaged=0),
            _row('/companies/7-read', 2, engaged=2),
            _row('/companies/8-skimmed', 6, engaged=1),
        ]
        out, _, manager = self._fetch(
            rows, companies=[_company(7, 'Read', 'RD'), _company(8, 'Skimmed', 'SK')],
        )
        self.assertEqual(set(manager.filter.call_args.kwargs['id__in']), {7, 8})
        self.assertEqual([(r['company_id'], r['engaged_sessions'], r['pageviews']) for r in out],
                         [(7, 2, 2), (8, 1, 6)])

    def test_api_error_returns_empty_logs_and_alerts(self):
        with self.assertLogs('core.reports.ga4', level='ERROR'), \
                patch.object(ga4, '_alert_failure') as alert:
            out, _, _ = self._fetch(run_report=RuntimeError('INVALID_ARGUMENT'))
        self.assertEqual(out, [])
        alert.assert_called_once()
        self.assertIn('INVALID_ARGUMENT', alert.call_args.args[0])

    def test_no_rows_is_not_an_alert(self):
        with patch.object(ga4, '_alert_failure') as alert:
            out, _, _ = self._fetch(rows=[])
        self.assertEqual(out, [])
        alert.assert_not_called()


class AlertFailureTests(SimpleTestCase):
    """The mail itself: recipients and delivery mocked, cache mocked."""

    def test_mails_each_recipient_once_and_sets_the_key(self):
        cache = MagicMock()
        cache.get.return_value = None
        with patch('django.core.cache.cache', cache), \
                patch('core.socrates_quality.report_recipients', return_value=['a@x.ca', 'b@x.ca']), \
                patch('core.notifications._deliver') as deliver:
            ga4._alert_failure('RuntimeError: PERMISSION_DENIED')
        self.assertEqual([c.args[3] for c in deliver.call_args_list], ['a@x.ca', 'b@x.ca'])
        self.assertIn('PERMISSION_DENIED', deliver.call_args.args[1])
        cache.set.assert_called_once()
        self.assertEqual(cache.set.call_args.args[0], ga4.ALERT_KEY)

    def test_already_sent_mails_nothing(self):
        cache = MagicMock()
        cache.get.return_value = 1.0
        with patch('django.core.cache.cache', cache), \
                patch('core.notifications._deliver') as deliver:
            ga4._alert_failure('x')
        deliver.assert_not_called()

    def test_failed_delivery_leaves_the_key_unset(self):
        cache = MagicMock()
        cache.get.return_value = None
        with patch('django.core.cache.cache', cache), \
                patch('core.socrates_quality.report_recipients', return_value=['a@x.ca']), \
                patch('core.notifications._deliver', side_effect=RuntimeError('smtp')), \
                self.assertLogs('core.notifications', level='ERROR'):
            ga4._alert_failure('x')
        cache.set.assert_not_called()

    def test_another_process_sending_mails_nothing(self):
        cache = MagicMock()
        cache.get.return_value = None
        cache.add.return_value = False  # the ':sending' key is held
        with patch('django.core.cache.cache', cache), \
                patch('core.socrates_quality.report_recipients', return_value=['a@x.ca']), \
                patch('core.notifications._deliver') as deliver:
            ga4._alert_failure('x')
        deliver.assert_not_called()
        self.assertEqual(cache.add.call_args.args[0], f'{ga4.ALERT_KEY}:sending')

    def test_billing_alert_shares_the_once_only_sender(self):
        from claude_integration import billing
        cache = MagicMock()
        cache.get.return_value = None
        with patch('django.core.cache.cache', cache), \
                patch('core.socrates_quality.report_recipients', return_value=['a@x.ca']), \
                patch('core.notifications._deliver') as deliver:
            billing._alert('socrates', RuntimeError('credit balance is too low'))
        deliver.assert_called_once()
        self.assertIn('out of credit', deliver.call_args.args[0])
        self.assertEqual(cache.set.call_args.args[0], billing.ALERT_KEY)
