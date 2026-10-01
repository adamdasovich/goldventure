"""
Management-tab tasks: who runs each company and who sits on its board.

  refresh_management_task          nightly, 1:30 AM ET, scrape queue. Visits
                                   the companies whose next check has come
                                   (about monthly each) plus never-checked
                                   ones, reads their team pages, and asks
                                   Claude for the people only when the page
                                   text changed since the last read.
  scrape_company_management_task   one company, now. Queued by onboarding a
                                   minute after the company is saved, and
                                   by `manage.py scrape_management`.

Pages: mcp_servers/management_scraper.py. Claude, checks and saving:
core/management_extraction.py. Schedule and memory: ManagementScrapeState.
The nightly run samples free memory and load before every company
(core/resource_guard.py, the financial pipeline's thresholds) and leaves the
rest for the next night if the box is busy.

Everything here is imported by core/tasks.py so Celery's autodiscovery
registers it; the task names are core.tasks_management.*.
"""

import asyncio
import logging
import random
from datetime import timedelta
from typing import Dict, List, Optional

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.db.models import F, Q
from django.utils import timezone

from .tasks import log_task_failure

logger = logging.getLogger(__name__)

DEFAULT_CONFIG = {
    'ENABLED': True,
    # A first pass over ~400 companies drains in ten nights at 40; once
    # drained, a 30-day cycle is ~13 a night.
    'MAX_COMPANIES_PER_RUN': 40,
    # Teams change a few times a year. A month keeps a departure or an
    # appointment from showing for long, at one page fetch per company when
    # nothing changed (no Claude call).
    'RECHECK_DAYS': 30,
    # Spread the first pass's companies over the following month instead of
    # bringing all of them due on one night.
    'RECHECK_JITTER_DAYS': 6,
    'NO_PAGE_RECHECK_DAYS': 30,
    # Retry spacing after consecutive failures (unreachable site, API error).
    'FAILURE_BACKOFF_DAYS': [1, 3, 7, 14, 30],
    # Re-read soon after a read that found far fewer people than are shown.
    'SUSPICIOUS_RECHECK_DAYS': 3,
}


def pipeline_config() -> Dict:
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(getattr(settings, 'MANAGEMENT_PIPELINE', {}) or {})
    return cfg


def eligible_companies():
    from .models import Company
    return Company.objects.filter(is_active=True, is_deleted=False).exclude(website='')


def due_states(now):
    """States the next run selects, earliest first. NULL next_crawl_at is due."""
    from .models import ManagementScrapeState
    return (
        ManagementScrapeState.objects
        .filter(Q(next_crawl_at__lte=now) | Q(next_crawl_at__isnull=True))
        .exclude(status='disabled')
        .filter(company__is_active=True, company__is_deleted=False)
        .exclude(company__website='')
        .order_by(F('next_crawl_at').asc(nulls_first=True))
    )


def select_companies(now, company_ids: Optional[List[int]] = None, limit: int = 40) -> List:
    """Due states first, then companies never checked."""
    base = eligible_companies()
    if company_ids:
        return list(base.filter(id__in=company_ids).order_by('id'))
    ids = list(due_states(now).values_list('company_id', flat=True)[:limit])
    if len(ids) < limit:
        ids.extend(base.filter(management_scrape_state__isnull=True)
                   .order_by('id').values_list('id', flat=True)[:limit - len(ids)])
    by_id = {c.id: c for c in base.filter(id__in=ids)}
    return [by_id[i] for i in ids if i in by_id]


def _next_ok(now, cfg):
    return now + timedelta(days=cfg['RECHECK_DAYS'] + random.uniform(0, cfg['RECHECK_JITTER_DAYS']))


def _next_failure(now, cfg, failures: int):
    backoff = cfg['FAILURE_BACKOFF_DAYS']
    return now + timedelta(days=backoff[min(max(failures, 1), len(backoff)) - 1])


def refresh_company(company, force: bool = False, dry_run: bool = False,
                    cfg: Optional[Dict] = None) -> Dict:
    """
    Read one company's team pages and update its people.

    force: call Claude even when the page text is unchanged.
    dry_run: crawl and extract, write nothing. The Claude call is still made
        (and billed) unless the pages are unchanged.

    Returns a result dict: outcome, people (as cleaned), dropped, pages,
    usage, save stats.
    """
    from mcp_servers.management_scraper import content_hash, gather_team_pages

    from .management_extraction import (
        ManagementExtractionError, apply_people, call_claude, clean_people,
        estimate_cost_usd, is_suspicious_drop, mark_seen,
    )
    from .models import CompanyPerson, ManagementScrapeState

    cfg = cfg or pipeline_config()
    now = timezone.now()
    state = (ManagementScrapeState.objects.filter(company=company).first()
             or ManagementScrapeState(company=company))
    out = {'company_id': company.id, 'company': company.name, 'outcome': '', 'pages': [],
           'people': [], 'dropped': [], 'usage': None, 'cost_usd': 0.0, 'save': None}

    def finish(status: str, result: str, next_at, failed: bool = False):
        out['outcome'] = status
        out['result'] = result
        if dry_run:
            return out
        state.status = status
        state.last_result = result[:300]
        state.last_crawl_at = now
        state.consecutive_failures = (state.consecutive_failures + 1) if failed else 0
        state.next_crawl_at = next_at if not failed else _next_failure(now, cfg, state.consecutive_failures)
        state.save()
        return out

    crawl = asyncio.run(gather_team_pages(company.website, state.team_url_override))
    out['pages'] = [{'url': p.url, 'chars': len(p.text), 'roles': p.role_hits} for p in crawl.pages]
    if not crawl.reached_site:
        return finish('unreachable', f'website did not load ({crawl.pages_fetched} attempts)', None, failed=True)
    if not crawl.pages:
        return finish('no_page', f'no team page in {crawl.pages_fetched} page(s)',
                      now + timedelta(days=cfg['NO_PAGE_RECHECK_DAYS']))

    digest = content_hash(crawl.pages)
    if not force and state.pk and state.status == 'ok' and digest == state.content_hash:
        if not dry_run:
            mark_seen(company, now)
            state.team_urls = [p.url for p in crawl.pages]
        return finish('ok', f'unchanged; {state.people_found} people', _next_ok(now, cfg))

    try:
        raw, usage = call_claude(company.name, company.website, crawl.pages)
    except ManagementExtractionError as exc:
        return finish('failed', f'extraction: {exc}', None, failed=True)
    out['usage'] = usage
    out['cost_usd'] = estimate_cost_usd(usage['model'], usage['input_tokens'], usage['output_tokens'])
    people, dropped = clean_people(raw, crawl.pages)
    out['people'], out['dropped'] = people, dropped
    if dropped:
        logger.info(f"[MGMT] {company.name}: dropped {len(dropped)}: {'; '.join(dropped[:8])}")

    if not dry_run:
        state.model = usage['model'][:60]
        state.input_tokens = usage['input_tokens']
        state.output_tokens = usage['output_tokens']
        state.last_extracted_at = now

    shown = CompanyPerson.displayed(company.id).count()
    if not people:
        if shown:
            # A page that read as a team page but gave nobody, where people
            # are shown: keep them and look again soon.
            return finish('no_people', f'nobody read from {len(crawl.pages)} page(s); {shown} kept',
                          now + timedelta(days=cfg['SUSPICIOUS_RECHECK_DAYS']))
        return finish('no_people', f'nobody read from {len(crawl.pages)} page(s)',
                      now + timedelta(days=cfg['NO_PAGE_RECHECK_DAYS']))

    if dry_run:
        out['save'] = {'would_hold': is_suspicious_drop(shown, len(people))}
        return finish('ok', f'{len(people)} people (dry run)', None)

    saved = apply_people(company, people, now)
    out['save'] = saved
    state.team_urls = [p.url for p in crawl.pages]
    state.people_found = len(people)
    if saved['held']:
        # Do not remember this text as read: the next visit re-reads it.
        state.content_hash = ''
        return finish('ok', f'{len(people)} people, {shown} shown before: previous team kept',
                      now + timedelta(days=cfg['SUSPICIOUS_RECHECK_DAYS']))
    state.content_hash = digest
    return finish('ok', f"{len(people)} people ({saved['created']} new, {saved['retired']} left)",
                  _next_ok(now, cfg))


@shared_task(bind=True, time_limit=5400, soft_time_limit=5280, on_failure=log_task_failure)
def refresh_management_task(self, company_ids=None, limit=None, force=False, dry_run=False):
    """Nightly: read the team pages of the companies due a check."""
    from .resource_guard import RunMeter, wait_for_headroom

    cfg = pipeline_config()
    if not cfg['ENABLED'] and not company_ids:
        logger.info("[MGMT] Disabled by MANAGEMENT_PIPELINE['ENABLED']; nothing to do")
        return {'status': 'disabled'}

    now = timezone.now()
    companies = select_companies(now, company_ids, limit or cfg['MAX_COMPANIES_PER_RUN'])
    meter = RunMeter()
    stats = {'selected': len(companies), 'ok': 0, 'unchanged': 0, 'no_page': 0, 'no_people': 0,
             'unreachable': 0, 'failed': 0, 'errors': 0, 'people': 0, 'claude_calls': 0,
             'input_tokens': 0, 'output_tokens': 0, 'cost_usd': 0.0, 'stopped_for_resources': False}
    logger.info(f"[MGMT] {len(companies)} company site(s) to read{' (dry run)' if dry_run else ''}")

    for position, company in enumerate(companies):
        ok, waited, snap = wait_for_headroom()
        meter.observe(snap, waited)
        if not ok:
            stats['stopped_for_resources'] = True
            logger.warning(f"[MGMT] Stopping for resource pressure; {len(companies) - position} "
                           f"company(ies) stay due for the next run")
            break
        try:
            result = refresh_company(company, force=force, dry_run=dry_run, cfg=cfg)
        except SoftTimeLimitExceeded:
            raise
        except Exception as e:
            stats['errors'] += 1
            logger.exception(f"[MGMT] {company.name} failed: {e}")
            if not dry_run:
                from .models import ManagementScrapeState
                ManagementScrapeState.objects.update_or_create(
                    company=company,
                    defaults={'next_crawl_at': now + timedelta(days=1),
                              'last_result': f'error: {str(e)[:250]}'},
                )
            continue
        outcome = result['outcome']
        if outcome == 'ok' and result.get('usage') is None:
            stats['unchanged'] += 1
        elif outcome in stats:
            stats[outcome] += 1
        if result.get('usage'):
            stats['claude_calls'] += 1
            stats['input_tokens'] += result['usage']['input_tokens']
            stats['output_tokens'] += result['usage']['output_tokens']
            stats['cost_usd'] = round(stats['cost_usd'] + result['cost_usd'], 4)
        stats['people'] += len(result.get('people') or [])
        logger.info(f"[MGMT] {company.name}: {outcome}: {result.get('result', '')}")

    stats['resources'] = meter.as_dict()
    logger.info(f"[MGMT] Complete: {stats}")
    return stats


@shared_task(bind=True, time_limit=900, soft_time_limit=840, on_failure=log_task_failure)
def scrape_company_management_task(self, company_id: int, force: bool = True):
    """One company, now (onboarding, or by hand)."""
    from .models import Company
    company = eligible_companies().filter(pk=company_id).first() or Company.objects.filter(pk=company_id).first()
    if not company or not company.website:
        return {'status': 'skipped', 'reason': 'no such company or no website'}
    result = refresh_company(company, force=force)
    logger.info(f"[MGMT] {company.name}: {result['outcome']}: {result.get('result', '')}")
    return {k: result.get(k) for k in ('company_id', 'outcome', 'result', 'cost_usd')}
