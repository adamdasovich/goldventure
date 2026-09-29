"""Clear the stored body and news-RAG chunks of releases judged NOT_A_RELEASE.

Until 2026-09-28 core/news_summaries.apply() only wrote the marker when the
summariser answered NOT_A_RELEASE. The text it had judged stayed: on that day
470 rows were marked, 463 still held full_text and 468 held 1,574 chunks in
news RAG (176 of them flagged is_material). The news pages build their public
excerpt from full_text, so visitors read newsfile robot pages, YouTube chrome,
cookie banners, Gladiator's landing page and Goldgroup's newsroom index; the
assistant and the financing pre-fill read the same text. apply() now clears
both at verdict time; this command does it for the rows marked before that.

Rows dated inside the nightly embed window (news_summaries.EMBED_WINDOW_DAYS)
lose their full_text but keep their chunks: the embed task's pending query
does not read the marker yet, so a chunkless recent release would hold one of
its nightly company slots until the date aged out. Re-run the command a week
later to clear those; the dry run counts them.

The verdict is noisy both ways: real Koryx drill results and Goldgroup
placements were marked. Read the dry-run list first and spare real releases
with --exclude. A spared row keeps its text and chunks; to have it summarised
again, clear its summary_model by hand.

    manage.py purge_not_a_release_bodies                     # list; dry run
    manage.py purge_not_a_release_bodies --apply --exclude 20123 20456
    manage.py purge_not_a_release_bodies --apply --ids 20123 --ids 20124

--apply writes data_backups/purge_not_a_release_bodies-<timestamp>.json first:
every row's id, company, title, url and full_text, and every chunk's fields
(chroma_id and text included), which is what a restore needs to put the rows
back and re-embed them. Deleting the NewsChunk rows removes their ChromaDB
vectors when the transaction commits (core/signals.py); if ChromaDB is down
then, `manage.py reindex_chroma` reconciles.
"""
import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.utils import timezone

from core.models import NewsChunk, NewsRelease
from core.news_summaries import NOT_A_RELEASE_MARK, chunk_purge_cutoff

CHUNK_FIELDS = (
    'id', 'news_release_id', 'company_id', 'content_type', 'chunk_index',
    'section_title', 'text', 'token_count', 'chroma_id', 'source_title',
    'source_url', 'source_date',
)
BATCH = 500


def backup_dir() -> Path:
    return Path(settings.BASE_DIR) / 'data_backups'


def selection(ids=None, exclude=None, company=None):
    """Marked rows that still hold text or chunks."""
    has_chunks = NewsChunk.objects.filter(news_release_id=OuterRef('pk'))
    qs = (
        NewsRelease.objects
        .filter(summary_model=NOT_A_RELEASE_MARK, summary='')
        .annotate(_has_chunks=Exists(has_chunks))
        .filter(Q(full_text__gt='') | Q(_has_chunks=True))
    )
    if ids:
        qs = qs.filter(id__in=ids)
    if exclude:
        qs = qs.exclude(id__in=exclude)
    if company:
        qs = qs.filter(company_id__in=company)
    return qs.order_by('company__name', '-release_date', 'id')


class Command(BaseCommand):
    help = "Clear full_text and news chunks of releases the summariser judged NOT_A_RELEASE."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='Clear them (after a JSON backup). Default is a dry run.')
        parser.add_argument('--ids', type=int, nargs='+', action='extend',
                            help='Only these release ids')
        parser.add_argument('--exclude', type=int, nargs='+', action='extend', default=[],
                            help='Spare these release ids (real releases the verdict got wrong)')
        parser.add_argument('--company', type=int, nargs='+', action='extend',
                            help='Only these company ids')
        parser.add_argument('--show', type=int, default=0,
                            help='Rows to list in the dry run (default: all)')

    def handle(self, *args, **opts):
        qs = selection(opts['ids'], opts['exclude'], opts['company'])
        rows = list(qs.values(
            'id', 'company_id', 'company__name', 'title', 'url', 'release_date',
            'is_material', 'full_text',
        ))
        ids = [r['id'] for r in rows]
        chunk_counts = dict(
            NewsChunk.objects.filter(news_release_id__in=ids)
            .values_list('news_release_id').annotate(n=Count('id'))
        )
        total_chunks = sum(chunk_counts.values())

        self.stdout.write(
            f"{len(rows)} NOT_A_RELEASE rows still hold text or chunks: "
            f"{sum(1 for r in rows if r['full_text'])} with full_text, "
            f"{len(chunk_counts)} with chunks ({total_chunks} chunks), "
            f"{sum(1 for r in rows if r['is_material'])} is_material."
        )
        cutoff = chunk_purge_cutoff()
        held = [r['id'] for r in rows if r['release_date'] >= cutoff and chunk_counts.get(r['id'])]
        if held:
            self.stdout.write(
                f"{len(held)} of them are dated on or after {cutoff}, inside the nightly "
                f"embed window: they lose full_text but keep their "
                f"{sum(chunk_counts[i] for i in held)} chunk(s) until they age out; re-run then.")
        if opts['exclude']:
            self.stdout.write(f"Sparing {len(opts['exclude'])} excluded id(s).")

        shown = rows if not opts['show'] else rows[:opts['show']]
        for r in shown:
            head = ' '.join((r['full_text'] or '').split())[:90]
            self.stdout.write(
                f"  {r['id']:>6}  {r['release_date']}  {(r['company__name'] or '')[:28]:<28}  "
                f"{(r['title'] or '')[:70]:<70}  text={len(r['full_text'] or ''):>6}  "
                f"chunks={chunk_counts.get(r['id'], 0):>3}  | {head}"
            )
        if len(shown) < len(rows):
            self.stdout.write(f"  ... {len(rows) - len(shown)} more (--show 0 lists all)")

        if not opts['apply']:
            self.stdout.write(self.style.WARNING(
                "Dry run: nothing changed. Check the list, then --apply "
                "(with --exclude for any real release)."))
            return
        if not rows:
            return

        chunks = list(
            NewsChunk.objects.filter(news_release_id__in=ids).values(*CHUNK_FIELDS)
        )
        backup_dir().mkdir(parents=True, exist_ok=True)
        path = backup_dir() / f'purge_not_a_release_bodies-{timezone.now():%Y%m%d-%H%M%S}.json'
        with open(path, 'w', encoding='utf-8') as fh:
            json.dump({'releases': rows, 'chunks': chunks}, fh, default=str, ensure_ascii=False)
        self.stdout.write(f"Backup: {path} ({len(rows)} releases, {len(chunks)} chunks)")

        cleared = deleted = 0
        for start in range(0, len(ids), BATCH):
            part = ids[start:start + BATCH]
            with transaction.atomic():
                # Re-checks the marker: a row re-summarised since the listing
                # is left alone.
                cleared += (
                    NewsRelease.objects
                    .filter(id__in=part, summary_model=NOT_A_RELEASE_MARK, summary='')
                    .exclude(full_text='')
                    .update(full_text='')
                )
                deleted += NewsChunk.objects.filter(
                    news_release_id__in=part,
                    news_release__summary_model=NOT_A_RELEASE_MARK,
                    news_release__summary='',
                    news_release__release_date__lt=cutoff,
                ).delete()[0]
        self.stdout.write(self.style.SUCCESS(
            f"Cleared full_text on {cleared} release(s); deleted {deleted} chunk(s) "
            f"and queued their ChromaDB vectors for removal."))
