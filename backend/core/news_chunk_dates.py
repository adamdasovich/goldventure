"""
A release's news chunks keep a copy of its date, headline, address and
company, written when the chunks are made: NewsChunk.source_date /
source_title / source_url / company and the Chroma metadata 'date' /
'title' / 'url' / 'company' / 'company_id'. The headline is also inside the
embedded text, as the "Title:" line the processor puts before the first
chunk. Socrates quotes a passage's date, headline and link from them.

Dates (2026-11-30). Until then nothing that re-dated a release afterwards
touched its chunks: the seven releases re-dated on 2026-11-29 kept their
old date on all 30 of their chunks. `sync_chunk_dates(release_ids)` puts
both copies back on each release's date, Chroma first, then Postgres: a
Chroma that cannot be reached leaves both as they were, and the chunk stays
stale in Postgres, which is where the next run looks (staleness is read
from Postgres alone). A chunk whose Chroma metadata already holds the date
is not written there again.

Headline, address and company (2026-11-30). A headline cannot be put right
in the metadata alone, since it is in the embedded text, so the chunks are
rebuilt from the release's stored text (`refresh_chunk_sources`, through
`NewsContentProcessor._process_news_item` with `existing_text`; nothing is
fetched). Read-only count that day: 482 releases under another headline,
615 at another address, 8 both, no company; 8,014 chunks. A rebuild is made
only when the stored text is the release's own and is what the chunks were
made from:
  - `rebuild`: every chunk's text (less its "Title:" line) is in the stored
    text, and the address is the same or the stored text states the
    current headline near its top (`news_bodies.carries_headline`);
  - `fresh_read`: the address moved and the stored text does not state the
    headline, so it may be the old page's (Banyan 9173's chunks came from a
    /2025/ page); it wants a read from the current address (the
    single-release retry on /admin/news-bodies);
  - `text_changed`: a chunk's text is not in the stored text (the text was
    replaced, or wiped, after the chunks were made); it wants a fresh read
    too.
The last two are listed, never rebuilt. A rebuild leaves the row's
body_status and body_checked_at as they were: it is not a fetch.

A date alone is not a reason to rebuild, and `sync_chunk_dates` leaves a
chunk made from another address alone (counted as `other_address`): its
text may be another release's, and the rebuild above is what it wants.

Who calls what:
  - the release admin's edit of a date, headline, address or company, and
    the release-date flag's "set to the dateline" action:
    `sync_after_commit` (both, once the write commits; the admin is told
    what was left);
  - `repair_release_titles_dates`, `resync_company_releases` (and its
    --url-only) and `repair_release_urls --recrawl`: `sync_chunks` after
    their writes;
  - the daily crawl, when `NewsRelease.upsert_from_scrape` gives a row with
    chunks another headline or address: `queue_refresh` (a task on the
    scrape queue, five minutes on, so the company's crawl has finished and
    a headline that flipped back in the same crawl costs nothing);
  - everything else (a one-off script's `.update()`, a path added later):
    `manage.py sync_news_chunk_dates`, a dry run by default.
"""
import logging
from collections import defaultdict
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

# The admin waits on this, so Chroma gets a bound rather than chromadb's
# unbounded session (core.chroma_client).
CHROMA_READ_TIMEOUT_S = 30
BATCH = 500
# How far into a chunk the stored-text test reads: the processor's token
# windows are decoded back to text, so a chunk's opening is the stored text
# as written, and 300 characters are plenty to place it.
PROBE_CHARS = 300
# The crawl's own rewrites are rebuilt this long after: the company's crawl
# has finished by then (its sweep is held to 150-300 s).
QUEUE_DELAY_S = 300


def stale_chunks(release_ids: Optional[Iterable[int]] = None):
    """Chunks of a news release whose source_date is not that release's
    date (or is blank)."""
    from django.db.models import F, Q

    from core.models import NewsChunk
    qs = NewsChunk.objects.filter(news_release__isnull=False).filter(
        Q(source_date__isnull=True) | ~Q(source_date=F('news_release__release_date')))
    if release_ids is not None:
        qs = qs.filter(news_release_id__in=list(release_ids))
    return qs


def _address(url) -> str:
    """An address for comparing two copies of it: no scheme, no www., no
    trailing slash, lower case."""
    text = (url or '').strip().lower().rstrip('/')
    text = text.split('://', 1)[-1]
    return text[4:] if text.startswith('www.') else text


def same_address(chunk_url, release_url) -> bool:
    """True when a chunk was made from its release's own address."""
    return bool(_address(chunk_url)) and _address(chunk_url) == _address(release_url)


def headline_key(text) -> str:
    """A headline as the processor writes it onto a chunk (mojibake undone,
    control characters out, 500 characters), whitespace and case aside, so
    a headline the processor's own cleaning changed is not a difference."""
    from mcp_servers.news_content_processor import NewsContentProcessor
    text = NewsContentProcessor.fix_mojibake(text or '')
    text = ''.join(ch for ch in text if ch in '\n\t' or (ord(ch) >= 32 and ord(ch) != 127))
    return ' '.join(text[:500].split()).casefold()


def _new_processor():
    """A NewsContentProcessor (its Chroma client and embedding function are
    built on first use)."""
    from mcp_servers.news_content_processor import NewsContentProcessor
    return NewsContentProcessor()


def news_collection():
    """The news_chunks collection through this process's bounded client."""
    from core.chroma_client import chroma_client
    from mcp_servers.embeddings import get_embedding_function
    return chroma_client(read_timeout=CHROMA_READ_TIMEOUT_S).get_collection(
        'news_chunks', embedding_function=get_embedding_function())


def sync_chunk_dates(release_ids: Optional[Iterable[int]] = None, apply: bool = True, collection=None) -> dict:
    """Put the chunks of these releases (every release when None) on their
    release's date. Returns {'chunks', 'releases', 'other_address',
    'other_releases', 'chroma', 'not_in_chroma', 'written', 'error'}: the
    stale chunks to re-date and the releases they belong to, the stale
    chunks left because they were made from another address (module
    docstring) and their releases, the Chroma records rewritten, chunk ids
    Chroma does not hold, the Postgres rows written. Writes only with
    `apply`. Never raises: a re-date must not fail on the index, and what
    is left stays findable."""
    from core.models import NewsChunk

    out = {'chunks': 0, 'releases': 0, 'other_address': 0, 'other_releases': 0, 'chroma': 0,
           'not_in_chroma': 0, 'written': 0, 'error': ''}
    try:
        if release_ids is not None:
            release_ids = [int(i) for i in release_ids]
            if not release_ids:
                return out
        found = list(stale_chunks(release_ids).order_by('id').values_list(
            'id', 'chroma_id', 'news_release_id', 'news_release__release_date', 'source_url', 'news_release__url'))
        rows = [r[:4] for r in found if same_address(r[4], r[5])]
        other = [r for r in found if not same_address(r[4], r[5])]
        out['chunks'], out['releases'] = len(rows), len({r[2] for r in rows})
        out['other_address'], out['other_releases'] = len(other), len({r[2] for r in other})
        if not rows or not apply:
            return out
        if collection is None and any(r[1] for r in rows):
            collection = news_collection()
        for start in range(0, len(rows), BATCH):
            batch = rows[start:start + BATCH]
            date_of = {cid: str(day) for _, cid, _, day in batch if cid}
            if date_of:
                got = collection.get(ids=list(date_of), include=['metadatas'])
                ids, metas = [], []
                for cid, meta in zip(got['ids'], got['metadatas']):
                    meta = dict(meta or {})
                    if meta.get('date') != date_of[cid]:
                        ids.append(cid)
                        metas.append({**meta, 'date': date_of[cid]})
                out['not_in_chroma'] += len(date_of) - len(got['ids'])
                if ids:
                    # The whole metadata goes back, so the write is right
                    # whether Chroma merges or replaces it.
                    collection.update(ids=ids, metadatas=metas)
                    out['chroma'] += len(ids)
            by_day = defaultdict(list)
            for chunk_id, _, _, day in batch:
                by_day[day].append(chunk_id)
            for day, ids in by_day.items():
                out['written'] += NewsChunk.objects.filter(id__in=ids).update(source_date=day)
    except Exception as exc:  # noqa: BLE001
        out['error'] = f'{type(exc).__name__}: {exc}'
        logger.warning('[CHUNK-DATES] chunks of %s not re-dated: %s',
                       'every release' if release_ids is None else f'{len(release_ids)} release(s)', out['error'])
    if out['written']:
        logger.info('[CHUNK-DATES] %s chunk(s) of %s release(s) re-dated (%s in Chroma)',
                    out['written'], out['releases'], out['chroma'])
    return out


# --------------------------------------------------------------------------
# Headline, address and company
# --------------------------------------------------------------------------

def drifted(release_ids: Optional[Iterable[int]] = None) -> dict:
    """{release id: {'chunks', 'headline', 'address', 'company'}} for each
    release (of these, or of all) whose chunks carry another headline,
    address or company than the row: its chunk count and how many of them
    differ on each."""
    from core.models import NewsChunk

    qs = NewsChunk.objects.filter(news_release__isnull=False)
    if release_ids is not None:
        qs = qs.filter(news_release_id__in=list(release_ids))
    per, keys = {}, {}
    for rid, chunk_title, title, chunk_url, url, chunk_company, company in qs.values_list(
            'news_release_id', 'source_title', 'news_release__title', 'source_url', 'news_release__url',
            'company_id', 'news_release__company_id').iterator(chunk_size=5000):
        p = per.setdefault(rid, {'chunks': 0, 'headline': 0, 'address': 0, 'company': 0})
        p['chunks'] += 1
        if rid not in keys:
            keys[rid] = headline_key(title)
        if headline_key(chunk_title) != keys[rid]:
            p['headline'] += 1
        if not same_address(chunk_url, url):
            p['address'] += 1
        if chunk_company != company:
            p['company'] += 1
    return {rid: p for rid, p in per.items() if p['headline'] or p['address'] or p['company']}


def _squeeze(text) -> str:
    return ' '.join((text or '').split())


def _body_of(chunk_text) -> str:
    """A chunk's text without the "Title: ..." line the processor puts first."""
    text = chunk_text or ''
    return text.split('\n\n', 1)[-1] if text.startswith('Title:') else text


def plan_for(release, chunk_texts, moved: bool) -> str:
    """'rebuild', 'fresh_read' or 'text_changed' (module docstring)."""
    from core.news_bodies import carries_headline
    if moved and not carries_headline(release.title, release.full_text or ''):
        return 'fresh_read'
    stored = _squeeze(release.full_text)
    if not stored or not all(_squeeze(_body_of(t))[:PROBE_CHARS] in stored for t in chunk_texts):
        return 'text_changed'
    return 'rebuild'


def rebuild_chunks(release, processor) -> int:
    """New chunks for this release from its stored text, with its current
    headline, address, date and company, through the processor's own path
    (old chunks and vectors go only once new ones are in hand). Returns the
    chunks made: 0 when the processor refused the text (the same body as
    another release's, say), and the old chunks then stay. The row's
    body_status and body_checked_at are put back: a rebuild is not a fetch."""
    from core.models import NewsRelease
    kept = NewsRelease.objects.filter(id=release.id).values('body_status', 'body_checked_at').first()
    made = processor._process_news_item('news_release', release.id, release.company, release.title,
                                        release.url, release.release_date, existing_text=release.full_text)
    if made and kept:
        NewsRelease.objects.filter(id=release.id).update(**kept)
    return made


def refresh_chunk_sources(release_ids: Optional[Iterable[int]] = None, apply: bool = True, processor=None,
                          limit: Optional[int] = None) -> dict:
    """Rebuild the chunks of these releases (every release when None) whose
    chunks carry another headline, address or company, where the stored
    text allows (module docstring). Returns {'releases', 'chunks',
    'headline', 'address', 'company', 'rebuild', 'fresh_read',
    'text_changed', 'rebuilt', 'chunks_made', 'failed', 'error'}: the
    releases found and their chunks, how many differ on each, the release
    ids in each plan, the releases rebuilt and the chunks made, {release id:
    why} for a rebuild that did not happen. `limit` caps the rebuilds of one
    call. Writes only with `apply`. Never raises."""
    from core.models import NewsChunk, NewsRelease

    out = {'releases': 0, 'chunks': 0, 'headline': 0, 'address': 0, 'company': 0, 'rebuild': [],
           'fresh_read': [], 'text_changed': [], 'rebuilt': 0, 'chunks_made': 0, 'failed': {}, 'error': ''}
    try:
        if release_ids is not None:
            release_ids = [int(i) for i in release_ids]
            if not release_ids:
                return out
        found = drifted(release_ids)
        out['releases'], out['chunks'] = len(found), sum(p['chunks'] for p in found.values())
        for key in ('headline', 'address', 'company'):
            out[key] = sum(1 for p in found.values() if p[key])
        for rid in sorted(found):
            release = NewsRelease.objects.only('id', 'title', 'full_text').filter(id=rid).first()
            if release is None:
                continue
            texts = NewsChunk.objects.filter(news_release_id=rid).values_list('text', flat=True)
            out[plan_for(release, texts, moved=bool(found[rid]['address']))].append(rid)
        todo = out['rebuild'][:limit] if limit is not None else out['rebuild']
        if not apply or not todo:
            return out
        if processor is None:
            processor = _new_processor()
        for rid in todo:
            release = NewsRelease.objects.select_related('company').filter(id=rid).first()
            if release is None:
                continue
            try:
                made = rebuild_chunks(release, processor)
            except Exception as exc:  # noqa: BLE001 - one release must not stop the rest
                out['failed'][rid] = f'{type(exc).__name__}: {exc}'[:300]
                continue
            if made:
                out['rebuilt'] += 1
                out['chunks_made'] += made
            else:
                out['failed'][rid] = 'the processor refused the stored text'
    except Exception as exc:  # noqa: BLE001
        out['error'] = f'{type(exc).__name__}: {exc}'
        logger.warning('[CHUNK-SOURCES] chunks of %s not rebuilt: %s',
                       'every release' if release_ids is None else f'{len(release_ids)} release(s)', out['error'])
    if out['rebuilt']:
        logger.info('[CHUNK-SOURCES] %s release(s) rebuilt from their stored text (%s chunks)',
                    out['rebuilt'], out['chunks_made'])
    left = out['fresh_read'] + out['text_changed'] + list(out['failed'])
    if left:
        logger.info('[CHUNK-SOURCES] left, wanting a fresh read or a look: %s', sorted(left)[:50])
    return out


def sync_chunks(release_ids: Optional[Iterable[int]] = None, apply: bool = True, collection=None,
                processor=None) -> dict:
    """refresh_chunk_sources, then sync_chunk_dates for what is left (a
    rebuilt chunk already carries the date). {'sources': ..., 'dates': ...}."""
    ids = None if release_ids is None else [int(i) for i in release_ids]
    return {'sources': refresh_chunk_sources(ids, apply=apply, processor=processor),
            'dates': sync_chunk_dates(ids, apply=apply, collection=collection)}


def left_over(result: dict) -> bool:
    """True when a sync_chunks result left something for a person."""
    s, d = result['sources'], result['dates']
    return bool(s['error'] or d['error'] or s['failed'] or s['fresh_read'] or s['text_changed']
                or (d['chunks'] and not d['written']))


def sync_after_commit(release_ids: Iterable[int], on_left=None) -> None:
    """sync_chunks once the caller's transaction commits (at once outside
    one), so the chunks never move ahead of a write that is rolled back.
    `on_left(result)` is called when something is left for a person."""
    from django.db import transaction

    ids = sorted({int(i) for i in release_ids})
    if not ids:
        return

    def run():
        result = sync_chunks(ids)
        if on_left is not None and left_over(result):
            on_left(result)
    transaction.on_commit(run)


def queue_refresh(release_id: int, countdown: int = QUEUE_DELAY_S) -> None:
    """For the daily crawl, which has just given this row another headline
    or address: rebuild its chunks on the scrape queue once the crawl is
    done, if it has any. Never raises: the crawl must not fail on it."""
    from django.db import transaction

    try:
        from core.models import NewsChunk
        if not NewsChunk.objects.filter(news_release_id=release_id).exists():
            return
    except Exception as exc:  # noqa: BLE001
        logger.warning('[CHUNK-SOURCES] release %s not queued: %s', release_id, exc)
        return

    def send():
        try:
            from core.tasks_news_bodies import refresh_chunk_sources_task
            refresh_chunk_sources_task.apply_async(args=[[int(release_id)]], countdown=countdown)
        except Exception as exc:  # noqa: BLE001
            logger.warning('[CHUNK-SOURCES] release %s not queued: %s', release_id, exc)
    transaction.on_commit(send, robust=True)


def summary(result: dict) -> str:
    """One line for a command's or the admin's output, from sync_chunk_dates."""
    other = (f" {result['other_address']} chunk(s) of {result['other_releases']} release(s) were made from "
             f"another address and are left (their text may be another release's)."
             if result.get('other_address') else '')
    if result['error']:
        return (f"Chunk dates: {result['chunks']} chunk(s) of {result['releases']} release(s) still carry another "
                f"date ({result['error']}); manage.py sync_news_chunk_dates --apply re-dates them." + other)
    if result['written']:
        return (f"Chunk dates: {result['written']} chunk(s) of {result['releases']} release(s) re-dated "
                f"({result['chroma']} in Chroma"
                + (f", {result['not_in_chroma']} not held there" if result['not_in_chroma'] else '') + ")." + other)
    if result['chunks']:
        return (f"Chunk dates: {result['chunks']} chunk(s) of {result['releases']} release(s) carry another date."
                + other)
    return ("Chunk dates: every chunk made from its release's address carries its date." + other)


def _ids(ids, show=8) -> str:
    ids = sorted(ids)
    return ', '.join(f'#{i}' for i in ids[:show]) + (f' and {len(ids) - show} more' if len(ids) > show else '')


def sources_summary(result: dict) -> str:
    """One line for a command's or the admin's output, from
    refresh_chunk_sources."""
    if not result['releases'] and not result['error']:
        return "Chunk headlines and addresses: every chunk carries its release's."
    parts = []
    if result['rebuilt']:
        parts.append(f"{result['rebuilt']} release(s) rebuilt from their stored text "
                     f"({result['chunks_made']} chunks)")
    elif result['rebuild']:
        parts.append(f"{len(result['rebuild'])} release(s) to rebuild from their stored text")
    if result['fresh_read']:
        parts.append(f"{len(result['fresh_read'])} want a fresh read (moved, and the stored text does not state "
                     f"the headline: {_ids(result['fresh_read'])}; retry each on /admin/news-bodies)")
    if result['text_changed']:
        parts.append(f"{len(result['text_changed'])} have a stored text that is not what their chunks were made "
                     f"from ({_ids(result['text_changed'])}; a fresh read)")
    if result['failed']:
        parts.append(f"{len(result['failed'])} not rebuilt ("
                     + '; '.join(f'#{k}: {v}' for k, v in sorted(result['failed'].items())[:3]) + ")")
    if result['error']:
        parts.append(f"stopped: {result['error']}; manage.py sync_news_chunk_dates --apply finishes it")
    return "Chunk headlines and addresses: " + '; '.join(parts) + '.'


def sync_summary(result: dict) -> str:
    """Both lines of a sync_chunks result."""
    # A chunk from another address is the sources line's to report.
    return sources_summary(result['sources']) + ' ' + summary({**result['dates'], 'other_address': 0})
