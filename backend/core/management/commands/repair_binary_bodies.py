"""
Repair release bodies and news chunks that are raw bytes instead of text.

Until 2026-11-14 financing_extraction.fetch_release_text handed a PDF
response to the HTML parser, which returned the file's raw bytes. The
body backfill of 2026-10-14..17 stored 283 such bodies (median 190K
characters, up to 2.5M) and chunked 234 of them: 138,176 chunks and as many
vectors, 45% of the news collection. A few hundred more byte chunks sat on
releases whose stored body is text or empty, and on company_news rows (a
Word file read as text).

For each affected release:
  body is bytes  -> fetched again (the PDF path now reads the text layer).
                    A usable text replaces the body, chunks and vectors;
                    otherwise the body is cleared, its chunks and vectors are
                    deleted and the outcome is recorded on the row.
  body is text   -> chunks and vectors rebuilt from it.
  body is empty  -> fetched as above; when that fails, only the byte chunks
                    are deleted.
A text body the embed gate refuses (a duplicate, a numbers-only page) keeps
its other chunks: only the byte chunks go.
company_news rows: rebuilt from `content` when it is text, else the byte
chunks deleted and a byte `content` cleared.

"Bytes" is the strict test below (looks_like_bytes): over 5% control / C1 /
U+FFFD characters, or PDF / Office markers. Not
NewsContentProcessor.looks_binary, whose under-one-letter-in-five arm flags
real drill-hole tables at chunk size (about 4,300 chunks on 2026-11-12).

    manage.py repair_binary_bodies              # dry run: fetches, writes nothing
    manage.py repair_binary_bodies --no-fetch   # counts only
    manage.py repair_binary_bodies --apply
"""

import re
import time
from collections import Counter, defaultdict
from urllib.parse import urlparse

from django.core.management.base import BaseCommand
from django.db.models.functions import Substr

from core.models import CompanyNews, NewsChunk, NewsRelease
from core.news_bodies import _REASON_TO_STATUS, _record, fetch_release_body

BODY_SAMPLE = 4000
CHUNK_SAMPLE = 1500
BYTE_MARKS = re.compile(r'%PDF-|\bendobj\b|\bendstream\b|/FlateDecode\b|\[Content_Types\]\.xml')


def looks_like_bytes(text, sample=BODY_SAMPLE) -> bool:
    s = (text or '')[:sample]
    if not s.strip():
        return False
    if BYTE_MARKS.search(s):
        return True
    bad = sum(1 for ch in s
              if (ord(ch) < 32 and ch not in '\n\t\r') or ch == '�' or 0x7F <= ord(ch) <= 0x9F)
    return bad / len(s) > 0.05


def build_processor():
    from mcp_servers.news_content_processor import NewsContentProcessor
    return NewsContentProcessor()


class Command(BaseCommand):
    help = 'Re-read or clear release bodies and news chunks that are raw bytes (dry run by default).'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write the changes.')
        parser.add_argument('--no-fetch', action='store_true',
                            help='Dry run without fetching anything: what is affected, not how it ends.')
        parser.add_argument('--limit', type=int, default=0, help='At most N releases (testing).')
        parser.add_argument('--pause', type=float, default=0.3, help='Seconds between fetches.')

    def handle(self, *args, **opts):
        apply = opts['apply']
        fetch = apply or not opts['no_fetch']
        out = self.stdout.write

        byte_bodies = set()
        for r in (NewsRelease.objects.exclude(full_text='')
                  .annotate(head=Substr('full_text', 1, BODY_SAMPLE))
                  .values('id', 'head').iterator(chunk_size=2000)):
            if looks_like_bytes(r['head']):
                byte_bodies.add(r['id'])
        byte_chunks = {'news_release': defaultdict(list), 'company_news': defaultdict(list)}
        for c in (NewsChunk.objects.filter(content_type__in=('news_release', 'company_news'))
                  .annotate(head=Substr('text', 1, CHUNK_SAMPLE))
                  .values('id', 'head', 'content_type', 'news_release_id', 'company_news_id')
                  .iterator(chunk_size=5000)):
            if not looks_like_bytes(c['head'], CHUNK_SAMPLE):
                continue
            parent = c['news_release_id'] if c['content_type'] == 'news_release' else c['company_news_id']
            if parent:
                byte_chunks[c['content_type']][parent].append(c['id'])

        releases = sorted(byte_bodies | set(byte_chunks['news_release']))
        if opts['limit']:
            releases = releases[:opts['limit']]
        n_byte_chunks = sum(len(v) for v in byte_chunks['news_release'].values())
        out(f"Byte bodies: {len(byte_bodies)}. Byte chunks: {n_byte_chunks} on "
            f"{len(byte_chunks['news_release'])} releases, "
            f"{sum(len(v) for v in byte_chunks['company_news'].values())} on "
            f"{len(byte_chunks['company_news'])} company_news rows. "
            f"{'Applying' if apply else 'Dry run'}{'' if fetch else ' without fetching'}; "
            f"{len(releases)} releases to go.")

        processor = build_processor()
        outcomes = Counter()
        deleted = created = 0
        failures = []
        for i, rid in enumerate(releases, 1):
            release = NewsRelease.objects.select_related('company').filter(id=rid).first()
            if release is None:
                continue
            body_is_bytes = rid in byte_bodies
            text = '' if body_is_bytes else (release.full_text or '')
            note = 'stored'
            if not text.strip():
                if not fetch:
                    outcomes['not fetched (dry run)'] += 1
                    continue
                if release.url:
                    text, note = fetch_release_body(release.url, allow_browser=False)
                    time.sleep(opts['pause'])
                else:
                    text, note = None, 'no url'
            reason = processor._body_rejection('news_release', rid, release.company, release.title, text)

            if reason is None:
                outcome = 'rebuilt from fetched text' if note != 'stored' else 'rebuilt from stored text'
                if apply:
                    deleted += processor._delete_chunks(NewsChunk.objects.filter(news_release_id=rid))
                    n = processor._process_news_item(
                        'news_release', rid, release.company, release.title,
                        release.url, release.release_date, existing_text=text)
                    created += n
                    if n == 0:  # stored text is the point; vectors follow on the nightly embed run
                        NewsRelease.objects.filter(id=rid).update(full_text=processor._sanitize_text(text))
                        _record(release, 'stored', f'repair_binary_bodies: {note}, not embedded',
                                count_attempt=False)
            elif body_is_bytes:
                outcome = 'body cleared'
                failures.append((rid, urlparse(release.url or '').netloc, f'{reason}; {note}'))
                if apply:
                    deleted += processor._delete_chunks(NewsChunk.objects.filter(news_release_id=rid))
                    NewsRelease.objects.filter(id=rid).update(full_text='')
                    status = _REASON_TO_STATUS.get(reason, 'error')
                    if status == 'short' and not (text or '').strip():
                        status = 'not_found' if '404' in note or 'not found' in note.lower() else 'error'
                    _record(release, status, f'repair_binary_bodies: {reason}; {note}', count_attempt=False)
            else:
                outcome = 'byte chunks deleted, text kept'
                if apply:
                    deleted += processor._delete_chunks(
                        NewsChunk.objects.filter(id__in=byte_chunks['news_release'].get(rid, [])))
            outcomes[outcome] += 1
            if i % 25 == 0:
                out(f'  {i}/{len(releases)} {dict(outcomes)}')

        for cid, chunk_ids in sorted(byte_chunks['company_news'].items()):
            item = CompanyNews.objects.select_related('company').filter(id=cid).first()
            if item is None:
                continue
            content = item.content or ''
            usable = (content.strip() and not looks_like_bytes(content)
                      and processor._body_rejection('company_news', cid, item.company, item.title, content) is None)
            if usable:
                outcomes['company_news rebuilt'] += 1
                if apply:
                    deleted += processor._delete_chunks(NewsChunk.objects.filter(company_news_id=cid))
                    created += processor._process_news_item(
                        'company_news', cid, item.company, item.title, item.source_url,
                        item.publication_date, existing_text=content)
            else:
                outcomes['company_news byte chunks deleted'] += 1
                if apply:
                    deleted += processor._delete_chunks(NewsChunk.objects.filter(id__in=chunk_ids))
                    if looks_like_bytes(content):
                        CompanyNews.objects.filter(id=cid).update(content='')

        out('\nOutcomes: ' + ', '.join(f'{k} {v}' for k, v in outcomes.most_common()))
        if apply:
            out(f'Chunks deleted: {deleted}. Chunks created: {created}.')
        if failures:
            out(f'\nBodies that could not be re-read ({len(failures)}), by host: '
                + ', '.join(f'{h} {n}' for h, n in Counter(h for _, h, _ in failures).most_common(15)))
            for rid, host, why in failures:
                out(f'  {rid} {host}: {why[:160]}')
        if not apply:
            out('\nDry run: nothing written. Re-run with --apply.')
