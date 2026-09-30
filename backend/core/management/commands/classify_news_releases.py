"""
Backfill NewsRelease.release_type by classifying each record's title.

The scrapers historically stored every release with the literal string
'news_release' (not even a valid choice), so catalyst-impact analytics
collapsed into a single bucket. This command reclassifies stored records,
with the company name, and writes is_material with the new type. Only rows
the keyword classifier owns are touched: release_type_source '' (no model
has seen the row) and 'keywords' (Jev answered below the gate). 'jev',
'crawler' and 'manual' rows are never selected, and a row whose source
changes between the read and the write is left alone.

Usage:
    python manage.py classify_news_releases          # fix only unclassified
    python manage.py classify_news_releases --all    # reclassify everything
    python manage.py classify_news_releases --dry-run # report, change nothing
"""

from collections import Counter

from django.core.management.base import BaseCommand
from django.db import transaction

from core.models import NewsRelease
from core.news_classification import classify_release_type, VALID_RELEASE_TYPES
from core.release_type_decisions import derive_is_material

from .reclassify_release_types import KEYWORD_SOURCES

BATCH_SIZE = 1000


class Command(BaseCommand):
    help = "Classify NewsRelease.release_type from title keywords."

    def add_arguments(self, parser):
        parser.add_argument(
            '--all', action='store_true',
            help='Reclassify every record (default: only invalid/unclassified).',
        )
        parser.add_argument(
            '--dry-run', action='store_true',
            help='Show the classification breakdown without saving.',
        )

    def handle(self, *args, **options):
        reclassify_all = options['all']
        dry_run = options['dry_run']

        # Never re-derive a type a model decided at creation ('jev', the
        # crawler's own type) or a hand edit ('manual'). A 'keywords' row is
        # the keyword classifier's own result and is recomputed with it
        # (roadmap c01; code review 2026-09-29; code review 3, AL2).
        queryset = NewsRelease.objects.filter(release_type_source__in=KEYWORD_SOURCES)
        if not reclassify_all:
            # Only touch records whose type is not a valid choice.
            queryset = queryset.exclude(release_type__in=VALID_RELEASE_TYPES)

        total = queryset.count()
        self.stdout.write(
            f"{'[DRY RUN] ' if dry_run else ''}Classifying {total} news release(s)"
            f" ({'all records' if reclassify_all else 'unclassified only'})…"
        )
        if total == 0:
            self.stdout.write(self.style.SUCCESS("Nothing to do."))
            return

        counts = Counter()
        batch = []   # (id, source as read, new_type, new_material)
        updated = skipped = 0

        def write(rows):
            # One conditional UPDATE per row, applied only while the row
            # still carries the source it was read with: the nightly catch-up
            # or a manual backfill may have typed it 'jev' since the scan
            # (this command reads every row at loop start through a held
            # cursor), and an unconditional bulk write then put the keyword
            # type back under Jev's provenance (code review 3, M3).
            n_updated = 0
            with transaction.atomic():
                for rid, source, new_type, new_material in rows:
                    n_updated += (NewsRelease.objects.filter(id=rid, release_type_source=source)
                                  .update(release_type=new_type, is_material=new_material))
            return n_updated, len(rows) - n_updated

        # With the company name: without it the issuer's own name is matched
        # as keywords, which typed every Discovery Silver release
        # drill_results. is_material is written with the type: by the
        # type-only rule for a row no model has seen, and with Jev's
        # reports_result for a 'keywords' row, as decide() derived it; a
        # stale is_material would disagree with the new type on the signal
        # page (code review 2, finding 4).
        for nr in queryset.select_related('company').only(
            'id', 'title', 'release_type', 'is_material', 'release_type_source', 'jev_reports_result',
            'company__name',
        ).iterator(chunk_size=BATCH_SIZE):
            new_type = classify_release_type(nr.title, nr.company.name if nr.company else '')
            new_material = derive_is_material(
                new_type, nr.jev_reports_result if nr.release_type_source == 'keywords' else None)
            counts[new_type] += 1
            if nr.release_type != new_type or nr.is_material != new_material:
                batch.append((nr.id, nr.release_type_source, new_type, new_material))
            if len(batch) >= BATCH_SIZE and not dry_run:
                n_up, n_skip = write(batch)
                updated += n_up
                skipped += n_skip
                batch = []

        if batch and not dry_run:
            n_up, n_skip = write(batch)
            updated += n_up
            skipped += n_skip

        self.stdout.write("")
        self.stdout.write("Classification breakdown:")
        for release_type, n in counts.most_common():
            pct = n / total * 100
            self.stdout.write(f"  {release_type:<16} {n:>6}  ({pct:.1f}%)")

        if dry_run:
            self.stdout.write(self.style.WARNING("\nDry run — no records changed."))
        else:
            self.stdout.write(
                self.style.SUCCESS(f"\nDone — updated {updated} record(s)."
                                   + (f" {skipped} changed by something else between read and write "
                                      f"and left alone." if skipped else ''))
            )
