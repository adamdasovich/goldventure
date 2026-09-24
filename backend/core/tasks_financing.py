"""Celery side of the financing review queue: read a newly flagged release
with Claude as soon as the flag exists, so the queue shows its stage and
the form opens pre-filled.

Lives apart from core/tasks.py on purpose: that module carries the crawl
schedule and is edited often; this one is small and owns one concern.

The task runs on the `interactive` queue because that worker already has
the browser slots onboarding uses (crawl4ai / Playwright), and the fetch
falls back to a browser for JavaScript shells and bot-challenge pages.
`queue=` on the task is enough: CELERY_TASK_ROUTES names tasks
explicitly, so an unlisted task keeps its own queue.

Each run is one Opus-tier call, a few cents; FINANCING_EXTRACTION_AUTO=0
in the environment switches the automatic enqueue off (the management
command and the form's on-open call still work).
"""
import logging
import os

from celery import shared_task
from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import NewsReleaseFlag

logger = logging.getLogger(__name__)


def auto_extraction_enabled() -> bool:
    return os.getenv('FINANCING_EXTRACTION_AUTO', '1').strip().lower() not in ('0', 'false', 'no', '')


@shared_task(
    name='core.tasks_financing.extract_financing_terms_task',
    queue='interactive',
    bind=True,
    max_retries=2,
    default_retry_delay=300,
    soft_time_limit=420,
    time_limit=480,
)
def extract_financing_terms_task(self, flag_id: int, refresh: bool = False, allow_browser: bool = True):
    """Extract (and cache) the terms of one flagged release."""
    from . import financing_extraction as extraction

    flag = NewsReleaseFlag.objects.select_related('news_release__company').filter(id=flag_id).first()
    if flag is None:
        logger.info('Flag %s vanished before extraction', flag_id)
        return {'flag_id': flag_id, 'skipped': 'missing'}
    try:
        terms, cached = extraction.extract_for_flag(flag, refresh=refresh, allow_browser=allow_browser)
    except extraction.ExtractionError as exc:
        # A rate limit or a network blip is worth a retry; "no text at all"
        # is not, and retrying would not change it.
        message = str(exc)
        if 'rate limit' in message.lower() or 'could not reach' in message.lower():
            raise self.retry(exc=exc)
        logger.warning('Extraction gave up on flag %s: %s', flag_id, message)
        return {'flag_id': flag_id, 'error': message}
    return {
        'flag_id': flag_id,
        'cached': cached,
        'stage': terms.get('stage'),
        'confidence': terms.get('confidence'),
        'source': terms.get('source'),
    }


@receiver(post_save, sender=NewsReleaseFlag, dispatch_uid='financing_extraction_on_new_flag')
def enqueue_extraction_for_new_flag(sender, instance, created, raw=False, **kwargs):
    """A new flag gets read once the row is committed."""
    if not created or raw or not auto_extraction_enabled():
        return
    if instance.extracted_terms:
        return
    flag_id = instance.id
    transaction.on_commit(lambda: extract_financing_terms_task.delay(flag_id))
