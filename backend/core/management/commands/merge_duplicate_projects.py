"""
Merge project rows that describe the same asset under different names.

Reports name one asset several ways — "Ixtaca", "Ixtaca Project", "Ixtaca
Gold-Silver Project", "Ixtaca (Tuligtic Property)" — and extract_resources
originally matched project names exactly, so each variant created its own
Project. Almaden's single Ixtaca deposit ended up as six rows, which duplicated
it through Grade Ranker and made Resource Growth read as six one-report
projects.

Projects are grouped per company by their identifying tokens (parentheticals,
punctuation and structural words like "project"/"property" removed), merging
only when the token sets are *equal*. That keeps "True North Gold Mine" and
"True North Gold Project" together while leaving genuinely different names —
"Ixtaca" and "Tuligtic" — apart.

An earlier version also merged on strict subset. It over-merged: "Uravan
Properties" reduces to {uravan}, a subset of all three of Urano's Northern,
Central and Southern Uravan Districts, so union-find pulled three distinct
districts into one row. Equality-only leaves a few variants unmerged
("Ixtaca Gold-Silver Project" keeps its own row) — the right trade, since
merging two real projects destroys data while a leftover duplicate does not.

Within a group the survivor is the project with the most resource estimates,
then the most linked news releases, then a filled-in country and commodity,
then the lowest id. Estimates-then-id alone kept the empty 'Spur Gold Copper
Project' (0 releases) over 'Spur Project' (127) and 'Gabbs Project, Nevada'
over 'Gabbs Project' (38).

Every row pointing at a duplicate is moved to the survivor before the
duplicate is deleted — found from Project's relations, not a hand list. The
hand list covered ResourceEstimate, EconomicStudy and Document only, so a merge
set NewsRelease.project to NULL (22 of the 80 outstanding pairs had release
links on both sides) and cascade-deleted CompanyResource rows, with no record.
A flagged duplicate passes its flag to the survivor. Every duplicate's
aliases and name become the survivor's aliases, so a scrape or headline using
an old name still finds the project (core.claude_validator.find_existing_project,
core.project_linking).

Usage:
    python manage.py merge_duplicate_projects            # dry run (the default)
    python manage.py merge_duplicate_projects --apply    # write, after a JSON backup

The backup (backend/data_backups/merge_duplicate_projects-<timestamp>.json)
holds each deleted row, the ids of every row moved off it and the survivor's
aliases before and after.
"""

import json
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Count
from django.forms.models import model_to_dict
from django.utils import timezone

from core.models import (
    Company, NewsRelease, Project, ResourceEstimate,
)
from core.project_linking import clear_alias_cache

NOISE_WORDS = {
    # Structural words only. Commodity names are deliberately NOT noise:
    # stripping them collapsed "Nickel Island Property" to "Island", which then
    # matched "Rice Island Property" — two unrelated Wolfden assets.
    'project', 'projects', 'property', 'properties', 'deposit', 'deposits',
    'mine', 'mines', 'complex', 'claims', 'claim', 'the', 'and',
}


def identity_tokens(name):
    text = re.sub(r'\([^)]*\)', ' ', name or '')
    text = re.sub(r'[^a-z0-9\s]', ' ', text.lower())
    return frozenset(t for t in text.split() if t and t not in NOISE_WORDS)


# Cases where one asset is reported under names that share no identifying token,
# so no automatic rule can connect them without also merging real neighbours.
# Each entry is (company name, [names that are the same asset]); the names are
# matched case-insensitively and exactly, so this cannot drift onto a new
# project. Add an entry only after confirming the asset from the reports —
# Erdene's "Bayan Khundii" and "Bayan Khundii and Dark Horse" are deliberately
# absent, because Dark Horse is a separate deposit.
CURATED_ALIASES = [
    # Ixtaca is the deposit; Tuligtic is the property that hosts it.
    ('Almaden Minerals', [
        'Ixtaca Project',
        'Ixtaca Gold-Silver Project',
        'Tuligtic Project',
    ]),
    # 1911 Gold's True North mine and mill are reported as both "Mine" and
    # "Complex". Ogama-Rockland is a separate deposit and stays out.
    ('1911 Gold Corporation', [
        'True North Gold Mine',
        'True North Complex',
    ]),
]


def _project_relations():
    """Every foreign key pointing at Project, read from the model.

    Anything but a plain ForeignKey stops the merge: a new one-to-one or
    many-to-many onto Project needs its own handling, and deleting the
    duplicate would otherwise cascade or orphan it without a word.
    """
    relations = []
    for rel in Project._meta.related_objects:
        if rel.many_to_many or rel.one_to_one or not rel.field.concrete:
            raise RuntimeError(
                f'merge_duplicate_projects cannot re-point {rel.related_model.__name__}.'
                f'{rel.field.name} ({type(rel.field).__name__}); add handling first.'
            )
        relations.append((rel.related_model, rel.field.name))
    return relations


def _alias_key(text):
    """Case, accents and spacing folded, as upsert_project_rows compares aliases."""
    decomposed = unicodedata.normalize('NFKD', text or '')
    plain = ''.join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r'\s+', ' ', plain).strip().casefold()


def merged_aliases(survivor, duplicates):
    """The survivor's aliases after a merge: its own, then each duplicate's
    aliases and name, whitespace-tidied and without repeats or the
    survivor's own name.

    Review finding 3: a merge deleted the duplicates' aliases with them, and
    their names too, so the next scrape reading a duplicate's name ("Ixtaca
    (Tuligtic Property)") and the linker reading an alias ("El Domo") found
    nothing to match.
    """
    seen = {_alias_key(survivor.name)}
    out = []
    for text in list(survivor.aliases or []) + [
            t for p in duplicates for t in list(p.aliases or []) + [p.name]]:
        if not isinstance(text, str):
            continue
        text = re.sub(r'\s+', ' ', text).strip()
        key = _alias_key(text)
        if key and key not in seen:
            seen.add(key)
            out.append(text)
    return out


def snapshot(survivor, duplicates):
    """What a merge will change: each duplicate row, the ids moved off it and
    the survivor's aliases before and after."""
    ids = [p.id for p in duplicates]
    moved = {}
    for model, field in _project_relations():
        rows = model._base_manager.filter(**{f'{field}__in': ids}).values_list('id', field)
        if rows:
            moved[f'{model.__name__}.{field}'] = [[rid, pid] for rid, pid in rows]
    return {
        'survivor_id': survivor.id,
        'survivor_name': survivor.name,
        'survivor_aliases_before': list(survivor.aliases or []),
        'survivor_aliases_after': merged_aliases(survivor, duplicates),
        'deleted': [model_to_dict(p) for p in duplicates],
        'moved': moved,
    }


def merge_into(survivor, duplicates):
    """Move every row off `duplicates` onto `survivor`, carry their aliases
    and names into the survivor's aliases, then delete them.

    Returns {relation: rows moved}. Call inside a transaction.
    """
    ids = [p.id for p in duplicates]
    moved = {}
    for model, field in _project_relations():
        moved[f'{model.__name__}.{field}'] = model._base_manager.filter(
            **{f'{field}__in': ids},
        ).update(**{field: survivor})
    aliases = merged_aliases(survivor, duplicates)
    if aliases != list(survivor.aliases or []):
        # A queryset update, as upsert_project_rows does: Project.save() also
        # unflags the company's other flagship rows.
        Project.objects.filter(id=survivor.id).update(aliases=aliases, updated_at=timezone.now())
        survivor.aliases = aliases
    if any(p.is_flagship for p in duplicates) and not survivor.is_flagship:
        survivor.is_flagship = True
        survivor.save(update_fields=['is_flagship', 'updated_at'])
    Project.objects.filter(id__in=ids).delete()
    # The update above sends no signal; release linking reads aliases from a
    # per-process cache that a Project save or delete clears.
    clear_alias_cache()
    return moved


def write_backup(entries):
    folder = Path(settings.BASE_DIR) / 'data_backups'
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'merge_duplicate_projects-{timezone.now():%Y%m%dT%H%M%S}.json'
    path.write_text(json.dumps(entries, indent=1, default=str, ensure_ascii=False),
                    encoding='utf-8')
    return path


class Command(BaseCommand):
    help = "Merge duplicate Project rows created from naming variants (dry run unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='Merge for real, after a JSON backup. Default is a dry run.')
        # Kept so an old invocation still does what it says; a dry run is the
        # default now, and --dry-run wins over --apply.
        parser.add_argument('--dry-run', action='store_true',
                            help='Report only (the default).')

    def handle(self, *args, **opts):
        dry_run = opts['dry_run'] or not opts['apply']
        plan = []

        for company in Company.objects.filter(is_deleted=False).iterator():
            projects = list(Project.objects.filter(company=company))
            if len(projects) < 2:
                continue

            for survivor, duplicates in self._group(projects):
                if not duplicates:
                    continue
                plan.append((survivor, duplicates))
                names = ', '.join(f'"{p.name}"' for p in duplicates)
                self.stdout.write(
                    f'  {company.name[:28]:28s} keep "{survivor.name}" '
                    f'<- {len(duplicates)} dup(s): {names}'
                )

        merged_rows = sum(len(d) for _, d in plan)
        if dry_run:
            self.stdout.write(self.style.SUCCESS(
                f'\n{len(plan)} group(s), {merged_rows} duplicate project(s) would be merged'
            ))
            self.stdout.write(self.style.NOTICE('Dry run — nothing written. Re-run with --apply.'))
            return
        if not plan:
            self.stdout.write('Nothing to merge.')
            return

        # The backup is written before anything changes, so a failure part-way
        # still leaves a record of every group.
        path = write_backup([snapshot(s, d) for s, d in plan])
        self.stdout.write(f'Backup: {path}')

        totals = defaultdict(int)
        for survivor, duplicates in plan:
            with transaction.atomic():
                for relation, n in merge_into(survivor, duplicates).items():
                    totals[relation] += n
        moved = ', '.join(f'{n} {rel}' for rel, n in sorted(totals.items()) if n) or 'no rows'
        self.stdout.write(self.style.SUCCESS(
            f'\n{len(plan)} group(s), {merged_rows} duplicate project(s) merged; moved {moved}'
        ))

    def _group(self, projects):
        """Return [(survivor, [duplicates])] for one company."""
        tokenized = [(p, identity_tokens(p.name)) for p in projects]
        tokenized = [(p, t) for p, t in tokenized if t]

        # A curated alias forces one shared token set across its listed names,
        # which then flows through the normal equality grouping below.
        company_name = projects[0].company.name
        for alias_company, names in CURATED_ALIASES:
            if alias_company.lower() != company_name.lower():
                continue
            lowered = {n.lower() for n in names}
            shared = frozenset({'curated-alias', alias_company.lower(), names[0].lower()})
            tokenized = [(p, shared if p.name.lower() in lowered else t)
                         for p, t in tokenized]

        # Union-find over token-set equality. Equality is transitive, so this is
        # just a grouping; it stays as union-find only so a looser relation
        # can be reintroduced later without restructuring.
        parent = {p.id: p.id for p, _ in tokenized}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        for i, (pa, ta) in enumerate(tokenized):
            for pb, tb in tokenized[i + 1:]:
                # Equality only. The subset rule let a short generic name
                # ("Uravan Properties") bridge three distinct districts through
                # union-find, and produced 131 merges where many were wrong.
                if ta == tb:
                    union(pa.id, pb.id)

        clusters = defaultdict(list)
        by_id = {p.id: p for p, _ in tokenized}
        for pid in parent:
            clusters[find(pid)].append(by_id[pid])

        def per_project(model):
            return {
                row['project_id']: row['n']
                for row in model.objects
                .filter(project_id__in=by_id)
                .values('project_id')
                .annotate(n=Count('id'))
            }

        estimates = per_project(ResourceEstimate)
        releases = per_project(NewsRelease)

        def completeness(p):
            country = (p.country or '').strip().lower()
            return int(bool(country) and country != 'unknown') + int(bool(p.primary_commodity))

        result = []
        for members in clusters.values():
            if len(members) < 2:
                continue
            members.sort(key=lambda p: (
                -estimates.get(p.id, 0), -releases.get(p.id, 0), -completeness(p), p.id,
            ))
            result.append((members[0], members[1:]))
        return result
