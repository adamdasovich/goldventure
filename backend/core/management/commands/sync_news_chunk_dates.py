"""Put news chunks back on their release's date (core/news_chunk_dates.py).

    manage.py sync_news_chunk_dates                    # dry run: stale chunks by release
    manage.py sync_news_chunk_dates --release 18834    # one release (repeatable)
    manage.py sync_news_chunk_dates --apply

A chunk carries its release's date twice (NewsChunk.source_date and the
Chroma metadata 'date'), written when the chunk is made. The re-dating paths
in the code re-date their chunks themselves; this catches what they do not
reach: a one-off script's `.update(release_date=...)`, a path added later,
and every re-date before 2026-11-30. Run it after such a script.

--apply writes data_backups/sync_news_chunk_dates-<timestamp>.json first
(each chunk's id, Chroma id and old date), then writes Chroma and then
Postgres. Run as the service user, so the backup is not root's.
"""
from collections import defaultdict

from django.core.management.base import BaseCommand

from core.management.commands._release_backup import write_backup


class Command(BaseCommand):
    help = "Put news chunks back on their release's date (dry run by default)."

    def add_arguments(self, parser):
        parser.add_argument('--release', type=int, action='append', default=None, help='Release id (repeatable)')
        parser.add_argument('--apply', action='store_true', help='Write the dates (default: dry run).')
        parser.add_argument('--show', type=int, default=20, help='Releases to list (default 20)')
        parser.add_argument('--backup-dir', default=None)

    def handle(self, *args, **opts):
        from core.news_chunk_dates import same_address, stale_chunks, summary, sync_chunk_dates

        w = self.stdout.write
        found = list(stale_chunks(opts['release']).order_by('news_release_id', 'chunk_index').values_list(
            'id', 'chroma_id', 'news_release_id', 'source_date', 'news_release__release_date',
            'news_release__company__name', 'news_release__title', 'source_url', 'news_release__url'))
        rows = [r[:7] for r in found if same_address(r[7], r[8])]
        other = defaultdict(list)
        for r in found:
            if not same_address(r[7], r[8]):
                other[r[2]].append(r)
        by_release = defaultdict(list)
        for row in rows:
            by_release[row[2]].append(row)
        w(f"{len(rows):,} chunk(s) of {len(by_release):,} release(s) carry another date than their release.")
        ranked = sorted(by_release.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        for release_id, chunks in ranked[:opts['show']]:
            _, _, _, _, day, company, title = chunks[0]
            old = sorted({str(c[3]) for c in chunks})
            w(f"  #{release_id} {(company or '')[:24]:<24} {len(chunks):>3} chunk(s) {', '.join(old)} -> {day}"
              f"  {(title or '')[:60]}")
        if len(ranked) > opts['show']:
            w(f"  ... and {len(ranked) - opts['show']:,} more release(s)")
        if other:
            w(f"Left: {sum(len(v) for v in other.values()):,} chunk(s) of {len(other):,} release(s) made from "
              f"another address than the release's (their text may be another release's; they want new chunks, "
              f"not a date):")
            for release_id, chunks in sorted(other.items()):
                c = chunks[0]
                w(f"  #{release_id} {(c[5] or '')[:24]:<24} {len(chunks):>3} chunk(s) {c[3]} vs {c[4]}  "
                  f"{(c[7] or '')[:60]} -> {(c[8] or '')[:60]}")
        if not opts['apply']:
            w(self.style.WARNING('Dry run: nothing written. Re-run with --apply.'))
            return
        if not rows:
            return
        path = write_backup('sync_news_chunk_dates', {'chunks': [
            {'id': cid, 'chroma_id': chroma_id, 'news_release_id': rid, 'source_date': old, 'release_date': day}
            for cid, chroma_id, rid, old, day, _, _ in rows]}, opts['backup_dir'])
        w(f"Backup written: {path}")
        result = sync_chunk_dates(sorted(by_release))
        line = summary(result)
        w(self.style.ERROR(line) if result['error'] else self.style.SUCCESS(line))
