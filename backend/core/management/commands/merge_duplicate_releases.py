"""
Merge a release stored twice: the same headline, from the same company,
dated within a few days, under two URLs (usually the HTML page and its PDF).

168 candidate pairs in the 180 days to 2026-09-28, 66 of them with exactly
the same headline (NexGold, Silver Viper, Founders, Valkea; Scout's Agnico
release twice). Each copy gets its own flag verdict, summary and vectors.

    python manage.py merge_duplicate_releases                 # dry run
    python manage.py merge_duplicate_releases --company-id 12
    python manage.py merge_duplicate_releases --apply         # merge + backup

Matching: headlines equal after furniture is stripped and case, punctuation
and spacing are ignored; release dates at most --days apart (default 3).
Annual repeats ("AGM Results") never match: they are a year apart.

Which copy stays: an HTML URL over a PDF, then the copy with a flag, then
the one with a stored body, then the older row. From each copy removed,
the kept row takes any financing or report flag it lacks, and any summary,
body or project it lacks. A group where two copies carry the same kind of
flag is listed and skipped: two reviewer verdicts need a person.

--apply DELETES the removed copies (their chunks and vectors go with them)
after writing them, and every flag it moves, to
data_backups/merge_duplicate_releases-<timestamp>.json.

A merge holds: when a later crawl emits a removed copy's URL, the scrape's
upsert finds the kept row by the same headline and date window
(ScrapedNewsMixin.match_same_headline) and neither stores nor flags it again.
"""

import argparse
from collections import defaultdict

from django.core.management.base import BaseCommand
from django.db import transaction

from core.models import NewsRelease, NewsReleaseFlag, NewsReportFlag
from core.models.news import news_title_key

from ._release_backup import rows_as_dicts, write_backup
from core.frontend_cache import revalidate_companies, summary


def title_key(release):
    # The fold the scrape's create-time guard uses (match_same_headline), so a
    # copy merged away here is recognised when a crawl emits its URL again.
    return news_title_key(release.title, release.release_date)


def is_pdf(url):
    return (url or '').lower().split('?')[0].endswith('.pdf')


def duplicate_groups(releases, days):
    """Groups of 2+ releases sharing company and headline, dated within `days`."""
    by_key = defaultdict(list)
    for nr in releases:
        key = title_key(nr)
        if len(key) >= 20:
            by_key[(nr.company_id, key)].append(nr)
    groups = []
    for rows in by_key.values():
        rows.sort(key=lambda r: (r.release_date, r.id))
        current = [rows[0]]
        for nr in rows[1:]:
            if (nr.release_date - current[0].release_date).days <= days:
                current.append(nr)
            else:
                if len(current) > 1:
                    groups.append(current)
                current = [nr]
        if len(current) > 1:
            groups.append(current)
    return groups


class Command(BaseCommand):
    help = "Merge the same release stored under two URLs (HTML and PDF)."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Merge (default: dry run).')
        parser.add_argument('--company-id', type=int, default=None)
        parser.add_argument('--days', type=int, default=3, help='Max days between copies.')
        parser.add_argument('--limit', type=int, default=60, help='Groups to list.')
        parser.add_argument('--backup-dir', default=None, help=argparse.SUPPRESS)

    def handle(self, *args, **opts):
        qs = NewsRelease.objects.all()
        if opts['company_id']:
            qs = qs.filter(company_id=opts['company_id'])
        # Group on light rows (bodies run to 60 KB each), then load in full
        # only the rows that are in a group.
        light = list(qs.only('id', 'company_id', 'title', 'url', 'release_date'))
        full = NewsRelease.objects.select_related('company').in_bulk(
            [nr.id for g in duplicate_groups(light, opts['days']) for nr in g]
        )
        groups = duplicate_groups(list(full.values()), opts['days'])

        ids = [nr.id for g in groups for nr in g]
        release_flags = {f.news_release_id: f for f in NewsReleaseFlag.objects.filter(news_release_id__in=ids)}
        report_flags = {f.news_release_id: f for f in NewsReportFlag.objects.filter(news_release_id__in=ids)}

        plans, skipped = [], []
        for group in groups:
            if (sum(nr.id in release_flags for nr in group) > 1
                    or sum(nr.id in report_flags for nr in group) > 1):
                skipped.append(group)
                continue
            keep = min(group, key=lambda nr: (
                is_pdf(nr.url), nr.id not in release_flags and nr.id not in report_flags,
                not nr.full_text, nr.id,
            ))
            plans.append((keep, [nr for nr in group if nr.id != keep.id]))

        self.stdout.write(f"{len(groups)} duplicate groups; {len(plans)} mergeable, "
                          f"{len(skipped)} skipped (more than one flag of a kind).")
        for keep, drop in plans[:opts['limit']]:
            self.stdout.write(f"  keep #{keep.id} {keep.release_date} {keep.company.name[:20]} | "
                              f"{keep.title[:70]} | {keep.url[-50:]}")
            for nr in drop:
                moved = []
                if nr.id in release_flags and keep.id not in release_flags:
                    moved.append(f"financing flag {release_flags[nr.id].id}")
                if nr.id in report_flags and keep.id not in report_flags:
                    moved.append(f"report flag {report_flags[nr.id].id}")
                extra = f" (moves {', '.join(moved)})" if moved else ''
                self.stdout.write(f"      drop #{nr.id} {nr.release_date} | {nr.url[-50:]}{extra}")
        for group in skipped[:opts['limit']]:
            self.stdout.write("  SKIP " + ", ".join(f"#{nr.id}" for nr in group) + f" | {group[0].title[:70]}")

        if not opts['apply']:
            self.stdout.write(self.style.WARNING(
                'Dry run: nothing written. --apply deletes the dropped copies and moves their flags.'))
            return
        if not plans:
            self.stdout.write('Nothing to merge.')
            return

        drop_rows = [nr for _, drop in plans for nr in drop]
        moved_flags = []
        for keep, drop in plans:
            for nr in drop:
                if nr.id in release_flags and keep.id not in release_flags:
                    moved_flags.append({'model': 'NewsReleaseFlag', 'id': release_flags[nr.id].id,
                                        'from_release': nr.id, 'to_release': keep.id})
                if nr.id in report_flags and keep.id not in report_flags:
                    moved_flags.append({'model': 'NewsReportFlag', 'id': report_flags[nr.id].id,
                                        'from_release': nr.id, 'to_release': keep.id})
        path = write_backup('merge_duplicate_releases', {
            'kept': [{'id': keep.id, 'summary': keep.summary, 'full_text_len': len(keep.full_text or ''),
                      'project_id': keep.project_id} for keep, _ in plans],
            'dropped': rows_as_dicts(NewsRelease.objects.filter(id__in=[nr.id for nr in drop_rows])),
            'moved_flags': moved_flags,
        }, opts['backup_dir'])
        self.stdout.write(f"Backup written: {path}")

        with transaction.atomic():
            for keep, drop in plans:
                fill = {}
                for nr in drop:
                    if nr.id in release_flags and keep.id not in release_flags:
                        NewsReleaseFlag.objects.filter(id=release_flags[nr.id].id).update(news_release=keep)
                        release_flags[keep.id] = release_flags.pop(nr.id)
                    if nr.id in report_flags and keep.id not in report_flags:
                        NewsReportFlag.objects.filter(id=report_flags[nr.id].id).update(news_release=keep)
                        report_flags[keep.id] = report_flags.pop(nr.id)
                    if not keep.summary and not fill.get('summary') and nr.summary:
                        fill['summary'] = nr.summary
                    if not keep.full_text and not fill.get('full_text') and nr.full_text:
                        fill['full_text'] = nr.full_text
                    if not keep.project_id and not fill.get('project_id') and nr.project_id:
                        fill['project_id'] = nr.project_id
                if fill:
                    NewsRelease.objects.filter(id=keep.id).update(**fill)
                NewsRelease.objects.filter(id__in=[nr.id for nr in drop]).delete()
        self.stdout.write(self.style.SUCCESS(
            f"Merged {len(plans)} groups: {len(drop_rows)} copies deleted, {len(moved_flags)} flags moved."))
        self.stdout.write(summary(revalidate_companies({keep.company_id for keep, _ in plans})))
