"""
Celery tasks for the service and dealer directory (core/models/services.py).

  onboard_service_provider_task   one superuser onboarding from a website URL.
                                  Plain HTTP on `interactive`; a site that needs
                                  a browser is re-queued here on `scrape`, where
                                  Chromium fits (it shared interactive's 900M
                                  cgroup badly when management reads tried it).
  crawl_service_releases_task     one firm's own news or blog posts, 24 months,
                                  on `scrape`; queued by every onboarding.
  refresh_service_releases_task   weekly (Sunday 6:30 AM ET): the 40 firms
                                  least recently checked.
  extract_service_mentions_task   the mention extractor. Nightly at 2:50 AM ET
                                  over the last few days and every body the
                                  2:15 AM sweep fetched; on demand for one firm
                                  after its aliases change.
"""

import logging

from celery import shared_task

from .tasks import log_task_failure

logger = logging.getLogger(__name__)


@shared_task(bind=True, time_limit=960, soft_time_limit=900, on_failure=log_task_failure)
def onboard_service_provider_task(self, run_id: int, browser: bool = False):
    from .models.services import ServiceOnboardingRun
    from .service_onboarding import run_onboarding

    run = ServiceOnboardingRun.objects.filter(pk=run_id).first()
    if run is None:
        return 'missing'
    outcome = run_onboarding(run, browser=browser)
    if outcome == 'needs_browser':
        onboard_service_provider_task.apply_async(args=[run_id], kwargs={'browser': True}, queue='scrape')
    logger.info(f'[SERVICES] onboarding run {run_id} ({run.url}): {outcome}')
    return outcome


@shared_task(bind=True, time_limit=1500, soft_time_limit=1440, on_failure=log_task_failure)
def crawl_service_releases_task(self, provider_id: int, months: int = 24):
    """One firm's own posts (core/service_releases.py). On `scrape`: the last
    fallback is the issuer crawler, which starts a browser."""
    from .models.services import ServiceProvider
    from .service_releases import crawl, summary_line

    provider = ServiceProvider.objects.filter(pk=provider_id, is_deleted=False).first()
    if provider is None:
        return 'missing'
    s = crawl(provider, months=months, apply=True)
    line = summary_line(s)
    logger.info(f'[SERVICES] releases for {provider.name}: {line}')
    return line


# Firms a weekly run re-reads: the oldest-checked first.
RELEASE_REFRESH_LIMIT = 40


@shared_task(bind=True, time_limit=3 * 3600, soft_time_limit=3 * 3600 - 120, on_failure=log_task_failure)
def refresh_service_releases_task(self, limit: int = RELEASE_REFRESH_LIMIT, months: int = 24):
    """Weekly: new posts for the firms least recently checked. A firm with
    no website, or hidden (draft, suspended, opted out), is skipped."""
    from django.db.models import F

    from .models.services import ServiceProvider
    from .service_releases import crawl, summary_line

    qs = (ServiceProvider.objects.filter(is_active=True, is_deleted=False,
                                         status__in=ServiceProvider.PUBLIC_STATUSES)
          .exclude(website='').order_by(F('releases_checked_at').asc(nulls_first=True))[:limit])
    done = 0
    for provider in qs:
        try:
            s = crawl(provider, months=months, apply=True)
            logger.info(f'[SERVICES] releases for {provider.name}: {summary_line(s)}')
            done += 1
        except Exception:  # noqa: BLE001 - one firm's site must not stop the run
            logger.exception(f'[SERVICES] release crawl failed for {provider.name}')
    return {'firms': done}


@shared_task(bind=True, time_limit=1800, soft_time_limit=1700, on_failure=log_task_failure)
def extract_service_mentions_task(self, days: int = 3, provider_ids=None, recent_body_hours=None):
    from .service_mentions import extract

    summary = extract(days=days, provider_ids=provider_ids, recent_body_hours=recent_body_hours, apply=True)
    brief = {k: v for k, v in summary.items() if k != 'by_provider'}
    logger.info(f'[SERVICES] mention extraction: {brief}')
    return brief
