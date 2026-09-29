"""
Apply the crawler's headline and date repairs to releases already stored.

The crawler now strips headline furniture ("Read →", glued category labels
and dates) and corrects a listing date from the URL or the headline. New
releases get that at the crawl; stored rows do not, and since the scrape sets
release_date only when a row is created, a wrong date never heals by itself.

    python manage.py repair_release_titles_dates                 # dry run
    python manage.py repair_release_titles_dates --company-id 430
    python manage.py repair_release_titles_dates --apply         # write + backup

Dates, three cases (all from website_crawler, the same code the crawl runs):
  * the URL carries a full date with the same month/day and another year
    (vrr.ca: /news/20220915/...);
  * the URL's full date is the stored date with day and month swapped
    (Homeland Uranium, five rows; Renegade Gold, one);
  * the headline ends with a full date with the same month/day and another
    year (Wolfden: "..., Sep 9, 2025" stored as 2026-09-09, eight rows).

Headlines: furniture is removed only when what remains is still a valid
headline. A date after a comma, dash or bracket is removed only when it has
the stored date's month and day; otherwise it is the event the headline
announces ("Record Date - June 30, 2026") and stays. A headline that is
nothing but furniture (Westward's "News Release — August 6, 2026Read →") is
listed and left alone; it is a candidate for audit_junk_releases, not for
renaming.

The CompanyNews row stored for the same URL gets the same headline and
date: the scrape no longer rewrites its date either.

--apply writes every changed row's old title and date (and those of the
CompanyNews rows it touches) to
data_backups/repair_release_titles_dates-<timestamp>.json first. Run
reclassify_release_types afterwards: a cleaner headline can change the type.
"""

import argparse
from datetime import date

from django.core.management.base import BaseCommand
from django.db import transaction

from core.models import CompanyNews, NewsRelease
from mcp_servers.website_crawler import (
    is_valid_news_title,
    reconcile_day_month_with_url,
    reconcile_year_with_title,
    reconcile_year_with_url,
    strip_title_furniture,
)

from ._release_backup import write_backup


def repaired(release):
    """(new_title, new_date, furniture_only) for one stored release."""
    title = release.title or ''
    # The stored date stands in for the listing date: a date set off by
    # punctuation is cut only when it has the same month and day (Wolfden),
    # so "... to be Held Thursday, June 12, 2026" keeps its meeting date.
    clean, title_date = strip_title_furniture(title, release.release_date)
    new_title = title
    furniture_only = False
    if clean != title:
        if is_valid_news_title(clean):
            new_title = clean
        else:
            furniture_only = True

    new_date = release.release_date
    if release.release_date:
        stored = release.release_date.isoformat()
        fixed = reconcile_year_with_url(stored, release.url)
        fixed = reconcile_day_month_with_url(fixed, release.url)
        fixed = reconcile_year_with_title(fixed, title_date)
        if fixed != stored:
            new_date = date.fromisoformat(fixed)
            # Never move a release into the future.
            if new_date > date.today():
                new_date = release.release_date
    return new_title, new_date, furniture_only


class Command(BaseCommand):
    help = "Strip headline furniture and correct wrong-year / swapped release dates."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write changes (default: dry run).')
        parser.add_argument('--company-id', type=int, default=None)
        parser.add_argument('--since', type=date.fromisoformat, default=None,
                            help='Only releases dated on/after YYYY-MM-DD.')
        parser.add_argument('--limit', type=int, default=60, help='Rows to list per section.')
        parser.add_argument('--backup-dir', default=None, help=argparse.SUPPRESS)

    def handle(self, *args, **opts):
        qs = NewsRelease.objects.select_related('company').order_by('company_id', 'release_date')
        if opts['company_id']:
            qs = qs.filter(company_id=opts['company_id'])
        if opts['since']:
            qs = qs.filter(release_date__gte=opts['since'])

        title_changes, date_changes, furniture_only = [], [], []
        changes = {}
        for nr in qs.iterator(chunk_size=2000):
            new_title, new_date, junk = repaired(nr)
            if junk:
                furniture_only.append(nr)
            if new_title != nr.title:
                title_changes.append((nr, new_title))
            if new_date != nr.release_date:
                date_changes.append((nr, new_date))
            if new_title != nr.title or new_date != nr.release_date:
                changes[nr.id] = (nr, new_title, new_date)

        limit = opts['limit']
        self.stdout.write(f"Headlines to clean: {len(title_changes)}")
        for nr, new in title_changes[:limit]:
            self.stdout.write(f"  #{nr.id} {nr.company.name[:24]}: {nr.title[:90]!r} -> {new[:90]!r}")
        self.stdout.write(f"Dates to correct: {len(date_changes)}")
        for nr, new in date_changes[:limit]:
            self.stdout.write(f"  #{nr.id} {nr.company.name[:24]}: {nr.release_date} -> {new} | {nr.title[:70]}")
        self.stdout.write(f"Furniture-only headlines (left alone; see audit_junk_releases): {len(furniture_only)}")
        for nr in furniture_only[:limit]:
            self.stdout.write(f"  #{nr.id} {nr.company.name[:24]}: {nr.title[:90]!r}")

        if not opts['apply']:
            self.stdout.write(self.style.WARNING('Dry run: nothing written. Re-run with --apply.'))
            return
        if not changes:
            self.stdout.write('Nothing to change.')
            return

        # The CompanyNews copy of each changed release, matched on company and URL.
        wanted = {(nr.company_id, nr.url): (new_title, new_date) for nr, new_title, new_date in changes.values()}
        paired = []
        for cn in CompanyNews.objects.filter(source_url__in={url for _, url in wanted}).only(
                'id', 'company_id', 'source_url', 'title', 'publication_date'):
            target = wanted.get((cn.company_id, cn.source_url))
            if target and (cn.title, cn.publication_date) != target:
                paired.append((cn, *target))

        path = write_backup('repair_release_titles_dates', {
            'fields': ['title', 'release_date'],
            'rows': [
                {'id': nr.id, 'title': nr.title, 'release_date': nr.release_date}
                for nr, _, _ in changes.values()
            ],
            'company_news': [
                {'id': cn.id, 'title': cn.title, 'publication_date': cn.publication_date}
                for cn, _, _ in paired
            ],
        }, opts['backup_dir'])
        self.stdout.write(f"Backup written: {path}")

        with transaction.atomic():
            for nr, new_title, new_date in changes.values():
                NewsRelease.objects.filter(id=nr.id).update(title=new_title, release_date=new_date)
            for cn, new_title, new_date in paired:
                CompanyNews.objects.filter(id=cn.id).update(title=new_title, publication_date=new_date)
        self.stdout.write(self.style.SUCCESS(
            f"Updated {len(changes)} releases ({len(title_changes)} headlines, {len(date_changes)} dates) "
            f"and {len(paired)} CompanyNews rows."
        ))
