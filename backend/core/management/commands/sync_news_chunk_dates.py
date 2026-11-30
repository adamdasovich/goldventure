"""Bring news chunks back in step with their release (core/news_chunk_dates.py).

    manage.py sync_news_chunk_dates                    # dry run: chunks out of step, by release
    manage.py sync_news_chunk_dates --release 18834    # one release (repeatable)
    manage.py sync_news_chunk_dates --apply [--limit N]

A chunk carries a copy of its release's date, headline, address and company
(NewsChunk.source_date / source_title / source_url / company and the Chroma
metadata), and the headline again inside its embedded text. The paths in the
code keep them in step themselves; this catches what they do not reach: a
one-off script's `.update()`, a path added later, and everything before
2026-11-30. Run it after such a script.

Two parts, in this order:
  - headline, address or company: the release's chunks are rebuilt from its
    stored text where that text is the release's own and is what the chunks
    were made from; a release that wants a fresh read is listed, never
    rebuilt (the module docstring has the rule). A rebuild embeds the text
    again (Voyage; about a token per four characters, printed).
  - date: the chunks still on another date are re-dated in place, Chroma
    first, then Postgres.

--apply writes data_backups/sync_news_chunk_dates-<timestamp>.json first (the
chunk rows of every release it rebuilds, text included, and each re-dated
chunk's id, Chroma id and old date). --limit N rebuilds N releases at most
(the date part is not limited). Run as the service user, so the backup is
not root's.
"""
from collections import defaultdict

from django.core.management.base import BaseCommand

from core.management.commands._release_backup import rows_as_dicts, write_backup

REBUILD_BATCH = 50


class Command(BaseCommand):
    help = "Bring news chunks back in step with their release's date, headline and address (dry run by default)."

    def add_arguments(self, parser):
        parser.add_argument('--release', type=int, action='append', default=None, help='Release id (repeatable)')
        parser.add_argument('--apply', action='store_true', help='Write (default: dry run).')
        parser.add_argument('--limit', type=int, default=None, help='Rebuild this many releases at most')
        parser.add_argument('--show', type=int, default=20, help='Releases to list in each group (default 20)')
        parser.add_argument('--backup-dir', default=None)

    def handle(self, *args, **opts):
        from core.models import NewsChunk, NewsRelease
        from core.news_chunk_dates import (
            refresh_chunk_sources, sources_summary, stale_chunks, summary, sync_chunk_dates,
        )

        w = self.stdout.write
        show = opts['show']

        # -- headline, address, company --------------------------------------
        plan = refresh_chunk_sources(opts['release'], apply=False)
        if plan['error']:
            w(self.style.ERROR(sources_summary(plan)))
            return
        w(f"Headline, address or company: {plan['releases']:,} release(s) whose chunks carry another "
          f"({plan['headline']:,} headline, {plan['address']:,} address, {plan['company']:,} company); "
          f"{plan['chunks']:,} chunks.")
        rebuild = plan['rebuild'][:opts['limit']] if opts['limit'] is not None else plan['rebuild']
        chars = sum(len(t or '') for t in NewsRelease.objects.filter(id__in=rebuild)
                    .values_list('full_text', flat=True)) if rebuild else 0
        groups = (
            ('To rebuild from the stored text', plan['rebuild'],
             f" ({len(rebuild):,} this run, {chars:,} characters, ~{chars // 4:,} tokens to embed)"),
            ('Want a fresh read (moved, and the stored text does not state the headline)', plan['fresh_read'], ''),
            ('Stored text is not what the chunks were made from (a fresh read)', plan['text_changed'], ''),
        )
        for label, ids, note in groups:
            w(f"  {label}: {len(ids):,}{note if ids else ''}")
            for rid in ids[:show]:
                self._describe(rid, NewsRelease, NewsChunk)
            if len(ids) > show:
                w(f"    ... and {len(ids) - show:,} more")

        # -- dates --------------------------------------------------------------
        # Chunks of a release listed above are that part's (a rebuild writes
        # the date; one that wants a fresh read is left whole).
        drifted = set(plan['rebuild']) | set(plan['fresh_read']) | set(plan['text_changed'])
        rows = [r for r in stale_chunks(opts['release']).order_by('news_release_id', 'chunk_index').values_list(
            'id', 'chroma_id', 'news_release_id', 'source_date', 'news_release__release_date',
            'news_release__company__name', 'news_release__title') if r[2] not in drifted]
        by_release = defaultdict(list)
        for row in rows:
            by_release[row[2]].append(row)
        w(f"Date: {len(rows):,} chunk(s) of {len(by_release):,} release(s) carry another date than their release.")
        ranked = sorted(by_release.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        for release_id, chunks in ranked[:show]:
            _, _, _, _, day, company, title = chunks[0]
            old = sorted({str(c[3]) for c in chunks})
            w(f"  #{release_id} {(company or '')[:24]:<24} {len(chunks):>3} chunk(s) {', '.join(old)} -> {day}"
              f"  {(title or '')[:60]}")
        if len(ranked) > show:
            w(f"  ... and {len(ranked) - show:,} more release(s)")

        if not opts['apply']:
            w(self.style.WARNING('Dry run: nothing written. Re-run with --apply.'))
            return
        if not rebuild and not rows:
            return
        path = write_backup('sync_news_chunk_dates', {
            'rebuilt_chunks': rows_as_dicts(NewsChunk.objects.filter(news_release_id__in=rebuild)
                                            .order_by('news_release_id', 'chunk_index')),
            'chunks': [{'id': cid, 'chroma_id': chroma_id, 'news_release_id': rid, 'source_date': old,
                        'release_date': day} for cid, chroma_id, rid, old, day, _, _ in rows],
        }, opts['backup_dir'])
        w(f"Backup written: {path}")

        if rebuild:
            from core.news_chunk_dates import _new_processor
            processor = _new_processor()
            total = {'rebuilt': 0, 'chunks_made': 0, 'failed': {}, 'left': []}
            for start in range(0, len(rebuild), REBUILD_BATCH):
                part = refresh_chunk_sources(rebuild[start:start + REBUILD_BATCH], processor=processor)
                if part['error']:
                    w(self.style.ERROR(f"  stopped after {start:,}: {part['error']}"))
                    break
                total['rebuilt'] += part['rebuilt']
                total['chunks_made'] += part['chunks_made']
                total['failed'].update(part['failed'])
                total['left'] += part['fresh_read'] + part['text_changed']
                w(f"  {min(start + REBUILD_BATCH, len(rebuild)):,} of {len(rebuild):,}: "
                  f"{total['rebuilt']:,} rebuilt, {total['chunks_made']:,} chunks made, "
                  f"{len(total['failed'])} not rebuilt")
                self.stdout.flush()
            line = (f"Rebuilt {total['rebuilt']:,} release(s) from their stored text "
                    f"({total['chunks_made']:,} chunks).")
            w(self.style.SUCCESS(line))
            for rid, why in sorted(total['failed'].items()):
                w(self.style.WARNING(f"  not rebuilt #{rid}: {why}"))
            if total['left']:
                w(self.style.WARNING(f"  changed since the plan and left: {sorted(total['left'])}"))

        result = sync_chunk_dates(opts['release'])
        line = summary({**result, 'other_address': 0})
        w(self.style.ERROR(line) if result['error'] else self.style.SUCCESS(line))

    def _describe(self, rid, NewsRelease, NewsChunk):
        from core.news_chunk_dates import headline_key, same_address
        r = NewsRelease.objects.select_related('company').filter(id=rid).first()
        chunk = NewsChunk.objects.filter(news_release_id=rid).order_by('chunk_index').first()
        if r is None or chunk is None:
            return
        n = NewsChunk.objects.filter(news_release_id=rid).count()
        self.stdout.write(f"    #{rid} {r.company.name[:24]:<24} {n:>3} chunk(s), body {r.body_status or '-'}")
        if headline_key(chunk.source_title) != headline_key(r.title):
            self.stdout.write(f"        headline {chunk.source_title[:70]!r}\n              -> {r.title[:70]!r}")
        if not same_address(chunk.source_url, r.url):
            self.stdout.write(f"        address  {chunk.source_url[:90]}\n              -> {r.url[:90]}")
        if chunk.company_id != r.company_id:
            self.stdout.write(f"        company  {chunk.company_id} -> {r.company_id}")
