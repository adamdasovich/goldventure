"""
Recompute a completed weekly report's data sections without regenerating
the narrative or sending email.

    manage.py refresh_weekly_report_sections --week 2026-09-18
    manage.py refresh_weekly_report_sections --all
    manage.py refresh_weekly_report_sections --all --no-rerender

Used on 2026-09-22 when the snapshot grew the breadth, deal-terms, forward
calendar and release-mix sections: the eighteen existing weeks needed them
for the Next.js page without re-running the Friday task, which would have
re-emailed every recipient and re-spent the narrative call. The frozen
`top_developments` and `narrative` are kept exactly, so the glosses still
describe the developments they were written for; every other section is
recomputed from the database as of now.

The stored HTML and PDF are re-rendered from the refreshed data unless
`--no-rerender` is passed. They are derived from it, so leaving them behind
lets the page and the print copy disagree: on 2026-09-27 the stored HTML
still carried cash figures the parser had since fixed and insider rows the
public surfaces now cap. Re-rendering spends no API call, because the
narrative is reused rather than regenerated, and sends no email.
"""

from __future__ import annotations

from datetime import date

from django.core.management.base import BaseCommand, CommandError

from core.models import WeeklyIndustryReport
from core.reports.weekly_industry import collect_weekly_data


class Command(BaseCommand):
    help = "Recompute the data sections of completed weekly reports in place."

    def add_arguments(self, parser):
        parser.add_argument('--week', type=date.fromisoformat, default=None,
                            help='week_ending YYYY-MM-DD')
        parser.add_argument('--all', action='store_true', help='Every completed week, oldest first.')
        parser.add_argument('--no-rerender', action='store_true',
                            help='Update data_snapshot only; leave the stored HTML and PDF.')

    def handle(self, *args, **opts):
        if bool(opts['week']) == bool(opts['all']):
            raise CommandError('Pass exactly one of --week or --all.')
        qs = WeeklyIndustryReport.objects.filter(status='completed').defer('html')
        qs = qs.order_by('week_ending') if opts['all'] else qs.filter(week_ending=opts['week'])
        reports = list(qs)
        if not reports:
            raise CommandError('No completed report matches.')

        for report in reports:
            old = report.data_snapshot or {}
            fresh = collect_weekly_data(report.week_ending)
            fresh['top_developments'] = old.get('top_developments', [])
            fresh['narrative'] = old.get('narrative', {})
            # GA4 answers [] when it errors or the command ran without the
            # GA4 env file; keep the stored attention rows rather than wipe them.
            if not fresh.get('attention') and old.get('attention'):
                fresh['attention'] = old['attention']
                fresh['ga4_top_companies'] = old.get('ga4_top_companies', [])
                # The kept rows were counted under the old exclusion, if any.
                if 'attention_excluded_countries' in old:
                    fresh['attention_excluded_countries'] = old['attention_excluded_countries']
                else:
                    fresh.pop('attention_excluded_countries', None)
                # And under the old ranking, if they were ranked by views.
                if 'attention_ranked_by' in old:
                    fresh['attention_ranked_by'] = old['attention_ranked_by']
                else:
                    fresh.pop('attention_ranked_by', None)
            report.data_snapshot = fresh
            fields = ['data_snapshot', 'updated_at']

            if not opts['no_rerender']:
                from django.core.files.base import ContentFile
                from core.reports.render import render_report

                html, pdf_bytes = render_report(fresh)
                report.html = html
                fields.append('html')
                if pdf_bytes:
                    # Storage suffixes a name that already exists, so every
                    # run would otherwise leave orphaned copies behind.
                    report.pdf_file.delete(save=False)
                    report.pdf_file.save(
                        f'weekly-{report.week_ending.isoformat()}.pdf',
                        ContentFile(pdf_bytes), save=False,
                    )
                    fields.append('pdf_file')
                else:
                    # render_pdf swallows its failures, so say so here: a
                    # stale PDF beside corrected HTML is the divergence this
                    # re-render exists to prevent.
                    self.stderr.write(
                        f'  {report.week_ending}: PDF render produced nothing; '
                        f'the stored PDF is now older than the HTML.'
                    )

            report.save(update_fields=fields)
            b = fresh['breadth']['summary']
            self.stdout.write(
                f"{report.week_ending}: {b['n']} priced, {b['pct_up']}% up, "
                f"{len(fresh['breadth']['cohorts'])} cohorts, "
                f"{fresh['financings']['count']} financings, "
                f"{len(fresh['reports_due'])} reports due, "
                f"{len(fresh['warrant_radar']['items'])} warrant tranches"
            )
