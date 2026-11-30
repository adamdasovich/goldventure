"""
A release's news chunks carry its date twice: NewsChunk.source_date, which
the news search's BM25 leg reads, and the 'date' of the chunk's Chroma
metadata, which its vector leg reads. Both are written when the chunks are
made. Until 2026-11-30 nothing that re-dated a release afterwards touched
them: the seven releases re-dated on 2026-11-29 kept their old date on all
30 of their chunks, and Socrates quotes a passage's date from them.

`sync_chunk_dates(release_ids)` puts both back on each release's date. The
re-dating paths call it once their write is committed: the release admin's
date edit, the release-date flag's "set to the dateline" action,
`repair_release_titles_dates` and `resync_company_releases`.
`manage.py sync_news_chunk_dates` finds and fixes the rest (a one-off
script's `.update()`, a path added later); a dry run by default.

Chroma is written first, then Postgres: a Chroma that cannot be reached
leaves both as they were, and the chunk stays stale in Postgres, which is
where the next run looks (staleness is read from Postgres alone). A chunk
whose Chroma metadata already holds the date is not written there again.

A chunk made from another address than its release's (`source_url`, the
www, scheme and a trailing slash aside) is left alone and counted as
`other_address`: the release was moved since, and the chunk's text may be
another release's (Banyan 9173's came from a /2025/ page; the release is
now dated 2024). It wants new chunks from the release's own text, not a
date. A different headline is not that sign: the first run found 154
chunks under a headline corrected since (Volta's re-paired rows, Metals
Creek's date-prefixed ones), made from the release's own address.
"""
import logging
from collections import defaultdict
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

# The admin waits on this, so Chroma gets a bound rather than chromadb's
# unbounded session (core.chroma_client).
CHROMA_READ_TIMEOUT_S = 30
BATCH = 500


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


def sync_after_commit(release_ids: Iterable[int], on_error=None) -> None:
    """sync_chunk_dates once the caller's transaction commits (at once
    outside one), so the chunks never move ahead of a date that is rolled
    back. `on_error(result)` is called when it could not finish."""
    from django.db import transaction

    ids = sorted({int(i) for i in release_ids})
    if not ids:
        return

    def run():
        result = sync_chunk_dates(ids)
        if result['error'] and on_error is not None:
            on_error(result)
    transaction.on_commit(run)


def summary(result: dict) -> str:
    """One line for a command's or the admin's output."""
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
