"""
Find the projects the onboarding verifier added that fail the save-time rules.

    manage.py audit_verifier_projects            # dry run: every verifier add, flagged or not
    manage.py audit_verifier_projects --apply    # hide the flagged ones (is_active=False)

The post-onboarding verifier (core.claude_validator.verify_onboarded_company)
added up to five projects per company from Claude's "missing_projects" with
only a length check. Its log records 480 adds, 442 still on file on
2026-09-28, at an estimated precision of 0.35-0.45: "Klow Property, British
Columbia", "Nevada Gold Projects", "James Bay". New adds now pass the shared
name rules in strict mode and must appear in the fetched page text; this runs
the same name rules over the old ones. (The page-text check cannot be
replayed offline, so this finds fewer than the verifier would now reject.)

A flagged project that anything points at -- resource estimates, studies,
documents, linked news, company resources -- is listed but never hidden.
--apply sets is_active=False (reversible; nothing is deleted). That hides the
rows from public profiles, tools and the sitemap, so review the dry run first.
The backup (backend/data_backups/audit_verifier_projects-<timestamp>.json)
holds each hidden row's id, name and reason.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core.claude_validator import project_name_rejection_reason
from core.models import (
    CompanyPerson, CompanyResource, CompanyVerificationLog, Document, EconomicStudy,
    NewsRelease, Project, ResourceEstimate,
)

ADDED_PREFIX = 'Added project: '


def verifier_added_projects() -> list[Project]:
    """Projects whose company's verification log records adding that name."""
    added = defaultdict(set)
    for company_id, fixes in CompanyVerificationLog.objects.values_list('company_id', 'fixes_applied'):
        for fix in fixes or []:
            if isinstance(fix, str) and fix.startswith(ADDED_PREFIX):
                added[company_id].add(fix[len(ADDED_PREFIX):].strip().lower())
    projects = []
    for p in Project.objects.filter(company_id__in=added).select_related('company').order_by('id'):
        if p.name.strip().lower() in added[p.company_id]:
            projects.append(p)
    return projects


def linked_project_ids(ids) -> set:
    linked = set()
    for model in (ResourceEstimate, EconomicStudy, Document, NewsRelease, CompanyResource):
        linked.update(
            model.objects.filter(project_id__in=ids).values_list('project_id', flat=True).distinct()
        )
    return linked


def plan() -> list[dict]:
    projects = verifier_added_projects()
    ids = [p.id for p in projects]
    linked = linked_project_ids(ids)
    people = defaultdict(list)
    for company_id, full_name in CompanyPerson.objects.filter(
            company_id__in={p.company_id for p in projects}).values_list('company_id', 'full_name'):
        people[company_id].append(full_name)

    rows = []
    for p in projects:
        reason = project_name_rejection_reason(
            p.name, company_name=p.company.name, people=people[p.company_id], strict=True,
        )
        rows.append({
            'id': p.id, 'name': p.name, 'company': p.company.name,
            'is_active': p.is_active, 'reason': reason, 'linked': p.id in linked,
        })
    return rows


class Command(BaseCommand):
    help = "Flag (and optionally hide) verifier-added projects that fail the name rules."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='Set is_active=False on flagged, unlinked rows (after a JSON backup).')

    def handle(self, *args, **opts):
        rows = plan()
        flagged = [r for r in rows if r['reason'] and r['is_active']]
        self.stdout.write(f'{len(rows)} verifier-added project(s) on file; {len(flagged)} active and flagged.')
        for reason, n in Counter(r['reason'] for r in flagged).most_common():
            self.stdout.write(f'  {reason:40s} {n}')
        for r in flagged:
            note = '  (linked -- kept)' if r['linked'] else ''
            self.stdout.write(
                f"    {r['id']:>5} {r['company'][:26]:26s} {r['name'][:44]:44s} {r['reason']}{note}"
            )

        to_hide = [r for r in flagged if not r['linked']]
        self.stdout.write(f'\n{len(to_hide)} project(s) would be hidden.')
        if not opts['apply']:
            self.stdout.write(self.style.NOTICE('Dry run - nothing written. Re-run with --apply.'))
            return
        if not to_hide:
            return

        folder = Path(settings.BASE_DIR) / 'data_backups'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"audit_verifier_projects-{timezone.now():%Y%m%dT%H%M%S}.json"
        path.write_text(json.dumps(to_hide, indent=1, ensure_ascii=False), encoding='utf-8')
        self.stdout.write(f'Backup: {path}')

        with transaction.atomic():
            written = Project.objects.filter(
                id__in=[r['id'] for r in to_hide], is_active=True,
            ).update(is_active=False)
        self.stdout.write(self.style.SUCCESS(f'{written} project(s) hidden (is_active=False).'))
