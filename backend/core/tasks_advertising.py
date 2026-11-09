"""
The /advertise media kit's monthly audience snapshot (core/advertising.py).

On `default`: the worker loads /etc/goldventure/ga4.env, and the job is
four GA4 reports and a handful of counts.
"""

import logging

from celery import shared_task

from .tasks import log_task_failure

logger = logging.getLogger(__name__)


@shared_task(bind=True, time_limit=600, soft_time_limit=540, on_failure=log_task_failure)
def refresh_audience_snapshot_task(self):
    from django.core.cache import cache

    from .advertising import build_snapshot, save_snapshot, summary_lines
    from .views.advertising import CACHE_KEY

    data = build_snapshot()
    save_snapshot(data)
    cache.delete(CACHE_KEY)
    for line in summary_lines(data):
        logger.info(f'[ADVERTISE] {line}')
    return data['period_end']
