"""
Celery side of the Adjective Assay (core/adjective_assay.py).

  score_releases_task(limit)   every 30 minutes (:20 and :50): the releases
                               whose text is new, re-read since it was
                               scored, or scored by an older VERSION. Regex
                               over stored text, no network; a few seconds.

ADJECTIVE_ASSAY_SWEEP=0 in .env stops it (the scores on file stay).
"""

from __future__ import annotations

import logging
import os

from celery import shared_task
from django.core.cache import cache

logger = logging.getLogger(__name__)

LOCK_KEY = 'adjective-assay-sweep-lock'
LOCK_TTL = 20 * 60


@shared_task(queue='default', soft_time_limit=900, time_limit=960)
def score_releases_task(limit: int = 800):
    if os.getenv('ADJECTIVE_ASSAY_SWEEP', '1').strip().lower() in ('0', 'false', 'no', 'off'):
        return {'skipped': 'off'}
    from core import adjective_assay
    if not cache.add(LOCK_KEY, 1, LOCK_TTL):
        return {'skipped': 'locked'}
    try:
        counts = adjective_assay.score_rows(limit=limit)
        if counts.get('rows'):
            logger.info('[ASSAY] sweep: %s', counts)
        return counts
    finally:
        cache.delete(LOCK_KEY)
