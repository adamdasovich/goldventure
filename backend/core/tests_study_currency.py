"""A study's NPV and capex carry their currency (2026-11-29).

`EconomicStudy.npv_5_usd` and `initial_capex_usd` hold the figures as the
report states them, and some Canadian studies state C$: Snowline's Rogue
C$3,367M was handed on as "US$3.37 billion", and the Peer Comparison tool
divided a US$ market cap by it for P/NAV.
"""
from datetime import date
from decimal import Decimal
from unittest import mock

from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIRequestFactory

from core.models import Company, EconomicStudy, MarketData, Project


class HelperTests(SimpleTestCase):
    def test_prefix_and_conversion(self):
        cad = EconomicStudy(currency='CAD', npv_5_usd=Decimal('3367'))
        usd = EconomicStudy(currency='USD', npv_5_usd=Decimal('500'))
        blank = EconomicStudy(npv_5_usd=Decimal('500'))
        self.assertEqual((cad.money_prefix, usd.money_prefix, blank.money_prefix), ('C$', 'US$', 'US$'))
        self.assertAlmostEqual(cad.usd_millions(cad.npv_5_usd, 0.72), 2424.24)
        self.assertEqual(usd.usd_millions(usd.npv_5_usd, 0.72), 500.0)
        self.assertEqual(blank.usd_millions(blank.npv_5_usd, None), 500.0)
        self.assertIsNone(cad.usd_millions(None, 0.72))
        with mock.patch('core.money.usd_per_cad', return_value=None):
            self.assertIsNone(cad.usd_millions(cad.npv_5_usd))   # no rate, no figure

    def test_the_weekly_report_names_it(self):
        from core.reports.render import _render_technical_reports_html
        html = _render_technical_reports_html([{
            'company_name': 'Snowline Gold Corp.', 'ticker': 'SGD', 'title': 'Rogue PEA',
            'economics': {'currency': 'CAD', 'npv_5_usd_millions': 3367}}])
        self.assertIn('NPV5 C$3367M', html)
        html = _render_technical_reports_html([{
            'company_name': 'Older Report', 'ticker': 'OLD', 'title': 'PEA',
            'economics': {'npv_5_usd_millions': 120}}])
        self.assertIn('NPV5 $120M', html)    # a report stored before the field says what it said


class ExtractionCurrencyTests(TestCase):
    """extract_resources records the currency the model reads beside the
    figures; a new study was blank until 2026-11-29."""

    def test_the_answer_is_normalised(self):
        from core.management.commands.extract_resources import Command
        for answer, code in (('CAD', 'CAD'), ('C$', 'CAD'), ('cdn$', 'CAD'), ('CAD$', 'CAD'), ('USD', 'USD'),
                             ('US$', 'USD'), ('USD$', 'USD'), (None, ''), ('', ''), ('AUD', ''), ('null', '')):
            self.assertEqual(Command._currency(answer), code, answer)
        for answer, other in (('AUD', True), ('A$', True), ('mxn', True), ('CAD', False), ('CAD$', False),
                              ('US', False), (None, False), ('null', False), ('not stated', False)):
            self.assertEqual(Command._other_currency(answer), other, answer)

    def test_a_study_in_another_currency_keeps_no_npv_or_capex(self):
        # An A$ study: a blank currency reads as US$, so its NPV and capex are not stored as US dollars
        from types import SimpleNamespace

        from core.management.commands.extract_resources import Command
        co = Company.objects.create(name='Aussie Test Ltd', is_active=True)
        proj = Project.objects.create(company=co, name='Outback', project_stage='pfs',
                                      primary_commodity='gold', country='Australia')
        doc = SimpleNamespace(id=987655, document_date=date(2025, 7, 1))
        Command()._save_study(doc, proj, {'study_type': 'pfs', 'currency': 'AUD', 'npv_5_usd_millions': 900,
                                          'initial_capex_usd_millions': 400, 'irr_percent': 31.5})
        study = EconomicStudy.objects.get(project=proj)
        self.assertEqual((study.currency, study.npv_5_usd, study.initial_capex_usd, study.irr_percent),
                         ('', None, None, Decimal('31.50')))

    def test_the_study_is_saved_with_it(self):
        from types import SimpleNamespace

        from core.management.commands.extract_resources import Command
        co = Company.objects.create(name='Currency Test Corp', is_active=True)
        proj = Project.objects.create(company=co, name='Rogue', project_stage='pea',
                                      primary_commodity='gold', country='Canada')
        doc = SimpleNamespace(id=987654, document_date=date(2025, 7, 1))
        saved = Command()._save_study(doc, proj, {'study_type': 'pea', 'currency': 'CAD',
                                                  'npv_5_usd_millions': 3367, 'initial_capex_usd_millions': 1200})
        self.assertEqual(saved, 1)
        study = EconomicStudy.objects.get(project=proj)
        self.assertEqual((study.currency, study.npv_5_usd, study.report_url), ('CAD', Decimal('3367.00'), 'doc:987654'))
        Command()._save_study(doc, proj, {'study_type': 'pea', 'npv_5_usd_millions': 500})
        self.assertEqual(EconomicStudy.objects.get(project=proj).currency, '')   # not stated: blank, read as US$


class PeerTests(TestCase):
    def test_p_nav_divides_by_us_dollars(self):
        from core.views.investor_tools import peer_comparison
        co = Company.objects.create(name='Snowline Test Corp', is_active=True)
        proj = Project.objects.create(company=co, name='Rogue', project_stage='pea',
                                      primary_commodity='gold', country='Canada')
        EconomicStudy.objects.create(project=proj, study_type='pea', release_date=date(2025, 7, 1),
                                     npv_5_usd=Decimal('3367'), currency='CAD')
        MarketData.objects.create(company=co, date=date(2026, 11, 27), open_price=1, high_price=1, low_price=1,
                                  close_price=1, volume=1, market_cap_usd=Decimal('1212120000'))
        with mock.patch('core.money.usd_per_cad', return_value=0.72):
            peer = peer_comparison(APIRequestFactory().get('/', {'company_ids': str(co.id)})).data['peers'][0]
        self.assertAlmostEqual(peer['npv_usd_m'], 2424.24)
        self.assertEqual(peer['p_nav'], 0.5)     # 1,212.12M / 2,424.24M; as C$ it read 0.36
