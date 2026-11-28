"""core/advertising.py: the media kit's month and rate card. No database."""

import os
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from core import advertising as ad


class AdvertisingTests(SimpleTestCase):
    def test_last_full_month(self):
        self.assertEqual(ad.last_full_month(date(2026, 11, 9)), (date(2026, 10, 1), date(2026, 10, 31)))
        self.assertEqual(ad.last_full_month(date(2026, 3, 1)), (date(2026, 2, 1), date(2026, 2, 28)))
        self.assertEqual(ad.last_full_month(date(2027, 1, 15)), (date(2026, 12, 1), date(2026, 12, 31)))

    def test_rate_card(self):
        card = ad.rate_card()
        self.assertEqual(card['currency'], 'CAD')
        self.assertEqual([r['term'] for r in card['core_shack']], ['Week', 'Month', 'Quarter', 'Year'])
        for r in card['core_shack']:
            self.assertLess(r['founding'], r['list'], r['term'])

    def test_rate_card_reads_the_row(self):
        class Row:
            core_shack = {'Week': {'founding': 200, 'list': 600}}
            make_good_impressions = 100
            list_rate_engaged_sessions = 5000
            directory_founding = 250

        card = ad.rate_card(Row())
        week = card['core_shack'][0]
        self.assertEqual((week['founding'], week['list']), (200, 600))
        self.assertEqual(card['core_shack'][1]['founding'], 500)  # Month: default
        self.assertEqual((card['make_good_impressions'], card['list_rate_engaged_sessions'],
                          card['directory_founding']), (100, 5000, 250))
        self.assertEqual(ad.rate_card()['directory_founding'], ad.DIRECTORY_FOUNDING)

    def test_validate_rates(self):
        current = ad.rate_card()
        changes, errors = ad.validate_rates(
            {'core_shack': [{'term': 'Week', 'founding': '175', 'list': '1,000'}],
             'make_good_impressions': 120, 'unknown': 1}, current)
        self.assertEqual(errors, {})
        self.assertEqual(changes['core_shack']['Week'], {'founding': 175, 'list': 1000})
        self.assertEqual(changes['core_shack']['Year'], {'founding': 1300, 'list': 4200})
        self.assertEqual(changes['make_good_impressions'], 120)
        self.assertNotIn('unknown', changes)

        _, errors = ad.validate_rates({'core_shack': [{'term': 'Week', 'founding': 900}]}, current)
        self.assertIn('Week.founding', errors)  # above the list price
        _, errors = ad.validate_rates({'core_shack': [{'term': 'Week', 'list': -1}]}, current)
        self.assertIn('Week.list', errors)
        _, errors = ad.validate_rates({'core_shack': [{'term': 'Day', 'list': 10}]}, current)
        self.assertIn('core_shack', errors)
        _, errors = ad.validate_rates({'list_rate_engaged_sessions': 'lots', 'directory_founding': True}, current)
        self.assertEqual(set(errors), {'list_rate_engaged_sessions', 'directory_founding'})

    def test_feature_weeks(self):
        self.assertEqual(ad.feature_weeks(date(2026, 11, 16), date(2026, 11, 22)), 1)
        self.assertEqual(ad.feature_weeks(date(2026, 11, 16), date(2026, 11, 16)), 1)
        self.assertEqual(ad.feature_weeks(date(2026, 11, 16), date(2026, 11, 23)), 2)
        self.assertEqual(ad.feature_weeks(date(2026, 11, 16), date(2026, 11, 29)), 2)

    def test_rate_card_names_the_plan_weeks(self):
        card = ad.rate_card()
        self.assertEqual(card['company_plan_weeks'], ad.COMPANY_PLAN_CORE_SHACK_WEEKS)
        self.assertEqual(card['company_plan_annual'], 500)


try:
    from google.analytics.data_v1beta.types import Filter
    HAVE_GA4 = True
except ImportError:
    HAVE_GA4 = False


@unittest.skipUnless(HAVE_GA4, 'google-analytics-data not installed')
@patch.dict(os.environ, {'GA4_PROPERTY_ID': '123', 'GA4_CREDENTIALS_PATH': '/nonexistent.json'})
class AudienceRequestTests(SimpleTestCase):
    """The request the snapshot sends GA4: the library's real proto, the client mocked."""

    def _requests(self):
        client = MagicMock()
        client.run_report.return_value = SimpleNamespace(rows=[])
        with patch('google.oauth2.service_account.Credentials.from_service_account_file'), \
                patch('google.analytics.data_v1beta.BetaAnalyticsDataClient', return_value=client):
            out = ad.ga4_figures(date(2026, 11, 1), date(2026, 11, 30))
        self.assertNotIn('error', out)
        return [c.args[0] for c in client.run_report.call_args_list]

    def _left_out(self, expression):
        """The not-expressions of the audience filter, as plain tuples."""
        out = []
        for e in expression.and_group.expressions:
            inner = e.not_expression
            if 'filter' in inner:
                out.append((inner.filter.field_name, tuple(inner.filter.in_list_filter.values)))
            else:
                out.append(tuple((x.filter.field_name, x.filter.string_filter.value,
                                  x.filter.string_filter.match_type)
                                 for x in inner.and_group.expressions))
        return out

    def test_countries_and_the_crawler_screen_are_left_out(self):
        exact = Filter.StringFilter.MatchType.EXACT
        self.assertEqual(self._left_out(ad.audience_filter()), [
            ('country', ('Singapore', 'China')),
            (('screenResolution', '1280x1200', exact), ('operatingSystem', 'Windows', exact)),
        ])

    def test_every_request_carries_the_filter(self):
        requests = self._requests()
        self.assertEqual(len(requests), 4)
        expected = self._left_out(ad.audience_filter())
        plain = [r for r in requests if 'not_expression' in r.dimension_filter.and_group.expressions[0]]
        self.assertEqual(len(plain), 3)
        for r in plain:
            self.assertEqual(self._left_out(r.dimension_filter), expected)
        # The Core Shack count: the audience filter and the event, together.
        shack = [r for r in requests if r not in plain]
        self.assertEqual(len(shack), 1)
        audience, event = shack[0].dimension_filter.and_group.expressions
        self.assertEqual(self._left_out(audience), expected)
        self.assertEqual(event.filter.string_filter.value, 'core_shack_impression')

    def test_snapshot_names_what_it_left_out(self):
        with patch.object(ad, 'ga4_figures', return_value={}), \
                patch.object(ad, 'platform_figures', return_value={}):
            data = ad.build_snapshot(date(2026, 11, 1), date(2026, 11, 30))
        self.assertEqual(data['excluded_countries'], ['Singapore', 'China'])
        self.assertEqual(data['excluded_screens'], [{'resolution': '1280x1200', 'os': 'Windows'}])
