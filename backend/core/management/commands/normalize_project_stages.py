"""
Put every Project.project_stage on a valid key, and raise stages to the floor
their structured data proves.

    manage.py normalize_project_stages                    # dry run: counts and samples
    manage.py normalize_project_stages --only invalid     # just the invalid keys
    manage.py normalize_project_stages --only floors      # just the floors
    manage.py normalize_project_stages --apply            # write, after a JSON backup

Two passes, invalid keys first so the floor compares valid stages:

1. Invalid keys. On 2026-09-28, 507 of 1,359 projects held a value that is not
   a PROJECT_STAGES key — 'exploration' 500 (440 of the verifier's 442
   auto-adds), blank 5, 'operation' 1, 'feasibility' 1 — and every stage
   filter treated them as unknown. They are mapped with
   core.models.mining.normalize_project_stage, the same function Project.save()
   now applies to new writes ('exploration' -> early_exploration,
   'feasibility' -> fs, 'operation' -> production, blank -> early_exploration).

2. Floors. A project with a ResourceEstimate is at least 'resource'; one with
   an EconomicStudy is at least that study's stage (pea, pfs, fs). 45 projects
   sat below their floor — Mt Todd 'exploration' beside a feasibility study,
   Gunnison early_exploration beside a PEA. A stage is only ever raised:
   production, care_maintenance, closed and anything else already at or above
   the floor are left alone.

Both passes change the stage badge on public profiles, so the dry run is for
review before --apply. The backup (backend/data_backups/
normalize_project_stages-<timestamp>.json) holds each row's old and new stage.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core.models import EconomicStudy, Project, ResourceEstimate
from core.models.mining import normalize_project_stage

# PROJECT_STAGES order is the lifecycle order; care_maintenance and closed sit
# after production, so no study floor can pull them back.
STAGE_RANK = {key: i for i, (key, _) in enumerate(Project.PROJECT_STAGES)}
STUDY_FLOOR = {'pea': 'pea', 'pfs': 'pfs', 'fs': 'fs', 'updated_fs': 'fs'}


def floor_stages() -> dict[int, str]:
    """{project_id: the highest stage its estimates and studies prove}."""
    floors: dict[int, str] = {}

    def raise_to(pid, stage):
        if pid not in floors or STAGE_RANK[stage] > STAGE_RANK[floors[pid]]:
            floors[pid] = stage

    for pid in ResourceEstimate.objects.values_list('project_id', flat=True).distinct():
        raise_to(pid, 'resource')
    for pid, study_type in EconomicStudy.objects.values_list('project_id', 'study_type'):
        stage = STUDY_FLOOR.get(study_type)
        if stage:
            raise_to(pid, stage)
    return floors


def plan_changes(only: str | None = None) -> list[dict]:
    """[{id, name, company, old, new, reason}] — nothing is written."""
    floors = floor_stages() if only != 'invalid' else {}
    changes = []
    rows = Project.objects.select_related('company').only(
        'id', 'name', 'project_stage', 'company__name',
    ).order_by('id')
    for p in rows.iterator(chunk_size=1000):
        old = p.project_stage
        new, reasons = old, []
        if only != 'floors':
            valid = normalize_project_stage(old)
            if valid != old:
                new = valid
                reasons.append(f'invalid key {old!r}')
        floor = floors.get(p.id)
        # Ranked on the valid key, so `--only floors` still lifts an
        # 'exploration' row that sits below its floor.
        if floor and STAGE_RANK[normalize_project_stage(new)] < STAGE_RANK[floor]:
            new = floor
            reasons.append(f'floor {floor}')
        if new != old:
            changes.append({
                'id': p.id, 'name': p.name, 'company': p.company.name,
                'old': old, 'new': new, 'reason': '; '.join(reasons),
            })
    return changes


class Command(BaseCommand):
    help = "Map invalid project stages to valid keys and raise stages to their data floor."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='Write the changes (after a JSON backup). Default is a dry run.')
        parser.add_argument('--only', choices=['invalid', 'floors'], default=None,
                            help='Run one pass only.')
        parser.add_argument('--samples', type=int, default=40,
                            help='Changes to print (default 40).')

    def handle(self, *args, **opts):
        changes = plan_changes(opts['only'])

        transitions = Counter((c['old'] or '(blank)', c['new']) for c in changes)
        for (old, new), n in transitions.most_common():
            self.stdout.write(f'  {old:>20s} -> {new:20s} {n}')
        floor_rows = [c for c in changes if 'floor' in c['reason']]
        if floor_rows:
            self.stdout.write(f'\nFloor raises (first {min(len(floor_rows), opts["samples"])}):')
        for c in floor_rows[:opts['samples']]:
            self.stdout.write(
                f"  {c['id']:>5} {c['company'][:24]:24s} {c['name'][:36]:36s} "
                f"{c['old'] or '(blank)'} -> {c['new']} ({c['reason']})"
            )
        self.stdout.write(f'\n{len(changes)} project stage(s) to change.')

        if not opts['apply']:
            self.stdout.write(self.style.NOTICE('Dry run - nothing written. Re-run with --apply.'))
            return
        if not changes:
            return

        folder = Path(settings.BASE_DIR) / 'data_backups'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"normalize_project_stages-{timezone.now():%Y%m%dT%H%M%S}.json"
        path.write_text(json.dumps(changes, indent=1, ensure_ascii=False), encoding='utf-8')
        self.stdout.write(f'Backup: {path}')

        written = 0
        with transaction.atomic():
            for c in changes:
                # update(), not save(): no flagship side effects, and the old
                # value in the filter skips a row edited since the scan.
                written += Project.objects.filter(
                    id=c['id'], project_stage=c['old'],
                ).update(project_stage=c['new'])
        self.stdout.write(self.style.SUCCESS(f'{written} project stage(s) updated.'))
