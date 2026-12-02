"""
Celery side of the weekly wire report (core/wire_watch.py).

  wire_watch_weekly_task()   Monday 6:30 AM ET, on `scrape`: TMX headlines of
                             the 7 days ending 2 days ago for every active
                             TSX / TSX-V / CSE company, less what is on file
                             and what is noise, mailed to the report
                             recipients. About 8 minutes of plain requests.
"""

from __future__ import annotations

import logging

from celery import shared_task
from django.core.cache import cache

logger = logging.getLogger(__name__)

LOCK_KEY = 'wire-watch-lock'
LOCK_TTL = 3600


@shared_task(queue='scrape', soft_time_limit=2400, time_limit=2700)
def wire_watch_weekly_task():
    from core import wire_watch
    if not cache.add(LOCK_KEY, 1, LOCK_TTL):
        logger.info('[WIRE WATCH] skipped: a run is under way')
        return {'skipped': 'locked'}
    try:
        result = wire_watch.run()
        delivered = wire_watch.send(result)
        logger.info('[WIRE WATCH] %d listed, %s, mailed %d', len(result['rows']), result['classes'], delivered)
        return {'listed': len(result['rows']), 'classes': result['classes'], 'stats': result['stats'],
                'mailed': delivered}
    finally:
        cache.delete(LOCK_KEY)
