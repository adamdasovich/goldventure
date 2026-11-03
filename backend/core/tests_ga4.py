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


def _row(path, views):
    return SimpleNamespace(
        dimension_values=[SimpleNamespace(value=path)],
        metric_values=[SimpleNamespace(value=str(views))],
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
        self.assertEqual(request.order_bys[0].metric.metric_name, 'screenPageViews')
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
            {'company_id': 5, 'company_name': 'Alpha Gold', 'ticker': 'ALP', 'pageviews': 5},
            {'company_id': 7, 'company_name': 'Beta', 'ticker': 'BET', 'pageviews': 1},
        ])

    def test_api_error_returns_empty_and_logs(self):
        with self.assertLogs('core.reports.ga4', level='ERROR'):
            out, _, _ = self._fetch(run_report=RuntimeError('INVALID_ARGUMENT'))
        self.assertEqual(out, [])
