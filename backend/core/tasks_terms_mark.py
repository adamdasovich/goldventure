"""
Celery side of the Unimpressed mark (core/terms_mark.py).

  refresh_terms_marks_task()   hourly at :40: reads every live equity round's
                               terms again and stores what changed (a new
                               round, a closing, a fixed row, a new share
                               count). Database only, about 10 seconds.

TERMS_MARK_SWEEP=0 in .env stops it (the marks on file stay).
"""

from __future__ import annotations

import logging
import os

from celery import shared_task
from django.core.cache import cache

logger = logging.getLogger(__name__)

LOCK_KEY = 'terms-mark-sweep-lock'
LOCK_TTL = 20 * 60


@shared_task(queue='default', soft_time_limit=600, time_limit=660)
def refresh_terms_marks_task():
    if os.getenv('TERMS_MARK_SWEEP', '1').strip().lower() in ('0', 'false', 'no', 'off'):
        return {'skipped': 'off'}
    from core import terms_mark
    if not cache.add(LOCK_KEY, 1, LOCK_TTL):
        return {'skipped': 'locked'}
    try:
        counts = terms_mark.refresh(apply=True)
        if counts.get('changed') or counts.get('cleared'):
            logger.info('[TERMS MARK] sweep: %s', counts)
        return counts
    finally:
        cache.delete(LOCK_KEY)
