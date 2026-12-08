"""
Celery side of the IndexNow sitemap sweep (core/social/indexnow.py).

  indexnow_sitemap_changes_task()   hourly at :35: the sitemap addresses
                                    whose lastmod changed since the last
                                    send go to IndexNow (Bing and the
                                    engines sharing its feed) in one POST.
                                    One sitemap read and one request.

Hourly, the owner's choice on 2026-12-08: release rows are stored from 6 AM
to 8 PM ET (74% by noon over the 14 days read that day) and insider pages
change after the 9:30 PM fetch, so a change reaches Bing within about an
hour of the sitemap's own hourly refresh. Each address is still sent once
per change.

A refusal or a sitemap that cannot be read is logged and left: the next
run finds the same addresses unsent. INDEXNOW_SITEMAP_SWEEP=0 in .env stops
it (the weekly report's own ping, core.tasks.indexnow_submit_task, stays).
"""

from __future__ import annotations

import logging
import os

import requests
from celery import shared_task
from django.core.cache import cache

logger = logging.getLogger(__name__)

LOCK_KEY = 'indexnow-sitemap-sweep-lock'
LOCK_TTL = 10 * 60


@shared_task(queue='default', soft_time_limit=240, time_limit=300)
def indexnow_sitemap_changes_task():
    if os.getenv('INDEXNOW_SITEMAP_SWEEP', '1').strip().lower() in ('0', 'false', 'no', 'off'):
        return {'skipped': 'off'}
    from core.social.indexnow import IndexNowError, submit_sitemap_changes

    if not cache.add(LOCK_KEY, 1, LOCK_TTL):
        return {'skipped': 'locked'}
    try:
        out = submit_sitemap_changes(apply=True)
    except IndexNowError as exc:
        logger.error('[INDEXNOW] sweep refused: %s', exc)
        return {'error': str(exc)}
    except requests.RequestException as exc:
        logger.warning('[INDEXNOW] sweep could not read the sitemap: %s', exc)
        return {'error': f'sitemap: {exc}'}
    finally:
        cache.delete(LOCK_KEY)
    if out['submitted']:
        logger.info('[INDEXNOW] sent %d changed of %d sitemap addresses (%d never sent before), HTTP %s',
                    out['submitted'], out['sitemap'], out['never_sent'], out['status'])
    return {k: v for k, v in out.items() if k != 'sample'}
