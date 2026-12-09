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

--url-only (b24) is the other way round, for flagged rows only: when the
crawl shows a flagged row's URL under another headline, and shows the row's
own headline and date at exactly one other URL, the row moves to that URL and
nothing else changes: title, date, type, flags and Financing links stay as the
reviewer left them. At Volta, 18714 "Closing of Non-Brokered LIFE Offering"
(flag 1163, Financing 513) holds the June met-results PDF and 17784 "Amends
... LIFE Offering" (flag 1170, Financing 513) the $215,000 OJEP grant PDF; the
reviewed headline and date are right and only the link is wrong. A row is
held back, and listed with the reason, when no crawled item or more than one
carries its headline on its date, or when the URL it should take is already
another stored row's that is not itself moving (17329: the drill release it
now describes is stored as 21449). The body, summary and vector chunks
fetched from the old URL are left alone and listed; after the move the
chunks are rebuilt from that body only where it states the row's own
headline near its top, and otherwise listed for a fresh read
(core/news_chunk_dates.py). The URL a row gives up
is picked up by the next daily scrape as its own release unless its headline
is already stored; the dry run says which.

    python manage.py resync_company_releases --company-id 313 --url-only
    python manage.py resync_company_releases --company-id 313 --url-only --apply
"""

import argparse
import asyncio
from collections import Counter
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.models import Company, NewsChunk, NewsRelease, NewsReleaseFlag, NewsReportFlag
from core.models.news import news_title_key, news_url_identity
from core.news_classification import classify_release_type, is_material_release_type

from ._release_backup import rows_as_dicts, write_backup
from core.frontend_cache import revalidate_companies, summary


def crawl(company, months):
    from mcp_servers.egress_proxy import proxy_url_for
    from mcp_servers.website_crawler import crawl_news_releases
    items, _ = asyncio.run(crawl_news_releases(
        url=company.website,
        months=months,
        custom_news_url=company.news_url or None,
        cached_news_url=company.last_working_news_url or None,
        proxy_url=proxy_url_for(company, 'news crawl'),
    ))
    return items


# Columns core/release_type_decisions.py writes when it classifies a release.
PROVENANCE_FIELDS = ('release_type_source', 'jev_release_type', 'jev_release_type_confidence',
                      'jev_reports_result', 'jev_model')
PROVENANCE_BLANK = {'release_type_source': '', 'jev_release_type': '',
                     'jev_release_type_confidence': None, 'jev_reports_result': None, 'jev_model': ''}
# Sources a new headline does not unseat: the crawler's own type, a hand edit.
KEEP_UNDER_NEW_HEADLINE = ('crawler', 'manual')


def resync_fields(nr, title, new_date, new_type):
    """
    The columns one corrected row gets.

    A row classified at creation (release_type_source set) holds a type and a
    materiality that also weighed whether the headline reports a result;
    recomputing them from the type alone would put a drill plan back into the
    signal page's hard news (code review, 2026-09-29). So a date-only fix
    leaves them alone. A new headline makes the old answer stale: the row takes
    the keyword type and blank provenance; the --apply run then asks Jev
    about the new headline itself (Command._reclassify), because the nightly
    catch-up only covers rows stored in the last 14 days.

    A 'crawler' row keeps its type, materiality and provenance even under a
    new headline: the crawler's own document type always wins over keywords
    and Jev in c01, and blanking it would hand the row to Jev (code review 2,
    finding 5). So does a 'manual' row: a hand edit is final (code review 3,
    B8).
    """
    fields = {'title': title, 'release_date': new_date}
    if not nr.release_type_source:
        fields.update(release_type=new_type, is_material=is_material_release_type(new_type))
    elif title != nr.title and nr.release_type_source not in KEEP_UNDER_NEW_HEADLINE:
        fields.update(release_type=new_type, is_material=is_material_release_type(new_type),
                      **PROVENANCE_BLANK)
    return fields


class Command(BaseCommand):
    help = "Re-crawl one company and fix stored headlines/dates that no longer match their URL."

    def add_arguments(self, parser):
        parser.add_argument('--company-id', type=int, required=True)
        parser.add_argument('--months', type=int, default=12, help='How far back to crawl.')
        parser.add_argument('--apply', action='store_true', help='Write changes (default: dry run).')
        parser.add_argument('--include-flagged', action='store_true',
                            help='Also correct rows that carry a financing/report flag.')
        parser.add_argument('--url-only', action='store_true',
                            help="Flagged rows only: move a row whose URL is another release's "
                                 "document to the URL the crawl gives its own headline and date; "
                                 "change nothing else.")
        parser.add_argument('--backup-dir', default=None, help=argparse.SUPPRESS)

    def handle(self, *args, **opts):
        if opts['url_only'] and opts['include_flagged']:
            raise CommandError('--url-only keeps flagged headlines; it cannot be combined with '
                               '--include-flagged, which rewrites them.')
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

        if opts['url_only']:
            return self._url_only(company, items, stored, release_flags, report_flags, opts)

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
            # A crawler-typed or hand-edited row keeps its type
            # (resync_fields), so the dry run shows the type it will really
            # have (finding 5).
            new_type = (classify_release_type(title, company.name)
                        if title != nr.title and nr.release_type_source not in KEEP_UNDER_NEW_HEADLINE
                        else nr.release_type)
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
                 'release_type': nr.release_type, 'is_material': nr.is_material,
                 **{f: getattr(nr, f) for f in PROVENANCE_FIELDS}}
                for nr, _, _, _ in changes
            ],
        }, opts['backup_dir'])
        self.stdout.write(f"Backup written: {path}")
        blanked = []
        with transaction.atomic():
            for nr, title, new_date, new_type in changes:
                fields = resync_fields(nr, title, new_date, new_type)
                NewsRelease.objects.filter(id=nr.id).update(**fields)
                if nr.release_type_source and fields.get('release_type_source') == '':
                    blanked.append((nr.id, title, new_type))
        self.stdout.write(self.style.SUCCESS(f"Corrected {len(changes)} releases."))
        self.stdout.write(summary(revalidate_companies({company.id})))
        # The releases' news chunks carry a copy of the headline (inside the
        # embedded text) and of the date: rebuilt or re-dated to match.
        from core.news_chunk_dates import sync_chunks, sync_summary
        self.stdout.write(sync_summary(sync_chunks([nr.id for nr, _, _, _ in changes])))
        if blanked:
            self._reclassify(company, blanked)

    def _reclassify(self, company, blanked):
        """
        Ask Jev about the new headlines of rows a classifier had decided.

        These are usually old rows, and the nightly catch-up only covers rows
        stored in the last 14 days, so waiting for it would leave them on the
        type-only rule for good (code review, 2026-09-29). A row Jev cannot
        answer keeps the keyword type and blank provenance; the command prints
        how to retry them.

        An answer whose release-type part was unreadable is no answer: decide()
        would store the keyword type with blank provenance, which the row
        already has, so it counts as unanswered and goes into the retry hint
        (code review 2, finding 7). The write applies only while the row's
        provenance is still blank, so it can never replace a type the
        crawler or the nightly catch-up set in the meantime (finding 5).
        """
        from core import jev, release_type_decisions as rtd
        asked = changed = 0
        unanswered = []
        for rid, title, keyword_type in blanked:
            a = rtd.assess(title, jev.company_label(company))
            asked += 1
            if a is None or not a.release_type:
                unanswered.append(rid)
                continue
            decision = rtd.decide(a, keyword_type)
            n = (NewsRelease.objects.filter(id=rid, release_type_source='')
                 .update(**rtd.release_fields(a, decision)))
            changed += 1 - n
        self.stdout.write(f"Re-asked Jev about {asked} changed headline(s); "
                          f"{asked - len(unanswered) - changed} classified, {len(unanswered)} left on the "
                          f"keyword type"
                          + (f", {changed} changed by something else meanwhile and left alone"
                             if changed else '') + '.')
        if unanswered:
            # Exactly the rows this run blanked and could not answer. A hint
            # scoped to the company alone selected its whole unclassified
            # history, which the --max-calls guard then refused (code review
            # 3, A7).
            ids = ','.join(str(i) for i in unanswered)
            self.stdout.write(f"  Retry: python manage.py jev_release_type_backfill --apply "
                              f"--company-id {company.id} --ids {ids} --max-calls {len(unanswered)}")

    # ------------------------------------------------------------------
    # --url-only
    # ------------------------------------------------------------------

    def _url_only(self, company, items, stored, release_flags, report_flags, opts):
        w = self.stdout.write
        crawled = {}
        for item in items:
            url = (item.get('url') or '').strip()
            if url and (item.get('title') or '').strip():
                crawled.setdefault(url, item)

        def item_date(item):
            try:
                return date.fromisoformat(str(item['date'])[:10]) if item.get('date') else None
            except ValueError:
                return None

        def same_headline(a, b, day):
            key_a, key_b = news_title_key(a, day), news_title_key(b, day)
            if key_a and key_b:
                return key_a == key_b
            return (a or '').strip().casefold() == (b or '').strip().casefold()

        flagged_ids = set(release_flags) | set(report_flags)
        rows = list(stored.values())
        proposed, held = [], []
        for nr in sorted((r for r in rows if r.id in flagged_ids), key=lambda r: r.id):
            at_url = crawled.get(nr.url)
            # A URL the crawl does not list is not evidence of anything; a URL
            # the crawl lists under this row's own headline is paired right.
            if at_url is None or same_headline(at_url['title'], nr.title, nr.release_date):
                continue
            own = [url for url, item in crawled.items()
                   if url != nr.url and item_date(item) == nr.release_date
                   and same_headline(item['title'], nr.title, nr.release_date)]
            if len(own) == 1:
                proposed.append((nr, own[0], at_url))
            else:
                held.append((nr, at_url, 'no crawled item carries this headline on this date'
                             if not own else f"{len(own)} crawled items carry this headline"))

        # Settle conflicts against the final state: the new URL must not stay
        # on a row that is not moving, nor be wanted by two rows. Holding one
        # move back can block another (it no longer vacates its URL), so
        # repeat until nothing changes.
        while True:
            moving = {nr.id for nr, _, _ in proposed}
            wanted = Counter(url for _, url, _ in proposed)
            keep, blocked = [], []
            for nr, new_url, at_url in proposed:
                identity = news_url_identity(new_url)
                holder = next((r for r in rows if r.id != nr.id and r.id not in moving and (
                    r.url == new_url or (identity and news_url_identity(r.url) == identity))), None)
                if wanted[new_url] > 1:
                    blocked.append((nr, at_url, f"{wanted[new_url]} flagged rows want {new_url}"))
                elif holder is not None:
                    mark = ', flagged' if holder.id in flagged_ids else ''
                    blocked.append((nr, at_url, f"{new_url.split('/')[-1]} is already #{holder.id}'s "
                                                f"({holder.release_date} '{holder.title[:70]}'{mark})"))
                else:
                    keep.append((nr, new_url, at_url))
            held.extend(blocked)
            if not blocked:
                break
            proposed = keep
        moves = proposed

        chunks = dict(Counter(NewsChunk.objects.filter(
            news_release_id__in=[nr.id for nr, _, _ in moves]).values_list('news_release_id', flat=True)))

        def mark(nr):
            flag = release_flags.get(nr.id)
            if flag is not None:
                return f"[flag {flag.id} {flag.status}, financing {flag.created_financing_id or '-'}]"
            return '[report flag]'

        w(f"Flagged rows to move to their own document (URL only): {len(moves)}")
        for nr, new_url, at_url in moves:
            w(f"  #{nr.id} {mark(nr)} {nr.release_date} {nr.title[:90]}")
            w(f"      now {nr.url}")
            w(f"          (the crawl lists it as {item_date(at_url) or '?'} '{at_url['title'][:80]}')")
            w(f"   -> {new_url}")
            body = len(nr.full_text or '')
            if body or nr.summary or chunks.get(nr.id):
                w(f"      kept as they are, though read from the old document: body {body:,} chars, "
                  f"summary {'yes' if nr.summary else 'no'}, {chunks.get(nr.id, 0)} vector chunks")
            freed_date = item_date(at_url)
            same = (NewsRelease.match_same_headline(company, at_url['title'], freed_date)
                    if freed_date else None)
            if freed_date is None:
                w("      the URL it gives up: listed undated, so the daily scrape skips it")
            elif same is not None and same.id != nr.id:
                w(f"      the URL it gives up: its headline is stored as #{same.id}, so the next "
                  f"scrape adds nothing")
            else:
                w("      the URL it gives up: its headline is not stored; the next daily scrape "
                  "adds it as a new release")
        w(f"Flagged rows held back: {len(held)}")
        for nr, at_url, reason in held:
            w(f"  #{nr.id} {mark(nr)} {nr.release_date} {nr.title[:90]}")
            w(f"      now {nr.url} (listed as '{at_url['title'][:70]}')")
            w(f"      held: {reason}")

        if not opts['apply']:
            w(self.style.WARNING('Dry run: nothing written. Re-run with --apply.'))
            return
        if not moves:
            w('Nothing to change.')
            return
        path = write_backup('resync_company_releases', {
            'company_id': company.id,
            'mode': 'url_only',
            'moves': [{'id': nr.id, 'old_url': nr.url, 'new_url': new_url}
                      for nr, new_url, _ in moves],
            'rows': rows_as_dicts([nr for nr, _, _ in moves]),
        }, opts['backup_dir'])
        w(f"Backup written: {path}")
        with transaction.atomic():
            from core.news_bodies import address_holder, set_release_url
            # Another row already at an address is the release, and the row
            # stays, unless that row moves off it in this batch (a swap). A
            # row that cannot move does not vacate its own address, so the
            # set of moves is settled before any is written.
            moving = {nr.id for nr, _, _ in moves}
            while True:
                refused = {nr.id for nr, new_url, _ in moves
                           if nr.id in moving and address_holder(nr, new_url, vacating=moving)}
                if not refused:
                    break
                moving -= refused
            held = [(nr, new_url) for nr, new_url, _ in moves if nr.id not in moving]
            for nr, new_url, _ in moves:
                if nr.id in moving:
                    set_release_url(nr, new_url, vacating=moving)  # a verdict on the old URL's page goes with it
        for nr, new_url in held:
            w(self.style.WARNING(f"  not moved: release {nr.id} -> {new_url} (another row's address)"))
        moves = [m for m in moves if m[0].id in moving]
        w(self.style.SUCCESS(f"Moved {len(moves)} flagged releases to their own document."))
        w(summary(revalidate_companies({company.id})))
        # Their chunks carry the old address: rebuilt from the stored text
        # where it states the headline, else listed for a fresh read.
        from core.news_chunk_dates import sync_chunks, sync_summary
        w(sync_summary(sync_chunks([nr.id for nr, _, _ in moves])))
