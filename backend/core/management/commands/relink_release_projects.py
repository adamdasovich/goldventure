"""
Re-check existing NewsRelease.project links against the current matching rules.

    manage.py relink_release_projects                      # dry run: counts and samples
    manage.py relink_release_projects --since 2026-01-01   # recent releases only
    manage.py relink_release_projects --apply              # write, after a JSON backup

`link_release_projects` never overwrites a link, so the links the first
stem matcher wrote survive its fixes (core/project_linking.py rules 3-5).
Measured on 2026-09-28: 470 links at 14 companies whose project stem is part of
the company's own name ("Gunnison Copper Reports Q2" on the Gunnison Project),
2,220 summary-only links of which 1,702 are on non-technical releases (a CFO
appointment on Antino, an annual report on Tiros), and 269 titles naming two
projects that went to the longer stem (Renforth's Victoria-and-Parbec update).

A link is re-decided only when the old matcher reproduces it — NewsRelease
has no link-source column, and that is the one way to tell a matcher-made link
from one set by hand or by a later linker. On 2026-09-28 every one of the
7,297 links was reproducible. A re-decided link is cleared when the current
rules find nothing, moved when they find another project, and left alone when
they agree.

Only the weekly report reads the link (a project label on release rows), and
a missing label is invisible while a wrong one is a published error.

Hold --apply until every storage-time caller passes company_name: the two
scrape paths in core/tasks.py and mcp_servers/news_release_storage.py. A
caller without it still links "Gunnison Copper Reports Q2" to the Gunnison
Project, so the daily scrape would write the cleared links straight back.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core.models import Company, NewsRelease, Project
from core.project_linking import match_project, project_stem


def _legacy_match(projects, title, summary=''):
    """The matcher as it was before 2026-09-28, kept only as a provenance test.

    Title stems first, the longest winning; otherwise a summary stem when
    exactly one project matched.
    """
    def find(stem, text):
        return re.search(
            r'(?<![A-Za-z0-9])' + re.escape(stem) + r'(?![A-Za-z0-9])', text,
        ) is not None

    stems = [(pid, s) for pid, s in ((pid, project_stem(n)) for pid, n in projects) if s]
    if not stems:
        return None
    title_l, summary_l = (title or '').lower(), (summary or '').lower()
    title_hits = [(pid, s) for pid, s in stems if find(s, title_l)]
    if title_hits:
        return max(title_hits, key=lambda h: len(h[1]))[0]
    summary_hits = {pid for pid, s in stems if find(s, summary_l)}
    return next(iter(summary_hits)) if len(summary_hits) == 1 else None


def backup_dir() -> Path:
    return Path(settings.BASE_DIR) / 'data_backups'


class Command(BaseCommand):
    help = "Re-check matcher-made release-to-project links; dry run unless --apply."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='Write the changes (after a JSON backup). Default is a dry run.')
        parser.add_argument('--since', type=date.fromisoformat, default=None,
                            help='Only releases dated on/after this YYYY-MM-DD.')
        parser.add_argument('--samples', type=int, default=25,
                            help='Changes to print per kind (default 25).')

    def handle(self, *args, **opts):
        projects_by_company: dict[int, list[tuple[int, str]]] = defaultdict(list)
        project_names = {}
        for cid, pid, name in Project.objects.filter(is_active=True).values_list(
            'company_id', 'id', 'name',
        ):
            projects_by_company[cid].append((pid, name))
            project_names[pid] = name
        company_names = dict(Company._base_manager.values_list('id', 'name'))

        qs = NewsRelease.objects.filter(project__isnull=False)
        if opts['since']:
            qs = qs.filter(release_date__gte=opts['since'])
        qs = qs.order_by('id').values_list(
            'id', 'company_id', 'project_id', 'title', 'summary', 'release_type',
        )

        counts = Counter()
        changes = []  # (kind, release_id, company_id, title, old_pid, new_pid)
        for rid, cid, old_pid, title, summary, rtype in qs.iterator(chunk_size=2000):
            counts['scanned'] += 1
            projects = projects_by_company.get(cid, [])
            if _legacy_match(projects, title, summary) != old_pid:
                counts['kept_not_matcher_made'] += 1
                continue
            new_pid = match_project(
                projects, title, summary,
                company_name=company_names.get(cid, ''), release_type=rtype,
            )
            if new_pid == old_pid:
                counts['unchanged'] += 1
                continue
            kind = 'clear' if new_pid is None else 'move'
            counts[kind] += 1
            changes.append((kind, rid, cid, title, old_pid, new_pid))

        for kind in ('clear', 'move'):
            rows = [c for c in changes if c[0] == kind][:opts['samples']]
            if rows:
                self.stdout.write(f'\n{kind} (first {len(rows)}):')
            for _, rid, cid, title, old_pid, new_pid in rows:
                self.stdout.write(
                    f'  {rid:>6} {company_names.get(cid, "?")[:24]:24s} '
                    f'{(title or "")[:70]!r}: {project_names.get(old_pid, old_pid)!r} -> '
                    f'{project_names.get(new_pid) if new_pid else None!r}'
                )

        self.stdout.write(
            f"\n{counts['scanned']} linked releases scanned: "
            f"{counts['unchanged']} unchanged, {counts['clear']} to clear, "
            f"{counts['move']} to move, {counts['kept_not_matcher_made']} kept "
            f"(not reproducible by the old matcher)"
        )

        if not opts['apply']:
            self.stdout.write(self.style.NOTICE('Dry run - nothing written. Re-run with --apply.'))
            return
        if not changes:
            return

        folder = backup_dir()
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"relink_release_projects-{timezone.now():%Y%m%dT%H%M%S}.json"
        path.write_text(json.dumps([
            {'release_id': rid, 'company_id': cid, 'title': title,
             'old_project_id': old_pid, 'new_project_id': new_pid, 'kind': kind}
            for kind, rid, cid, title, old_pid, new_pid in changes
        ], indent=1, ensure_ascii=False), encoding='utf-8')
        self.stdout.write(f'Backup: {path}')

        # Grouped by (old, new) so each update also checks the old value: a
        # link changed since the scan is left alone rather than overwritten.
        groups: dict[tuple, list[int]] = defaultdict(list)
        for _, rid, _, _, old_pid, new_pid in changes:
            groups[(old_pid, new_pid)].append(rid)
        written = 0
        with transaction.atomic():
            for (old_pid, new_pid), rids in groups.items():
                written += NewsRelease.objects.filter(
                    id__in=rids, project_id=old_pid,
                ).update(project_id=new_pid)
        self.stdout.write(self.style.SUCCESS(
            f"{written} release link(s) updated ({counts['clear']} cleared, {counts['move']} moved)."
        ))
