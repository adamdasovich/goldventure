"""List stored release bodies that are not their release, for a hand check.

Two tests over NewsRelease.full_text:

  duplicate  One company's releases with different headlines storing the same
             body (first 3,000 characters): the site answered each release URL
             with one template page. The 2026-09 survey found 525 such rows in
             62 groups; Goldgroup stored its 10,381-character newsroom page on
             every release. Within a group, `headline_ok` marks the member
             whose headline the body actually carries: usually the one
             genuine row when the others redirected to its page.
  headline   The body lacks the headline's grades, or under a third of its
             content words (core/news_summaries.headline_check). 96 of 3,000
             sampled bodies failed this; 31 carried a public summary of a
             different release (Harfang's placement summarised from an Eramet
             LOI, Aurania's from an appointment, Puma's drone survey from
             trenching). Opus flagged none of the 12 it was shown, so the
             summariser cannot be relied on to catch them.

The embed path refuses both kinds from now on
(news_content_processor._body_rejection, news_summaries.prepare); this finds
the rows stored before that.

    manage.py audit_news_bodies                          # both tests; dry run
    manage.py audit_news_bodies --test headline --summarised-only
    manage.py audit_news_bodies --csv /tmp/bodies.csv    # full list for review
    manage.py audit_news_bodies --apply --ids 19888 19850
    manage.py audit_news_bodies --apply --ids-file /tmp/checked_ids.txt

--apply acts only on ids given explicitly, from a hand-checked list. For each
it clears full_text and summary, deletes the release's chunks (their ChromaDB
vectors go on commit, core/signals.py) and writes summary_model='wrong_body',
so neither the summariser nor the embed path picks the row up again; the news
pages then show the headline and the link. It writes
data_backups/audit_news_bodies-<timestamp>.json first: every row's full_text,
summary, summary_model and summary_generated_at, and every chunk.

A row dated inside the nightly embed window (news_summaries.EMBED_WINDOW_DAYS)
keeps its chunks, because the embed task's pending query does not read the
marker yet and a chunkless recent release would hold one of its nightly
company slots. --apply prints those ids; apply them again once they age out.
"""
import csv
import hashlib
import json
import re
from collections import defaultdict
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from core.models import NewsChunk, NewsRelease
from core.news_summaries import (
    WRONG_BODY_MARK, chunk_purge_cutoff, headline_check, headline_mismatch,
)

PREFIX_CHARS = 3000
CHUNK_FIELDS = (
    'id', 'news_release_id', 'company_id', 'content_type', 'chunk_index',
    'section_title', 'text', 'token_count', 'chroma_id', 'source_title',
    'source_url', 'source_date',
)
CSV_FIELDS = (
    'test', 'id', 'company_id', 'company', 'release_date', 'title', 'url',
    'has_summary', 'summary_model', 'body_chars', 'group', 'group_size',
    'headline_ok', 'words', 'missing_words', 'missing_numbers', 'body_head',
    'summary_head',
)


def backup_dir() -> Path:
    return Path(settings.BASE_DIR) / 'data_backups'


def _read_ids_file(path):
    ids = []
    with open(path, encoding='utf-8') as fh:
        for line in fh:
            m = re.match(r'\s*(?:[a-z]+,)?(\d+)', line)
            if m:
                ids.append(int(m.group(1)))
    return ids


class Command(BaseCommand):
    help = "Find release bodies that belong to another page or release (dry run by default)."

    def add_arguments(self, parser):
        parser.add_argument('--test', choices=['duplicate', 'headline', 'both'], default='both')
        parser.add_argument('--company', type=int, nargs='+', action='extend',
                            help='Only these company ids')
        parser.add_argument('--since', help='Only releases dated on or after YYYY-MM-DD')
        parser.add_argument('--summarised-only', action='store_true',
                            help='Only rows with a public summary')
        parser.add_argument('--csv', help='Write every flagged row to this CSV')
        parser.add_argument('--show', type=int, default=60,
                            help='Rows to print per test (default 60; 0 = all)')
        parser.add_argument('--apply', action='store_true',
                            help='Clear the rows given by --ids / --ids-file (after a JSON backup)')
        parser.add_argument('--ids', type=int, nargs='+', action='extend',
                            help='Release ids to clear with --apply')
        parser.add_argument('--ids-file',
                            help='File of release ids to clear with --apply (one per line, '
                                 'or this command\'s CSV)')

    def handle(self, *args, **opts):
        if opts['apply']:
            return self._apply(opts)

        qs = NewsRelease.objects.exclude(full_text='')
        if opts['company']:
            qs = qs.filter(company_id__in=opts['company'])
        if opts['since']:
            qs = qs.filter(release_date__gte=date.fromisoformat(opts['since']))
        if opts['summarised_only']:
            qs = qs.exclude(summary='')
        fields = ('id', 'company_id', 'company__name', 'release_date', 'title', 'url',
                  'summary', 'summary_model', 'full_text')

        flagged = []
        groups = defaultdict(list)
        scanned = 0
        for row in qs.values(*fields).order_by('id').iterator(chunk_size=200):
            scanned += 1
            text = row.pop('full_text') or ''
            name = row['company__name'] or ''
            words, missing, numbers = headline_check(row['title'], text, name)
            row.update(
                body_chars=len(text),
                body_head=' '.join(text.split())[:140],
                summary_head=' '.join((row['summary'] or '').split())[:140],
                has_summary=bool(row['summary']),
                words=' '.join(words), missing_words=' '.join(missing),
                missing_numbers=' '.join(numbers),
                headline_ok=not headline_mismatch(row['title'], text, name),
            )
            row.pop('summary')
            if opts['test'] in ('headline', 'both') and not row['headline_ok']:
                flagged.append({**row, 'test': 'headline', 'group': '', 'group_size': ''})
            if opts['test'] in ('duplicate', 'both'):
                key = hashlib.sha1(text[:PREFIX_CHARS].encode('utf-8', 'ignore')).hexdigest()[:12]
                groups[(row['company_id'], key)].append(row)

        dup_groups = 0
        for (company_id, key), members in groups.items():
            titles = {(m['title'] or '').strip().casefold() for m in members}
            if len(members) < 2 or len(titles) < 2:
                continue
            dup_groups += 1
            for m in members:
                flagged.append({**m, 'test': 'duplicate', 'group': key, 'group_size': len(members)})

        by_test = defaultdict(list)
        for f in flagged:
            by_test[f['test']].append(f)
        self.stdout.write(
            f"Scanned {scanned} releases with stored text. "
            f"headline: {len(by_test['headline'])} "
            f"({sum(1 for f in by_test['headline'] if f['has_summary'])} with a public summary); "
            f"duplicate: {len(by_test['duplicate'])} rows in {dup_groups} groups "
            f"({sum(1 for f in by_test['duplicate'] if f['has_summary'])} with a public summary)."
        )

        for test in ('headline', 'duplicate'):
            rows = by_test.get(test) or []
            if not rows:
                continue
            if test == 'duplicate':
                rows.sort(key=lambda f: (f['company__name'] or '', f['group'], str(f['release_date'])))
            self.stdout.write(f"\n== {test} ==")
            shown = rows if not opts['show'] else rows[:opts['show']]
            for f in shown:
                extra = (f"group={f['group']}x{f['group_size']} headline_ok={f['headline_ok']}"
                         if test == 'duplicate'
                         else f"missing={f['missing_words']!r} nums={f['missing_numbers']!r}")
                self.stdout.write(
                    f"  {f['id']:>6}  {f['release_date']}  {(f['company__name'] or '')[:26]:<26}  "
                    f"{(f['title'] or '')[:68]:<68}  summary={'Y' if f['has_summary'] else '-'}  "
                    f"{extra}\n          body: {f['body_head'][:110]}"
                )
            if len(shown) < len(rows):
                self.stdout.write(f"  ... {len(rows) - len(shown)} more (--csv for the full list)")

        if opts['csv']:
            with open(opts['csv'], 'w', newline='', encoding='utf-8') as fh:
                writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS, extrasaction='ignore')
                writer.writeheader()
                for f in flagged:
                    writer.writerow({**f, 'company': f['company__name']})
            self.stdout.write(f"\nWrote {len(flagged)} rows to {opts['csv']}")

        self.stdout.write(self.style.WARNING(
            "\nDry run: nothing changed. Hand-check the rows, then "
            "--apply --ids ... (or --ids-file) for the ones that are wrong."))

    def _apply(self, opts):
        ids = list(opts['ids'] or [])
        if opts['ids_file']:
            ids += _read_ids_file(opts['ids_file'])
        ids = sorted(set(ids))
        if not ids:
            raise CommandError('--apply needs --ids or --ids-file: it only acts on hand-checked rows.')

        rows = list(NewsRelease.objects.filter(id__in=ids).values(
            'id', 'company_id', 'company__name', 'title', 'url', 'release_date',
            'full_text', 'summary', 'summary_model', 'summary_generated_at',
        ))
        missing = sorted(set(ids) - {r['id'] for r in rows})
        if missing:
            self.stdout.write(self.style.WARNING(f"No such release(s): {missing}"))
        if not rows:
            return
        found = [r['id'] for r in rows]
        chunks = list(NewsChunk.objects.filter(news_release_id__in=found).values(*CHUNK_FIELDS))

        backup_dir().mkdir(parents=True, exist_ok=True)
        path = backup_dir() / f'audit_news_bodies-{timezone.now():%Y%m%d-%H%M%S}.json'
        with open(path, 'w', encoding='utf-8') as fh:
            json.dump({'releases': rows, 'chunks': chunks}, fh, default=str, ensure_ascii=False)
        self.stdout.write(f"Backup: {path} ({len(rows)} releases, {len(chunks)} chunks)")

        cutoff = chunk_purge_cutoff()
        with transaction.atomic():
            updated = NewsRelease.objects.filter(id__in=found).update(
                full_text='', summary='', summary_model=WRONG_BODY_MARK,
                summary_generated_at=timezone.now(),
            )
            deleted = NewsChunk.objects.filter(
                news_release_id__in=found, news_release__release_date__lt=cutoff,
            ).delete()[0]
        self.stdout.write(self.style.SUCCESS(
            f"Cleared body and summary on {updated} release(s), marked '{WRONG_BODY_MARK}'; "
            f"deleted {deleted} chunk(s) and queued their ChromaDB vectors for removal."))
        held = sorted(
            {c['news_release_id'] for c in chunks}
            & {r['id'] for r in rows if r['release_date'] >= cutoff}
        )
        if held:
            self.stdout.write(self.style.WARNING(
                f"{len(held)} release(s) dated on or after {cutoff} keep their chunks "
                f"(nightly embed window); after they age out run: --apply --ids "
                f"{' '.join(map(str, held))}"))
