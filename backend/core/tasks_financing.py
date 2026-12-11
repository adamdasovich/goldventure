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


def daily_cap() -> int:
    """Most automatic extractions per calendar day. A backfill or a large
    onboarding can create hundreds of flags at once; past the cap they wait
    for the management command, which prints its cost before running."""
    try:
        return int(os.getenv('FINANCING_EXTRACTION_DAILY_CAP', '60'))
    except ValueError:
        return 60


CAP_KEY_PREFIX = 'financing_extraction_auto'
BROWSER_LOCK_KEY = 'financing_extraction_browser_lock'
BROWSER_LOCK_TTL = 480  # matches the task's hard time limit
# Waiting for the lock re-dispatches a fresh task rather than using
# self.retry: the retry counter belongs to genuine API failures, and a task
# that had waited a few times would otherwise have none left for a rate
# limit. After this many waits it reads the page without a browser, which
# is worse than a rendered read but better than never reading it.
LOCK_WAIT_SECONDS = 120
MAX_LOCK_WAITS = 10


def _acquire_browser_lock() -> bool:
    from django.core.cache import cache
    try:
        return bool(cache.add(BROWSER_LOCK_KEY, 1, timeout=BROWSER_LOCK_TTL))
    except Exception:
        return True  # cache down: run rather than stall


def _release_browser_lock() -> None:
    from django.core.cache import cache
    try:
        cache.delete(BROWSER_LOCK_KEY)
    except Exception:
        pass


def _under_daily_cap() -> bool:
    from django.core.cache import cache
    from django.utils import timezone

    key = f'{CAP_KEY_PREFIX}:{timezone.localdate().isoformat()}'
    try:
        cache.add(key, 0, timeout=2 * 86400)
        count = cache.incr(key)
    except Exception:  # cache down: do not let counting stop the read
        return True
    if count > daily_cap():
        if count == daily_cap() + 1:
            logger.warning(
                'Automatic financing extraction hit its daily cap (%d); further flags today '
                'wait for `manage.py extract_financing_terms --apply`', daily_cap(),
            )
        return False
    return True


@shared_task(
    name='core.tasks_financing.extract_financing_terms_task',
    queue='interactive',
    bind=True,
    max_retries=2,
    default_retry_delay=300,
    soft_time_limit=420,
    time_limit=480,
)
def extract_financing_terms_task(self, flag_id: int, refresh: bool = False,
                                 allow_browser: bool = True, lock_waits: int = 0):
    """Extract (and cache) the terms of one flagged release."""
    from . import financing_extraction as extraction

    flag = NewsReleaseFlag.objects.select_related('news_release__company').filter(id=flag_id).first()
    if flag is None:
        logger.info('Flag %s vanished before extraction', flag_id)
        return {'flag_id': flag_id, 'skipped': 'missing'}
    cached_terms = flag.extracted_terms or {}
    # The wizard may have read the flag first, without a browser, and cached
    # a title-only result. This task exists to do better than that, so a
    # cached summary read is re-done when the browser is allowed.
    if allow_browser and cached_terms.get('source') == 'summary':
        refresh = True
    # Answer from the cache before touching the lock: a no-op read must not
    # wait behind someone else's browser.
    if cached_terms and not refresh:
        return {
            'flag_id': flag_id, 'cached': True,
            'stage': cached_terms.get('stage'), 'confidence': cached_terms.get('confidence'),
            'source': cached_terms.get('source'),
        }

    # One Chromium at a time on this worker. Two extraction browsers next to
    # an onboarding crawl would push the 900 MB interactive unit past
    # MemoryMax.
    lock_held = False
    if allow_browser:
        lock_held = _acquire_browser_lock()
        if not lock_held:
            if lock_waits < MAX_LOCK_WAITS:
                extract_financing_terms_task.apply_async(
                    (flag_id,),
                    {'refresh': refresh, 'allow_browser': True, 'lock_waits': lock_waits + 1},
                    countdown=LOCK_WAIT_SECONDS,
                )
                return {'flag_id': flag_id, 'deferred': f'browser busy, retry {lock_waits + 1}'}
            logger.info('Flag %s gave up waiting for the browser lock; reading without one', flag_id)
            allow_browser = False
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
    finally:
        if lock_held:
            _release_browser_lock()
    if not cached and terms.get('source') != 'summary':
        retype_with_text(flag_id)
    return {
        'flag_id': flag_id,
        'cached': cached,
        'stage': terms.get('stage'),
        'confidence': terms.get('confidence'),
        'source': terms.get('source'),
    }


def retype_with_text(flag_id: int) -> str:
    """Jev's financing type asked again with the release text once the read
    above has stored it (2026-12-11, part 5): the flag's type was asked from
    the headline alone when the release was stored, and a bare "Closes US$30
    Million Financing with Queen's Road Capital" read as a private placement
    (Selkirk, flag 2963: convertible debentures). Replayed over the 1,968
    flags linked to a recorded round (c:/tmp/decisions/backlog_run_2026_12_11_p5/
    fin_type_body_replay.py, US$0.24): the type's family was right on 1,931
    from the headline and 1,955 with the text; debt 37 of 44 and 44 of 44,
    equity 1,833 of 1,863 and 1,860; one warrant exercise lost (Orosur's
    "Corporate update, Exercise of options and warrants"). The type seeds the
    review form until its own read answers, and labels the flag in the list
    and the alert. Returns the type written, '' when nothing changed. Never
    raises."""
    try:
        from . import financing_decisions, jev
        flag = NewsReleaseFlag.objects.select_related('news_release__company').filter(id=flag_id).first()
        release = flag.news_release if flag is not None else None
        text = (release.full_text or '').strip() if release is not None else ''
        if not text:
            return ''
        assessment = financing_decisions.assess(release.title or '', text, jev.company_label(release.company))
        if assessment is None or not assessment.financing_type:
            return ''
        if assessment.financing_type == flag.jev_financing_type:
            return ''
        NewsReleaseFlag.objects.filter(id=flag_id).update(jev_financing_type=assessment.financing_type)
        logger.info('Flag %s: Jev reads %s with the release text (was %s from the headline)',
                    flag_id, assessment.financing_type, flag.jev_financing_type or '-')
        return assessment.financing_type
    except Exception as exc:  # noqa: BLE001 - a side answer never fails the read
        logger.warning('Flag %s: Jev type with the text failed: %s: %s', flag_id, type(exc).__name__, exc)
        return ''


# The review note a flag on a release found more than 90 days after its date
# opens with (core.tasks._maybe_flag_financing, 2026-11-29): such a flag is
# not read automatically. A history scrape can store dozens of an existing
# company's older rounds at once, and each read is an Opus-tier call.
FOUND_LATE_PREFIX = 'Found late:'


@receiver(post_save, sender=NewsReleaseFlag, dispatch_uid='financing_extraction_on_new_flag')
def enqueue_extraction_for_new_flag(sender, instance, created, raw=False, **kwargs):
    """A new flag gets read once the row is committed, unless it was found
    late (FOUND_LATE_PREFIX)."""
    if not created or raw or not auto_extraction_enabled():
        return
    if instance.extracted_terms:
        return
    if (instance.review_notes or '').startswith(FOUND_LATE_PREFIX):
        return
    if not _under_daily_cap():
        return
    flag_id = instance.id
    transaction.on_commit(lambda: extract_financing_terms_task.delay(flag_id))
