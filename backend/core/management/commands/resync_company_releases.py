"""
Re-crawl one company and correct stored releases whose headline or date no
longer matches the page they point at.

Written for Volta Metals (company 313). Its Squarespace listing was read by
pairing the n-th date with the n-th PDF on the page, so every release after
an item without a PDF carried its neighbour's link: release 18714 "Announces
Closing of Non-Brokered LIFE Offering" points at the met-results PDF, and
flag 1163 was reviewed against that body. The crawler now pairs each date
with the PDF in its own item. Rows are matched on URL, so the next daily
scrape rewrites an unflagged row's headline to the right one, but not its
date or type (set once, at creation), and leaves a flagged row exactly as
its reviewer saw it (upsert_from_scrape's keep_ids). This command does all
three, and is the only thing that changes a flagged row.

    python manage.py resync_company_releases --company-id 313            # crawl, diff
    python manage.py resync_company_releases --company-id 313 --apply    # unflagged rows
    python manage.py resync_company_releases --company-id 313 --apply --include-flagged

Runs the live crawler (a headless browser, no GPU). Only rows whose URL the
crawl returns are touched: headline, release_date, release_type and
is_material. Rows with a financing or report flag are listed and skipped
unless --include-flagged: correcting them changes the release a reviewer's
verdict, and any Financing recorded from it, refers to.

--apply writes each changed row's old values to
data_backups/resync_company_releases-<timestamp>.json first.
"""

import argparse
import asyncio
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.models import Company, NewsRelease, NewsReleaseFlag, NewsReportFlag
from core.news_classification import classify_release_type, is_material_release_type

from ._release_backup import write_backup


def crawl(company, months):
    from mcp_servers.website_crawler import crawl_news_releases
    items, _ = asyncio.run(crawl_news_releases(
        url=company.website,
        months=months,
        custom_news_url=company.news_url or None,
        cached_news_url=company.last_working_news_url or None,
    ))
    return items


class Command(BaseCommand):
    help = "Re-crawl one company and fix stored headlines/dates that no longer match their URL."

    def add_arguments(self, parser):
        parser.add_argument('--company-id', type=int, required=True)
        parser.add_argument('--months', type=int, default=12, help='How far back to crawl.')
        parser.add_argument('--apply', action='store_true', help='Write changes (default: dry run).')
        parser.add_argument('--include-flagged', action='store_true',
                            help='Also correct rows that carry a financing/report flag.')
        parser.add_argument('--backup-dir', default=None, help=argparse.SUPPRESS)

    def handle(self, *args, **opts):
        try:
            company = Company.objects.get(id=opts['company_id'])
        except Company.DoesNotExist:
            raise CommandError(f"No company {opts['company_id']}")
        if not company.website:
            raise CommandError(f"{company.name} has no website")

        items = crawl(company, opts['months'])
        self.stdout.write(f"{company.name}: crawl returned {len(items)} items.")

        stored = {nr.url: nr for nr in NewsRelease.objects.filter(company=company)}
        release_flags = {f.news_release_id: f for f in NewsReleaseFlag.objects.filter(news_release__company=company)}
        report_flags = set(NewsReportFlag.objects.filter(news_release__company=company)
                           .values_list('news_release_id', flat=True))

        changes, held, unseen = [], [], 0
        for item in items:
            url, title = (item.get('url') or '').strip(), (item.get('title') or '').strip()
            nr = stored.get(url)
            if nr is None or not title:
                unseen += nr is None
                continue
            new_date = nr.release_date
            if item.get('date'):
                try:
                    new_date = date.fromisoformat(str(item['date'])[:10])
                except ValueError:
                    pass
            if title == nr.title and new_date == nr.release_date:
                continue
            new_type = classify_release_type(title, company.name) if title != nr.title else nr.release_type
            change = (nr, title, new_date, new_type)
            if (nr.id in release_flags or nr.id in report_flags) and not opts['include_flagged']:
                held.append(change)
            else:
                changes.append(change)

        def show(label, rows):
            self.stdout.write(f"{label}: {len(rows)}")
            for nr, title, new_date, new_type in rows:
                flag = release_flags.get(nr.id)
                mark = ''
                if flag is not None:
                    mark = f" [flag {flag.id} {flag.status}, financing {flag.created_financing_id or '-'}]"
                elif nr.id in report_flags:
                    mark = ' [report flag]'
                self.stdout.write(f"  #{nr.id} {nr.url.split('/')[-1][:48]}{mark}")
                self.stdout.write(f"      {nr.release_date} {nr.release_type:<15} {nr.title[:90]}")
                self.stdout.write(f"   -> {new_date} {new_type:<15} {title[:90]}")

        show('Rows to correct', changes)
        show('Flagged rows held back (--include-flagged to correct)', held)
        self.stdout.write(f"Crawled items with no stored row: {unseen} (the daily scrape creates those).")

        if not opts['apply']:
            self.stdout.write(self.style.WARNING('Dry run: nothing written. Re-run with --apply.'))
            return
        if not changes:
            self.stdout.write('Nothing to change.')
            return

        path = write_backup('resync_company_releases', {
            'company_id': company.id,
            'rows': [
                {'id': nr.id, 'url': nr.url, 'title': nr.title, 'release_date': nr.release_date,
                 'release_type': nr.release_type, 'is_material': nr.is_material}
                for nr, _, _, _ in changes
            ],
        }, opts['backup_dir'])
        self.stdout.write(f"Backup written: {path}")
        with transaction.atomic():
            for nr, title, new_date, new_type in changes:
                NewsRelease.objects.filter(id=nr.id).update(
                    title=title, release_date=new_date, release_type=new_type,
                    is_material=is_material_release_type(new_type),
                )
        self.stdout.write(self.style.SUCCESS(f"Corrected {len(changes)} releases."))
