"""
Celery side of release bodies (core/news_bodies.py).

  fetch_release_body_task(release_id)        one release, enqueued by the
                                             scrape paths the moment a row is
                                             created; browser fallback
  fetch_missing_release_bodies_task(days)    nightly sweep (2:15 AM ET, before
                                             the 3 AM embed run) that enqueues
                                             the window's text-less releases
  refresh_chunk_sources_task(release_ids)    rebuilds the chunks of a row the
                                             crawl gave another headline or
                                             address, from its stored text
                                             (core/news_chunk_dates.py)
  embed_stored_bodies_task()                 nightly (3:50 AM ET): chunks and
                                             embeds, from the stored text,
                                             releases with a body and no
                                             chunks, whatever their date

All run on the `scrape` queue, which has the browser slots and the memory
for the embedding function. Browser fetches are limited to BROWSER_SLOTS at
a time with cache keys, so a burst of new releases cannot start a browser
per task alongside the morning crawl.
"""

from __future__ import annotations

import logging
import random

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.core.cache import cache

from core.news_bodies import (
    fetch_and_store_body, has_body, missing_body_queryset, record_out_of_time, retry_due, start_attempt,
)

logger = logging.getLogger(__name__)

# How long a delivered fetch is remembered by its task id. Redis hands a
# reserved task to a worker again after the broker's visibility_timeout
# (2 h), and both deliveries wait for the same countdown, so this outlasts
# both with room to spare.
TWIN_TTL = 6 * 3600

SWEEP_GAP_S = 12

BROWSER_SLOTS = 2
# Seconds. A browser fetch is 5-15 s; a release that walks every source
# (page, its PDFs, the WordPress API, the browser, a download inside the
# browser session) is held to news_bodies.WALK_BUDGET_S. A hung one is
# freed by the TTL.
BROWSER_SLOT_TTL = 400
LOCK_TTL = 420


def _acquire_browser_slot():
    for i in range(BROWSER_SLOTS):
        key = f'news-body-browser-slot-{i}'
        if cache.add(key, 1, BROWSER_SLOT_TTL):
            return key
    return None


def _ran_key(task_id: str) -> str:
    return f'news-body-ran-{task_id}'


@shared_task(bind=True, queue='scrape', max_retries=5, soft_time_limit=340, time_limit=400)
def fetch_release_body_task(self, release_id: int, allow_browser: bool = True, force: bool = False,
                            override_verdict: bool = False):
    """``override_verdict``: the admin retried this one release, so a
    summariser verdict on it does not refuse the fetch (news_bodies)."""
    from core.models import NewsRelease
    lock_key = f'news-body-lock-{release_id}'
    if not cache.add(lock_key, 1, LOCK_TTL):
        logger.info('[NEWS BODY] release %s skipped: another fetch holds its lock', release_id)
        return {'release_id': release_id, 'skipped': 'locked'}
    slot = None
    task_id = getattr(self.request, 'id', None)
    try:
        if task_id and cache.get(_ran_key(task_id)):
            # The same fetch delivered twice. Redis hands a reserved task to
            # the worker again after visibility_timeout (2 h), so a fetch
            # queued with a longer countdown arrives twice: the backfill of
            # 2026-11-22 was queued up to four hours ahead. Told apart by
            # the task id, which a redelivery keeps and a new fetch does not:
            # until 2026-11-23 any forced fetch of a row checked in the last
            # 30 minutes was taken for one, the admin's retry of a company
            # included.
            return {'release_id': release_id, 'skipped': 'just checked'}
        release = NewsRelease.objects.select_related('company').filter(id=release_id).first()
        if release is None:
            return {'release_id': release_id, 'skipped': 'gone'}
        if has_body(release) and not override_verdict:
            # Forced or not. A forced fetch is for a row without a body (a
            # backfill, the sources after a verdict); only the admin's retry
            # of one release reads over a stored text.
            return {'release_id': release_id, 'skipped': 'has body'}
        if not force:
            if not retry_due(release.body_status, release.body_attempts, release.body_checked_at):
                logger.info('[NEWS BODY] release %s skipped: %s after %d attempts',
                            release_id, release.body_status or 'no status', release.body_attempts)
                return {'release_id': release_id, 'skipped': release.body_status or 'attempts'}
        count_attempt = True
        if allow_browser:
            slot = _acquire_browser_slot()
            if slot is None:
                if self.request.retries < self.max_retries:
                    raise self.retry(countdown=45 + random.randint(0, 30))
                # Read without a browser rather than never. Not an attempt:
                # the sources that need one have not been asked.
                allow_browser, count_attempt = False, False
        if count_attempt:
            start_attempt(release)   # still an attempt if a time limit ends the walk
        try:
            status = fetch_and_store_body(release, allow_browser=allow_browser, override_verdict=override_verdict,
                                          count_attempt=count_attempt, counted=count_attempt)
        except SoftTimeLimitExceeded:
            record_out_of_time(release, count_attempt, counted=count_attempt)
            status = 'error'
            logger.warning('[NEWS BODY] release %s: the soft time limit ended the walk', release_id)
        if task_id:
            cache.set(_ran_key(task_id), 1, TWIN_TTL)
        logger.info('[NEWS BODY] release %s (%s): %s%s', release_id, release.company.name[:30], status,
                    ' (browser allowed)' if allow_browser else '')
        return {'release_id': release_id, 'status': status, 'browser': bool(slot)}
    finally:
        if slot:
            cache.delete(slot)
        cache.delete(lock_key)


@shared_task(queue='scrape', soft_time_limit=120, time_limit=180)
def fetch_missing_release_bodies_task(days: int = 30, limit: int = 300, allow_browser: bool = True):
    """Enqueue a fetch for every text-less release in the window that may
    still be read, newest first, spread over a few minutes."""
    ids = list(missing_body_queryset(days=days).values_list('id', flat=True)[:limit])
    for i, release_id in enumerate(ids):
        # SWEEP_GAP_S apart: at 4 s, 300 fetches were queued in 20 minutes
        # on two browser slots, and a fetch that waits five minutes for a
        # slot reads without one. 300 x 12 s is an hour, inside the
        # broker's two-hour visibility_timeout (a longer countdown is
        # delivered twice).
        fetch_release_body_task.apply_async(
            args=[release_id], kwargs={'allow_browser': allow_browser}, countdown=i * SWEEP_GAP_S,
        )
    logger.info('[NEWS BODY] sweep: %d releases without text in %d days, %d enqueued',
                missing_body_queryset(days=days, include_final=True).count(), days, len(ids))
    return {'days': days, 'enqueued': len(ids)}


@shared_task(queue='scrape', soft_time_limit=1500, time_limit=1560)
def embed_stored_bodies_task(limit: int = 200):
    """Embed releases whose text was stored without vectors
    (news_bodies.embed_stored_bodies); nothing is fetched."""
    from core.news_bodies import embed_stored_bodies
    out = embed_stored_bodies(limit=limit)
    if out['found']:
        logger.info('[NEWS BODY] stored texts without chunks: %d found, %d embedded (%d chunks), '
                    '%d refused, %d failed', out['found'], out['embedded'], out['chunks'],
                    out['refused'], out['failed'])
    return out


# Body fetches for one host are spread this far apart. A crawl that stores a
# year of releases queued them all for +10 s; Solitario's host (pair
# Networks) bans an address that asks for many pages at once, and did ban
# the droplet, a proxy exit and a home connection on 2026-11-14.
HOST_GAP_S = 5
HOST_WINDOW_S = 1800


def _host_slot(release_id: int) -> int:
    """How many fetches for this release's host were queued in the last
    HOST_WINDOW_S (0 for the first). 0 when the cache or the row is missing."""
    from urllib.parse import urlparse
    from core.models import NewsRelease
    try:
        url = NewsRelease.objects.filter(id=release_id).values_list('url', flat=True).first() or ''
        host = (urlparse(url).hostname or '').lower()
        if not host:
            return 0
        key = f'news-body-host-slot:{host}'
        cache.add(key, 0, HOST_WINDOW_S)
        return max(cache.incr(key) - 1, 0)
    except Exception:  # noqa: BLE001 - spacing is a courtesy, never a failure
        return 0


def enqueue_body_fetch(release_id: int, countdown: int = 10, force: bool = False) -> None:
    """What the scrape paths call for a created row, spaced per host
    (HOST_GAP_S). Never raises: a broker hiccup must not fail the scrape
    that stored the release. ``force``: the summariser refused the row's
    text and its next sources are due whatever the attempt count says
    (news_bodies.on_verdict)."""
    from core.news_bodies import body_fetch_auto
    if not body_fetch_auto():
        return
    try:
        countdown += _host_slot(release_id) * HOST_GAP_S
        fetch_release_body_task.apply_async(args=[release_id], kwargs={'force': True} if force else {},
                                            countdown=countdown)
    except Exception as exc:
        logger.warning('[NEWS BODY] could not enqueue release %s: %s', release_id, exc)


@shared_task(queue='scrape', soft_time_limit=240, time_limit=300)
def refresh_chunk_sources_task(release_ids):
    """Rebuild, from their stored text, the chunks of releases the crawl has
    just given another headline or address (news_chunk_dates.queue_refresh).
    Nothing is fetched; a release whose stored text is not its own is left
    and logged."""
    from core.news_chunk_dates import sources_summary, sync_chunks
    result = sync_chunks(release_ids)
    if result['sources']['releases'] or result['sources']['error']:
        logger.info('[CHUNK-SOURCES] %s: %s', release_ids, sources_summary(result['sources']))
    return {'release_ids': release_ids, 'rebuilt': result['sources']['rebuilt'],
            'left': result['sources']['fresh_read'] + result['sources']['text_changed']}
