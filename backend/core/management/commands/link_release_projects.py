"""
Set NewsRelease.project on releases that name one of their company's projects.

    manage.py link_release_projects --dry-run          # report only
    manage.py link_release_projects                    # link everything unlinked
    manage.py link_release_projects --since 2026-06-01 # recent releases only

Idempotent and deterministic (core.project_linking.match_project): only rows
with project unset are touched, so re-running after summaries are generated
picks up the releases whose only mention of the project is in the summary.
Never overwrites a link that exists.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from django.core.management.base import BaseCommand

from core.models import NewsRelease, Project
from core.project_linking import match_project


class Command(BaseCommand):
    help = "Link news releases to the project their title or summary names."

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Count only; write nothing.')
        parser.add_argument('--since', type=date.fromisoformat, default=None,
                            help='Only releases dated on/after this YYYY-MM-DD.')

    def handle(self, *args, **opts):
        projects_by_company: dict[int, list[tuple[int, str]]] = defaultdict(list)
        for cid, pid, name in Project.objects.filter(is_active=True).values_list(
            'company_id', 'id', 'name',
        ):
            projects_by_company[cid].append((pid, name))

        qs = NewsRelease.objects.filter(project__isnull=True)
        if opts['since']:
            qs = qs.filter(release_date__gte=opts['since'])
        qs = qs.values_list('id', 'company_id', 'title', 'summary')

        scanned = matched = 0
        updates: dict[int, list[int]] = defaultdict(list)  # project_id -> release ids
        for rid, cid, title, summary in qs.iterator(chunk_size=2000):
            scanned += 1
            pid = match_project(projects_by_company.get(cid, []), title, summary)
            if pid:
                matched += 1
                updates[pid].append(rid)

        if not opts['dry_run']:
            for pid, rids in updates.items():
                NewsRelease.objects.filter(id__in=rids).update(project_id=pid)

        verb = 'would link' if opts['dry_run'] else 'linked'
        self.stdout.write(
            f"{scanned} unlinked releases scanned, {verb} {matched} "
            f"({matched * 100 // scanned if scanned else 0}%) across {len(updates)} projects"
        )
