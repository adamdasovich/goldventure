"""
Check each active project's stored province against the sentences that name
the project (core/project_locations.py) and set Project.location_verified.

    manage.py verify_project_locations                      # dry run: counts, the doubtful
    manage.py verify_project_locations --company 176        # one company, every verdict
    manage.py verify_project_locations --apply              # write the flag and note

A dry run writes nothing. `contradicted` and `disputed` rows are listed with
their counts: read the evidence and correct the province by hand (Django
admin); the next run verifies it. Runs weekly (tasks_project_locations).
"""

from collections import Counter

from django.core.management.base import BaseCommand

from core.project_locations import verify


class Command(BaseCommand):
    help = "Verify projects' stored provinces against the text that names them."

    def add_arguments(self, parser):
        parser.add_argument('--company', type=int, action='append', dest='companies')
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **opts):
        rows = verify(company_ids=opts.get('companies'), apply=opts['apply'])
        tally = Counter(r['verdict'] for r in rows)
        self.stdout.write(f"{len(rows)} projects: {dict(tally)}"
                          + (' (written)' if opts['apply'] else ' (dry run, nothing written)'))
        for r in rows:
            if opts.get('companies') or r['verdict'] in ('contradicted', 'disputed'):
                self.stdout.write(f"  {r['verdict']:13} {r['project']:5} {r['company'][:28]:28} "
                                  f"{r['name'][:34]:34} stored={r['stored']!r} {r['note']}")
