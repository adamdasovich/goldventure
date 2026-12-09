"""
Information-circular pipeline tasks.

The financial pipeline's shape (core/tasks_financials.py), on the meeting
calendar:

  hunt_information_circulars_task      nightly, 04:10 ET. First reads the
                                       last few days' releases for a special
                                       meeting, an arrangement or a circular
                                       and makes those companies due tonight.
                                       Then visits the due companies (ahead of
                                       each one's annual meeting) and the
                                       never-visited ones, catalogues every
                                       circular on their meeting-materials
                                       page, and schedules the next visit. On
                                       a queue day (the GPU batch days) it
                                       then creates DocumentProcessingJob rows
                                       for the catalogued backlog, newest
                                       meeting first. Never processes anything
                                       itself.
  finalize_information_circulars_task  every 30 minutes. Picks up jobs the GPU
                                       finished, audits that the text is a
                                       circular, reads the meeting date,
                                       record date and meeting type, classifies
                                       the sections and the special business,
                                       titles and dates the Document, and
                                       upserts the chunks into ChromaDB with
                                       circular metadata.

Separation from the other document pipelines: circulars have their own
catalogue (InformationCircular), their own job and document type
('info_circular'), their own Chroma doc_kind, and the default document search
leaves them out (rag_utils.search_documents). The financial and technical
hunters already refuse circular links.

Imported by core/tasks.py so Celery registers the tasks as
core.tasks_circulars.*.
"""

import asyncio
import logging
from datetime import date, datetime, time as dtime, timedelta
from typing import Dict, List, Optional

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.db import transaction
from django.db.models import Count, F, Q
from django.utils import timezone

from .models import CIRCULAR_DOCUMENT_TYPE, CIRCULAR_JOB_TYPE, MAX_JOB_URL_LENGTH
from .tasks import log_task_failure
from .tasks_financials import (
    DEFAULT_CONFIG as FINANCIAL_DEFAULT_CONFIG,
    EDGE_BLOCKED_REASON,
    _chroma_collection,
    _find_or_create_job,
    huntable_companies,
    is_edge_blocked,
)

logger = logging.getLogger(__name__)

DEFAULT_CONFIG = {
    'ENABLED': False,
    'MAX_COMPANIES_PER_RUN': 20,
    'MAX_QUEUE_PER_RUN': 60,
    'MAX_QUEUE_PER_COMPANY': 4,
    'BACKFILL_YEARS': 2,
    'QUEUE_WEEKDAYS': [0, 2, 4],
    'TRIGGER_LOOKBACK_DAYS': 3,
    'CHROMA_BATCH': 100,
    # The hosts that 403 the droplet at their edge are the same whatever is
    # being fetched (tasks_financials.DEFAULT_CONFIG).
    'EDGE_BLOCKED_HOSTS': list(FINANCIAL_DEFAULT_CONFIG['EDGE_BLOCKED_HOSTS']),
}

ANNUAL_KINDS = ('annual', 'annual_special')
# Kinds that can be the annual meeting's circular: a circular whose link did
# not say which meeting is taken as the annual one until its text says.
CYCLE_KINDS = ('annual', 'annual_special', 'unknown')

HELD_MESSAGE_PREFIX = 'held by the content audit:'
SAME_DOCUMENT_PREFIX = 'same document as circular '


def pipeline_config() -> Dict:
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(getattr(settings, 'CIRCULAR_PIPELINE', {}) or {})
    return cfg


def is_queue_day(today: date, cfg) -> bool:
    return today.weekday() in set(cfg.get('QUEUE_WEEKDAYS') or [])


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------

HUNT_STATE_FIELDS = [
    'hunt_status', 'circulars_url', 'meeting_month', 'meeting_day', 'meeting_source',
    'latest_meeting_date', 'expected_meeting_date', 'misses', 'crawl_attempts',
    'last_crawl_at', 'next_crawl_at', 'last_result', 'documents_found', 'updated_at',
]

HUNT_LOCK_KEY = 'circular_hunt_lock'
HUNT_TIME_LIMIT = 5400
HUNT_LOCK_TTL = HUNT_TIME_LIMIT + 60


def _save_hunt_state(state, loaded_status):
    """Write the visit's columns only; a 'disabled' set while it ran stays,
    and so does a trigger the news sweep wrote meanwhile (not in the list)."""
    from .models import CircularHuntState
    with transaction.atomic():
        current = CircularHuntState.objects.select_for_update().filter(pk=state.pk).first()
        if current is None:
            state.save()
            return
        if current.hunt_status == 'disabled' and loaded_status != 'disabled':
            state.hunt_status = 'disabled'
            state.next_crawl_at = None
        state.save(update_fields=HUNT_STATE_FIELDS)


def due_hunt_states(now):
    """Hunt states the next run will select, in selection order (as
    tasks_financials.due_hunt_states: a NULL next_crawl_at is due)."""
    from .models import CircularHuntState
    return (
        CircularHuntState.objects
        .filter(Q(next_crawl_at__lte=now) | Q(next_crawl_at__isnull=True))
        .exclude(hunt_status='disabled')
        .filter(company__is_active=True, company__is_deleted=False)
        .exclude(company__website='')
        .order_by(F('next_crawl_at').asc(nulls_first=True))
    )


def _select_companies(now, company_ids: Optional[List[int]], limit: int) -> List:
    """Due hunt states first (earliest next_crawl_at), then never-visited."""
    base = huntable_companies()
    if company_ids:
        return list(base.filter(id__in=company_ids).order_by('id'))
    ids = list(due_hunt_states(now).values_list('company_id', flat=True)[:limit])
    if len(ids) < limit:
        ids.extend(
            base.filter(circular_hunt_state__isnull=True)
            .order_by('id')
            .values_list('id', flat=True)[:limit - len(ids)]
        )
    by_id = {c.id: c for c in base.filter(id__in=ids)}
    return [by_id[i] for i in ids if i in by_id]


def _at_local(day: date) -> datetime:
    """An aware datetime on `day`, at the hour the nightly hunt runs."""
    return timezone.make_aware(datetime.combine(day, dtime(hour=4, minute=10)),
                               timezone.get_current_timezone())


# ---------------------------------------------------------------------------
# News: triggers and meeting days
# ---------------------------------------------------------------------------

def apply_news_triggers(now, today: date, cfg, dry_run=False) -> int:
    """
    Make due tonight every company with a release in the last
    TRIGGER_LOOKBACK_DAYS that names a special meeting, an arrangement or a
    circular (circular_hunter.MEETING_TRIGGER). The release date is kept on
    the state, and schedule_next_visit adds the follow-up visits from it. A
    trigger already recorded for that date or a later one is not applied
    again. Returns the number of companies triggered.
    """
    from .models import CircularHuntState, NewsRelease
    from mcp_servers.circular_hunter import is_meeting_trigger

    since = today - timedelta(days=cfg['TRIGGER_LOOKBACK_DAYS'])
    rows = (NewsRelease.objects
            .filter(release_date__gte=since, release_date__lte=today,
                    company__in=huntable_companies())
            .values_list('company_id', 'release_date', 'title'))
    latest: Dict[int, date] = {}
    for company_id, release_date, title in rows:
        if is_meeting_trigger(title) and release_date > latest.get(company_id, date.min):
            latest[company_id] = release_date
    triggered = 0
    for company_id, release_date in latest.items():
        state = CircularHuntState.objects.filter(company_id=company_id).first()
        if state is not None and (state.hunt_status == 'disabled' or (
                state.trigger_release_date and state.trigger_release_date >= release_date)):
            continue
        triggered += 1
        logger.info(f"[CIRC-HUNT] Company {company_id}: release of {release_date} names a meeting "
                    f"or a circular; due tonight")
        if dry_run:
            continue
        if state is None:
            CircularHuntState.objects.create(company_id=company_id, trigger_release_date=release_date,
                                             next_crawl_at=now)
        else:
            CircularHuntState.objects.filter(pk=state.pk).update(
                trigger_release_date=release_date, next_crawl_at=now, updated_at=timezone.now())
    return triggered


def learn_meeting(company, today: date):
    """
    (month, day, source, latest_meeting_date) for a company's annual meeting.

    The most recent meeting known for sure wins: a circular whose text gave
    the meeting date, or a meeting-results release (dated the day of the
    meeting or the day after). Then a meeting date read off a circular's
    link, then the fiscal year-end plus six months, then June.
    """
    from .models import FinancialHuntState, InformationCircular, NewsRelease
    from mcp_servers.circular_hunter import (
        DEFAULT_MEETING_DAY, DEFAULT_MEETING_MONTH, LEARN_WINDOW_DAYS,
        is_agm_results, learn_meeting_day, meeting_month_from_year_end,
    )

    since = today - timedelta(days=LEARN_WINDOW_DAYS)
    circ_rows = list(
        InformationCircular.objects
        .filter(company=company, circular_kind__in=ANNUAL_KINDS, meeting_date__gte=since)
        .exclude(status='rejected')
        .values_list('meeting_date', 'meeting_date_from_text')
    )
    text_dates = [d for d, from_text in circ_rows if from_text and d <= today]
    link_dates = [d for d, from_text in circ_rows if not from_text and d <= today]
    news_dates = [d for d, title in NewsRelease.objects
                  .filter(company=company, release_date__gte=since, release_date__lte=today)
                  .values_list('release_date', 'title') if is_agm_results(title)]

    sure = text_dates + news_dates
    month, day = learn_meeting_day(sure, today)
    if month:
        latest = max(sure)
        return month, day, ('circular' if latest in text_dates else 'news'), latest
    month, day = learn_meeting_day(link_dates, today)
    if month:
        return month, day, 'circular', max(link_dates)
    fin = FinancialHuntState.objects.filter(company=company).only('fiscal_year_end_month').first()
    if fin and fin.fiscal_year_end_month:
        return (meeting_month_from_year_end(fin.fiscal_year_end_month), DEFAULT_MEETING_DAY,
                'year_end', None)
    return DEFAULT_MEETING_MONTH, DEFAULT_MEETING_DAY, 'default', None


# ---------------------------------------------------------------------------
# Hunt
# ---------------------------------------------------------------------------

def backfill_cutoff_for(today: date, cfg) -> date:
    return date(today.year - cfg['BACKFILL_YEARS'], today.month, 1)


def archive_reason(circ, cfg, backfill_cutoff: date) -> Optional[str]:
    """Why a catalogued circular is not queued automatically, or None."""
    from mcp_servers.circular_hunter import DEFAULT_MEETING_DAY, DEFAULT_MEETING_MONTH, QUEUE_THRESHOLD

    if is_edge_blocked(circ.source_url, cfg):
        return EDGE_BLOCKED_REASON
    # A row known only by its year is judged at a mid-year meeting day: by
    # the year alone, a 2024 circular stayed inside a window that began in
    # November 2024 while a dated one from the same meeting was archived
    # (NexGold, Renegade, 2026-11-29 dry run).
    meeting_day = circ.meeting_date or (
        date(circ.meeting_year, DEFAULT_MEETING_MONTH, DEFAULT_MEETING_DAY) if circ.meeting_year else None)
    if meeting_day and meeting_day < backfill_cutoff:
        return f'meeting before the {cfg["BACKFILL_YEARS"]}-year backfill window'
    if not circ.meeting_date and not circ.meeting_year:
        return 'meeting year not readable from the link, file name or row'
    if circ.classification_score < QUEUE_THRESHOLD:
        return 'classification score below the queue threshold'
    return None


def _seed_candidates(company) -> List[Dict]:
    """
    Document links the onboarding scraper stored for the company
    (CompanyDocument), offered to the classifier beside the crawl's: some
    circulars were found there and typed 'other'.
    """
    from .models import CompanyDocument
    out = []
    for title, url in CompanyDocument.objects.filter(company=company).values_list('title', 'source_url'):
        if url:
            out.append({'url': url, 'text': title or '', 'context': '', 'source_page': '',
                        'is_pdf': '.pdf' in url.lower(), 'seeded': True})
    return out


def _adoptable_document(company, circ):
    """A Document already holding this PDF (an admin batch-add), or None.
    Never one a financial filing or another circular already holds."""
    from .models import Document, FinancialDocument, InformationCircular
    urls = [u for u in (circ.canonical_url, circ.source_url) if len(u) <= MAX_JOB_URL_LENGTH]
    prior = Document.objects.filter(company=company, file_url__in=urls).first()
    if prior is None:
        return None
    if FinancialDocument.objects.filter(document=prior).exists() \
            or InformationCircular.objects.filter(document=prior).exists():
        return None
    return prior


def _hunt_company(company, run, cfg, stats, now, today, backfill_cutoff,
                  dry_run=False, company_ids=None):
    """One company's visit: crawl, catalogue, schedule the next visit."""
    from .models import CircularHuntState, FinancialHuntState, InformationCircular
    from mcp_servers.circular_hunter import (
        GIVE_UP_AFTER_DAYS, NO_PAGE_RETRY_DAYS, SEDAR_ONLY_RETRY_DAYS,
        CrawlResult, expected_meeting, found_for_cycle, gather_circular_candidates,
        rank_circular_candidates, schedule_next_visit,
    )

    state = CircularHuntState.objects.filter(company=company).first()
    if state is None:
        state = CircularHuntState(company=company)
        if not dry_run:
            state.save()
    loaded_status = state.hunt_status
    was_disabled = loaded_status == 'disabled'
    if was_disabled and not company_ids:
        return
    if is_edge_blocked(company.website, cfg) and not company_ids:
        state.last_result = EDGE_BLOCKED_REASON
        state.next_crawl_at = now + timedelta(days=60)
        if not dry_run:
            state.save(update_fields=['last_result', 'next_crawl_at', 'updated_at'])
        return

    fin = FinancialHuntState.objects.filter(company=company).only('financials_url').first()
    extra = [fin.financials_url] if fin and fin.financials_url else []
    try:
        result = asyncio.run(gather_circular_candidates(
            company.website or '', state.circulars_url, extra))
    except SoftTimeLimitExceeded:
        raise
    except Exception as e:
        logger.warning(f"[CIRC-HUNT] Crawl failed for {company.name}: {e}")
        result = CrawlResult()
    run.companies_crawled += 1
    run.pages_fetched += result.pages_fetched
    run.candidates_seen += len(result.candidates)
    stats['crawled'] += 1
    stats['candidates'] += len(result.candidates)

    ranked = rank_circular_candidates(result.candidates + _seed_candidates(company), today=today)
    existing = {c.canonical_url: c for c in InformationCircular.objects.filter(company=company)}
    # canonical_url is unique across all companies (two company records that
    # share a site link the same PDF).
    foreign = set(
        InformationCircular.objects
        .filter(canonical_url__in=[c['canonical_url'] for c in ranked])
        .exclude(company=company)
        .values_list('canonical_url', flat=True)
    )

    new_rows = 0
    for cand in ranked:
        key = cand['canonical_url'][:2000]
        if key in foreign:
            logger.info(f"[CIRC-HUNT]   [SKIP] already catalogued under another company: {key[-60:]}")
            continue
        circ = existing.get(key)
        if circ is not None:
            # Fill what an earlier visit could not read; never overwrite what
            # the circular's own text gave.
            changed = []
            if not circ.meeting_year and cand['meeting_year']:
                circ.meeting_year = cand['meeting_year']
                changed.append('meeting_year')
            if not circ.meeting_date and cand['meeting_date']:
                circ.meeting_date = cand['meeting_date']
                changed.append('meeting_date')
            if circ.circular_kind == 'unknown' and cand['kind'] != 'unknown':
                circ.circular_kind = cand['kind']
                changed.append('circular_kind')
            if changed and not dry_run:
                circ.save(update_fields=changed + ['updated_at'])
            continue

        circ = InformationCircular(
            company=company,
            circular_kind=cand['kind'],
            meeting_year=cand['meeting_year'],
            meeting_date=cand['meeting_date'],
            language='fr' if cand['is_french'] else 'en',
            source_url=cand['url'][:2000],
            canonical_url=key,
            source_page=(cand.get('source_page') or '')[:2000],
            link_text=(cand.get('text') or '')[:300],
            context_text=(cand.get('context') or '')[:500],
            classification_score=cand['score'],
            classification_reasons=cand['score_reasons'] + (['seeded from CompanyDocument']
                                                            if cand.get('seeded') else []),
            status='discovered',
        )
        circ.document = _adoptable_document(company, circ)
        reason = archive_reason(circ, cfg, backfill_cutoff)
        if reason:
            circ.status = 'archived'
            circ.error_message = reason
            stats['archived'] += 1
            run.documents_archived += 1
        if not dry_run:
            circ.save()
        existing[key] = circ
        new_rows += 1
        stats['new'] += 1
        run.documents_new += 1
        logger.info(f"[CIRC-HUNT]   [NEW] {circ.circular_kind} {circ.meeting_year or '?'} "
                    f"score={cand['score']} {circ.status} {circ.link_text[:40]!r} {circ.source_url[-50:]}")

    # The meeting calendar.
    month, day, source, latest = learn_meeting(company, today)
    expected = expected_meeting(today, month, day)
    live = [c for c in existing.values() if c.status != 'rejected' and c.circular_kind in CYCLE_KINDS]
    dates = [c.meeting_date for c in live if c.meeting_date]
    undated_years = [c.meeting_year for c in live if not c.meeting_date and c.meeting_year]
    found = found_for_cycle(expected, dates, undated_years)
    previous = state.expected_meeting_date
    if found:
        state.misses = 0
    elif previous and previous < expected and previous + timedelta(days=GIVE_UP_AFTER_DAYS) < today \
            and not found_for_cycle(previous, dates, undated_years):
        state.misses += 1
        stats['missed_cycles'] += 1
        logger.info(f"[CIRC-HUNT] {company.name}: no circular found for the meeting expected "
                    f"{previous}; {state.misses} cycle(s) missed in a row")
    state.meeting_month, state.meeting_day, state.meeting_source = month, day, source
    if latest:
        state.latest_meeting_date = latest
    state.expected_meeting_date = expected
    calendar_visit = schedule_next_visit(today, expected, found, state.trigger_release_date)

    state.crawl_attempts += 1
    state.last_crawl_at = now
    state.documents_found = len(existing)
    if result.circulars_url:
        state.circulars_url = result.circulars_url[:2000]
    if not result.reached_site:
        stats['unreachable'] += 1
        state.last_result = 'site unreachable'
        state.next_crawl_at = now + timedelta(days=min(7 * state.crawl_attempts, 60))
    elif not existing:
        if result.external_filing_links:
            state.hunt_status = 'sedar_only'
            state.last_result = (f'{result.external_filing_links} link(s) to SEDAR+, '
                                 f'no circulars on the site')
            retry = SEDAR_ONLY_RETRY_DAYS
            stats['sedar_only'] += 1
        else:
            state.hunt_status = 'no_page'
            state.last_result = f'no circulars found across {result.pages_fetched} page(s)'
            retry = NO_PAGE_RETRY_DAYS
            stats['no_page'] += 1
        # The calendar's visits around the meeting still happen: some sites
        # post the materials only for the meeting.
        state.next_crawl_at = _at_local(min(today + timedelta(days=retry), calendar_visit))
    else:
        state.hunt_status = 'active'
        state.next_crawl_at = _at_local(calendar_visit)
        state.last_result = (f"{new_rows} new, {len(existing)} catalogued; meeting expected {expected} "
                             f"({source}); {'found' if found else 'awaiting its circular'}")
    if was_disabled:
        state.hunt_status = 'disabled'
        state.next_crawl_at = None
    if not dry_run:
        _save_hunt_state(state, loaded_status)
    if state.next_crawl_at:
        logger.info(f"[CIRC-HUNT] {company.name}: {state.last_result}; next visit "
                    f"{state.next_crawl_at:%Y-%m-%d}")
    else:
        logger.info(f"[CIRC-HUNT] {company.name}: {state.last_result}; no next visit (disabled)")


def _queue_circular(circ, run, cfg, stats) -> bool:
    """Create (or adopt) the GPU job for one catalogued circular."""
    from mcp_servers.circular_hunter import check_circular_candidate

    ok, size_mb, reason = check_circular_candidate(circ.source_url)
    if size_mb is not None:
        circ.file_size_mb = round(size_mb, 2)
    if ok and len(circ.canonical_url) > MAX_JOB_URL_LENGTH:
        ok, reason = False, f'URL exceeds the {MAX_JOB_URL_LENGTH}-character job limit'
    if not ok:
        circ.status = 'archived' if 'exceeds' in reason else 'rejected'
        circ.error_message = reason
        circ.save(update_fields=['status', 'error_message', 'file_size_mb', 'updated_at'])
        stats['gated'] += 1
        logger.info(f"[CIRC-HUNT]   [GATED] {reason}: {circ.link_text[:50]} ({circ.source_url[-60:]})")
        return False

    job, created = _find_or_create_job(circ.canonical_url, {
        'document_type': CIRCULAR_JOB_TYPE,
        'company_name': circ.company.name,
        'status': 'pending',
    })
    circ.processing_job = job
    if not created and job.status == 'failed':
        circ.status = 'failed'
        circ.error_message = job.error_message or 'existing job failed'
        circ.save(update_fields=['status', 'error_message', 'processing_job', 'file_size_mb', 'updated_at'])
        return False
    if not created and job.status == 'cancelled':
        circ.status = 'rejected'
        circ.error_message = 'existing job was cancelled from the document queue'
        circ.save(update_fields=['status', 'error_message', 'processing_job', 'file_size_mb', 'updated_at'])
        return False
    circ.status = 'queued'
    circ.queued_at = timezone.now()
    circ.save(update_fields=['status', 'queued_at', 'processing_job', 'file_size_mb', 'updated_at'])
    if created:
        run.documents_queued += 1
        stats['queued'] += 1
        logger.info(f"[CIRC-HUNT]   [QUEUED] {reason}: {circ.meeting_label} {circ.source_url[-60:]}")
    else:
        stats['adopted_jobs'] += 1
    return created


def queue_backlog(run, cfg, stats, company_ids=None) -> int:
    """
    Create GPU jobs for the catalogued backlog: every 'discovered' circular
    of an active company, newest meeting first, at most MAX_QUEUE_PER_COMPANY
    a company and MAX_QUEUE_PER_RUN in all. Rows catalogued on the nights
    between queue days wait here. Returns the jobs created.
    """
    from .models import InformationCircular

    qs = (InformationCircular.objects
          .filter(status='discovered', processing_job__isnull=True,
                  company__is_active=True, company__is_deleted=False)
          .exclude(company__circular_hunt_state__hunt_status='disabled')
          .select_related('company'))
    if company_ids:
        qs = qs.filter(company_id__in=company_ids)
    qs = qs.order_by(F('meeting_year').desc(nulls_last=True), F('meeting_date').desc(nulls_last=True),
                     '-classification_score', 'id')
    per_company: Dict[int, int] = {}
    created = 0
    for circ in qs[:cfg['MAX_QUEUE_PER_RUN'] * 4]:
        if run.documents_queued >= cfg['MAX_QUEUE_PER_RUN']:
            logger.info(f"[CIRC-HUNT] Run queue cap {cfg['MAX_QUEUE_PER_RUN']} reached; the rest "
                        f"waits for the next queue day")
            break
        if per_company.get(circ.company_id, 0) >= cfg['MAX_QUEUE_PER_COMPANY']:
            continue
        if circ.document_id:
            # Adopted Document: nothing for the GPU; finalize reads it.
            circ.status = 'queued'
            circ.save(update_fields=['status', 'updated_at'])
            continue
        if _queue_circular(circ, run, cfg, stats):
            created += 1
            per_company[circ.company_id] = per_company.get(circ.company_id, 0) + 1
    return created


@shared_task(bind=True, time_limit=HUNT_TIME_LIMIT, soft_time_limit=HUNT_TIME_LIMIT - 120,
             on_failure=log_task_failure)
def hunt_information_circulars_task(self, company_ids=None, limit=None, dry_run=False, queue=None):
    """
    Nightly: news triggers, then visit due companies and catalogue their
    circulars, then (on a queue day) queue the backlog for the GPU.

    Args:
        company_ids: explicit companies, bypassing the schedule and the
            ENABLED switch.
        limit: companies per run (default MAX_COMPANIES_PER_RUN).
        dry_run: crawl and classify, write nothing but the run row.
        queue: None queues on a queue day only (QUEUE_WEEKDAYS); True queues
            whatever the day (an explicit run's --queue-now); False never.
    """
    from .models import CircularHuntState, CircularPipelineRun
    from .resource_guard import RunMeter, wait_for_headroom

    cfg = pipeline_config()
    if not cfg['ENABLED'] and not company_ids:
        logger.info("[CIRC-HUNT] Disabled by CIRCULAR_PIPELINE['ENABLED']; nothing to do")
        return {'status': 'disabled'}

    from django.core.cache import cache
    if not cache.add(HUNT_LOCK_KEY, self.request.id or 'manual', timeout=HUNT_LOCK_TTL):
        logger.warning(f"[CIRC-HUNT] Another hunt holds {HUNT_LOCK_KEY} "
                       f"(task {cache.get(HUNT_LOCK_KEY)}); skipping")
        return {'status': 'locked'}

    try:
        now = timezone.now()
        today = timezone.localdate(now)
        queue_today = (is_queue_day(today, cfg) if queue is None else bool(queue)) and not dry_run
        triggered = 0 if company_ids else apply_news_triggers(now, today, cfg, dry_run=dry_run)
        limit = limit or cfg['MAX_COMPANIES_PER_RUN']
        companies = _select_companies(now, company_ids, limit)
        run = CircularPipelineRun.objects.create(dry_run=dry_run, queue_day=queue_today,
                                                 companies_selected=len(companies))
    except Exception:
        cache.delete(HUNT_LOCK_KEY)
        raise
    meter = RunMeter()
    stats = {
        'run_id': run.id, 'selected': len(companies), 'triggered': triggered, 'crawled': 0,
        'unreachable': 0, 'candidates': 0, 'new': 0, 'archived': 0, 'queued': 0,
        'adopted_jobs': 0, 'gated': 0, 'no_page': 0, 'sedar_only': 0, 'missed_cycles': 0,
        'errors': 0, 'queue_day': queue_today, 'stopped_for_resources': False,
    }
    logger.info(f"[CIRC-HUNT] Run {run.id}: {len(companies)} company site(s) to visit, "
                f"{triggered} triggered by news{' (dry run)' if dry_run else ''}"
                f"{'; queue day' if queue_today else ''}")
    backfill_cutoff = backfill_cutoff_for(today, cfg)

    try:
        for position, company in enumerate(companies):
            ok, waited, snap = wait_for_headroom()
            meter.observe(snap, waited)
            if not ok:
                run.companies_skipped_resources = len(companies) - position
                run.status = 'stopped_resources'
                stats['stopped_for_resources'] = True
                logger.warning(f"[CIRC-HUNT] Stopping run {run.id} for resource pressure with "
                               f"{run.companies_skipped_resources} company(ies) left")
                break
            try:
                _hunt_company(company, run, cfg, stats, now, today, backfill_cutoff,
                              dry_run=dry_run, company_ids=company_ids)
            except SoftTimeLimitExceeded:
                run.status = 'failed'
                run.error_message = 'soft time limit reached'
                raise
            except Exception as e:
                stats['errors'] += 1
                logger.exception(f"[CIRC-HUNT] {company.name} failed: {e}")
                if not dry_run:
                    CircularHuntState.objects.update_or_create(
                        company=company,
                        defaults={'next_crawl_at': now + timedelta(days=1),
                                  'last_result': f'error: {str(e)[:250]}'},
                    )

        # Queue even after a resource stop: creating jobs is a few HEAD
        # requests, and the backlog is what the GPU day is for.
        if queue_today:
            queue_backlog(run, cfg, stats, company_ids=company_ids)

        if run.status == 'running':
            run.status = 'completed'
    except Exception as e:
        run.status = 'failed'
        run.error_message = run.error_message or str(e)[:2000]
        logger.exception(f"[CIRC-HUNT] Run {run.id} failed")
        raise
    finally:
        cache.delete(HUNT_LOCK_KEY)
        readings = meter.as_dict()
        run.mem_available_min_mb = readings['mem_available_min_mb']
        run.mem_available_max_mb = readings['mem_available_max_mb']
        run.load1_max = readings['load1_max']
        run.memory_psi_max = readings['memory_psi_max']
        run.resource_waits_seconds = readings['resource_waits_seconds']
        run.finished_at = timezone.now()
        run.stats = stats
        run.save()

    logger.info(f"[CIRC-HUNT] Complete: {stats}")
    return stats


# ---------------------------------------------------------------------------
# Finalize
# ---------------------------------------------------------------------------

def _upsert_chunks(collection, circ, doc, ranges, batch_size: int) -> int:
    """
    Write a circular's chunks and metadata to ChromaDB; returns the count.
    A chunk the collection holds gets its metadata updated without its text
    (nothing re-embedded); one it does not hold yet is upserted with its
    text. Same approach as tasks_financials._upsert_chunks.
    """
    from .chroma_payload import build_document_payload
    from .circular_sections import section_map
    from .models import DocumentChunk

    rows = list(DocumentChunk.objects.filter(document=doc)
                .select_related('document', 'document__company').order_by('chunk_index'))
    sections = {doc.id: section_map(ranges)}
    done = 0
    for start in range(0, len(rows), batch_size):
        payload = build_document_payload(rows[start:start + batch_size], None, sections, {doc.id: circ})
        if not payload['ids']:
            continue
        present = set(collection.get(ids=payload['ids'], include=[])['ids'])
        held = [i for i, cid in enumerate(payload['ids']) if cid in present]
        missing = [i for i, cid in enumerate(payload['ids']) if cid not in present]
        if held:
            collection.update(ids=[payload['ids'][i] for i in held],
                              metadatas=[payload['metadatas'][i] for i in held])
            done += len(held)
        if missing:
            collection.upsert(ids=[payload['ids'][i] for i in missing],
                              documents=[payload['documents'][i] for i in missing],
                              metadatas=[payload['metadatas'][i] for i in missing])
            done += len(missing)
    return done


def _hold(circ, reason: str):
    """
    The audit's rejection, kept reversible: the row is rejected, the
    Document, its chunks and the job stay (a requeue or a reviewer can undo
    it). Its chunks are typed info_circular, so no default search reaches
    them. The financial audit learned this the hard way (tasks_financials.
    _hold_document).
    """
    circ.status = 'rejected'
    circ.error_message = f'{HELD_MESSAGE_PREFIX} {reason}'[:2000]
    circ.save(update_fields=['status', 'error_message', 'updated_at'])


def _record_meeting_on_state(circ):
    """A meeting date read from an annual circular's text teaches the
    company's meeting day, when it is the newest known."""
    from .models import CircularHuntState
    if not (circ.meeting_date_from_text and circ.meeting_date and circ.circular_kind in ANNUAL_KINDS):
        return
    if circ.meeting_date > timezone.localdate():
        # The meeting is still ahead: it teaches the day, not the latest held.
        updates = {'meeting_month': circ.meeting_date.month, 'meeting_day': circ.meeting_date.day,
                   'meeting_source': 'circular'}
        CircularHuntState.objects.filter(company_id=circ.company_id).update(**updates)
        return
    (CircularHuntState.objects
     .filter(company_id=circ.company_id)
     .filter(Q(latest_meeting_date__isnull=True) | Q(latest_meeting_date__lt=circ.meeting_date))
     .update(latest_meeting_date=circ.meeting_date, meeting_month=circ.meeting_date.month,
             meeting_day=circ.meeting_date.day, meeting_source='circular'))


def finalize_one(circ, collection, cfg, dry_run=False) -> str:
    """Audit, read, classify, title and index one circular. Returns an outcome tag."""
    from .circular_sections import (
        audit_circular, classify_circular_chunks, read_meeting_facts, special_business_tags,
    )
    from .models import CircularSection

    doc = circ.document
    chunks = list(doc.chunks.order_by('chunk_index').values_list('chunk_index', 'section_title', 'text'))
    if not chunks:
        if not dry_run:
            circ.status = 'failed'
            circ.error_message = 'processed document has no chunks'
            circ.save(update_fields=['status', 'error_message', 'updated_at'])
        return 'no_chunks'

    texts = [c[2] for c in chunks]
    ok, reason = audit_circular(texts)
    if not ok:
        logger.warning(f"[CIRC-FINALIZE] Document {doc.id} ({len(chunks)} chunks) {reason}; held: "
                       f"{(texts[0] or '')[:80]!r}")
        if not dry_run:
            _hold(circ, reason)
        return 'held'

    facts = read_meeting_facts(texts)
    ranges = classify_circular_chunks(chunks)
    tags = special_business_tags(chunks, ranges)
    if dry_run:
        return 'would_finalize'

    with transaction.atomic():
        circ.sections.all().delete()
        CircularSection.objects.bulk_create([
            CircularSection(circular=circ, section_type=r['section_type'], heading=r['heading'][:300],
                            first_chunk_index=r['first_chunk_index'],
                            last_chunk_index=r['last_chunk_index'], order=i)
            for i, r in enumerate(ranges)
        ])
        if facts['meeting_date']:
            circ.meeting_date = facts['meeting_date']
            circ.meeting_year = facts['meeting_date'].year
            circ.meeting_date_from_text = True
        if facts['record_date']:
            circ.record_date = facts['record_date']
        if facts['circular_date']:
            circ.circular_date = facts['circular_date']
            if not circ.meeting_year:
                circ.meeting_year = facts['circular_date'].year
        if facts['kind'] != 'unknown':
            circ.circular_kind = facts['kind']
        circ.special_business = tags
        circ.sections_indexed = sorted({r['section_type'] for r in ranges})
        circ.chunks_count = len(chunks)
        circ.save(update_fields=['meeting_date', 'meeting_year', 'meeting_date_from_text', 'record_date',
                                 'circular_date', 'circular_kind', 'special_business', 'sections_indexed',
                                 'chunks_count', 'updated_at'])
        doc.title = circ.display_title()[:300]
        doc.document_type = CIRCULAR_DOCUMENT_TYPE
        doc.document_date = circ.meeting_date or circ.circular_date or doc.document_date
        doc.save(update_fields=['title', 'document_type', 'document_date', 'updated_at'])
    _record_meeting_on_state(circ)

    # 'processed' only once ChromaDB holds the metadata; until then the row
    # stays where the task's selection finds it and is retried.
    if collection is None:
        circ.error_message = 'sections classified; ChromaDB unavailable, upsert will retry'
        circ.save(update_fields=['error_message', 'updated_at'])
        logger.error(f"[CIRC-FINALIZE] Document {doc.id}: ChromaDB unavailable, will retry")
        return 'finalized_unindexed'
    try:
        n = _upsert_chunks(collection, circ, doc, ranges, cfg['CHROMA_BATCH'])
    except Exception as e:
        circ.error_message = f'sections classified; ChromaDB upsert failed, will retry: {str(e)[:300]}'
        circ.save(update_fields=['error_message', 'updated_at'])
        logger.error(f"[CIRC-FINALIZE] Document {doc.id}: Chroma upsert failed, will retry: {e}")
        return 'finalized_unindexed'

    circ.status = 'processed'
    circ.processed_at = timezone.now()
    circ.error_message = ''
    circ.save(update_fields=['status', 'processed_at', 'error_message', 'updated_at'])
    logger.info(f"[CIRC-FINALIZE] Document {doc.id}: {circ.meeting_label}, meeting {circ.meeting_date}, "
                f"{len(ranges)} section range(s), special business {tags or 'none'}, {n} vectors")
    return 'finalized'


def _link_document(circ, document_id, dry_run=False) -> bool:
    """
    Point the row at the job's Document. False, with the row archived, when
    another circular already holds that Document (the same PDF at a second
    address, which the GPU worker attached to the one on file), or a
    financial filing does (a job found by URL that the financial pipeline
    made: finalize would retitle and retype its Document).
    """
    from .models import FinancialDocument, InformationCircular
    holder = (InformationCircular.objects.filter(document_id=document_id)
              .exclude(pk=circ.pk).values_list('id', flat=True).first())
    financial = (None if holder else
                 FinancialDocument.objects.filter(document_id=document_id).values_list('id', flat=True).first())
    if holder or financial:
        if not dry_run:
            circ.status = 'archived'
            circ.error_message = (f'{SAME_DOCUMENT_PREFIX}{holder} at another address' if holder else
                                  f'document {document_id} belongs to financial filing {financial}')
            circ.save(update_fields=['status', 'error_message', 'updated_at'])
        return False
    if circ.document_id != document_id:
        circ.document_id = document_id
        if not dry_run:
            circ.save(update_fields=['document', 'updated_at'])
    return True


@shared_task(bind=True, time_limit=1800, soft_time_limit=1740, on_failure=log_task_failure)
def finalize_information_circulars_task(self, limit=100, dry_run=False):
    """Sync GPU job outcomes onto the catalogue, then finalize what finished."""
    from .models import InformationCircular

    cfg = pipeline_config()
    outcomes: Dict[str, int] = {}

    def _count(tag):
        outcomes[tag] = outcomes.get(tag, 0) + 1

    queued = InformationCircular.objects.filter(status='queued', processing_job__isnull=False)
    finished = (queued.filter(processing_job__status__in=['completed', 'failed', 'cancelled'])
                .select_related('processing_job', 'document', 'company')
                .order_by('processing_job__completed_at', 'id')[:limit])
    outcomes['still_pending'] = queued.exclude(
        processing_job__status__in=['completed', 'failed', 'cancelled']).count()
    to_finalize = []
    for circ in finished:
        job = circ.processing_job
        if job.status == 'completed' and job.document_id:
            if _link_document(circ, job.document_id, dry_run=dry_run):
                circ.document = job.document
                to_finalize.append(circ)
            else:
                _count('same_document')
        elif job.status == 'failed':
            if not dry_run:
                circ.status = 'failed'
                circ.error_message = (job.error_message or 'GPU job failed')[:2000]
                circ.save(update_fields=['status', 'error_message', 'updated_at'])
            _count('job_failed')
        elif job.status == 'cancelled':
            if not dry_run:
                circ.status = 'rejected'
                circ.error_message = 'job cancelled from the document queue'
                circ.save(update_fields=['status', 'error_message', 'updated_at'])
            _count('job_cancelled')
        elif job.status == 'completed':
            if not dry_run:
                circ.status = 'failed'
                circ.error_message = 'job completed without a document (company could not be resolved)'
                circ.save(update_fields=['status', 'error_message', 'updated_at'])
            _count('job_no_document')

    # Adopted Documents (an admin batch-add matched by URL, no job of ours).
    # They need no GPU, so a 'discovered' one does not wait for a queue day.
    adopted = (InformationCircular.objects
               .filter(status__in=['queued', 'discovered'], processing_job__isnull=True,
                       document__isnull=False)
               .annotate(n_chunks=Count('document__chunks'))
               .select_related('document', 'company')[:limit])
    for circ in adopted:
        if circ.n_chunks:
            to_finalize.append(circ)
            continue
        if not dry_run:
            circ.status = 'failed'
            circ.error_message = 'adopted document has no chunks; requeue it to process it on the GPU'
            circ.save(update_fields=['status', 'error_message', 'updated_at'])
        _count('adopted_no_chunks')

    if not to_finalize:
        logger.info(f"[CIRC-FINALIZE] Nothing to finalize ({outcomes})")
        return outcomes

    collection = None if dry_run else _chroma_collection()
    for circ in to_finalize:
        try:
            _count(finalize_one(circ, collection, cfg, dry_run=dry_run))
        except Exception as e:
            logger.exception(f"[CIRC-FINALIZE] Document {circ.document_id} failed: {e}")
            _count('error')
    logger.info(f"[CIRC-FINALIZE] Done: {outcomes}")
    return outcomes


# ---------------------------------------------------------------------------
# Requeue and reject (circular_pipeline_status --requeue / --reject)
# ---------------------------------------------------------------------------

def _pipeline_owns(circ) -> bool:
    """True when the Document came from this pipeline's own GPU job; an
    adopted Document is never ours to delete."""
    job = circ.processing_job
    return (job is not None and circ.document_id is not None
            and job.document_id == circ.document_id and job.document_type == CIRCULAR_JOB_TYPE)


def _tear_down(circ, reason: str):
    """
    Remove what processing produced: our Document with its chunks and
    vectors (and the job's link to it), or only the link for an adopted
    Document. The row is left for the caller to set.
    """
    from .models import DocumentProcessingJob

    doc = circ.document
    if doc is None:
        return
    owned = _pipeline_owns(circ)
    chroma_ids = []
    with transaction.atomic():
        circ.sections.all().delete()
        circ.document = None
        circ.sections_indexed = []
        circ.chunks_count = 0
        circ.save(update_fields=['document', 'sections_indexed', 'chunks_count', 'updated_at'])
        if owned:
            chroma_ids = list(doc.chunks.exclude(chroma_id='').exclude(chroma_id__isnull=True)
                              .values_list('chroma_id', flat=True))
            DocumentProcessingJob.objects.filter(document_id=doc.id).update(document=None)
            doc.delete()
    if chroma_ids:
        collection = _chroma_collection()
        if collection is not None:
            try:
                collection.delete(ids=chroma_ids)
            except Exception as e:
                logger.warning(f"[CIRC] Could not remove {len(chroma_ids)} vectors ({reason}): {e}")


def requeue_circular(circ, user=None) -> Dict:
    """Queue (or re-queue) one catalogued circular for the GPU."""
    if len(circ.canonical_url) > MAX_JOB_URL_LENGTH:
        return {'error': f'URL exceeds the {MAX_JOB_URL_LENGTH}-character job limit'}
    job = circ.processing_job
    if job is None or job.status in ('failed', 'cancelled') or circ.status == 'rejected':
        # A fresh job produces a fresh Document; the previous one, if ours,
        # goes with its chunks and vectors so the circular is not indexed twice.
        _tear_down(circ, 'requeue')
        job, created = _find_or_create_job(circ.canonical_url, {
            'document_type': CIRCULAR_JOB_TYPE,
            'company_name': circ.company.name,
            'status': 'pending',
            'created_by': user,
        })
        if not created and job.status != 'pending':
            job.status = 'pending'
            job.document_type = CIRCULAR_JOB_TYPE
            job.error_message = ''
            job.progress_message = 'Requeued from the circular pipeline'
            job.document = None
            job.started_at = job.completed_at = None
            # A revived job keeps its first created_at; the GPU orchestrator's
            # 48-hour rule reads queued_at, so a job created months ago does
            # not read as overdue and start a droplet on a day with no batch
            # (2026-12-08). The automatic retry budget is left alone.
            job.queued_at = timezone.now()
            job.save(update_fields=['status', 'document_type', 'error_message', 'progress_message',
                                    'document', 'started_at', 'completed_at', 'queued_at'])
    circ.processing_job = job
    circ.status = 'queued'
    circ.queued_at = timezone.now()
    circ.error_message = ''
    circ.save(update_fields=['processing_job', 'status', 'queued_at', 'error_message', 'updated_at'])
    return {'job_id': job.id, 'job_status': job.status}


def reject_circular(circ, reason: str = '', user=None) -> Dict:
    """Not a circular: cancel a pending job, tear down what processing
    produced, and never auto-queue the URL again."""
    who = getattr(user, 'username', None) or 'admin'
    reason = (reason or 'rejected by hand')[:500]
    job = circ.processing_job
    if job is not None and job.status == 'pending':
        job.status = 'cancelled'
        job.error_message = f'Rejected by {who}: {reason}'[:2000]
        job.save(update_fields=['status', 'error_message'])
    elif job is not None and job.status == 'completed' and _pipeline_owns(circ):
        job.status = 'cancelled'
        job.error_message = f'Reverted by {who}: {reason}'[:2000]
        job.save(update_fields=['status', 'error_message'])
    _tear_down(circ, 'reject')
    circ.status = 'rejected'
    circ.error_message = reason
    circ.save(update_fields=['status', 'error_message', 'updated_at'])
    return {'status': circ.status}
