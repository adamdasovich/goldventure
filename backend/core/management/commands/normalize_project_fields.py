"""
Put Project.primary_commodity on a model key and Project.country on one
spelling.

    manage.py normalize_project_fields                     # dry run: counts and samples
    manage.py normalize_project_fields --only commodity    # just the commodity codes
    manage.py normalize_project_fields --only country      # just the countries
    manage.py normalize_project_fields --apply             # write, after a JSON backup

Commodity. On 2026-09-28, 16 projects held codes that are not
Project.COMMODITY_TYPES keys -- 'ree' 8, 'pgm' 5, 'base metals' 2, 'moly' 1 --
written by the old name guessers and score_commodity. The companies filter
never matches them. They map through core.claude_validator.normalize_commodity,
the function every writer now uses (ree -> rare_earths, pgm -> platinum,
moly -> molybdenum, base metals -> multi_metal).

    Run this in the same deploy as the rare-earth facet change (b59): the
    landing page's facet still queries 'ree', so moving the 8 rows first
    would drop them from it until that change is live.

Country. 36 rows held the literal 'Unknown', the Ivory Coast was stored under
two spellings (4 and 2 rows), and provinces and states sit in a country
column. They map through company_scraper.normalize_country, as new writes do.
A value that is not recognisably a place is left alone.

Both change what public profiles show, so review the dry run before --apply.
The backup (backend/data_backups/normalize_project_fields-<timestamp>.json)
holds every changed row's old and new value.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core.claude_validator import normalize_commodity
from core.models import Project
from mcp_servers.company_scraper import normalize_country


def plan_changes(only: str | None = None) -> list[dict]:
    """[{id, name, company, field, old, new}] -- nothing is written."""
    valid = {key for key, _ in Project.COMMODITY_TYPES}
    changes = []
    rows = Project.objects.select_related('company').only(
        'id', 'name', 'primary_commodity', 'country', 'company__name',
    ).order_by('id')
    for p in rows.iterator(chunk_size=1000):
        if only in (None, 'commodity') and p.primary_commodity and p.primary_commodity not in valid:
            new = normalize_commodity(p.primary_commodity)
            if new != p.primary_commodity:
                changes.append({'id': p.id, 'name': p.name, 'company': p.company.name,
                                'field': 'primary_commodity', 'old': p.primary_commodity, 'new': new})
        if only in (None, 'country') and p.country:
            new = normalize_country(p.country)[:100]
            if new != p.country:
                changes.append({'id': p.id, 'name': p.name, 'company': p.company.name,
                                'field': 'country', 'old': p.country, 'new': new})
    return changes


class Command(BaseCommand):
    help = "Map project commodity codes to model keys and countries to one spelling."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='Write the changes (after a JSON backup). Default is a dry run.')
        parser.add_argument('--only', choices=['commodity', 'country'], default=None,
                            help='Run one field only.')
        parser.add_argument('--samples', type=int, default=30,
                            help='Changes to print per field (default 30).')

    def handle(self, *args, **opts):
        changes = plan_changes(opts['only'])

        for field in ('primary_commodity', 'country'):
            rows = [c for c in changes if c['field'] == field]
            if not rows:
                continue
            self.stdout.write(f'\n{field}: {len(rows)} row(s)')
            for (old, new), n in Counter((c['old'], c['new'] or '(blank)') for c in rows).most_common():
                self.stdout.write(f'  {old[:30]:>30s} -> {new:24s} {n}')
            for c in rows[:opts['samples']]:
                self.stdout.write(
                    f"    {c['id']:>5} {c['company'][:24]:24s} {c['name'][:36]:36s} "
                    f"{c['old']!r} -> {c['new']!r}"
                )
        self.stdout.write(f'\n{len(changes)} value(s) to change.')

        if not opts['apply']:
            self.stdout.write(self.style.NOTICE('Dry run - nothing written. Re-run with --apply.'))
            return
        if not changes:
            return

        folder = Path(settings.BASE_DIR) / 'data_backups'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"normalize_project_fields-{timezone.now():%Y%m%dT%H%M%S}.json"
        path.write_text(json.dumps(changes, indent=1, ensure_ascii=False), encoding='utf-8')
        self.stdout.write(f'Backup: {path}')

        written = Counter()
        with transaction.atomic():
            for c in changes:
                # update(), not save(): no stage/flagship side effects, and the
                # old value in the filter skips a row edited since the scan.
                n = Project.objects.filter(id=c['id'], **{c['field']: c['old']}).update(
                    **{c['field']: c['new']}
                )
                written[c['field']] += n
        self.stdout.write(self.style.SUCCESS(
            f"Updated {written['primary_commodity']} commodity and {written['country']} country value(s)."
        ))
