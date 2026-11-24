"""
Celery side of the news-crawl health check (core/news_crawl_health.py).

  check_news_crawl_health_task(limit)   daily, 10:30 AM ET, after the 7 AM
                                        crawl has drained: the next `limit`
                                        companies with no release stored in
                                        30 days get a 12-month read-only
                                        crawl, compared with the rows on file

On the `scrape` queue: it runs the news crawler (a headless browser). One
run at a time.
"""

from __future__ import annotations

import logging

from celery import shared_task
from django.core.cache import cache

logger = logging.getLogger(__name__)

LOCK_KEY = 'news-crawl-health-lock'
LOCK_TTL = 2 * 3600


# PER_RUN checks of up to CRAWL_TIMEOUT_S each (12 x 400 s), with room for
# the mail; inside LOCK_TTL and the broker's two-hour visibility_timeout.
@shared_task(queue='scrape', soft_time_limit=5400, time_limit=5700)
def check_news_crawl_health_task(limit: int = None):
    from core import news_crawl_health
    if not cache.add(LOCK_KEY, 1, LOCK_TTL):
        logger.info('[CRAWL HEALTH] skipped: a run is under way')
        return {'skipped': 'locked'}
    try:
        counts = news_crawl_health.run(limit or news_crawl_health.PER_RUN)
        logger.info('[CRAWL HEALTH] run: %s', counts)
        return counts
    finally:
        cache.delete(LOCK_KEY)
