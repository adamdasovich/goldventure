"""The Grade Ranker's "Without the Inferred" (core/views/investor_tools.py,
2026-12-04; the "Socrates Personality Layer" doc, section 6): every figure
from the Measured and Indicated rows alone, each row's place against the full
list, the cut-off each estimate states, and what the list lost, counted.
"""
from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from core.trading_calendar import today_et
from core.views import investor_tools as tools


def _company(name, ticker):
    from core.models import Company
    return Company.objects.create(name=name, status='public', exchange='tsxv', ticker_symbol=ticker,
                                  is_active=True)


def _project(company, name, commodity='gold', stage='resource'):
    from core.models import Project
    return Project.objects.create(company=company, name=name, project_stage=stage, primary_commodity=commodity,
                                  country='Canada', is_active=True)


def _estimate(project, category, tonnes, grade=None, ounces=None, cutoff=None, days_ago=200, copper=None):
    from core.models import ResourceEstimate
    day = today_et() - timedelta(days=days_ago)
    return ResourceEstimate.objects.create(
        project=project, category=category, tonnes=Decimal(str(tonnes)),
        gold_grade_gpt=Decimal(str(grade)) if grade is not None else None,
        gold_ounces=Decimal(str(ounces)) if ounces is not None else None,
        copper_grade_pct=Decimal(str(copper)) if copper is not None else None,
        cutoff_grade=Decimal(str(cutoff)) if cutoff is not None else None,
        report_date=day, effective_date=day)


class WithoutTheInferredTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        # Alpha: high-grade Inferred on top of a lower-grade Indicated.
        self.alpha = _company("Alpha Gold Corp", "ALP")
        p = _project(self.alpha, "Alpha Project")
        _estimate(p, 'indicated', 10_000_000, grade=1.0, ounces=321_500, cutoff=0.5)
        _estimate(p, 'inferred', 10_000_000, grade=5.0, ounces=1_607_500, cutoff=2.5)
        # Beta: Measured and Indicated only, between Alpha's two grades.
        self.beta = _company("Beta Gold Corp", "BET")
        p = _project(self.beta, "Beta Project")
        _estimate(p, 'measured', 2_000_000, grade=2.4, ounces=154_300, cutoff=0.3)
        _estimate(p, 'indicated', 8_000_000, grade=2.0, ounces=514_400, cutoff=0.3)
        # Gamma: every ounce on file Inferred.
        self.gamma = _company("Gamma Gold Corp", "GAM")
        _estimate(_project(self.gamma, "Gamma Project"), 'inferred', 5_000_000, grade=4.0, ounces=643_000)
        # Delta: one Inferred-only project, and Indicated ounces at another.
        self.delta = _company("Delta Gold Corp", "DEL")
        _estimate(_project(self.delta, "Delta North"), 'inferred', 3_000_000, grade=3.0, ounces=289_400)
        _estimate(_project(self.delta, "Delta South"), 'indicated', 20_000_000, grade=0.5, ounces=321_500,
                  cutoff=0.2)

    def get(self, **params):
        resp = self.client.get('/api/tools/grade-ranker/', {'commodity': 'gold', **params})
        self.assertEqual(resp.status_code, 200)
        return resp.data

    def test_the_list_as_it_was_gains_rank_and_cut_off_and_nothing_else_moves(self):
        data = self.get()
        self.assertEqual(data['filters']['basis'], 'all')
        self.assertEqual(data['basis_label'], '')
        self.assertNotIn('left', data)
        self.assertEqual([(r['rank'], r['project_name']) for r in data['results']],
                         [(1, 'Gamma Project'), (2, 'Alpha Project'), (3, 'Delta North'),
                          (4, 'Beta Project'), (5, 'Delta South')])
        alpha = data['results'][1]
        self.assertEqual(alpha['grade'], 3.0)                       # tonnage-weighted over both rows
        self.assertEqual(alpha['ounces'], 1_929_000)
        self.assertEqual(alpha['cutoff_text'], '0.5 / 2.5')
        self.assertNotIn('rank_change', alpha)
        self.assertEqual(data['results'][0]['cutoff_text'], '')    # none on file

    def test_without_the_inferred(self):
        data = self.get(basis='mi')
        self.assertEqual(data['filters']['basis'], 'mi')
        self.assertEqual(data['basis_label'], 'Measured and Indicated only')
        self.assertEqual((data['count'], data['count_all']), (3, 5))
        rows = data['results']
        self.assertEqual([(r['rank'], r['rank_all'], r['rank_change'], r['project_name']) for r in rows],
                         [(1, 4, 3, 'Beta Project'), (2, 2, 0, 'Alpha Project'), (3, 5, 2, 'Delta South')])
        alpha = rows[1]
        # The Indicated row alone: its grade, its ounces, its cut-off.
        self.assertEqual((alpha['grade'], alpha['ounces'], alpha['tonnes']), (1.0, 321_500, 10_000_000))
        self.assertEqual(alpha['cutoff_text'], '0.5')
        self.assertEqual(alpha['inferred_oz'], 1_607_500)           # still reported, as left out
        self.assertEqual(alpha['resource_categories'], ['indicated'])
        beta = rows[0]
        self.assertEqual(beta['grade'], 2.08)                       # (2 x 2.4 + 8 x 2.0) / 10
        self.assertEqual(beta['ounces'], 668_700)

    def test_what_the_list_lost_is_counted_in_fixed_sentences(self):
        left = self.get(basis='mi')['left']
        self.assertEqual({k: v for k, v in left.items() if k != 'lines'},
                         {'rows': 2, 'companies_all_inferred': 1, 'other_projects': 1, 'below_minimum': 0})
        self.assertEqual(left['lines'], [
            "1 company left the list: every ounce it reports is Inferred.",
            "1 other project left it: no Measured or Indicated ounces on file for it.",
        ])

    def test_the_doc_sentence_in_the_plural(self):
        epsilon = _company("Epsilon Gold Corp", "EPS")
        _estimate(_project(epsilon, "Epsilon Project"), 'inferred', 1_000_000, grade=2.0, ounces=64_300)
        self.assertEqual(self.get(basis='mi')['left']['lines'][0],
                         "2 companies left the list: every ounce they report is Inferred.")

    def test_a_reserve_or_an_older_estimate_decides_who_reports_only_inferred(self):
        from core.models import ResourceEstimate
        # Gamma's other project holds a reserve: not every ounce it reports is Inferred.
        other = _project(self.gamma, "Gamma Mine", commodity='silver')
        ResourceEstimate.objects.create(project=other, category='probable', tonnes=Decimal('1000000'),
                                        report_date=today_et(), effective_date=today_et())
        left = self.get(basis='mi')['left']
        self.assertEqual((left['companies_all_inferred'], left['other_projects']), (0, 2))
        self.assertEqual(left['lines'],
                         ["2 projects left it: no Measured or Indicated ounces on file for them."])
        other.delete()
        cache.clear()
        # An Indicated row in an estimate since replaced does not count: the newest is all Inferred.
        _estimate(self.gamma.projects.get(), 'indicated', 1_000_000, grade=1.0, ounces=32_000, days_ago=900)
        self.assertEqual(self.get(basis='mi')['left']['companies_all_inferred'], 1)

    def test_a_row_under_the_minimum_without_its_inferred_is_counted_apart(self):
        data = self.get(basis='mi', min_ounces='500000')
        # In the full list at 500,000 oz: Gamma (643,000), Alpha (1,929,000), Beta (668,700).
        self.assertEqual(data['count_all'], 3)
        self.assertEqual([r['project_name'] for r in data['results']], ['Beta Project'])
        self.assertEqual(data['left']['lines'], [
            "1 company left the list: every ounce it reports is Inferred.",
            "1 more falls under the minimum of 500,000 ounces once the Inferred is left out.",
        ])
        self.assertEqual(data['results'][0]['rank_change'], 2)      # third of three, now first

    def test_the_combined_row_is_not_added_to_its_parts(self):
        zeta = _company("Zeta Gold Corp", "ZET")
        p = _project(zeta, "Zeta Project")
        _estimate(p, 'measured', 1_000_000, grade=1.0, ounces=32_150)
        _estimate(p, 'indicated', 1_000_000, grade=1.0, ounces=32_150)
        _estimate(p, 'mni', 2_000_000, grade=1.0, ounces=64_300)
        _estimate(p, 'inferred', 2_000_000, grade=1.0, ounces=64_300)
        row = next(r for r in self.get(basis='mi')['results'] if r['project_name'] == 'Zeta Project')
        self.assertEqual((row['ounces'], row['tonnes']), (64_300, 2_000_000))

    def test_copper_counts_tonnes(self):
        eta = _company("Eta Copper Corp", "ETA")
        _estimate(_project(eta, "Eta Project", commodity='copper'), 'inferred', 50_000_000, copper=0.4)
        data = self.client.get('/api/tools/grade-ranker/', {'commodity': 'copper', 'basis': 'mi'}).data
        self.assertEqual(data['left']['lines'],
                         ["1 company left the list: every tonne it reports is Inferred."])

    def test_the_two_lists_are_cached_apart(self):
        first = self.get()
        self.assertEqual(self.get(basis='mi')['count'], 3)
        self.assertEqual(self.get()['count'], first['count'])
        self.assertEqual(self.get(basis='nonsense')['filters']['basis'], 'all')

    def test_the_rank_change_follows_the_sort(self):
        rows = self.get(basis='mi', sort='ounces')['results']
        # By ounces in full: Alpha 1,929,000, Beta 668,700, Gamma 643,000, Delta South 321,500, Delta North 289,400.
        self.assertEqual([(r['project_name'], r['rank_all'], r['rank']) for r in rows],
                         [('Beta Project', 2, 1), ('Alpha Project', 1, 2), ('Delta South', 4, 3)])
        self.assertEqual([r['rank_change'] for r in rows], [1, -1, 1])


class WordingTests(SimpleTestCase):
    def test_the_label_and_tooltip_are_the_docs(self):
        self.assertEqual(tools.MI_ONLY_LABEL, "Measured and Indicated only")
        self.assertEqual(
            tools.MI_ONLY_TOOLTIP,
            "Ranks on Measured and Indicated only: the categories drilled closely enough to support a mine plan.")

    def test_cut_off_figures_as_stated(self):
        self.assertEqual(tools._cutoff_text([0.5, 2.5]), '0.5 / 2.5')
        self.assertEqual(tools._cutoff_text([4.0]), '4')
        self.assertEqual(tools._cutoff_text([0.35]), '0.35')
        self.assertEqual(tools._cutoff_text([13.99, 110.0]), '13.99 / 110')
        self.assertEqual(tools._cutoff_text([]), '')
        # No unit is claimed for it.
        self.assertIn("The unit is not stored", tools.CUTOFF_NOTE)


class DerivedGradeTests(SimpleTestCase):
    """A row with contained ounces and tonnes and no stated grade is read at the
    grade those imply (2026-12-06: Silver X and Bunker Hill ranked at 0.0)."""

    class Row:
        def __init__(self, category, tonnes, silver_ounces=None, silver_grade_gpt=None):
            self.category, self.tonnes = category, tonnes
            self.silver_ounces, self.silver_grade_gpt = silver_ounces, silver_grade_gpt
            self.gold_ounces = self.gold_grade_gpt = self.copper_grade_pct = None
            self.report_date = self.cutoff_grade = None

    def test_silver_with_ounces_and_no_grade_is_read_at_the_implied_grade(self):
        rows = [self.Row('indicated', 950_970, silver_ounces=6_395_890),
                self.Row('inferred', 5_394_620, silver_ounces=27_602_910)]
        out = tools.summarize_resources(rows, 'silver')
        implied = (6_395_890 + 27_602_910) * tools.GRAMS_PER_TROY_OZ / (950_970 + 5_394_620)
        self.assertAlmostEqual(out['grade'], implied, places=6)
        self.assertTrue(out['grade_derived'])
        self.assertGreater(out['grade'], 100)

    def test_a_stated_grade_is_never_replaced(self):
        rows = [self.Row('indicated', 1_000_000, silver_ounces=1_000_000, silver_grade_gpt=50)]
        out = tools.summarize_resources(rows, 'silver')
        self.assertEqual(out['grade'], 50.0)
        self.assertFalse(out['grade_derived'])

    def test_no_ounces_and_no_grade_stays_zero(self):
        out = tools.summarize_resources([self.Row('indicated', 1_000_000)], 'silver')
        self.assertIsNone(out)
