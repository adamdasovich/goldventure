"""
Create missing Project rows and add aliases to existing ones, from a JSON spec.

Written for b105: on 2026-09-28, 54 huntable technical-report flags matched no
project (report_hunt_backlog section 5), because the company had no row for
the project the headline names (Silverco's La Negra Mine, ONGold's Monument
Bay, RUA's Auld Creek ...) or the headline uses another name for a row that
exists (Salazar's "El Domo" for Curipamba, Emerita's "IBW"). Nothing can
auto-queue a report for a flag with no project, and no release can be linked
to one.

    python manage.py upsert_project_rows --file spec.json           # dry run
    python manage.py upsert_project_rows --file spec.json --apply

The spec is a list of rows (or {"rows": [...]}):

    {"company_id": 394, "company": "Salazar Resources Ltd.",
     "name": "Curipamba", "aliases": ["El Domo"],
     "evidence": [16205], "note": "why"}
    {"company_id": 153, "name": "Tulkubash Gold Project", "commodity": "gold",
     "country": "Kyrgyzstan", "province_state": "", "stage": "resource",
     "aliases": ["Tulkubash"]}

A row whose name is already the company's (compared without case, accents or
spacing) gains the aliases it lacks and nothing else: stage, commodity and
country of existing rows are never changed here. "project_id" names the row
to add aliases to when its stored name differs. Otherwise a new row is
created, which needs commodity, country and stage (Project.COMMODITY_TYPES and
PROJECT_STAGES keys). Refused, and reported: a new name whose core is an
existing row's ("Monument Bay Gold Project" beside "Monument Bay"), an alias
that is another of the company's projects' name or alias (it would make both
ambiguous), an alias the matchers could never use, and a "company" that is
not the named company_id's name. "evidence" and "note" are printed, not
stored. New rows are active, not flagship.

--apply writes every existing row it will touch (full field dump) and the
rows it will create to data_backups/upsert_project_rows-<timestamp>.json
first, then adds the created ids to that file.
"""

import argparse
import json
import re
import unicodedata

from django.core.management.base import BaseCommand, CommandError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.utils import timezone

from core.models import Company, Project
from core.project_linking import _alias_variants, clear_alias_cache, project_core_stem

from ._release_backup import rows_as_dicts, write_backup

COMMAND = 'upsert_project_rows'


def fold(text):
    """Case, accents and spacing folded: 'Stavaträsk ' == 'stavatrask'."""
    decomposed = unicodedata.normalize('NFKD', text or '')
    plain = ''.join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r'\s+', ' ', plain).strip().casefold()


def load_spec(path):
    try:
        with open(path, encoding='utf-8') as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise CommandError(f"Cannot read {path}: {exc}")
    rows = data.get('rows') if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise CommandError('The spec must be a list of rows or {"rows": [...]}')
    return rows


class Command(BaseCommand):
    help = "Create missing Project rows and add aliases to existing ones from a JSON spec (dry run by default)."

    def add_arguments(self, parser):
        parser.add_argument('--file', required=True, help='JSON spec (see the module docstring).')
        parser.add_argument('--apply', action='store_true', help='Write (default: dry run).')
        parser.add_argument('--backup-dir', default=None, help=argparse.SUPPRESS)

    def handle(self, *args, **opts):
        rows = load_spec(opts['file'])
        stages = {k for k, _ in Project.PROJECT_STAGES}
        commodities = {k for k, _ in Project.COMMODITY_TYPES}

        creates, alias_updates, unchanged, refused = [], {}, [], []
        # Names and aliases claimed so far, per company, including this spec's
        # own earlier rows, so two spec rows cannot claim one alias either.
        claimed = {}

        def claims_for(company_id):
            if company_id not in claimed:
                taken = {}
                for p in Project.objects.filter(company_id=company_id):
                    taken.setdefault(fold(p.name), p.id)
                    for a in p.aliases or []:
                        if isinstance(a, str):
                            taken.setdefault(fold(a), p.id)
                claimed[company_id] = taken
            return claimed[company_id]

        for n, spec in enumerate(rows, 1):
            label = f"row {n}"
            if not isinstance(spec, dict):
                refused.append((label, 'not an object'))
                continue
            name = (spec.get('name') or '').strip()
            label = f"row {n} '{name}'"
            try:
                company = Company.objects.get(id=int(spec.get('company_id')))
            except (TypeError, ValueError, Company.DoesNotExist):
                refused.append((label, f"no company {spec.get('company_id')!r}"))
                continue
            label = f"row {n} {company.name} / '{name}'"
            if spec.get('company') and fold(spec['company']) != fold(company.name):
                refused.append((label, f"company_id {company.id} is {company.name!r}, "
                                       f"not {spec['company']!r}"))
                continue
            aliases = spec.get('aliases') or []
            if not isinstance(aliases, list) or not all(isinstance(a, str) for a in aliases):
                refused.append((label, 'aliases must be a list of strings'))
                continue
            aliases = [a.strip() for a in aliases if a.strip()]
            if not name and not spec.get('project_id'):
                refused.append((label, 'no name'))
                continue

            existing = self._find_existing(company, name, spec.get('project_id'))
            if isinstance(existing, str):
                refused.append((label, existing))
                continue
            taken = claims_for(company.id)
            own_id = existing.id if existing else None

            problem = None
            for alias in aliases:
                owner = taken.get(fold(alias))
                if owner is not None and owner != own_id:
                    problem = (f"alias {alias!r} is already project #{owner}'s name or alias "
                               f"at {company.name}" if owner != 'new'
                               else f"alias {alias!r} is claimed by another row of this spec")
                    break
                if not _alias_variants(alias):
                    problem = f"alias {alias!r} is too short or too generic to ever match"
                    break
            if problem:
                refused.append((label, problem))
                continue

            if existing is not None:
                have = {fold(a) for a in existing.aliases or [] if isinstance(a, str)}
                have.add(fold(existing.name))
                new = []
                for alias in aliases:
                    if fold(alias) not in have:
                        have.add(fold(alias))
                        new.append(alias)
                if not new:
                    unchanged.append((existing, spec))
                    continue
                entry = alias_updates.setdefault(existing.id, [existing, [], spec])
                entry[1].extend(new)
                for alias in new:
                    taken[fold(alias)] = existing.id
                continue

            # A new row.
            core = project_core_stem(name)
            twin = None
            if core:
                twin = next((p for p in Project.objects.filter(company=company)
                             if project_core_stem(p.name) == core), None)
            if twin is not None:
                refused.append((label, f"probable duplicate of #{twin.id} '{twin.name}' (both read "
                                       f"'{core}'); give project_id {twin.id} to add aliases to it"))
                continue
            if fold(name) in taken:
                refused.append((label, f"name is already project #{taken[fold(name)]}'s alias "
                                       f"or a row of this spec"))
                continue
            commodity = (spec.get('commodity') or '').strip()
            stage = (spec.get('stage') or '').strip()
            if commodity not in commodities:
                refused.append((label, f"commodity {commodity!r} is not a Project.COMMODITY_TYPES key"))
                continue
            if stage not in stages:
                refused.append((label, f"stage {stage!r} is not a Project.PROJECT_STAGES key"))
                continue
            if not isinstance(spec.get('country'), str):
                refused.append((label, 'country missing (use "" when the releases do not say)'))
                continue
            row = {
                'company_id': company.id, 'company': company.name, 'name': name,
                'primary_commodity': commodity, 'project_stage': stage,
                'country': spec['country'].strip(),
                'province_state': (spec.get('province_state') or '').strip(),
                'aliases': aliases, 'evidence': spec.get('evidence') or [],
                'note': spec.get('note') or '',
            }
            creates.append(row)
            taken[fold(name)] = 'new'
            for alias in aliases:
                taken[fold(alias)] = 'new'

        self._report(creates, alias_updates, unchanged, refused)

        if not opts['apply']:
            self.stdout.write(self.style.WARNING('Dry run: nothing written. Re-run with --apply.'))
            return
        if not creates and not alias_updates:
            self.stdout.write('Nothing to write.')
            return

        touched = [entry[0] for entry in alias_updates.values()]
        payload = {
            'command': COMMAND,
            'spec_file': str(opts['file']),
            'existing_rows_before': rows_as_dicts(touched),
            'aliases_added': {str(pid): new for pid, (_, new, _) in alias_updates.items()},
            'rows_to_create': creates,
            'created_ids': [],
        }
        path = write_backup(COMMAND, payload, opts['backup_dir'])
        self.stdout.write(f"Backup written: {path}")

        created_ids = []
        with transaction.atomic():
            for pid, (project, new, _) in alias_updates.items():
                # A queryset update, not save(): Project.save() also unflags
                # the company's other flagship rows, which is not this
                # command's business.
                current = Project.objects.select_for_update().get(id=pid).aliases or []
                Project.objects.filter(id=pid).update(
                    aliases=list(current) + new, updated_at=timezone.now())
            for row in creates:
                project = Project(
                    company_id=row['company_id'], name=row['name'],
                    primary_commodity=row['primary_commodity'],
                    project_stage=row['project_stage'], country=row['country'],
                    province_state=row['province_state'], aliases=row['aliases'],
                    is_flagship=False, is_active=True,
                )
                project.save()
                created_ids.append(project.id)
        clear_alias_cache()

        payload['created_ids'] = created_ids
        with open(path, 'w', encoding='utf-8') as fh:
            json.dump(payload, fh, cls=DjangoJSONEncoder, indent=1, ensure_ascii=False)
        self.stdout.write(self.style.SUCCESS(
            f"Created {len(created_ids)} project rows {created_ids}; added aliases to "
            f"{len(alias_updates)} rows. Other processes see new aliases within five minutes "
            f"(core.project_linking.ALIAS_CACHE_SECONDS)."))

    def _find_existing(self, company, name, project_id):
        """The existing row this spec row names, None for a new one, or a refusal."""
        if project_id:
            try:
                project = Project.objects.get(id=int(project_id))
            except (TypeError, ValueError, Project.DoesNotExist):
                return f"no project {project_id!r}"
            if project.company_id != company.id:
                return f"project #{project.id} belongs to company {project.company_id}, not {company.id}"
            return project
        folded = fold(name)
        matches = [p for p in Project.objects.filter(company=company).order_by('id')
                   if fold(p.name) == folded]
        if len(matches) > 1:
            return (f"{len(matches)} rows are named this ({', '.join(f'#{p.id}' for p in matches)}); "
                    f"give project_id")
        return matches[0] if matches else None

    def _report(self, creates, alias_updates, unchanged, refused):
        w = self.stdout.write
        w(f"Rows to create: {len(creates)}")
        for row in creates:
            where = ', '.join(x for x in (row['province_state'], row['country']) if x) or 'country blank'
            w(f"  + {row['company']} (#{row['company_id']}): '{row['name']}' {row['primary_commodity']}, "
              f"{row['project_stage']}, {where}; aliases {row['aliases']}")
            if row['evidence'] or row['note']:
                w(f"      evidence {row['evidence']} {row['note']}")
        w(f"Existing rows gaining aliases: {len(alias_updates)}")
        for project, new, spec in alias_updates.values():
            w(f"  ~ #{project.id} {project.company.name}: '{project.name}' "
              f"{list(project.aliases or [])} + {new}")
            if spec.get('evidence') or spec.get('note'):
                w(f"      evidence {spec.get('evidence') or []} {spec.get('note') or ''}")
        w(f"Already as specified: {len(unchanged)}")
        for project, _ in unchanged:
            w(f"  = #{project.id} '{project.name}' {project.aliases}")
        w(f"Refused: {len(refused)}")
        for label, reason in refused:
            w(f"  ! {label}: {reason}")
