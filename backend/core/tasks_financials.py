"""
Financial-document pipeline tasks: annual reports and quarterly financials.

Mirrors the technical-report chain (hunt -> GPU -> audit) with the calendar
in place of the news flag:

  hunt_financial_documents_task      nightly. Visits the companies whose next
                                     filing deadline has arrived (plus a slice
                                     of never-visited ones), catalogues every
                                     statement on their financials page, and
                                     on a queue night (QUEUE_WEEKDAYS, the
                                     GPU batch days) queues the recent ones,
                                     and the backlog catalogued since, as
                                     DocumentProcessingJob rows for the GPU
                                     orchestrator. Never processes anything
                                     itself.
  finalize_financial_documents_task  every 30 minutes. Picks up jobs the GPU
                                     finished, classifies the chunks into
                                     statement / MD&A sections, audits that
                                     the text really is a financial filing,
                                     writes the canonical title and date onto
                                     the Document, and upserts the chunks into
                                     ChromaDB with section metadata.

Resource management: the hunt samples free memory, load and memory pressure
before every company (core/resource_guard.py) and ends the run — leaving the
rest for the next night — if the box has no headroom. Each run's readings and
throughput are stored as a FinancialPipelineRun row.

Everything here is imported by core/tasks.py so Celery's autodiscovery
registers it; the task names are core.tasks_financials.*.
"""

import asyncio
import logging
from datetime import date, datetime, time as dtime, timedelta
from typing import Dict, List, Optional
from urllib.parse import urlparse

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.db import transaction
from django.db.models import Count, F, Q
from django.utils import timezone

from .models import FINANCIAL_JOB_TYPES, MAX_JOB_URL_LENGTH
from .task_failures import log_task_failure

logger = logging.getLogger(__name__)

# Which catalogue kinds are queued to the GPU, and as which job type.
KIND_TO_JOB_TYPE = {
    'annual_fs': 'financial_statement',
    'interim_fs': 'financial_statement',
    'annual_mda': 'mda',
    'interim_mda': 'mda',
    'annual_report': 'annual_report',
    # AIFs are catalogue-only (QUEUE_KINDS excludes 'aif' from the nightly
    # auto-queue), but a superuser can still hit "Requeue" on one from the
    # admin page; without an entry here it silently fell back to
    # 'financial_statement' and mislabeled the resulting Document.
    'aif': 'financial_statement',
    'other_financial': 'financial_statement',
}
KIND_TO_DOCUMENT_TYPE = {
    'annual_fs': 'financial_stmt',
    'interim_fs': 'financial_stmt',
    'annual_mda': 'mda',
    'interim_mda': 'mda',
    'annual_report': 'annual_report',
    'aif': 'other',
    'other_financial': 'financial_stmt',
}
# Kinds whose period end is a reporting-period end. An AIF or a glossy annual
# report carries a filing or publication date, which must not teach the
# year-end or advance the calendar.
CALENDAR_KINDS = ('annual_fs', 'interim_fs', 'annual_mda', 'interim_mda')
ANNUAL_CALENDAR_KINDS = ('annual_fs', 'annual_mda')

# Queue priority: newest period first, statements before MD&A, annual before
# interim within a period.
_KIND_PRIORITY = {'annual_fs': 0, 'interim_fs': 1, 'annual_mda': 2, 'interim_mda': 3,
                  'annual_report': 4, 'other_financial': 5, 'aif': 9}

DEFAULT_CONFIG = {
    'ENABLED': True,
    # Companies visited per nightly run. Each visit is 2-6 page loads through
    # crawl4ai, ~1-2 minutes; 30 keeps the run inside an hour alongside the
    # technical chain on the scrape queue.
    'MAX_COMPANIES_PER_RUN': 30,
    # Ceiling on GPU jobs created per run. Measured over the first 288
    # documents, a statement is 14-18s of droplet time and an MD&A 10-12s, so
    # 250 is about an hour a night, ~$1.60.
    'MAX_QUEUE_PER_RUN': 250,
    # Per company per run. Raised from 8 with MAX_QUEUE_PER_RUN on 2026-09-27:
    # at eight a visit, a company whose whole filing history was catalogued in
    # one go drained over months, and the catalogue grew faster than that.
    'MAX_QUEUE_PER_COMPANY': 25,
    # Statements whose period ended within this many years are queued;
    # older ones are catalogued as archived.
    'BACKFILL_YEARS': 3,
    # Kinds that are queued automatically. AIFs are catalogued only.
    'QUEUE_KINDS': ['annual_fs', 'interim_fs', 'annual_mda', 'interim_mda', 'annual_report'],
    # Nights (Toronto weekday, Monday 0) the hunt creates GPU jobs; on the
    # others it catalogues only, and the next queue night's backlog pass
    # (queue_backlog) picks those rows up. Keep equal to the orchestrator's
    # GPU_BATCH_DAYS, as CIRCULAR_PIPELINE's is (2026-12-09, the owner's
    # choice): on Tuesday 2026-12-08 the hunt queued 40 jobs, past the
    # orchestrator's 10-pending rule, and a droplet started on a day with no
    # batch.
    'QUEUE_WEEKDAYS': [0, 2, 4],
    # Chroma upsert batch size in the finalize task.
    'CHROMA_BATCH': 100,
    # Hosts whose edge (Kinsta / Cloudflare) 403s the droplet on every
    # request, homepage included, whatever the user agent or browser. Measured
    # 2026-09-28: curl, full browser headers and headless Chromium all 403
    # while another network loads the site. Not crawled, never queued; their
    # rows are archived with EDGE_BLOCKED_REASON. A subdomain matches too.
    # Remove a host to put it back: `reclassify_financial_documents --apply`
    # un-archives its rows.
    'EDGE_BLOCKED_HOSTS': ['grsilvermining.com', 'fortunamining.com'],
}

EDGE_BLOCKED_REASON = 'host blocks the server at the edge (EDGE_BLOCKED_HOSTS)'


def is_edge_blocked(url: str, cfg) -> bool:
    """True when the URL's host, or a parent domain of it, is in EDGE_BLOCKED_HOSTS."""
    host = (urlparse(url or '').hostname or '').lower()
    return any(host == h or host.endswith('.' + h) for h in cfg.get('EDGE_BLOCKED_HOSTS') or [])


def pipeline_config() -> Dict:
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(getattr(settings, 'FINANCIAL_PIPELINE', {}) or {})
    return cfg


def is_queue_day(today: date, cfg) -> bool:
    return today.weekday() in set(cfg.get('QUEUE_WEEKDAYS') or [])


# ---------------------------------------------------------------------------
# Hunt
# ---------------------------------------------------------------------------

# The columns a visit writes. hunt_status is here because a visit moves it
# (active / no_page / sedar_only / exhausted); a 'disabled' set by an admin
# while the visit ran is read back under the lock and kept. The rest of the
# row -- fiscal_year_end_locked, the previous-year-end trio, notes -- is the
# admin's, and a full save() after minutes of crawling overwrote it
# (audit 2026-10-24; same shape as tasks_management.refresh_company.finish).
HUNT_STATE_FIELDS = [
    'hunt_status', 'financials_url', 'fiscal_year_end_month', 'fiscal_year_end_day',
    'latest_period_end', 'awaiting_period_end', 'awaiting_deadline', 'crawl_attempts',
    'misses_since_deadline', 'last_crawl_at', 'next_crawl_at', 'last_result',
    'documents_found', 'updated_at',
]

# One hunt at a time: the 04:05 beat run and an admin's explicit run must not
# both walk the due set (audit 2026-10-24). Same cache.add pattern as
# tasks_insiders; the TTL outlives the task's hard limit.
HUNT_LOCK_KEY = 'financial_hunt_lock'
HUNT_LOCK_TTL = 7260
# An explicit run waits this many one-minute retries for the lock.
HUNT_LOCK_WAIT_MAX_RETRIES = 120


def _save_hunt_state(state, loaded_status):
    """Write the visit's columns only, honouring a 'disabled' and a locked
    year-end set while the visit ran."""
    from .models import FinancialHuntState
    with transaction.atomic():
        current = FinancialHuntState.objects.select_for_update().filter(pk=state.pk).first()
        if current is None:
            state.save()
            return
        if current.hunt_status == 'disabled' and loaded_status != 'disabled':
            state.hunt_status = 'disabled'
            state.next_crawl_at = None
        if current.fiscal_year_end_locked:
            state.fiscal_year_end_locked = True
            state.fiscal_year_end_month = current.fiscal_year_end_month
            state.fiscal_year_end_day = current.fiscal_year_end_day
        state.save(update_fields=HUNT_STATE_FIELDS)


def huntable_companies():
    """Companies the hunt may visit: active, not deleted, with a website."""
    from .models import Company
    return Company.objects.filter(is_active=True, is_deleted=False).exclude(website='')


def due_hunt_states(now):
    """
    Hunt states the next run will select, in selection order. The one
    definition of "due", shared with the status board and the status command
    so the number shown is the number visited.

    A state with no next_crawl_at is due, not forgotten: a run killed
    mid-company, or an admin flipping a disabled row back to active, leaves
    the column NULL, and a NULL fails `<= now`. States whose company has
    since gone inactive, been deleted or lost its website are excluded —
    they would otherwise be selected every night and dropped every night,
    holding slots that real companies never get.
    """
    from .models import FinancialHuntState
    return (
        FinancialHuntState.objects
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

    due_ids = list(due_hunt_states(now).values_list('company_id', flat=True)[:limit])
    ids = list(due_ids)
    if len(ids) < limit:
        fresh = list(
            base.filter(financial_hunt_state__isnull=True)
            .order_by('id')
            .values_list('id', flat=True)[:limit - len(ids)]
        )
        ids.extend(fresh)
    by_id = {c.id: c for c in base.filter(id__in=ids)}
    return [by_id[i] for i in ids if i in by_id]


def _at_local(day: date, now) -> datetime:
    """An aware datetime on `day`, at the hour the nightly hunt runs."""
    naive = datetime.combine(day, dtime(hour=4, minute=5))
    return timezone.make_aware(naive, timezone.get_current_timezone())


def _find_or_create_job(url: str, defaults: Dict):
    """
    (job, created) for a URL. DocumentProcessingJob.url is not unique — the
    admin batch-add creates rows without checking — so get_or_create raises
    MultipleObjectsReturned on any URL queued twice, and that took a whole
    company's visit down with it. Newest existing job wins.
    """
    from .models import DocumentProcessingJob
    job = DocumentProcessingJob.objects.filter(url=url).order_by('-created_at', '-id').first()
    if job is not None:
        return job, False
    return DocumentProcessingJob.objects.create(url=url, **defaults), True


def archive_reason(fd, cfg, backfill_cutoff) -> Optional[str]:
    """
    Why a catalogued row is not queued automatically, or None. One function
    for the hunt and for `reclassify_financial_documents`, so a row archived
    on a misparse is un-archived once the parser reads it correctly.
    """
    if is_edge_blocked(fd.source_url, cfg):
        return EDGE_BLOCKED_REASON
    if fd.doc_kind not in cfg['QUEUE_KINDS']:
        return 'kind is catalogued only'
    if (fd.period_end and fd.period_end < backfill_cutoff) or (
            not fd.period_end and fd.fiscal_year and fd.fiscal_year < backfill_cutoff.year):
        # Many pages carry only quarter labels, no dates, so period_end is
        # unknown until the year-end is learned; the fiscal year alone still
        # says whether the filing is inside the window.
        return f'period ended before the {cfg["BACKFILL_YEARS"]}-year backfill window'
    # The hunter's own constant, not a copy of its value: the two gates
    # silently diverge the day the threshold is tuned.
    from mcp_servers.financial_hunter import QUEUE_THRESHOLD
    if fd.classification_score < QUEUE_THRESHOLD:
        return 'classification score below the queue threshold'
    return None


AUTO_ARCHIVE_PREFIXES = ('kind is catalogued only', 'period ended before the',
                         'classification score below', EDGE_BLOCKED_REASON)

# The review flags computed over a company's whole catalogue, not one row.
COMPANY_FLAGS = ('duplicate_period', 'year_end_conflict')


def archive_same_documents(rows, writable=None) -> List:
    """
    Archive each 'discovered' row that is the same PDF as another row of the
    company, linked at a second address (financial_quirks.same_document_ids),
    so it is never queued and no longer counts as a duplicate. Only rows
    whose id is in `writable` change, when given. Returns the rows changed,
    unsaved. Not in AUTO_ARCHIVE_PREFIXES: a replay never un-archives one.
    """
    from .financial_quirks import SAME_DOCUMENT_PREFIX, same_document_ids
    by_id = {r.id: r for r in rows if r.id}
    changed = []
    for row_id, kept_id in same_document_ids(by_id.values()).items():
        fd = by_id[row_id]
        if fd.status == 'discovered' and (writable is None or row_id in writable):
            fd.status = 'archived'
            fd.error_message = f'{SAME_DOCUMENT_PREFIX}{kept_id} at another address'
            changed.append(fd)
    return changed


def backfill_cutoff_for(today: date, cfg) -> date:
    return date(today.year - cfg['BACKFILL_YEARS'], today.month, 1)


def _queue_document(fd, company, run, cfg, stats) -> bool:
    """Create (or adopt) the GPU job for one catalogued document."""
    from mcp_servers.financial_hunter import check_financial_candidate

    ok, size_mb, reason = check_financial_candidate(fd.source_url)
    if size_mb is not None:
        fd.file_size_mb = round(size_mb, 2)
    if ok and len(fd.canonical_url) > MAX_JOB_URL_LENGTH:
        # The job and document tables hold 500 characters; a sliced URL is a
        # different address, which the GPU would fetch, 404 on and fail
        # terminally. Keep the row, mark why, let a human decide.
        ok, reason = False, f'URL exceeds the {MAX_JOB_URL_LENGTH}-character job limit'
    if not ok:
        fd.status = 'archived' if 'exceeds' in reason else 'rejected'
        fd.error_message = reason
        fd.save(update_fields=['status', 'error_message', 'file_size_mb', 'updated_at'])
        stats['gated'] += 1
        logger.info(f"[FIN-HUNT]   [GATED] {reason}: {fd.link_text[:50]} ({fd.source_url[-60:]})")
        return False

    job, created = _find_or_create_job(fd.canonical_url, {
        'document_type': KIND_TO_JOB_TYPE.get(fd.doc_kind, 'financial_statement'),
        'company_name': company.name,
        'status': 'pending',
    })
    fd.processing_job = job
    if not created and job.status == 'failed':
        # Terminal failure is a property of the URL; do not spend the GPU
        # again. A superuser can requeue from the admin once the cause is fixed.
        fd.status = 'failed'
        fd.error_message = job.error_message or 'existing job failed'
        fd.save(update_fields=['status', 'error_message', 'processing_job', 'file_size_mb', 'updated_at'])
        return False
    if not created and job.status == 'cancelled':
        fd.status = 'rejected'
        fd.error_message = 'existing job was cancelled from the document queue'
        fd.save(update_fields=['status', 'error_message', 'processing_job', 'file_size_mb', 'updated_at'])
        return False

    if not created and job.status == 'completed' and job.document_id:
        fd.document_id = job.document_id
    fd.status = 'queued'
    fd.queued_at = timezone.now()
    fd.save(update_fields=['status', 'queued_at', 'processing_job', 'document',
                           'file_size_mb', 'updated_at'])
    if created:
        run.documents_queued += 1
        stats['queued'] += 1
        logger.info(f"[FIN-HUNT]   [QUEUED] {reason}: {fd.doc_kind} {fd.period_label} "
                    f"{fd.source_url[-60:]}")
    else:
        stats['adopted_jobs'] += 1
    return created


def queue_backlog(run, cfg, stats, today, skip_company_ids=(), company_ids=None) -> int:
    """
    On a queue night, create GPU jobs for the catalogued backlog: every
    'discovered' row of an active company whose hunt is not disabled, newest
    period first, statements before MD&A, at most MAX_QUEUE_PER_COMPANY a
    company and MAX_QUEUE_PER_RUN for the run (the visits' jobs count). Rows
    catalogued on the nights between queue nights wait here; so do a
    company's rows past its own cap, until a later queue night. Companies
    visited this run (skip_company_ids) have had their turn in the visit.
    A row no longer inside the queue rules (archive_reason: the backfill
    window has moved past it) is left for reclassify_financial_documents.
    Returns the jobs created.
    """
    from .models import FinancialDocument

    qs = (FinancialDocument.objects
          .filter(status='discovered', processing_job__isnull=True,
                  company__is_active=True, company__is_deleted=False)
          .exclude(company__financial_hunt_state__hunt_status='disabled')
          .exclude(company_id__in=list(skip_company_ids))
          .select_related('company'))
    if company_ids:
        qs = qs.filter(company_id__in=company_ids)
    # The visit's order (newest by fiscal year and quarter, which every row
    # carries even when period_end is unknown), across companies.
    rows = sorted(qs, key=lambda fd: (
        -(fd.fiscal_year or (fd.period_end.year if fd.period_end else 0)),
        -(fd.fiscal_quarter or 0),
        -(fd.period_end.toordinal() if fd.period_end else 0),
        _KIND_PRIORITY.get(fd.doc_kind, 9),
        fd.id,
    ))
    backfill_cutoff = backfill_cutoff_for(today, cfg)
    per_company: Dict[int, int] = {}
    created = 0
    for fd in rows:
        if run.documents_queued >= cfg['MAX_QUEUE_PER_RUN']:
            logger.info(f"[FIN-HUNT] Run queue cap {cfg['MAX_QUEUE_PER_RUN']} reached; the rest "
                        f"waits for the next queue night")
            break
        if per_company.get(fd.company_id, 0) >= cfg['MAX_QUEUE_PER_COMPANY']:
            continue
        if archive_reason(fd, cfg, backfill_cutoff):
            stats['backlog_outside_rules'] = stats.get('backlog_outside_rules', 0) + 1
            continue
        if fd.document_id:
            # Adopted document: nothing to queue, finalize will classify.
            fd.status = 'queued'
            fd.save(update_fields=['status', 'updated_at'])
            continue
        if _queue_document(fd, fd.company, run, cfg, stats):
            created += 1
            per_company[fd.company_id] = per_company.get(fd.company_id, 0) + 1
    stats['backlog_queued'] = created
    if created:
        logger.info(f"[FIN-HUNT] Backlog: {created} job(s) from {len(per_company)} company(ies) "
                    f"catalogued on earlier nights")
    return created


def _hunt_company(company, run, cfg, stats, now, today, backfill_cutoff,
                  dry_run=False, queue=True, company_ids=None):
    """
    One company's visit: crawl, catalogue, queue, schedule the next visit.

    Its own function so one company's failure — an unexpected page shape, a
    database error — is recorded on its hunt state and the run moves on to
    the next company instead of aborting the night.
    """
    from .financial_quirks import (
        candidate_flags, duplicate_period_flags, merge_flags, needs_review, repro_line,
        year_end_conflict_flags,
    )
    from .models import Document, FinancialDocument, FinancialHuntState
    from mcp_servers.financial_hunter import (
        NO_PAGE_RETRY_DAYS, SEDAR_ONLY_RETRY_DAYS,
        CrawlResult, gather_financial_candidates, is_venture_issuer, learn_fiscal_year_end,
        rank_financial_candidates, schedule_next_visit,
    )

    state = FinancialHuntState.objects.filter(company=company).first()
    if state is None:
        state = FinancialHuntState(company=company)
        if not dry_run:
            state.save()
    loaded_status = state.hunt_status
    was_disabled = loaded_status == 'disabled'
    if was_disabled and not company_ids:
        return
    if is_edge_blocked(company.website, cfg) and not company_ids:
        # A visit is 1-2 minutes of page loads that can only 403. An explicit
        # company_ids run still crawls, to test whether the block has lifted.
        state.last_result = EDGE_BLOCKED_REASON
        state.next_crawl_at = now + timedelta(days=60)
        if not dry_run:
            state.save(update_fields=['last_result', 'next_crawl_at'])
        return

    try:
        result = asyncio.run(gather_financial_candidates(
            company.website or '', state.financials_url))
    except SoftTimeLimitExceeded:
        raise
    except Exception as e:
        logger.warning(f"[FIN-HUNT] Crawl failed for {company.name}: {e}")
        result = CrawlResult()
    run.companies_crawled += 1
    run.pages_fetched += result.pages_fetched
    run.candidates_seen += len(result.candidates)
    stats['crawled'] += 1
    stats['candidates'] += len(result.candidates)

    existing = {fd.canonical_url: fd for fd in FinancialDocument.objects.filter(company=company)}

    # Year-end: learn from the annual statements seen, on this visit
    # and before, and re-rank so quarter labels resolve to dates.
    calendar = state.fiscal_calendar()
    ranked = rank_financial_candidates(result.candidates, calendar.month, calendar.day, calendar=calendar)
    annual_dates = [c['period_end'] for c in ranked
                    if c['kind'] in ANNUAL_CALENDAR_KINDS and c['period_end']
                    and not c['period_end_inferred']]
    # A rejected row is not a filing (a transcript, a results release) and
    # its date says nothing about the year-end.
    annual_dates += [fd.period_end for fd in existing.values()
                     if fd.doc_kind in ANNUAL_CALENDAR_KINDS and fd.period_end
                     and not fd.period_end_inferred and fd.status != 'rejected']
    # Only the annuals filed under the current year-end teach it.
    fye_month, fye_day = learn_fiscal_year_end(calendar.learnable(annual_dates))
    if fye_month and not state.fiscal_year_end_locked \
            and (fye_month, fye_day) != (state.fiscal_year_end_month, state.fiscal_year_end_day):
        state.fiscal_year_end_month, state.fiscal_year_end_day = fye_month, fye_day
        calendar = state.fiscal_calendar()
        ranked = rank_financial_candidates(result.candidates, fye_month, fye_day, calendar=calendar)
        logger.info(f"[FIN-HUNT] {company.name}: fiscal year-end learned as {fye_month}/{fye_day}")

    # canonical_url is unique across ALL companies. Two company records that
    # share a site (parent/subsidiary, a renamed duplicate) link the same
    # PDF; creating it twice raised IntegrityError and killed the run.
    foreign = set(
        FinancialDocument.objects
        .filter(canonical_url__in=[c['canonical_url'] for c in ranked])
        .exclude(company=company)
        .values_list('canonical_url', flat=True)
    )

    new_docs: List[FinancialDocument] = []
    latest = state.latest_period_end
    found_awaited = False
    for cand in ranked:
        if cand['canonical_url'] in foreign:
            logger.info(f"[FIN-HUNT]   [SKIP] already catalogued under another company: "
                        f"{cand['canonical_url'][-60:]}")
            continue
        fd = existing.get(cand['canonical_url'])
        if fd is not None:
            changed = []
            if not fd.period_end and cand['period_end']:
                fd.period_end, fd.period_end_inferred = cand['period_end'], cand['period_end_inferred']
                changed += ['period_end', 'period_end_inferred']
            if not fd.fiscal_year and cand['fiscal_year']:
                fd.fiscal_year = cand['fiscal_year']
                changed.append('fiscal_year')
            if not fd.fiscal_quarter and cand['fiscal_quarter']:
                fd.fiscal_quarter = cand['fiscal_quarter']
                changed.append('fiscal_quarter')
            if changed and not dry_run:
                fd.save(update_fields=changed + ['updated_at'])
            if fd.period_end and fd.doc_kind in CALENDAR_KINDS:
                latest = max(latest or fd.period_end, fd.period_end)
            continue

        fd = FinancialDocument(
            company=company,
            doc_kind=cand['kind'],
            fiscal_year=cand['fiscal_year'],
            fiscal_quarter=cand['fiscal_quarter'],
            period_end=cand['period_end'],
            period_end_inferred=cand['period_end_inferred'],
            includes_mda=cand['includes_mda'],
            source_url=cand['url'][:2000],
            canonical_url=cand['canonical_url'][:2000],
            source_page=(cand.get('source_page') or '')[:2000],
            link_text=(cand.get('text') or '')[:300],
            context_text=(cand.get('context') or '')[:500],
            classification_score=cand['score'],
            classification_reasons=cand['score_reasons'],
            status='discovered',
        )
        fd.review_flags = candidate_flags(cand, today)
        fd.needs_review = needs_review(fd.review_flags)
        # A document already processed by hand (admin batch-add) is
        # adopted rather than re-queued; finalize classifies it.
        prior = Document.objects.filter(
            company=company,
            file_url__in=[u for u in (fd.canonical_url, fd.source_url) if len(u) <= MAX_JOB_URL_LENGTH],
        ).first()
        if prior:
            fd.document = prior
        reason = archive_reason(fd, cfg, backfill_cutoff)
        if reason:
            fd.status = 'archived'
            fd.error_message = reason
            stats['archived'] += 1
            run.documents_archived += 1
        if not dry_run:
            fd.save()
        new_docs.append(fd)
        existing[fd.canonical_url] = fd
        stats['new'] += 1
        run.documents_new += 1
        logger.info(f"[FIN-HUNT]   [NEW] {fd.doc_kind} {fd.period_label} score={cand['score']} "
                    f"{fd.link_text[:40]!r} {fd.source_url[-50:]}")
        if fd.period_end and fd.doc_kind in CALENDAR_KINDS:
            latest = max(latest or fd.period_end, fd.period_end)
            if state.awaiting_period_end and fd.period_end >= state.awaiting_period_end:
                found_awaited = True

    # One PDF linked at two addresses is catalogued once; the other row is
    # archived before the flags, so it neither queues nor counts as a
    # duplicate.
    company_rows = list(existing.values())
    for fd in archive_same_documents(company_rows):
        stats['archived'] += 1
        if not dry_run:
            fd.save(update_fields=['status', 'error_message', 'updated_at'])

    # Per-company quirk checks over the whole catalogue: two rows claiming
    # the same period, an annual filing off the learned year-end. Every
    # flagged row is logged with the inputs that produced it, so the parser
    # can be worked on from the log alone (see core/financial_quirks.py).
    # Both are recomputed, not accumulated: a duplicate whose twin was
    # rejected since, or a conflict the year-end no longer makes, clears.
    dup = duplicate_period_flags(company_rows)
    conflict = year_end_conflict_flags(company_rows, state.fiscal_year_end_month, state.fiscal_year_end_locked,
                                       calendar=state.fiscal_calendar())
    for fd in company_rows:
        kept = [f for f in (fd.review_flags or []) if f not in COMPANY_FLAGS]
        flags = merge_flags(kept, dup.get(fd.id, []) if fd.id else [],
                            conflict.get(fd.id, []) if fd.id else [])
        if flags != list(fd.review_flags or []):
            fd.review_flags = flags
            fd.needs_review = needs_review(flags, fd.reviewed_flags)
            if not dry_run and fd.id:
                fd.save(update_fields=['review_flags', 'needs_review', 'updated_at'])
        if fd.needs_review:
            stats['needs_review'] += 1
            logger.warning(repro_line(
                company.name, fd.review_flags, fd.link_text, fd.source_url, fd.context_text,
                state.fiscal_year_end_month, state.fiscal_year_end_day,
                fd.doc_kind, fd.fiscal_year, fd.fiscal_quarter, fd.period_end))

    # Queue: newest period first, statements before MD&A. Includes
    # documents left 'discovered' by an earlier capped visit.
    if queue and not dry_run:
        queueable = [fd for fd in existing.values()
                     if fd.status == 'discovered' and fd.processing_job_id is None]
        # Newest first by fiscal year and quarter, which every row carries
        # even when period_end is unknown; a period_end-only sort put every
        # undated filing last and queued a company's 2018 statements before
        # its 2026 ones.
        queueable.sort(key=lambda fd: (
            -(fd.fiscal_year or (fd.period_end.year if fd.period_end else 0)),
            -(fd.fiscal_quarter or 0),
            -(fd.period_end.toordinal() if fd.period_end else 0),
            _KIND_PRIORITY.get(fd.doc_kind, 9),
        ))
        queued_here = 0
        for fd in queueable:
            if run.documents_queued >= cfg['MAX_QUEUE_PER_RUN']:
                logger.info(f"[FIN-HUNT] Run queue cap {cfg['MAX_QUEUE_PER_RUN']} reached; "
                            f"the rest stays catalogued for the next visit")
                break
            if queued_here >= cfg['MAX_QUEUE_PER_COMPANY']:
                break
            if fd.document_id and fd.processing_job_id is None:
                # Adopted document: nothing to queue, finalize will classify.
                fd.status = 'queued'
                fd.save(update_fields=['status', 'updated_at'])
                continue
            if _queue_document(fd, company, run, cfg, stats):
                queued_here += 1

    # Schedule the next visit.
    state.crawl_attempts += 1
    state.last_crawl_at = now
    state.documents_found = len(existing)
    if result.financials_url:
        state.financials_url = result.financials_url[:2000]
    if not result.reached_site:
        stats['unreachable'] += 1
        state.last_result = 'site unreachable'
        state.next_crawl_at = now + timedelta(days=min(7 * state.crawl_attempts, 60))
    elif not existing:
        if result.external_filing_links:
            state.hunt_status = 'sedar_only'
            state.last_result = (f'{result.external_filing_links} link(s) to SEDAR+, '
                                 f'no documents on the site')
            state.next_crawl_at = now + timedelta(days=SEDAR_ONLY_RETRY_DAYS)
            stats['sedar_only'] += 1
        else:
            state.hunt_status = 'no_page'
            state.last_result = f'no financial documents found across {result.pages_fetched} page(s)'
            state.next_crawl_at = now + timedelta(days=NO_PAGE_RETRY_DAYS)
            stats['no_page'] += 1
    else:
        state.hunt_status = 'active'
        found_new = found_awaited or state.awaiting_period_end is None
        next_visit, awaiting, deadline, misses, exhausted = schedule_next_visit(
            today, latest, state.fiscal_year_end_month, found_new, state.misses_since_deadline,
            venture=is_venture_issuer(company.exchange))
        state.latest_period_end = latest
        state.awaiting_period_end = awaiting
        state.awaiting_deadline = deadline
        state.misses_since_deadline = misses
        state.next_crawl_at = _at_local(next_visit, now)
        state.last_result = (
            f'{len(new_docs)} new, {len(existing)} catalogued; '
            + (f'gave up on {awaiting}' if exhausted else f'awaiting {awaiting} by {deadline}')
        )
        if exhausted:
            state.hunt_status = 'exhausted'
    if was_disabled:
        # An explicit hunt of a disabled company catalogues what it finds
        # but leaves the switch where the superuser put it.
        state.hunt_status = 'disabled'
        state.next_crawl_at = None
    if not dry_run:
        _save_hunt_state(state, loaded_status)
    logger.info(f"[FIN-HUNT] {company.name}: {state.last_result}; next visit "
                f"{state.next_crawl_at:%Y-%m-%d}" if state.next_crawl_at else
                f"[FIN-HUNT] {company.name}: {state.last_result}; no next visit (disabled)")


@shared_task(bind=True, time_limit=7200, soft_time_limit=7080, on_failure=log_task_failure)
def hunt_financial_documents_task(self, company_ids=None, limit=None, dry_run=False, queue=None):
    """
    Nightly: visit due companies, catalogue their financial filings, and on a
    queue night (QUEUE_WEEKDAYS) queue the recent ones for the GPU, with the
    backlog catalogued on the nights between (queue_backlog).

    Args:
        company_ids: explicit companies, bypassing the schedule.
        limit: companies per run (default MAX_COMPANIES_PER_RUN).
        dry_run: crawl and classify, but write nothing — no catalogue rows,
            no jobs, no schedule changes. The run record is still written,
            flagged dry_run, so the crawl cost is visible.
        queue: None queues on a queue night only (the beat entry, onboarding,
            the admin's hunt-now); True queues whatever the day (the
            command's --queue-now); False never.
    """
    from .models import FinancialHuntState, FinancialPipelineRun
    from .resource_guard import RunMeter, wait_for_headroom

    cfg = pipeline_config()
    if not cfg['ENABLED'] and not company_ids:
        logger.info("[FIN-HUNT] Disabled by FINANCIAL_PIPELINE['ENABLED']; nothing to do")
        return {'status': 'disabled'}

    from celery.exceptions import MaxRetriesExceededError
    from django.core.cache import cache
    if not cache.add(HUNT_LOCK_KEY, self.request.id or 'manual', timeout=HUNT_LOCK_TTL):
        holder = cache.get(HUNT_LOCK_KEY)
        if company_ids and not self.request.called_directly:
            # An admin asked for these companies: wait for the running hunt
            # rather than do nothing; past two hours leave a failed run row
            # so the status board shows what happened.
            try:
                raise self.retry(countdown=60, max_retries=HUNT_LOCK_WAIT_MAX_RETRIES)
            except MaxRetriesExceededError:
                FinancialPipelineRun.objects.create(
                    status='failed', finished_at=timezone.now(), dry_run=dry_run,
                    companies_selected=len(company_ids),
                    error_message=f'gave up waiting for the running hunt ({holder}) after '
                                  f'{HUNT_LOCK_WAIT_MAX_RETRIES} minutes')
                return {'status': 'locked'}
        logger.warning(f"[FIN-HUNT] Another hunt holds {HUNT_LOCK_KEY} (task {holder}); skipping")
        return {'status': 'locked'}

    try:
        now = timezone.now()
        today = timezone.localdate(now)
        queue_today = (is_queue_day(today, cfg) if queue is None else bool(queue)) and not dry_run
        limit = limit or cfg['MAX_COMPANIES_PER_RUN']
        companies = _select_companies(now, company_ids, limit)
        run = FinancialPipelineRun.objects.create(dry_run=dry_run, companies_selected=len(companies))
    except Exception:
        # Nothing is running; do not hold the lock for HUNT_LOCK_TTL.
        cache.delete(HUNT_LOCK_KEY)
        raise
    meter = RunMeter()
    stats = {
        'run_id': run.id, 'selected': len(companies), 'crawled': 0, 'unreachable': 0,
        'candidates': 0, 'new': 0, 'archived': 0, 'queued': 0, 'adopted_jobs': 0,
        'gated': 0, 'no_page': 0, 'sedar_only': 0, 'errors': 0, 'needs_review': 0,
        'stopped_for_resources': False, 'queue_day': queue_today,
    }
    logger.info(f"[FIN-HUNT] Run {run.id}: {len(companies)} company site(s) to visit"
                f"{' (dry run)' if dry_run else ''}"
                f"{'; queue night' if queue_today else '; catalogue only (not a queue night)'}")
    backfill_cutoff = backfill_cutoff_for(today, cfg)
    visited = []

    try:
        for position, company in enumerate(companies):
            ok, waited, snap = wait_for_headroom()
            meter.observe(snap, waited)
            if not ok:
                run.companies_skipped_resources = len(companies) - position
                run.status = 'stopped_resources'
                stats['stopped_for_resources'] = True
                logger.warning(f"[FIN-HUNT] Stopping run {run.id} for resource pressure with "
                               f"{run.companies_skipped_resources} company(ies) left; "
                               f"they stay due for the next run")
                break

            visited.append(company.id)
            try:
                _hunt_company(company, run, cfg, stats, now, today, backfill_cutoff,
                              dry_run=dry_run, queue=queue_today, company_ids=company_ids)
            except SoftTimeLimitExceeded:
                # Not a company failure: the run is out of time. Let the
                # outer handler close the run row; the remaining companies
                # stay due. Swallowing it here meant crawling on until the
                # hard limit SIGKILLed the worker with the run left 'running'.
                run.status = 'failed'
                run.error_message = 'soft time limit reached'
                raise
            except Exception as e:
                stats['errors'] += 1
                logger.exception(f"[FIN-HUNT] {company.name} failed: {e}")
                if not dry_run:
                    # Keep the company in rotation: retry tomorrow, and never
                    # leave next_crawl_at NULL on a row that exists.
                    FinancialHuntState.objects.update_or_create(
                        company=company,
                        defaults={
                            'next_crawl_at': now + timedelta(days=1),
                            'last_result': f'error: {str(e)[:250]}',
                        },
                    )

        # Queue even after a resource stop: creating jobs is a few HEAD
        # requests, and the backlog is what the queue night is for.
        if queue_today:
            queue_backlog(run, cfg, stats, today, skip_company_ids=visited, company_ids=company_ids)

        if run.status == 'running':
            run.status = 'completed'
    except Exception as e:
        run.status = 'failed'
        run.error_message = run.error_message or str(e)[:2000]
        logger.exception(f"[FIN-HUNT] Run {run.id} failed")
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

    logger.info(f"[FIN-HUNT] Complete: {stats}")
    return stats


# ---------------------------------------------------------------------------
# Finalize: sections, audit, ChromaDB
# ---------------------------------------------------------------------------

def _chroma_collection():
    """The document_chunks collection, or None if ChromaDB is unreachable."""
    try:
        from mcp_servers.rag_utils import RAGManager
        return RAGManager().collection
    except Exception as e:
        logger.warning(f"[FIN-FINALIZE] ChromaDB unavailable: {e}")
        return None


def _upsert_chunks(collection, fd, doc, ranges, batch_size: int, embed_missing: bool = True) -> int:
    """
    Write a document's section metadata to ChromaDB. Returns the count of
    chunks written.

    A chunk the collection already holds gets its metadata updated in place,
    with no text, so nothing is embedded again. Passing the text to upsert()
    made Chroma re-embed every chunk through the collection's embedding
    function on the main droplet (Voyage, or the local model when Voyage is
    down) just to change one metadata key: a --reprocess over the 918
    processed filings meant ~82,000 embeddings. Only a chunk the index does
    not hold yet — the hourly reconcile has not reached it — is upserted
    with its text, and not even that with embed_missing=False (a bulk
    relabel leaves it to the reconcile, which reads the same section
    metadata). update() merges keys: every key present is rewritten,
    but an optional one that has since gone empty (a fiscal quarter cleared)
    keeps its old value until the chunk is re-embedded.
    """
    from .chroma_payload import build_document_payload
    from .financial_sections import section_map
    from .models import DocumentChunk

    rows = list(DocumentChunk.objects.filter(document=doc)
                .select_related('document', 'document__company').order_by('chunk_index'))
    sections = {doc.id: section_map(ranges)}
    done = 0
    for start in range(0, len(rows), batch_size):
        payload = build_document_payload(rows[start:start + batch_size], {doc.id: fd}, sections)
        if not payload['ids']:
            continue
        present = set(collection.get(ids=payload['ids'], include=[])['ids'])
        held = [i for i, cid in enumerate(payload['ids']) if cid in present]
        missing = [i for i, cid in enumerate(payload['ids']) if cid not in present]
        if held:
            collection.update(ids=[payload['ids'][i] for i in held],
                              metadatas=[payload['metadatas'][i] for i in held])
            done += len(held)
        if missing and embed_missing:
            collection.upsert(ids=[payload['ids'][i] for i in missing],
                              documents=[payload['documents'][i] for i in missing],
                              metadatas=[payload['metadatas'][i] for i in missing])
            done += len(missing)
    return done


def _pipeline_owns(fd) -> bool:
    """
    True when the linked Document was produced by this pipeline's own GPU
    job. An adopted Document (matched by URL, no job of ours) may be a
    technical report or a hand-processed file that a mislabelled link merely
    pointed at; that is never ours to delete.
    """
    job = fd.processing_job
    return (job is not None and fd.document_id is not None
            and job.document_id == fd.document_id
            and job.document_type in FINANCIAL_JOB_TYPES)


def _unlink_document(fd, reason: str):
    """Reject the catalogue row and drop the link; the Document is untouched."""
    with transaction.atomic():
        fd.sections.all().delete()
        fd.document = None
        fd.status = 'rejected'
        fd.error_message = reason
        fd.save(update_fields=['document', 'status', 'error_message', 'updated_at'])


def _discard_document(fd):
    """Drop fd's Document before re-processing: delete it if ours, else unlink."""
    doc = fd.document
    if doc is None:
        return
    owned = _pipeline_owns(fd)
    chroma_ids = []
    with transaction.atomic():
        if owned:
            chroma_ids = list(doc.chunks.exclude(chroma_id='').exclude(chroma_id__isnull=True)
                              .values_list('chroma_id', flat=True))
        fd.sections.all().delete()
        fd.document = None
        fd.sections_indexed = []
        fd.chunks_count = 0
        fd.save(update_fields=['document', 'sections_indexed', 'chunks_count', 'updated_at'])
        if owned:
            doc.delete()
    if chroma_ids:
        collection = _chroma_collection()
        if collection is not None:
            try:
                collection.delete(ids=chroma_ids)
            except Exception as e:
                logger.warning(f"[FIN-REQUEUE] Could not remove {len(chroma_ids)} vectors: {e}")


def _revert_document(fd, reason: str, collection=None):
    """
    The text is not the filing the link promised. Same revert as the
    technical audit: job cancelled (bars the URL from auto-queueing again),
    document and chunks deleted, vectors removed, catalogue row rejected.
    Only for a Document this pipeline created — see _pipeline_owns.
    """
    from .models import DocumentProcessingJob

    if not _pipeline_owns(fd):
        _unlink_document(fd, reason)
        return
    doc = fd.document
    with transaction.atomic():
        for job in DocumentProcessingJob.objects.filter(document_id=doc.id):
            job.status = 'cancelled'
            job.error_message = f'Reverted by the financial pipeline: the document {reason}.'
            job.document = None
            job.save(update_fields=['status', 'error_message', 'document'])
        chroma_ids = list(doc.chunks.exclude(chroma_id='').exclude(chroma_id__isnull=True)
                          .values_list('chroma_id', flat=True))
        fd.document = None
        fd.status = 'rejected'
        fd.error_message = reason
        fd.sections.all().delete()
        fd.save(update_fields=['document', 'status', 'error_message', 'updated_at'])
        doc.delete()
    if collection is not None and chroma_ids:
        try:
            collection.delete(ids=chroma_ids)
        except Exception as e:
            logger.warning(f"[FIN-FINALIZE] Could not remove {len(chroma_ids)} vectors: {e}")


# Review flags the finalize audit sets. Both are hard in financial_quirks.
# FLAG_DESCRIPTIONS; this tuple is the list of flags a section or catalogue
# replay must carry over, because neither can recompute them.
CONTENT_REVIEW_FLAGS = ('content_audit_failed', 'content_kind_mismatch', 'cover_period_conflict')
# Set by the cover read in _learn_period_from_text; kept by every recompute
# (core/year_end_change.py).
COVER_FLAGS = ('year_end_changed',)


def _needs_review(flags, reviewed=()) -> bool:
    # Kept as a name: reclassify_financial_documents and
    # relabel_financial_sections import it.
    from .financial_quirks import needs_review
    return needs_review(flags or [], reviewed)


# error_message prefix of a held row. release_held_financial_documents finds
# held rows by it as well as by the flag, so a replay that loses the flag
# cannot strand a row as rejected with its Document kept.
HELD_MESSAGE_PREFIX = 'held by the content audit:'


def _hold_document(fd, reason: str):
    """
    The finalize audit's rejection, kept reversible. The row is rejected —
    the list and search tools, the weekly report and the hunter's queue all
    skip rejected rows — and flagged for review, but the Document, its
    chunks, its vectors and the completed job stay. The audit used to go
    through _revert_document, which deleted all of it and cancelled the job;
    it read English only and so destroyed Wallbridge's three French filings
    (6181, 6185, 6189) and at least Altius 1580 and Aston Bay 9, and getting
    any of them back meant a new GPU run. A reviewer who agrees uses the
    superuser reject, which still tears down; one who disagrees runs
    `manage.py release_held_financial_documents`.
    """
    from .financial_quirks import merge_flags

    fd.status = 'rejected'
    fd.error_message = f'{HELD_MESSAGE_PREFIX} {reason}'[:2000]
    fd.review_flags = merge_flags(fd.review_flags, ['content_audit_failed'])
    fd.needs_review = True
    fd.save(update_fields=['status', 'error_message', 'review_flags', 'needs_review', 'updated_at'])


def _learn_period_from_text(fd, chunks) -> bool:
    """
    Read the period from the filing's own cover — 'for the three and six
    months ended June 30, 2026' — which outranks whatever the link said.
    Fills a missing or inferred period end, the quarter and the year, and
    teaches the company's year-end from an annual filing when it is still
    unknown (1911 Gold's page carries no dates at all; its statements do).

    Returns True when the cover names a quarter the row's kind cannot have
    — an annual period on an interim row or the reverse. The quarter is
    not taken then, and that refusal used to be silent: Tinka 6037, an
    annual MD&A catalogued as interim statements, says 'for the year
    ended September 30, 2025' on its cover.
    """
    from .financial_quirks import candidate_flags, merge_flags, row_as_verdict
    from .models import FinancialHuntState
    from .year_end_change import apply_year_end_change, detect_year_end_change
    from mcp_servers.financial_hunter import parse_period_era

    cover = ' '.join((c[2] or '') for c in chunks[:3])[:4000]
    state = FinancialHuntState.objects.filter(company_id=fd.company_id).first()
    # A transition filing's cover names a change of year-end ("fifteen
    # months ended March 31, 2025"): recorded on the hunt state first, so
    # the period below reads on the new calendar, and the row is flagged
    # for a look. A locked year-end is not changed, only flagged.
    extra_flags = []
    outcome = None
    change = (detect_year_end_change(cover, annual=fd.doc_kind in ANNUAL_CALENDAR_KINDS)
              if state is not None else None)
    if change:
        outcome = apply_year_end_change(state, fd, change)
        if outcome in ('applied', 'locked'):
            extra_flags = list(COVER_FLAGS)
            logger.warning(f"[FIN-FINALIZE] {fd.company.name}: the cover of document {fd.document_id} names a "
                           f"change of year-end to {change['month']}/{change['day']} from "
                           f"{change['previous_month']}/{change['previous_day']} after {change['changed_after']} "
                           f"({change['how']}: {change['phrase']!r}); {outcome}")
    p = parse_period_era(cover, state.fiscal_calendar() if state else None)
    if (change and outcome in ('applied', 'known') and p['period_end']
            and (p['period_end'].month, p['period_end'].day) == (change['month'], change['day'])):
        # The transition period ends on the new year-end: an annual period,
        # whatever its length ("nine months ended" reads as Q3 otherwise).
        # Only on a change the state carries: a locked year-end that refused
        # it keeps the row on its calendar too.
        p['fiscal_quarter'] = 4
    if not p['period_end'] or p['inferred']:
        if extra_flags:
            fd.review_flags = merge_flags(list(fd.review_flags or []), extra_flags)
            fd.needs_review = _needs_review(fd.review_flags, fd.reviewed_flags)
            fd.save(update_fields=['review_flags', 'needs_review', 'updated_at'])
        return False
    changed = []
    if fd.period_end != p['period_end']:
        # The cover names its own period; a date read off the link or the
        # row (often a comparative or a posting date) yields to it.
        fd.period_end, fd.period_end_inferred = p['period_end'], False
        changed += ['period_end', 'period_end_inferred']
    quarter_fits_kind = (p['fiscal_quarter'] == 4) == (fd.doc_kind in ANNUAL_CALENDAR_KINDS)
    quarter_refused = bool(p['fiscal_quarter'] and fd.fiscal_quarter != p['fiscal_quarter']
                           and not quarter_fits_kind)
    if p['fiscal_quarter'] and fd.fiscal_quarter != p['fiscal_quarter'] and quarter_fits_kind:
        fd.fiscal_quarter = p['fiscal_quarter']
        changed.append('fiscal_quarter')
    if p['fiscal_year'] and fd.fiscal_year != p['fiscal_year']:
        fd.fiscal_year = p['fiscal_year']
        changed.append('fiscal_year')
    if changed or extra_flags:
        kept = [f for f in (fd.review_flags or []) if f in ('sections_incomplete', 'mostly_unclassified',
                                                            'duplicate_period', 'year_end_conflict')
                + CONTENT_REVIEW_FLAGS + COVER_FLAGS]
        fd.review_flags = merge_flags(candidate_flags(row_as_verdict(fd)), kept, extra_flags)
        fd.needs_review = _needs_review(fd.review_flags, fd.reviewed_flags)
        fd.save(update_fields=changed + ['review_flags', 'needs_review', 'updated_at'])
        logger.info(f"[FIN-FINALIZE] Document {fd.document_id}: period read from the text "
                    f"({', '.join(changed)}): {fd.period_label} {fd.period_end}")
    if (state is not None and not state.fiscal_year_end_month
            and fd.doc_kind in ANNUAL_CALENDAR_KINDS and fd.period_end
            and p['fiscal_quarter'] == 4 and fd.period_end == p['period_end']):
        state.fiscal_year_end_month = fd.period_end.month
        state.fiscal_year_end_day = fd.period_end.day
        state.save(update_fields=['fiscal_year_end_month', 'fiscal_year_end_day', 'updated_at'])
        logger.info(f"[FIN-FINALIZE] {fd.company.name}: fiscal year-end learned from the "
                    f"annual statements as {fd.period_end.month}/{fd.period_end.day}")
    return quarter_refused


def _content_kind_tiebreak(fd, chunks, ranges, reason, mismatch, dry_run):
    """The audit read the other family than the row claims (an MD&A
    catalogued as statements, or the reverse): Jev breaks the tie
    (core/financial_content_decisions.py). Returns (ok, reason, mismatch,
    ranges, rekinded). A re-kind is kept only when the audit then passes
    without a mismatch; any failure leaves the audit's own answer."""
    from . import financial_content_decisions as fcd
    from .financial_sections import audit_document, classify_chunks
    from .jev import company_label

    try:
        decision = fcd.decide(fd.doc_kind, fcd.assess(
            company_label(fd.company), fd.source_url, chunks[0][2], chunks[1][2] if len(chunks) > 1 else ''))
        if decision.action == 'hold':
            logger.warning(f"[FIN-FINALIZE] Document {fd.document_id}: {decision.reason}; held")
            return False, decision.reason, '', ranges, False
        if decision.action == 'rekind':
            new_ranges = classify_chunks(chunks, decision.kind)
            ok, new_reason, new_mismatch = audit_document(decision.kind, [c[2] for c in chunks], new_ranges)
            if ok and not new_mismatch:
                logger.info(f"[FIN-FINALIZE] Document {fd.document_id}: {fd.doc_kind} -> {decision.kind} "
                            f"({decision.reason})")
                fd.doc_kind = decision.kind
                fd.classification_reasons = list(fd.classification_reasons or []) + [decision.reason]
                if not dry_run:
                    fd.save(update_fields=['doc_kind', 'classification_reasons', 'updated_at'])
                return True, new_reason, '', new_ranges, True
    except Exception:  # noqa: BLE001 - the audit's own answer stands
        logger.exception(f"[FIN-FINALIZE] Document {fd.document_id}: content-kind tie-break failed")
    return True, reason, mismatch, ranges, False


def _refresh_duplicate_flags(company_id: int) -> None:
    """duplicate_period for one company's rows, recomputed after a row
    changed kind (the hunt recomputes it on its next visit otherwise)."""
    from .financial_quirks import duplicate_period_flags, merge_flags
    from .models import FinancialDocument

    rows = list(FinancialDocument.objects.filter(company_id=company_id))
    dup = duplicate_period_flags(rows)
    for r in rows:
        flags = merge_flags([f for f in (r.review_flags or []) if f != 'duplicate_period'], dup.get(r.id, []))
        if flags != list(r.review_flags or []):
            r.review_flags = flags
            r.needs_review = _needs_review(flags, r.reviewed_flags)
            r.save(update_fields=['review_flags', 'needs_review', 'updated_at'])


def finalize_one(fd, collection, cfg, dry_run=False, audit=True) -> str:
    """
    Classify, audit, title and index one document. Returns an outcome tag.

    audit=False skips the content audit, for a held row a reviewer has
    released (release_held_financial_documents).
    """
    from .financial_quirks import merge_flags, section_flags
    from .financial_sections import audit_document, classify_chunks
    from .models import FinancialDocumentSection

    doc = fd.document
    chunks = list(doc.chunks.order_by('chunk_index').values_list('chunk_index', 'section_title', 'text'))
    if not chunks:
        if not dry_run:
            fd.status = 'failed'
            fd.error_message = 'processed document has no chunks'
            fd.save(update_fields=['status', 'error_message', 'updated_at'])
        return 'no_chunks'

    ranges = classify_chunks(chunks, fd.doc_kind)
    ok, reason, mismatch = audit_document(fd.doc_kind, [c[2] for c in chunks], ranges)
    if not audit:
        ok, mismatch = True, ''
    rekinded = False
    if ok and mismatch:
        ok, reason, mismatch, ranges, rekinded = _content_kind_tiebreak(fd, chunks, ranges, reason, mismatch,
                                                                        dry_run)
    quarter_refused = False
    if ok and not dry_run:
        quarter_refused = _learn_period_from_text(fd, chunks)
    if not ok:
        logger.warning(f"[FIN-FINALIZE] Document {doc.id} ({fd.doc_kind}, {len(chunks)} chunks) "
                       f"{reason}; held for review: {chunks[0][2][:80]!r}")
        if not dry_run:
            _hold_document(fd, reason)
        return 'held'
    if mismatch or quarter_refused:
        logger.warning(f"[FIN-FINALIZE] Document {doc.id}: "
                       f"{mismatch or 'the cover names a period its kind cannot have'} "
                       f"({fd.doc_kind} {fd.period_label}, url={fd.source_url!r})")

    if dry_run:
        return 'would_finalize'

    with transaction.atomic():
        fd.sections.all().delete()
        FinancialDocumentSection.objects.bulk_create([
            FinancialDocumentSection(
                financial_document=fd, section_type=r['section_type'], heading=r['heading'][:300],
                first_chunk_index=r['first_chunk_index'], last_chunk_index=r['last_chunk_index'],
                order=i,
            ) for i, r in enumerate(ranges)
        ])
        doc.title = fd.display_title()[:300]
        doc.document_type = KIND_TO_DOCUMENT_TYPE.get(fd.doc_kind, doc.document_type)
        if fd.period_end:
            doc.document_date = fd.period_end
        doc.save(update_fields=['title', 'document_type', 'document_date', 'updated_at'])
        fd.sections_indexed = sorted({r['section_type'] for r in ranges})
        fd.chunks_count = len(chunks)
        # Section-level and content quirks replace any earlier ones; the
        # catalogue-time flags stay. A content/kind mismatch is flagged, not
        # rejected: the filing is real, only catalogued as the other kind.
        kept = [f for f in (fd.review_flags or [])
                if f not in ('sections_incomplete', 'mostly_unclassified') + CONTENT_REVIEW_FLAGS]
        fd.review_flags = merge_flags(kept, section_flags(fd.doc_kind, ranges, len(chunks)),
                                      ['content_kind_mismatch'] if mismatch else [],
                                      ['cover_period_conflict'] if quarter_refused else [])
        fd.needs_review = _needs_review(fd.review_flags, fd.reviewed_flags)
        if fd.needs_review:
            logger.warning(f"[QUIRK] {fd.company.name} | {','.join(fd.review_flags)} | document "
                           f"{doc.id} {fd.doc_kind} {fd.period_label}: sections={fd.sections_indexed} "
                           f"chunks={len(chunks)} url={fd.source_url!r}")
        fd.save(update_fields=['sections_indexed', 'chunks_count', 'review_flags', 'needs_review',
                               'updated_at'])
    if rekinded:
        _refresh_duplicate_flags(fd.company_id)

    # The row becomes 'processed' only once ChromaDB holds the section
    # metadata. Until then it stays where the task's selection finds it, so
    # a Chroma outage means a retry on the next pass, not a filing that is
    # forever unsearchable by section. Classification is idempotent.
    if collection is None:
        fd.error_message = 'sections classified; ChromaDB unavailable, upsert will retry'
        fd.save(update_fields=['error_message', 'updated_at'])
        logger.error(f"[FIN-FINALIZE] Document {doc.id}: ChromaDB unavailable, will retry")
        return 'finalized_unindexed'
    try:
        n = _upsert_chunks(collection, fd, doc, ranges, cfg['CHROMA_BATCH'])
    except Exception as e:
        fd.error_message = f'sections classified; ChromaDB upsert failed, will retry: {str(e)[:300]}'
        fd.save(update_fields=['error_message', 'updated_at'])
        logger.error(f"[FIN-FINALIZE] Document {doc.id}: Chroma upsert failed, will retry: {e}")
        return 'finalized_unindexed'

    fd.status = 'processed'
    fd.processed_at = timezone.now()
    fd.error_message = ''
    fd.save(update_fields=['status', 'processed_at', 'error_message', 'updated_at'])
    from .statement_metrics import store_quietly
    store_quietly(fd)
    logger.info(f"[FIN-FINALIZE] Document {doc.id}: {len(ranges)} section range(s), "
                f"{n} vectors upserted, sections={fd.sections_indexed}")
    return 'finalized'


@shared_task(bind=True, time_limit=1800, soft_time_limit=1740, on_failure=log_task_failure)
def finalize_financial_documents_task(self, limit=200, dry_run=False):
    """
    Pick up what the GPU finished: sync job outcomes onto the catalogue,
    classify sections, audit content, title the Document, index in ChromaDB.
    """
    from .models import FinancialDocument

    cfg = pipeline_config()
    outcomes: Dict[str, int] = {}

    def _count(tag):
        outcomes[tag] = outcomes.get(tag, 0) + 1

    # 1. Job outcomes.
    queued = FinancialDocument.objects.filter(status='queued', processing_job__isnull=False)
    # Only rows whose job has reached a terminal state are worth loading;
    # slicing the whole queued set let a few hundred still-pending jobs push
    # a finished one past `limit` on every pass.
    finished = (queued.filter(processing_job__status__in=['completed', 'failed', 'cancelled'])
                .select_related('processing_job', 'document', 'company')
                .order_by('processing_job__completed_at', 'id')[:limit])
    outcomes['still_pending'] = queued.exclude(
        processing_job__status__in=['completed', 'failed', 'cancelled']).count()
    to_finalize = []
    for fd in finished:
        job = fd.processing_job
        if job.status == 'completed' and job.document_id:
            if fd.document_id != job.document_id:
                fd.document_id = job.document_id
                if not dry_run:
                    fd.save(update_fields=['document', 'updated_at'])
                fd.document = job.document
            to_finalize.append(fd)
        elif job.status == 'failed':
            if not dry_run:
                fd.status = 'failed'
                fd.error_message = (job.error_message or 'GPU job failed')[:2000]
                fd.save(update_fields=['status', 'error_message', 'updated_at'])
            _count('job_failed')
        elif job.status == 'cancelled':
            if not dry_run:
                fd.status = 'rejected'
                fd.error_message = 'job cancelled from the document queue'
                fd.save(update_fields=['status', 'error_message', 'updated_at'])
            _count('job_cancelled')
        elif job.status == 'completed' and not job.document_id:
            if not dry_run:
                fd.status = 'failed'
                fd.error_message = 'job completed without a document (company could not be resolved)'
                fd.save(update_fields=['status', 'error_message', 'updated_at'])
            _count('job_no_document')

    # 2. Adopted documents (processed by hand, or linked without a job).
    adopted = (FinancialDocument.objects
               .filter(status__in=['queued', 'discovered'], processing_job__isnull=True,
                       document__isnull=False)
               .annotate(n_chunks=Count('document__chunks'))
               .select_related('document', 'company')[:limit])
    for fd in adopted:
        if fd.n_chunks:
            to_finalize.append(fd)
            continue
        # Nothing to classify and no job of ours will ever produce chunks;
        # left alone it would be re-selected every half hour forever.
        if not dry_run:
            fd.status = 'failed'
            fd.error_message = ('adopted document has no chunks; requeue from the admin to '
                                'process it on the GPU')
            fd.save(update_fields=['status', 'error_message', 'updated_at'])
        _count('adopted_no_chunks')

    if not to_finalize:
        logger.info(f"[FIN-FINALIZE] Nothing to finalize ({outcomes})")
        return outcomes

    collection = None if dry_run else _chroma_collection()
    for fd in to_finalize:
        try:
            _count(finalize_one(fd, collection, cfg, dry_run=dry_run))
        except Exception as e:
            logger.exception(f"[FIN-FINALIZE] Document {fd.document_id} failed: {e}")
            _count('error')

    logger.info(f"[FIN-FINALIZE] Done: {outcomes}")
    return outcomes


# ---------------------------------------------------------------------------
# Admin helpers (called by views and management commands)
# ---------------------------------------------------------------------------

def requeue_financial_document(fd, user=None) -> Dict:
    """Queue (or re-queue) one catalogued document for the GPU."""
    if len(fd.canonical_url) > MAX_JOB_URL_LENGTH:
        return {'error': f'URL exceeds the {MAX_JOB_URL_LENGTH}-character job limit; '
                         f'process it by hand from the Django admin batch-add'}
    job = fd.processing_job
    if job is None or job.status in ('failed', 'cancelled'):
        # A fresh job produces a fresh Document. The previous one — if it was
        # ours — goes, with its chunks and vectors, or the statements would be
        # searchable twice. An adopted Document is only unlinked.
        if fd.document_id:
            _discard_document(fd)
        job, created = _find_or_create_job(fd.canonical_url, {
            'document_type': KIND_TO_JOB_TYPE.get(fd.doc_kind, 'financial_statement'),
            'company_name': fd.company.name,
            'status': 'pending',
            'created_by': user,
        })
        if not created and job.status in ('failed', 'cancelled'):
            job.status = 'pending'
            job.error_message = ''
            job.progress_message = 'Requeued from the financial pipeline admin'
            job.document = None
            job.started_at = job.completed_at = None
            # Queued now: see requeue_circular (the orchestrator's 48-hour
            # rule reads queued_at).
            job.queued_at = timezone.now()
            job.save(update_fields=['status', 'error_message', 'progress_message',
                                    'document', 'started_at', 'completed_at', 'queued_at'])
    elif job.status == 'completed' and job.document_id:
        fd.document_id = job.document_id
    fd.processing_job = job
    fd.status = 'queued'
    fd.queued_at = timezone.now()
    fd.error_message = ''
    fd.save(update_fields=['processing_job', 'document', 'status', 'queued_at', 'error_message', 'updated_at'])
    return {'job_id': job.id, 'job_status': job.status}


def reject_financial_document(fd, reason: str = '', user=None) -> Dict:
    """
    Superuser rejection: cancel a pending job; never auto-queue again. A
    processed filing is torn down the way the audit does it — Document,
    chunks and vectors go if they are ours — so a rejected PDF is no longer
    searchable by the assistant.
    """
    who = getattr(user, 'username', 'admin')
    reason = (reason or 'rejected by a superuser')[:500]
    job = fd.processing_job
    if job is not None and job.status == 'pending':
        job.status = 'cancelled'
        job.error_message = f"Rejected by {who}: {reason}"[:2000]
        job.save(update_fields=['status', 'error_message'])
    if fd.document_id:
        _revert_document(fd, f'was rejected by {who}: {reason}', _chroma_collection())
    fd.status = 'rejected'
    fd.error_message = reason
    fd.save(update_fields=['status', 'error_message', 'updated_at'])
    return {'status': fd.status}
