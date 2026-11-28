"""insights_economic_rerate names its comparison and its currency (2026-11-28). No database.

An answer of 2026-11-27 read a bare `price_change_pct` of 69.77 (spot US$3,650
against a US$2,150 assumption) as the assumption being "69.7% below" spot, and
gave Snowline's Rogue NPV, stated in its report as C$3,367M, as "US$3.37 billion"
because the key said `usd`.
"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from mcp_servers.insights_tools import InsightsToolsServer


def _study():
    return SimpleNamespace(
        project=SimpleNamespace(name='Rogue'), get_study_type_display=lambda: 'PEA',
        release_date=date(2025, 7, 1), npv_5_usd=Decimal('3367'), irr_percent=Decimal('21'),
        gold_price_assumption=Decimal('2150'), aisc_per_oz=Decimal('1150'),
        annual_production_oz=300000, mine_life_years=Decimal('10'))


class _Studies(list):
    def select_related(self, *a):
        return self

    def order_by(self, *a):
        return self


class EconomicRerateWordingTests(SimpleTestCase):
    def _run(self, spot):
        company = SimpleNamespace(name='Snowline Gold Corp.')
        with mock.patch.object(InsightsToolsServer, '_resolve_company', return_value=company), \
                mock.patch('core.models.Project.objects') as projects, \
                mock.patch('core.models.EconomicStudy.objects') as studies:
            projects.filter.return_value = []
            studies.filter.return_value = _Studies([_study()])
            return InsightsToolsServer()._economic_rerate(
                {'company_name': 'Snowline', 'current_gold_price': spot})

    def test_the_comparison_names_its_direction(self):
        entry = self._run(3650)['studies'][0]
        self.assertNotIn('price_change_pct', entry)
        self.assertEqual(entry['spot_vs_assumption_pct'], 69.77)
        self.assertIn('69.8% above', entry['spot_vs_assumption'])
        self.assertIn('41.1% below', entry['spot_vs_assumption'])

    def test_a_spot_under_the_assumption(self):
        entry = self._run(1935)['studies'][0]
        self.assertIn('10.0% below', entry['spot_vs_assumption'])

    def test_the_npv_is_not_called_us_dollars(self):
        out = self._run(3650)
        entry = out['studies'][0]
        self.assertNotIn('original_npv_5pct_usd_m', entry)
        self.assertNotIn('rerated_npv_estimate_usd_m', entry)
        self.assertEqual(entry['original_npv_5pct_m'], 3367.0)
        # margin 1,000 -> 2,500: the re-rate is a ratio, so it stays in the study's currency
        self.assertEqual(entry['rerated_npv_estimate_m'], 8417.5)
        self.assertIn('C$', entry['npv_currency'])
        self.assertIn('never assume US$', out['methodology'])
