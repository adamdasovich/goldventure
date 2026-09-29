"""
Review projects whose 'production' stage may have come from their name.

    manage.py review_production_stages                       # list, with a proposed stage
    manage.py review_production_stages --apply --ids 424,368 # re-stage the chosen rows only

Until 2026-09-28 every onboarding path read 'mine' in a project name as
production, and the command copy matched substrings, so 'Mineral Creek',
'Coppermine River' and 'Miller' qualified too. 41 projects were production
on that day and most were explorers: Coppermine River, Miller Gold, Mine
Centre, Atlanta Gold Mine, Kay Mine, Scottie Gold Mine.

Some of the 41 really are producers (Haile, Didipio, Avino), and nothing
records where a stage came from, so no rule can pick the wrong ones out.
This lists every production row with what the current name rule says and the
floor its resource estimates and studies prove; --apply changes only the ids
you pass. The backup (backend/data_backups/review_production_stages-
<timestamp>.json) holds each changed row's old and new stage.
"""

from __future__ import annotations

import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from core.claude_validator import infer_project_stage_from_name
from core.models import EconomicStudy, Project, ResourceEstimate

STAGE_RANK = {key: i for i, (key, _) in enumerate(Project.PROJECT_STAGES)}
STUDY_STAGE = {'pea': 'pea', 'pfs': 'pfs', 'fs': 'fs', 'updated_fs': 'fs'}


def proposals() -> list[dict]:
    """Every production project, with the stage the evidence supports."""
    rows = list(
        Project.objects.filter(project_stage='production').select_related('company').order_by('id')
    )
    ids = [p.id for p in rows]
    with_resources = set(
        ResourceEstimate.objects.filter(project_id__in=ids).values_list('project_id', flat=True)
    )
    studies = {}
    for pid, study_type in EconomicStudy.objects.filter(project_id__in=ids).values_list(
            'project_id', 'study_type'):
        stage = STUDY_STAGE.get(study_type)
        if stage and STAGE_RANK[stage] > STAGE_RANK.get(studies.get(pid, ''), -1):
            studies[pid] = stage

    out = []
    for p in rows:
        by_name = infer_project_stage_from_name(p.name)
        proposed = by_name
        floor = studies.get(p.id) or ('resource' if p.id in with_resources else '')
        if floor and STAGE_RANK[floor] > STAGE_RANK[proposed]:
            proposed = floor
        out.append({
            'id': p.id, 'name': p.name, 'company': p.company.name,
            'old': p.project_stage, 'by_name': by_name, 'floor': floor,
            'new': proposed,
        })
    return out


class Command(BaseCommand):
    help = "List production-stage projects that may be name-derived; re-stage chosen ids."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='Write the proposed stage for --ids (after a JSON backup).')
        parser.add_argument('--ids', default='',
                            help='Comma-separated project ids to re-stage. Required with --apply.')

    def handle(self, *args, **opts):
        rows = proposals()
        self.stdout.write(f'{len(rows)} production-stage project(s):')
        for r in rows:
            marker = ' ' if r['new'] == 'production' else '*'
            self.stdout.write(
                f"  {marker} {r['id']:>5} {r['company'][:28]:28s} {r['name'][:40]:40s} "
                f"name rule: {r['by_name']:<20s} floor: {r['floor'] or '-':<9s} -> {r['new']}"
            )
        self.stdout.write('\n* = the current name rule would not say production.')

        if not opts['apply']:
            self.stdout.write(self.style.NOTICE(
                'Dry run - nothing written. Pick the explorers and re-run with --apply --ids ...'
            ))
            return
        try:
            wanted = {int(x) for x in opts['ids'].split(',') if x.strip()}
        except ValueError:
            raise CommandError('--ids must be comma-separated integers')
        if not wanted:
            raise CommandError(
                '--apply needs --ids: some production rows are real producers, so '
                'nothing is re-staged without a human choosing it.'
            )
        changes = [r for r in rows if r['id'] in wanted and r['new'] != r['old']]
        unknown = wanted - {r['id'] for r in rows}
        if unknown:
            self.stdout.write(self.style.WARNING(f'Not production-stage, skipped: {sorted(unknown)}'))
        if not changes:
            self.stdout.write('Nothing to change.')
            return

        folder = Path(settings.BASE_DIR) / 'data_backups'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"review_production_stages-{timezone.now():%Y%m%dT%H%M%S}.json"
        path.write_text(json.dumps(changes, indent=1, ensure_ascii=False), encoding='utf-8')
        self.stdout.write(f'Backup: {path}')

        written = 0
        with transaction.atomic():
            for c in changes:
                written += Project.objects.filter(id=c['id'], project_stage=c['old']).update(
                    project_stage=c['new']
                )
        self.stdout.write(self.style.SUCCESS(f'{written} project stage(s) updated.'))
