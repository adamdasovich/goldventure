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
data_backups/reclassify_release_types-<timestamp>.json first, then writes
each row only if it still holds the values the scan read; the summary
counts the rows left alone because something changed them meanwhile.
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
        # Only rows no classifier has decided (release_type_source blank).
        # Rows Jev (or the crawler's own doc_type) typed are left alone:
        # re-deriving them from keywords would undo a better answer and leave
        # the jev_* columns describing a type the row no longer has (roadmap
        # c01). 'keywords' rows are left alone too: Jev answered below the
        # gate, so the type is already the keyword type, but is_material also
        # weighed reports_result, and the type-only rule here would put every
        # plan and commencement back into hard news (code review, 2026-09-29).
        qs = NewsRelease.objects.filter(release_type_source='').order_by('id')
        if opts['since']:
            qs = qs.filter(release_date__gte=opts['since'])
        if opts['company_id']:
            qs = qs.filter(company_id=opts['company_id'])
        # Only the columns the classifier reads, as tuples: loading whole
        # rows put every body and summary in memory (about 86M characters
        # over the 18,570 unclassified rows on 2026-09-29), and `changes`
        # held on to them until the write, on a droplet with a known memory
        # ceiling (code review 2, finding 10).
        qs = qs.values_list('id', 'title', 'release_type', 'is_material', 'release_date', 'company__name')

        recent = date.today() - timedelta(days=90)
        before_hard = after_hard = recent_total = 0
        transitions = Counter()
        samples = defaultdict(list)
        changes = []  # (id, old_type, old_material, new_type, new_material)
        scanned = 0

        for rid, title, old_type, old_material, release_date, company_name in qs.iterator(chunk_size=2000):
            scanned += 1
            new_type = classify_release_type(title, company_name or '')
            new_material = is_material_release_type(new_type)
            if release_date and release_date >= recent:
                recent_total += 1
                before_hard += old_type in HARD_NEWS_TYPES
                after_hard += new_type in HARD_NEWS_TYPES
            if new_type != old_type or new_material != old_material:
                transitions[(old_type, new_type)] += 1
                if len(samples[(old_type, new_type)]) < opts['samples']:
                    samples[(old_type, new_type)].append(f"#{rid} {title[:110]}")
                changes.append((rid, old_type, old_material, new_type, new_material))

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
                {'id': rid, 'release_type': old_type, 'is_material': old_material}
                for rid, old_type, old_material, _, _ in changes
            ],
        }, opts['backup_dir'])
        self.stdout.write(f"Backup written: {path}")

        # Each write applies only if the row still holds what was read. The
        # scan and the write can be minutes apart, and the nightly catch-up
        # or a resync may classify a row in between; an unconditional
        # bulk_update then put the keyword type back under a 'jev' source
        # (code review 2, finding 6). One transaction per batch keeps the
        # row locks short for those writers.
        updated = skipped = 0
        for start in range(0, len(changes), BATCH):
            with transaction.atomic():
                for rid, old_type, old_material, new_type, new_material in changes[start:start + BATCH]:
                    n = (NewsRelease.objects
                         .filter(pk=rid, release_type_source='', release_type=old_type, is_material=old_material)
                         .update(release_type=new_type, is_material=new_material))
                    updated += n
                    skipped += 1 - n
        self.stdout.write(self.style.SUCCESS(
            f"Updated {updated} releases"
            + (f"; {skipped} were changed by something else between read and write and were left alone"
               if skipped else '') + '.'))
