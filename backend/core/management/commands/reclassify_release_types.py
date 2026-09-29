"""
Re-run the release-type classifier over stored releases, with company names.

The classifier (core/news_classification.py) was rebuilt on 2026-09-28: the
issuer's name is stripped before matching, financing is tested before
drilling, LIFE / warrant / strategic-investment phrases are financings, and
plans or permits are no longer drill results. Stored rows keep whatever the
old rules gave them, because the scrape now sets release_type only when a
row is created.

    python manage.py reclassify_release_types                    # dry run
    python manage.py reclassify_release_types --since 2025-09-28 # dry run, one year
    python manage.py reclassify_release_types --apply            # write + backup

Expect a baseline shift on the public signal-to-noise page: plans and
permits leave drill_results, so the sector "hard news" share drops. The dry
run prints the 90-day share before and after.

release_type and is_material are rewritten together; nothing else is
touched. --apply writes every changed row's old values to
data_backups/reclassify_release_types-<timestamp>.json first.
"""

import argparse
from collections import Counter, defaultdict
from datetime import date, timedelta

from django.core.management.base import BaseCommand
from django.db import transaction

from core.models import NewsRelease
from core.news_classification import classify_release_type, is_material_release_type

from ._release_backup import write_backup

HARD_NEWS_TYPES = ('drill_results', 'resource_update', 'study_results')
BATCH = 500


class Command(BaseCommand):
    help = "Reclassify NewsRelease.release_type / is_material with the current classifier."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write changes (default: dry run).')
        parser.add_argument('--since', type=date.fromisoformat, default=None,
                            help='Only releases dated on/after YYYY-MM-DD.')
        parser.add_argument('--company-id', type=int, default=None)
        parser.add_argument('--samples', type=int, default=3,
                            help='Example titles to print per transition.')
        parser.add_argument('--backup-dir', default=None, help=argparse.SUPPRESS)

    def handle(self, *args, **opts):
        # Rows Jev (or the crawler's own doc_type) typed at creation are left
        # alone: re-deriving them from keywords would undo a better answer and
        # leave release_type_source and the jev_* columns describing a type
        # the row no longer has (roadmap c01, 2026-09-28).
        qs = (NewsRelease.objects.select_related('company')
              .exclude(release_type_source__in=('jev', 'crawler')).order_by('id'))
        if opts['since']:
            qs = qs.filter(release_date__gte=opts['since'])
        if opts['company_id']:
            qs = qs.filter(company_id=opts['company_id'])

        recent = date.today() - timedelta(days=90)
        before_hard = after_hard = recent_total = 0
        transitions = Counter()
        samples = defaultdict(list)
        changes = []  # (release, new_type, new_material)
        scanned = 0

        for nr in qs.iterator(chunk_size=2000):
            scanned += 1
            new_type = classify_release_type(nr.title, nr.company.name if nr.company else '')
            new_material = is_material_release_type(new_type)
            if nr.release_date and nr.release_date >= recent:
                recent_total += 1
                before_hard += nr.release_type in HARD_NEWS_TYPES
                after_hard += new_type in HARD_NEWS_TYPES
            if new_type != nr.release_type or new_material != nr.is_material:
                transitions[(nr.release_type, new_type)] += 1
                if len(samples[(nr.release_type, new_type)]) < opts['samples']:
                    samples[(nr.release_type, new_type)].append(f"#{nr.id} {nr.title[:110]}")
                changes.append((nr, new_type, new_material))

        self.stdout.write(f"{scanned} releases scanned, {len(changes)} would change.")
        for (old, new), n in transitions.most_common():
            self.stdout.write(f"  {n:>6}  {old or '(blank)'} -> {new}")
            for line in samples[(old, new)]:
                self.stdout.write(f"            {line}")
        if recent_total:
            self.stdout.write(
                f"Hard-news share, releases dated in the last 90 days ({recent_total}): "
                f"{100.0 * before_hard / recent_total:.1f}% now, "
                f"{100.0 * after_hard / recent_total:.1f}% after."
            )

        if not opts['apply']:
            self.stdout.write(self.style.WARNING('Dry run: nothing written. Re-run with --apply.'))
            return
        if not changes:
            self.stdout.write('Nothing to change.')
            return

        path = write_backup('reclassify_release_types', {
            'fields': ['release_type', 'is_material'],
            'rows': [
                {'id': nr.id, 'release_type': nr.release_type, 'is_material': nr.is_material}
                for nr, _, _ in changes
            ],
        }, opts['backup_dir'])
        self.stdout.write(f"Backup written: {path}")

        updated = 0
        with transaction.atomic():
            for start in range(0, len(changes), BATCH):
                batch = []
                for nr, new_type, new_material in changes[start:start + BATCH]:
                    nr.release_type = new_type
                    nr.is_material = new_material
                    batch.append(nr)
                NewsRelease.objects.bulk_update(batch, ['release_type', 'is_material'])
                updated += len(batch)
        self.stdout.write(self.style.SUCCESS(f"Updated {updated} releases."))
