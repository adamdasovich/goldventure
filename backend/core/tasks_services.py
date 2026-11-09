"""
Celery tasks for the service and dealer directory (core/models/services.py).

  onboard_service_provider_task   one superuser onboarding from a website URL.
                                  Plain HTTP on `interactive`; a site that needs
                                  a browser is re-queued here on `scrape`, where
                                  Chromium fits (it shared interactive's 900M
                                  cgroup badly when management reads tried it).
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


@shared_task(bind=True, time_limit=1800, soft_time_limit=1700, on_failure=log_task_failure)
def extract_service_mentions_task(self, days: int = 3, provider_ids=None, recent_body_hours=None):
    from .service_mentions import extract

    summary = extract(days=days, provider_ids=provider_ids, recent_body_hours=recent_body_hours, apply=True)
    brief = {k: v for k, v in summary.items() if k != 'by_provider'}
    logger.info(f'[SERVICES] mention extraction: {brief}')
    return brief
