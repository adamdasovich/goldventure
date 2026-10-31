"""
The onboarding backfill steps that run a management command for one company
(`core.tasks_onboarding`): `step_release_projects` -> `link_release_projects
--company-id N --apply` and `step_project_locations` ->
`backfill_project_locations --company-id N --no-province`.

Each test runs the real command through `_command`, so a change to a
command's options or summary line shows up here, and checks that a second
company's rows are not touched (the `--company-id` scope).
"""

import tempfile
from datetime import date

from django.test import TestCase, override_settings

from core import project_linking as pl
from core.models import Company, NewsRelease, Project
from core.tasks_onboarding import step_project_locations, step_release_projects

IDAHO_SUMMARY = (
    "NevGold Corp. reports assay results from the 2026 drill program at its "
    "Nutmeg Mountain gold project in Idaho. The program tested the oxide gold "
    "mineralization along strike; Idaho permitting for the next phase is under "
    "way and the company expects to resume drilling at Nutmeg Mountain in the "
    "spring."
)
YUKON_SUMMARY = (
    "Other Mining Ltd. has mobilised a crew to the Ptarmigan project in the "
    "Yukon, where soil sampling in 2025 outlined a gold-in-soil anomaly. The "
    "Yukon field season runs through September and a first drill program is "
    "planned for the Ptarmigan target once the camp is in place."
)


def _release(company, title, summary="", day=date(2026, 9, 1), release_type="drill_results"):
    return NewsRelease.objects.create(
        company=company, title=title, summary=summary, release_type=release_type,
        release_date=day, url=f"https://example.com/{company.id}/{abs(hash(title))}",
    )


class BackfillCommandStepTests(TestCase):
    def setUp(self):
        pl.clear_alias_cache()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.nevgold = Company.objects.create(name="NevGold Corp.", is_active=True, status="public")
        self.other = Company.objects.create(name="Other Mining Ltd.", is_active=True, status="public")
        self.nutmeg = Project.objects.create(company=self.nevgold, name="Nutmeg Mountain",
                                             project_stage="early_exploration",
                                             primary_commodity="gold", country="")
        self.ptarmigan = Project.objects.create(company=self.other, name="Ptarmigan",
                                                project_stage="early_exploration",
                                                primary_commodity="gold", country="")
        self.nev_release = _release(self.nevgold, "NevGold Intersects 1.2 g/t Gold at Nutmeg Mountain, Idaho",
                                    IDAHO_SUMMARY)
        self.other_release = _release(self.other, "Other Mining Mobilises to Ptarmigan Project, Yukon",
                                      YUKON_SUMMARY)

    # -- step_release_projects -------------------------------------------

    def test_release_projects_step_links_this_company_only(self):
        with override_settings(BASE_DIR=self.tmp.name):
            detail = step_release_projects(self.nevgold)
        self.nev_release.refresh_from_db()
        self.other_release.refresh_from_db()
        self.assertEqual(self.nev_release.project_id, self.nutmeg.id)
        self.assertIsNone(self.other_release.project_id, "the other company's release is out of scope")
        # The command's summary line is the step's detail.
        self.assertIn("1 unlinked releases scanned, linked 1 of 1 matched", detail)
        self.assertNotIn("Dry run", detail)

    def test_release_projects_step_skips_a_company_without_projects(self):
        bare = Company.objects.create(name="Bare Corp.", is_active=True, status="public")
        _release(bare, "Bare Corp. Announces Something")
        self.assertEqual(step_release_projects(bare), "skipped: no projects")

    # -- step_project_locations ------------------------------------------

    def test_project_locations_step_sets_country_only_for_this_company(self):
        detail = step_project_locations(self.nevgold)
        self.nutmeg.refresh_from_db()
        self.ptarmigan.refresh_from_db()
        self.assertEqual(self.nutmeg.country, "USA")
        self.assertEqual(self.nutmeg.province_state, "", "--no-province: the state is not written")
        self.assertEqual(self.ptarmigan.country, "", "the other company's project is out of scope")
        # `pick` keeps the summary and the per-project line.
        self.assertIn("1 projects without a country: set 1", detail)
        self.assertIn("Nutmeg Mountain: USA", detail)
        self.assertIn("[gazetteer]", detail)

    def test_project_locations_step_skips_when_every_project_has_a_country(self):
        Project.objects.filter(pk=self.nutmeg.pk).update(country="USA")
        self.assertEqual(step_project_locations(self.nevgold), "skipped: every project has a country")

    def test_project_locations_step_reports_no_evidence(self):
        NewsRelease.objects.filter(company=self.nevgold).delete()
        detail = step_project_locations(self.nevgold)
        self.nutmeg.refresh_from_db()
        self.assertEqual(self.nutmeg.country, "")
        self.assertIn("1 projects without a country: set 0", detail)
        self.assertIn("1 with no usable evidence", detail)

    # -- the command options on their own -----------------------------------

    def test_backfill_project_locations_writes_the_province_without_no_province(self):
        from django.core.management import call_command
        call_command("backfill_project_locations", "--company-id", str(self.nevgold.id))
        self.nutmeg.refresh_from_db()
        self.ptarmigan.refresh_from_db()
        self.assertEqual((self.nutmeg.country, self.nutmeg.province_state), ("USA", "Idaho"))
        self.assertEqual(self.ptarmigan.country, "")

    def test_link_release_projects_company_id_dry_run_writes_nothing(self):
        import io
        from django.core.management import call_command
        out = io.StringIO()
        with override_settings(BASE_DIR=self.tmp.name):
            call_command("link_release_projects", "--company-id", str(self.other.id), stdout=out)
        self.other_release.refresh_from_db()
        self.assertIsNone(self.other_release.project_id)
        self.assertIn("1 unlinked releases scanned, would link 1", out.getvalue())
