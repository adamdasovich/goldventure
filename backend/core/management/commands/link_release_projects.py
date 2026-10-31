"""
Set NewsRelease.project on releases that name one of their company's projects.

    manage.py link_release_projects                    # dry run: counts only
    manage.py link_release_projects --apply            # link, after a JSON backup
    manage.py link_release_projects --since 2026-06-01 # recent releases only
    manage.py link_release_projects --company-id 432 --apply  # one company (onboarding)

Dry run by default: after the core-name rules (project_linking rule 2) a
read-only simulation on 2026-09-28 found ~800 releases it would link in one
pass, too many to write without a record of what was set. --apply writes
data_backups/link_release_projects-<timestamp>.json ({release_id,
project_id} per row) first; restoring is setting those ids back to NULL.
`--dry-run` is still accepted and wins over `--apply`.

Idempotent and deterministic (core.project_linking.match_project): only rows
with project unset are touched, so re-running after summaries are generated
picks up the releases whose only mention of the project is in the summary.
Never overwrites a link that exists; `relink_release_projects` re-checks
existing links against the current rules.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core.models import Company, NewsRelease, Project
from core.project_linking import match_project


class Command(BaseCommand):
    help = "Link news releases to the project their title or summary names."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='Write the links (after a JSON backup). Default is a dry run.')
        parser.add_argument('--dry-run', action='store_true',
                            help='Count only; write nothing. Wins over --apply.')
        parser.add_argument('--since', type=date.fromisoformat, default=None,
                            help='Only releases dated on/after this YYYY-MM-DD.')
        parser.add_argument('--company-id', type=int, default=None,
                            help='Only this company (the onboarding backfill step).')

    def handle(self, *args, **opts):
        company_id = opts.get('company_id')
        active_projects = Project.objects.filter(is_active=True)
        if company_id:
            active_projects = active_projects.filter(company_id=company_id)
        projects_by_company: dict[int, list[tuple[int, str]]] = defaultdict(list)
        for cid, pid, name in active_projects.values_list('company_id', 'id', 'name'):
            projects_by_company[cid].append((pid, name))
        # The company name keeps "Gunnison Copper ..." headlines off the
        # Gunnison Project; the release type gates summary-only matches.
        company_names = dict(Company._base_manager.values_list('id', 'name'))

        qs = NewsRelease.objects.filter(project__isnull=True)
        if company_id:
            qs = qs.filter(company_id=company_id)
        if opts['since']:
            qs = qs.filter(release_date__gte=opts['since'])
        qs = qs.values_list('id', 'company_id', 'title', 'summary', 'release_type')

        scanned = matched = 0
        updates: dict[int, list[int]] = defaultdict(list)  # project_id -> release ids
        for rid, cid, title, summary, release_type in qs.iterator(chunk_size=2000):
            scanned += 1
            pid = match_project(
                projects_by_company.get(cid, []), title, summary,
                company_name=company_names.get(cid, ''), release_type=release_type,
            )
            if pid:
                matched += 1
                updates[pid].append(rid)

        apply = opts['apply'] and not opts['dry_run']
        linked = 0
        if apply and updates:
            folder = Path(settings.BASE_DIR) / 'data_backups'
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"link_release_projects-{timezone.now():%Y%m%dT%H%M%S}.json"
            path.write_text(json.dumps([
                {'release_id': rid, 'project_id': pid}
                for pid, rids in updates.items() for rid in rids
            ], indent=1), encoding='utf-8')
            self.stdout.write(f'Backup: {path}')
            with transaction.atomic():
                for pid, rids in updates.items():
                    # project__isnull: a release linked since the scan (by the
                    # scrape, or by hand) keeps its link.
                    linked += NewsRelease.objects.filter(
                        id__in=rids, project__isnull=True,
                    ).update(project_id=pid)

        if apply:
            self.stdout.write(self.style.SUCCESS(
                f"{scanned} unlinked releases scanned, linked {linked} of {matched} matched "
                f"({matched * 100 // scanned if scanned else 0}%) across {len(updates)} projects"
            ))
        else:
            self.stdout.write(
                f"{scanned} unlinked releases scanned, would link {matched} "
                f"({matched * 100 // scanned if scanned else 0}%) across {len(updates)} projects"
            )
            self.stdout.write(self.style.NOTICE('Dry run - nothing written. Re-run with --apply.'))
