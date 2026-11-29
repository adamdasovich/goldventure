"""
List stored "releases" that are not company press releases.

Report only unless --apply is given. What it finds, by category:

  spam          gambling spam from compromised company sites, matched on
                headline or URL path: 94 rows on 2026-09-28 (BULGOLD 49,
                Electrum Copper 35, American Lithium 6, Ridgeline 4)
  media_host    third-party media, podcast or webinar hosts now on the
                crawler's blocklist (stockhead, news.google, Canadian Mining
                Journal, gotowebinar, ...)
  interview     interview and event pages (/brw-in-the-news/, Ore Group
                "Live Webinar + Q&A" pages)
  bad_title     a headline that is nothing but furniture, a page name, a
                presentation link or a ticker string ("CSE:GXLD| OTC:GXLDF|
                FSE:B630"); 82 rows on 2026-09-28, 74 of them "Investor
                Presentation" / "Corporate Presentation" links. Never
                judged on length: "Corporate Update" is a release.

    python manage.py audit_junk_releases                       # report
    python manage.py audit_junk_releases --category spam       # one category
    python manage.py audit_junk_releases --category spam --apply

--apply DELETES the listed rows of the chosen categories (at least one
--category is required), after writing each full row to
data_backups/audit_junk_releases-<timestamp>.json. Rows that carry a
financing or report flag are never deleted, only listed: a flag can hold a
reviewer's decision or a Financing link. Deleting a release also deletes its
news chunks, and the NewsChunk delete signal removes their vectors.

Syndicated copies of real releases (finance.yahoo.com, mailchi.mp,
newswires) are legitimate and are not reported. ASX announcement feeds
(api.investi.com.au) are not judged here: which lodgements count as releases
is a policy decision still to be made.
"""

import argparse
import re
from collections import Counter

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.models import NewsRelease, NewsReleaseFlag, NewsReportFlag
from mcp_servers.website_crawler import (
    _TICKER_STRING_RE,
    GENERIC_HEADLINE_RE,
    is_gambling_spam,
    is_media_coverage_url,
    is_non_release_path,
    strip_title_furniture,
)

from ._release_backup import rows_as_dicts, write_backup
from core.frontend_cache import revalidate_companies, summary

CATEGORIES = ('spam', 'media_host', 'interview', 'bad_title')

# A headline that is only a page name, a presentation link or a ticker
# string once furniture is off. Deliberately narrower than the crawler's
# is_valid_news_title: no length rule, because short real headlines
# ("Corporate Update", "Drilling Update", "AGM Results", "Orosur Mining Inc -
# Share Placing") are releases, and --apply deletes this category.
_PAGE_NAME_RE = re.compile(
    r'^(?:view |mif |red cloud )?(?:investor|corporate) presentation\b|^explore our media library$'
    r'|^latest news release$|^(?:news|press) releases?$|^fact sheet$',
    re.IGNORECASE,
)


def categorise(release):
    """The junk category of a stored release, or None."""
    title = (release.title or '').strip()
    if is_gambling_spam(title, release.url):
        return 'spam'
    if is_media_coverage_url(release.url):
        return 'media_host'
    if is_non_release_path(release.url):
        return 'interview'
    clean = strip_title_furniture(title, release.release_date)[0].strip()
    # Nothing but furniture: "News Release — August 6, 2026Read →".
    if clean != title and GENERIC_HEADLINE_RE.match(clean):
        return 'bad_title'
    if _PAGE_NAME_RE.search(clean) or _TICKER_STRING_RE.match(clean):
        return 'bad_title'
    return None


class Command(BaseCommand):
    help = "Report (and optionally delete) stored releases that are not press releases."

    def add_arguments(self, parser):
        parser.add_argument('--category', action='append', choices=CATEGORIES, default=None,
                            help='Limit to this category (repeatable). Required with --apply.')
        parser.add_argument('--company-id', type=int, default=None)
        parser.add_argument('--apply', action='store_true', help='Delete the listed rows.')
        parser.add_argument('--limit', type=int, default=40, help='Rows to list per category.')
        parser.add_argument('--backup-dir', default=None, help=argparse.SUPPRESS)

    def handle(self, *args, **opts):
        wanted = set(opts['category'] or CATEGORIES)
        if opts['apply'] and not opts['category']:
            raise CommandError('--apply needs at least one --category.')

        qs = NewsRelease.objects.select_related('company').order_by('company_id', 'release_date')
        if opts['company_id']:
            qs = qs.filter(company_id=opts['company_id'])

        flagged = set(NewsReleaseFlag.objects.values_list('news_release_id', flat=True))
        flagged |= set(NewsReportFlag.objects.values_list('news_release_id', flat=True))

        found = {c: [] for c in CATEGORIES}
        for nr in qs.iterator(chunk_size=2000):
            category = categorise(nr)
            if category in wanted:
                found[category].append(nr)

        for category in CATEGORIES:
            rows = found[category]
            if category not in wanted:
                continue
            by_company = Counter(nr.company.name for nr in rows)
            self.stdout.write(f"{category}: {len(rows)} rows across {len(by_company)} companies")
            for name, n in by_company.most_common(8):
                self.stdout.write(f"    {n:>4}  {name}")
            for nr in rows[:opts['limit']]:
                mark = ' [flagged, kept]' if nr.id in flagged else ''
                self.stdout.write(
                    f"  #{nr.id} {nr.release_date} {nr.company.name[:20]} | {nr.title[:70]} | {nr.url[:80]}{mark}"
                )

        doomed = [nr for c in wanted for nr in found[c] if nr.id not in flagged]
        if not opts['apply']:
            self.stdout.write(self.style.WARNING(
                f'Report only: {len(doomed)} unflagged rows in the selected categories. '
                'Deleting published releases is a decision; --apply --category X deletes.'
            ))
            return
        if not doomed:
            self.stdout.write('Nothing to delete.')
            return

        path = write_backup('audit_junk_releases', {
            'categories': sorted(wanted),
            'rows': rows_as_dicts(doomed),
        }, opts['backup_dir'])
        self.stdout.write(f"Backup written: {path}")
        with transaction.atomic():
            deleted, _ = NewsRelease.objects.filter(id__in=[nr.id for nr in doomed]).delete()
        self.stdout.write(self.style.SUCCESS(f"Deleted {len(doomed)} releases ({deleted} rows incl. chunks)."))
        self.stdout.write(summary(revalidate_companies({nr.company_id for nr in doomed})))
