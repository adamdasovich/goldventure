"""
Insider-activity pipeline: SEDI filings per company via TMX Money.

  fetch_insider_filings_task   nightly. For every listed company (TSX,
                               TSX-V, CSE) with a ticker, asks TMX Money for
                               the insider transactions and upserts them as
                               InsiderFiling rows. First contact asks for
                               INITIAL_MONTHS of history, later visits for
                               REFRESH_MONTHS. Companies TMX returns nothing
                               for are marked `no_data` and re-asked every
                               NO_DATA_RECHECK_DAYS; they are the coverage
                               gap listed at /admin/insider-coverage and by
                               `manage.py insider_coverage`.

One HTTP request per company per night, ~1 s apart: about 200 requests and
four minutes for the current universe. requests-only, no browser, so it runs
on the default queue.

Imported by core/tasks.py so Celery's autodiscovery registers it; the task
names are core.tasks_insiders.*.
"""

import logging
import os
import time
from datetime import timedelta
from decimal import Decimal
from typing import Dict, List, Optional

import requests
from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.db import transaction
from django.db.models import Count, F, Max, Q, Sum
from django.utils import timezone

from mcp_servers.tmx_insider_client import (
    TMX_EXCHANGES,
    TMXInsiderError,
    fetch_insider_transactions,
    normalise_row,
    tmx_symbol_candidates,
)

from .tasks import log_task_failure

logger = logging.getLogger(__name__)

DEFAULT_CONFIG = {
    'ENABLED': True,
    # Companies per run. The universe is ~200 listed companies; the cap is
    # a guard, not a schedule.
    'MAX_COMPANIES_PER_RUN': 600,
    # History asked for on first contact, and on every later refresh. SEDI
    # allows filings up to 5 days after the trade and amendments later, so
    # the refresh window overlaps generously.
    'INITIAL_MONTHS': 36,
    'REFRESH_MONTHS': 3,
    # Between requests.
    'REQUEST_DELAY_S': 1.0,
    # Covered companies are refreshed nightly; no_data ones re-asked weekly.
    'REFRESH_DAYS': 1,
    'NO_DATA_RECHECK_DAYS': 7,
    'ERROR_RETRY_HOURS': 12,
    # Every Nth visit to a covered company asks the full window again, so a
    # late filing or amendment for an old trade (outside the refresh
    # window) is still picked up and a moved symbol is noticed.
    'FULL_WINDOW_EVERY_VISITS': 7,
    # A run stops after this many companies in a row fail at transport
    # level (outage, block): the rest keep their schedule for next time.
    'MAX_CONSECUTIVE_FAILURES': 5,
}

# One fetch at a time: the beat run and the admin "run now" button must not
# both walk the due set. Same cache.add pattern as the news batch.
LOCK_KEY = 'insider_fetch_lock'
LOCK_TTL = 3600
# An explicit fetch waits this many one-minute retries for the lock.
LOCK_WAIT_MAX_RETRIES = 120
# Bumped by reclassify_insider_filings so cached summaries are rebuilt.
SUMMARY_CACHE_GEN_KEY = 'insider-summary-gen'


def pipeline_config() -> Dict:
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(getattr(settings, 'INSIDER_PIPELINE', {}) or {})
    return cfg


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------

# The columns a visit writes; symbol_override and notes are the admin's, and
# a full save() after the fetch overwrote an edit made meanwhile (audit
# 2026-10-24). A 'disabled' set during the visit is read back and kept.
COVERAGE_STATE_FIELDS = [
    'status', 'tmx_symbol', 'fetch_attempts', 'consecutive_empty', 'last_fetch_at',
    'next_fetch_at', 'last_window_months', 'filings_count', 'latest_transaction_date',
    'latest_filing_date', 'last_result', 'last_error', 'conviction_score', 'conviction',
    'conviction_at', 'updated_at',
]


def _save_coverage_state(state, loaded_status):
    from .models import InsiderCoverageState
    with transaction.atomic():
        current = InsiderCoverageState.objects.select_for_update().filter(pk=state.pk).first()
        if current is None:
            state.save()
            return
        if current.status == 'disabled' and loaded_status != 'disabled':
            state.status = 'disabled'
            state.next_fetch_at = None
        state.save(update_fields=COVERAGE_STATE_FIELDS)


def listed_companies():
    """Companies that can have SEDI filings on TMX: active, listed, not deleted."""
    from .models import Company
    return (Company.objects
            .filter(is_active=True, is_deleted=False)
            .filter(status__in=['public', 'public_cpc']))


def due_states(now):
    """Coverage states the next run will visit, in visiting order."""
    from .models import InsiderCoverageState
    return (InsiderCoverageState.objects
            .filter(Q(next_fetch_at__lte=now) | Q(next_fetch_at__isnull=True))
            .exclude(status='disabled')
            .filter(company__is_active=True, company__is_deleted=False,
                    company__status__in=['public', 'public_cpc'])
            .order_by(F('next_fetch_at').asc(nulls_first=True)))


def _select_companies(now, company_ids: Optional[List[int]], limit: int) -> List:
    base = listed_companies()
    if company_ids:
        return list(base.filter(id__in=company_ids).order_by('id'))
    ids = list(due_states(now).values_list('company_id', flat=True)[:limit])
    if len(ids) < limit:
        fresh = list(base.filter(insider_coverage__isnull=True)
                     .order_by('id').values_list('id', flat=True)[:limit - len(ids)])
        ids.extend(fresh)
    by_id = {c.id: c for c in base.filter(id__in=ids)}
    return [by_id[i] for i in ids if i in by_id]


# ---------------------------------------------------------------------------
# Per-company fetch
# ---------------------------------------------------------------------------

_UPSERT_FIELDS = [
    'issuer_number', 'insider_number', 'insider_name', 'relationship', 'ownership_type',
    'transaction_date', 'filing_date', 'tmx_type_code', 'transaction_type', 'category',
    'security_designation', 'underlying_security', 'amount', 'unit_price', 'price_currency',
    'market_value', 'balance_after', 'is_amendment', 'raw', 'updated_at',
]


def _upsert_filings(company, rows: List[Dict], dry_run: bool) -> Dict:
    """
    Write the normalised rows in one statement; returns counts and the
    latest dates seen. Rows whose TMX payload is byte-for-byte what we
    already hold are left alone, so a full-window re-ask of a quiet company
    is one SELECT and no writes rather than hundreds of UPDATEs.
    """
    from .models import InsiderFiling
    out = {'new': 0, 'updated': 0, 'unchanged': 0, 'skipped': 0,
           'latest_tx': None, 'latest_filing': None}
    existing = {}
    if not dry_run:
        # Payload AND category: a change to TMX_TYPE_CATEGORY must reach
        # stored rows on their next full-window visit, not only new ones.
        existing = {tx: (raw, cat) for tx, raw, cat in
                    InsiderFiling.objects.filter(company=company)
                    .values_list('tmx_transaction_id', 'raw', 'category')}
    # The same transaction can appear twice in one payload (a derivative
    # row and its underlying); the last copy wins. Collapse first, then
    # compare, or the first copy would be judged "changed" against the
    # stored last copy and the row would flip every night.
    latest: Dict[int, Dict] = {}
    for row in rows:
        fields = normalise_row(row)
        if fields is None:
            out['skipped'] += 1
            continue
        latest[fields['tmx_transaction_id']] = fields
    pending: List[InsiderFiling] = []
    for tx_id, fields in latest.items():
        if out['latest_tx'] is None or fields['transaction_date'] > out['latest_tx']:
            out['latest_tx'] = fields['transaction_date']
        fd = fields['filing_date']
        if fd and (out['latest_filing'] is None or fd > out['latest_filing']):
            out['latest_filing'] = fd
        if dry_run:
            continue
        if tx_id in existing:
            if existing[tx_id] == (fields['raw'], fields['category']):
                out['unchanged'] += 1
                continue
            out['updated'] += 1
        else:
            out['new'] += 1
        pending.append(InsiderFiling(company=company, **fields))
    if pending:
        InsiderFiling.objects.bulk_create(
            pending, batch_size=500,
            update_conflicts=True, unique_fields=['company', 'tmx_transaction_id'],
            update_fields=_UPSERT_FIELDS)
    return out


def fetch_company(company, state, cfg: Dict, session, dry_run: bool, stats: Dict, now):
    """
    Ask TMX for one company, write the filings, set the coverage verdict
    and the next visit. Returns the number of HTTP requests made.
    """
    from .models import InsiderFiling

    already = bool(state.filings_count or InsiderFiling.objects.filter(company=company).exists())
    state.fetch_attempts += 1
    # Covered companies get the short window; every Nth visit asks the full
    # history again against the ticker-derived symbols, whether or not the
    # refreshes were empty, so old-dated amendments land and a renamed or
    # moved issuer is noticed without paying the full window nightly.
    full_window = (not already or state.status != 'covered'
                   or state.fetch_attempts % cfg['FULL_WINDOW_EVERY_VISITS'] == 0)
    candidates = tmx_symbol_candidates(company.ticker_symbol, company.exchange)
    if state.symbol_override:
        symbols = [state.symbol_override]
    elif (state.status == 'covered' and state.tmx_symbol and not full_window
          and state.tmx_symbol in candidates):
        # The spelling that answered last time; no second guess on a refresh.
        symbols = [state.tmx_symbol]
    else:
        # Current ticker first; the old answer last in case the directory
        # row is the one that is wrong.
        symbols = list(candidates)
        if state.tmx_symbol and state.tmx_symbol not in symbols:
            symbols.append(state.tmx_symbol)
    state.last_fetch_at = now
    stats['transport_failed'] = False
    if not symbols:
        state.status = 'no_symbol'
        state.tmx_symbol = ''
        state.last_result = (f"no TMX symbol: ticker={company.ticker_symbol!r} "
                             f"exchange={company.exchange or '-'} (TMX quotes {', '.join(TMX_EXCHANGES)})")
        state.next_fetch_at = now + timedelta(days=cfg['NO_DATA_RECHECK_DAYS'])
        stats['no_symbol'] += 1
        return 0

    months = cfg['INITIAL_MONTHS'] if full_window else cfg['REFRESH_MONTHS']

    requests_made = 0
    rows: List[Dict] = []
    answered = ''
    failed = 0        # candidates that never answered
    last_error = ''
    for symbol in symbols:
        requests_made += 1
        try:
            rows = fetch_insider_transactions(symbol, months, session=session)
        except TMXInsiderError as exc:
            failed += 1
            last_error = str(exc)
            logger.warning(f"[INSIDERS] {company.name}: {exc}")
            time.sleep(cfg['REQUEST_DELAY_S'])
            continue
        if rows:
            answered = symbol
            break
        # Empty: try the other spelling before concluding no_data.
        time.sleep(cfg['REQUEST_DELAY_S'])

    if not rows and failed:
        # A spelling that never answered may be the right one: no verdict
        # until every candidate has replied cleanly.
        stats['transport_failed'] = True
        state.status = 'error'
        state.last_error = last_error[:2000]
        state.last_result = 'request failed'
        state.next_fetch_at = now + timedelta(hours=cfg['ERROR_RETRY_HOURS'])
        stats['errors'] += 1
        return requests_made

    state.last_error = ''
    state.tmx_symbol = answered or symbols[0]
    state.last_window_months = months
    if not rows:
        state.consecutive_empty += 1
        if already and not full_window:
            # A quiet company, not a coverage gap: nothing filed inside the
            # refresh window. Stays covered, keeps its nightly visit.
            state.status = 'covered'
            state.last_result = f"{state.tmx_symbol}: no filings in the last {months} months"
            state.next_fetch_at = now + timedelta(days=cfg['REFRESH_DAYS'])
            stats['covered'] += 1
            return requests_made
        window_start = timezone.localdate(now) - timedelta(days=int(months * 30.44))
        latest = (state.latest_transaction_date
                  or InsiderFiling.objects.filter(company=company)
                  .aggregate(m=Max('transaction_date'))['m'])
        if already and latest and latest < window_start:
            # Dormant issuer: everything on record predates the window, so
            # an empty full-window answer is what TMX should say.
            state.status = 'covered'
            state.latest_transaction_date = latest
            state.last_result = (f"{state.tmx_symbol}: dormant, last filing "
                                 f"{latest}, nothing in the last {months} months")
            state.next_fetch_at = now + timedelta(days=cfg['REFRESH_DAYS'])
            stats['covered'] += 1
            return requests_made
        if already:
            # Filings never disappear from SEDI, so a full-window empty
            # answer for a company with filings inside that window means
            # TMX no longer knows this symbol: the ticker changed or the
            # listing moved.
            state.status = 'no_data'
            state.last_result = (f"previously covered; TMX now returns nothing for "
                                 f"{' / '.join(symbols)} over {months} months (ticker changed?)")
            state.next_fetch_at = now + timedelta(days=cfg['NO_DATA_RECHECK_DAYS'])
            stats['no_data'] += 1
            return requests_made
        state.status = 'no_data'
        state.last_result = f"TMX returned no filings for {' / '.join(symbols)} over {months} months"
        state.next_fetch_at = now + timedelta(days=cfg['NO_DATA_RECHECK_DAYS'])
        stats['no_data'] += 1
        return requests_made

    written = _upsert_filings(company, rows, dry_run)
    state.status = 'covered'
    state.consecutive_empty = 0
    if not dry_run:
        # A trade several insiders reported counts once (insider_duplicates).
        # Never fails the fetch: the filings are written either way. Off
        # until the backfill (mark_duplicate_insider_reports --apply) has
        # run: INSIDER_MARK_DUPLICATES=1 in .env.
        if os.environ.get('INSIDER_MARK_DUPLICATES', '0') == '1':
            try:
                from .insider_duplicates import mark
                marked = mark([company.id], apply=True)
                if marked['to_mark'] or marked['to_clear']:
                    stats['duplicates_marked'] = stats.get('duplicates_marked', 0) + marked['to_mark']
            except Exception:  # noqa: BLE001
                logger.exception('[INSIDERS] %s: duplicate reports not marked', company.name)
        state.filings_count = InsiderFiling.objects.filter(company=company).count()
        agg = InsiderFiling.objects.filter(company=company).aggregate(
            tx=Max('transaction_date'), fd=Max('filing_date'))
        state.latest_transaction_date = agg['tx']
        state.latest_filing_date = agg['fd']
    else:
        state.latest_transaction_date = written['latest_tx'] or state.latest_transaction_date
        state.latest_filing_date = written['latest_filing'] or state.latest_filing_date
    state.last_result = (f"{answered}: {len(rows)} row(s) over {months} months, "
                         f"{written['new']} new, {written['updated']} updated, "
                         f"{written['unchanged']} unchanged")
    state.next_fetch_at = now + timedelta(days=cfg['REFRESH_DAYS'])
    stats['covered'] += 1
    stats['new'] += written['new']
    stats['updated'] += written['updated']
    return requests_made


# ---------------------------------------------------------------------------
# Task
# ---------------------------------------------------------------------------

@shared_task(bind=True, time_limit=3600, soft_time_limit=3500, on_failure=log_task_failure)
def fetch_insider_filings_task(self, company_ids=None, limit=None, months=None, dry_run=False):
    """
    Nightly: refresh insider filings for every listed company.

    Args:
        company_ids: explicit companies, bypassing the schedule.
        limit: companies per run (default MAX_COMPANIES_PER_RUN).
        months: override the history window for this run (e.g. a backfill).
        dry_run: ask TMX and count, write no filings and no state changes;
            the run row is still written, flagged dry_run.
    """
    from .models import InsiderCoverageState, InsiderFetchRun

    cfg = pipeline_config()
    if months:
        cfg['INITIAL_MONTHS'] = cfg['REFRESH_MONTHS'] = int(months)
    if not cfg['ENABLED'] and not company_ids:
        logger.info("[INSIDERS] Disabled by INSIDER_PIPELINE['ENABLED']; nothing to do")
        return {'status': 'disabled'}

    from celery.exceptions import MaxRetriesExceededError
    from django.core.cache import cache
    if not cache.add(LOCK_KEY, self.request.id or 'manual', timeout=LOCK_TTL):
        holder = cache.get(LOCK_KEY)
        if company_ids and not self.request.called_directly:
            # An admin asked for these companies: wait for the running fetch
            # rather than do nothing. Two hours covers a nightly run at its
            # time limit; past that, leave a failed run row so the admin
            # page shows what happened instead of a task id that went quiet.
            try:
                raise self.retry(countdown=60, max_retries=LOCK_WAIT_MAX_RETRIES)
            except MaxRetriesExceededError:
                InsiderFetchRun.objects.create(
                    status='failed', finished_at=timezone.now(),
                    companies_selected=len(company_ids),
                    error_message=f'gave up waiting for the running fetch ({holder}) after '
                                  f'{LOCK_WAIT_MAX_RETRIES} minutes')
                return {'status': 'locked'}
        logger.warning(f"[INSIDERS] Another fetch holds {LOCK_KEY} (task {holder}); skipping")
        return {'status': 'locked'}

    try:
        now = timezone.now()
        limit = limit or cfg['MAX_COMPANIES_PER_RUN']
        companies = _select_companies(now, company_ids, limit)
        run = InsiderFetchRun.objects.create(dry_run=dry_run, companies_selected=len(companies))
    except Exception:
        # Nothing is running; do not hold the lock for LOCK_TTL.
        cache.delete(LOCK_KEY)
        raise
    failure_streak = 0
    stats = {'run_id': run.id, 'selected': len(companies), 'fetched': 0, 'requests': 0,
             'covered': 0, 'no_data': 0, 'no_symbol': 0, 'errors': 0, 'new': 0, 'updated': 0}
    logger.info(f"[INSIDERS] Run {run.id}: {len(companies)} company(ies)"
                f"{' (dry run)' if dry_run else ''}")
    session = requests.Session()
    try:
        for company in companies:
            if dry_run:
                # Never persisted: a dry run must not create pending rows.
                state = (InsiderCoverageState.objects.filter(company=company).first()
                         or InsiderCoverageState(company=company))
            else:
                state, _ = InsiderCoverageState.objects.get_or_create(company=company)
            loaded_status = state.status
            was_disabled = loaded_status == 'disabled'
            if was_disabled and not company_ids:
                continue
            stats['transport_failed'] = False
            try:
                made = fetch_company(company, state, cfg, session, dry_run, stats, timezone.now())
                stats['requests'] += made
                stats['fetched'] += 1
            except SoftTimeLimitExceeded:
                raise
            except Exception as exc:  # noqa: BLE001 - one company must not end the run
                logger.exception(f"[INSIDERS] {company.name}: {exc}")
                state.status = 'error'
                state.last_error = f"{exc.__class__.__name__}: {exc}"[:2000]
                state.last_result = 'unexpected error'
                state.next_fetch_at = timezone.now() + timedelta(hours=cfg['ERROR_RETRY_HOURS'])
                stats['errors'] += 1
            if was_disabled:
                # An explicit fetch reads the filings; it does not re-enable
                # the nightly visit, whichever way the fetch went.
                state.status = 'disabled'
                state.next_fetch_at = None
            if not dry_run:
                # The score is refreshed on every visit whatever the verdict:
                # trades age out of the window, and a company that flipped to
                # no_data must not keep a stale number on the board.
                try:
                    from .insider_conviction import store_conviction
                    store_conviction(state, company, today=timezone.localdate())
                except Exception as exc:  # noqa: BLE001 - a scoring bug must not lose the fetch
                    logger.exception(f"[INSIDERS] {company.name}: conviction failed: {exc}")
                _save_coverage_state(state, loaded_status)
            failure_streak = failure_streak + 1 if stats.get('transport_failed') else 0
            if failure_streak >= cfg['MAX_CONSECUTIVE_FAILURES']:
                # An outage or a block, not five unlucky companies. Stop;
                # the rest keep their schedule and are visited next run.
                run.status = 'failed'
                run.error_message = (f"stopped after {failure_streak} consecutive transport failures: "
                                     f"{state.last_error[:300]}")
                stats['stopped_for_failures'] = True
                logger.error(f"[INSIDERS] Run {run.id}: {run.error_message}")
                break
            time.sleep(cfg['REQUEST_DELAY_S'])
        else:
            run.status = 'completed'
            if not dry_run and not company_ids:
                # A change to TMX_TYPE_CATEGORY only reaches rows TMX still
                # returns, so filings older than the visit window would keep
                # a stale category for good. Cheap when nothing disagrees:
                # one COUNT per code and no writes.
                try:
                    reclass = reclassify_stored_filings(apply=True)
                    stats['reclassified'] = reclass['total']
                    if reclass['total']:
                        logger.info(
                            f"[INSIDERS] Reclassified {reclass['total']} stored filing(s) "
                            f"from the type map: {reclass['changes']}"
                        )
                except Exception as exc:  # noqa: BLE001 - must not lose the fetch
                    logger.exception(f"[INSIDERS] Reclassification failed: {exc}")
    except SoftTimeLimitExceeded:
        run.status = 'failed'
        run.error_message = 'soft time limit'
        logger.error(f"[INSIDERS] Run {run.id} hit the soft time limit")
    except Exception as exc:  # noqa: BLE001
        run.status = 'failed'
        run.error_message = f"{exc.__class__.__name__}: {exc}"[:2000]
        logger.exception(f"[INSIDERS] Run {run.id} failed: {exc}")
    finally:
        session.close()
        cache.delete(LOCK_KEY)
        run.finished_at = timezone.now()
        run.companies_fetched = stats['fetched']
        run.requests_made = stats['requests']
        run.filings_new = stats['new']
        run.filings_updated = stats['updated']
        run.companies_covered = stats['covered']
        run.companies_no_data = stats['no_data']
        run.companies_no_symbol = stats['no_symbol']
        run.errors = stats['errors']
        run.stats = stats
        run.save()
    logger.info(f"[INSIDERS] Run {run.id} {run.status}: {stats}")
    return stats


# ---------------------------------------------------------------------------
# Read-side helpers (views, reports)
# ---------------------------------------------------------------------------

# Dollar figures are summed in Canadian dollars only. A filing priced in
# another currency (a US-listed line of a dual-listed issuer) is counted in
# the row and unit totals and reported as `foreign_count`, never added to a
# CAD figure as if it were one. No FX table exists here to convert it.
CAD = Q(price_currency__in=['CAD', ''])
SUMMARY_CACHE_SECONDS = 3600


def _window_stats(qs) -> Dict:
    """Buys vs sells over a queryset of open-market common-share filings."""
    buys = qs.filter(amount__gt=0)
    sells = qs.filter(amount__lt=0)
    agg = dict(n=Count('id'), units=Sum('amount'), value=Sum('market_value', filter=CAD),
               foreign=Count('id', filter=~CAD), insiders=Count('insider_number', distinct=True))
    b = buys.aggregate(**agg)
    s = sells.aggregate(**agg)
    bu, su = b['units'] or Decimal(0), -(s['units'] or Decimal(0))
    bv, sv = b['value'] or Decimal(0), s['value'] or Decimal(0)
    return {
        'buys': {'count': b['n'], 'units': bu, 'value': bv, 'insiders': b['insiders'],
                 'foreign_count': b['foreign']},
        'sells': {'count': s['n'], 'units': su, 'value': sv, 'insiders': s['insiders'],
                  'foreign_count': s['foreign']},
        'net_units': bu - su,
        'net_value': bv - sv,
    }


def company_insider_summary(company_id: int, today=None) -> Dict:
    """
    The numbers the profile tab shows: open-market buying vs selling over
    30 / 90 / 365 days, placement participation, and the latest activity.
    Open-market means TMX category 'open_market' on common shares; grants,
    exercises and plan purchases are excluded from the signal on purpose.
    """
    from django.core.cache import cache
    from .models import InsiderCoverageState, InsiderFiling
    today = today or timezone.localdate()
    # ~16 queries; the answer only changes when a fetch writes, so it is
    # cached until the next fetch (key carries last_fetch_at) or tomorrow.
    state = (InsiderCoverageState.objects.filter(company_id=company_id)
             .only('id', 'company_id', 'status', 'last_fetch_at', 'conviction_score', 'conviction',
                   'conviction_at').first())
    fetched_at = state.last_fetch_at if state else None
    gen = cache.get(SUMMARY_CACHE_GEN_KEY, 0)
    key = (f"insider-summary:{company_id}:{today.isoformat()}:"
           f"{fetched_at.timestamp() if fetched_at else 0}:{gen}")
    cached = cache.get(key)
    if cached is not None:
        return cached
    base = InsiderFiling.objects.filter(company_id=company_id)
    signal = base.signal()
    # Shares bought privately from another holder, not from the issuer
    # (PRIVATE_TRADE): counted apart since 2026-11-28, when they had been
    # New Found Gold's whole 12-month "placements". One that matches a round
    # of the company's (window and price, as the Insider Placement Tracker
    # matches) stays a placement.
    from .insider_signals import private_trades_matching_rounds
    from .models.insiders import PRIVATE_TRADE
    take_up = private_trades_matching_rounds(company_id, today - timedelta(days=365), today)
    placements = base.placements(private_trades=True).filter(~PRIVATE_TRADE | Q(id__in=take_up))
    private_purchases = base.private_purchases().exclude(id__in=take_up)
    windows = {}
    for days in (30, 90, 365):
        since = today - timedelta(days=days)
        w = _window_stats(signal.filter(transaction_date__gte=since))
        for key, qs in (('placements', placements), ('private_purchases', private_purchases)):
            p = qs.filter(transaction_date__gte=since).aggregate(
                n=Count('id'), value=Sum('market_value', filter=CAD), foreign=Count('id', filter=~CAD),
                insiders=Count('insider_number', distinct=True))
            w[key] = {'count': p['n'], 'value': p['value'] or Decimal(0),
                      'insiders': p['insiders'], 'foreign_count': p['foreign']}
        windows[str(days)] = w
    currencies = sorted(set(base.exclude(price_currency='').values_list('price_currency', flat=True)))
    latest = base.order_by('-transaction_date').values_list('transaction_date', flat=True).first()
    # Cluster buy: two or more insiders buying within ten days, ending in
    # the last 30 days. The strongest single insider signal in the sector.
    from .insider_signals import cluster_for_companies, cluster_json
    cluster = cluster_json(cluster_for_companies([company_id], today=today).get(company_id))
    # Written by the nightly fetch and `recompute_insider_conviction`; a
    # read never writes.
    conviction = (state.conviction or None) if state is not None else None
    out = {
        'filings_count': base.count(),
        'latest_transaction_date': latest,
        'currencies': currencies,
        'windows': windows,
        'cluster': cluster,
        'conviction': conviction,
    }
    cache.set(key, out, SUMMARY_CACHE_SECONDS)
    return out


def recent_insider_activity(days: int = 30, limit: int = 50, exchange: str = '') -> Dict[str, List[Dict]]:
    """
    Cross-company board: open-market common-share buying and selling per
    company over the window. {'buyers': up to `limit` net buyers, biggest
    first; 'sellers': up to `limit` net sellers, biggest first} — two lists
    so neither end of the table is lost to the other, and so the tier gate
    stubs each side separately. Filter by exchange before the cut, not after.
    """
    from .models import InsiderFiling
    since = timezone.localdate() - timedelta(days=days)
    qs = (InsiderFiling.objects.signal()
          .filter(transaction_date__gte=since,
                  company__is_active=True, company__is_deleted=False))
    if exchange:
        qs = qs.filter(company__exchange=exchange)
    # order_by() clears any ordering so nothing extra lands in GROUP BY.
    rows = (qs.order_by()
            .values('company_id', 'company__name', 'company__slug', 'company__ticker_symbol',
                    'company__exchange')
            .annotate(
                buy_count=Count('id', filter=Q(amount__gt=0)),
                sell_count=Count('id', filter=Q(amount__lt=0)),
                buy_units=Sum('amount', filter=Q(amount__gt=0)),
                sell_units=Sum('amount', filter=Q(amount__lt=0)),
                buy_value=Sum('market_value', filter=Q(amount__gt=0) & CAD),
                sell_value=Sum('market_value', filter=Q(amount__lt=0) & CAD),
                foreign_count=Count('id', filter=~CAD),
                buyers=Count('insider_number', distinct=True, filter=Q(amount__gt=0)),
                sellers=Count('insider_number', distinct=True, filter=Q(amount__lt=0)),
                insiders=Count('insider_number', distinct=True),
                last_date=Max('transaction_date'),
            ))
    out = []
    for r in rows:
        bv = r['buy_value'] or Decimal(0)
        sv = r['sell_value'] or Decimal(0)
        net = bv - sv
        out.append({
            'company_id': r['company_id'],
            'company_name': r['company__name'],
            'company_slug': r['company__slug'],
            'ticker_symbol': r['company__ticker_symbol'],
            'exchange': r['company__exchange'],
            'buy_count': r['buy_count'], 'sell_count': r['sell_count'],
            'buy_units': r['buy_units'] or Decimal(0),
            'sell_units': -(r['sell_units'] or Decimal(0)),
            'buy_value': bv, 'sell_value': sv, 'net_value': net,
            'buyers': r['buyers'], 'sellers': r['sellers'],
            # Distinct people, not buyers + sellers (one person can be both).
            'insiders': r['insiders'],
            'foreign_count': r['foreign_count'],
            'last_transaction_date': r['last_date'],
        })
    buyers = sorted((r for r in out if r['net_value'] >= 0),
                    key=lambda r: (r['net_value'], r['buy_value']), reverse=True)
    sellers = sorted((r for r in out if r['net_value'] < 0),
                     key=lambda r: (r['net_value'], -r['sell_value']))
    return {'buyers': buyers[:limit], 'sellers': sellers[:limit]}


def reclassify_stored_filings(apply: bool = True) -> Dict:
    """Bring every stored filing's category in line with TMX_TYPE_CATEGORY.

    `write_filings` recomputes category only for rows TMX still returns, so
    a change to the map never reaches filings older than the visit window.
    This applies it across the table in a handful of statements: one UPDATE
    per code whose rows disagree, plus one for codes the map does not name.
    Nothing is loaded into Python, so a dry run costs the same as a write
    and neither grows with the size of the table.

    Returns {'total', 'changes': {(code, category): n}, 'cache_generation'}.
    """
    from .models import InsiderFiling
    from mcp_servers.tmx_insider_client import TMX_TYPE_CATEGORY

    now = timezone.now()
    changes: Dict = {}
    for code, category in TMX_TYPE_CATEGORY.items():
        qs = InsiderFiling.objects.filter(tmx_type_code=code).exclude(category=category)
        n = qs.count()
        if not n:
            continue
        changes[(code, category)] = n
        if apply:
            qs.update(category=category, updated_at=now)

    unmapped = (InsiderFiling.objects
                .exclude(tmx_type_code__in=list(TMX_TYPE_CATEGORY))
                .exclude(category='other'))
    n = unmapped.count()
    if n:
        changes[(None, 'other')] = n
        if apply:
            unmapped.update(category='other', updated_at=now)

    total = sum(changes.values())
    generation = invalidate_summary_cache() if (apply and total) else None
    return {'total': total, 'changes': changes, 'cache_generation': generation}


def invalidate_summary_cache() -> int:
    """Make every cached company summary stale (after a reclassification)."""
    from django.core.cache import cache
    gen = int(cache.get(SUMMARY_CACHE_GEN_KEY, 0)) + 1
    cache.set(SUMMARY_CACHE_GEN_KEY, gen, None)
    return gen


def coverage_report() -> Dict:
    """
    Which listed companies TMX Money does and does not answer for. The
    not-covered list carries the exchange because that is usually the
    explanation (moved boards, renamed, delisted).
    """
    from .models import InsiderCoverageState
    listed = listed_companies()
    states = (InsiderCoverageState.objects
              .filter(company__in=listed)
              .select_related('company')
              .order_by('company__exchange', 'company__name'))
    # Counted on an unordered queryset: order_by columns join the GROUP BY
    # and would make every company its own group.
    by_status = dict(InsiderCoverageState.objects.filter(company__in=listed)
                     .order_by().values_list('status').annotate(n=Count('id')))
    never = listed.filter(insider_coverage__isnull=True).order_by('exchange', 'name')

    def row(company, state=None):
        return {
            'company_id': company.id,
            'company_name': company.name,
            'company_slug': company.slug,
            'ticker_symbol': company.ticker_symbol,
            'exchange': company.exchange,
            'exchange_label': company.get_exchange_display() if company.exchange else '',
            'status': state.status if state else 'pending',
            'tmx_symbol': state.tmx_symbol if state else '',
            'symbol_override': state.symbol_override if state else '',
            'last_fetch_at': state.last_fetch_at if state else None,
            'next_fetch_at': state.next_fetch_at if state else None,
            'last_result': state.last_result if state else '',
            'filings_count': state.filings_count if state else 0,
            'latest_transaction_date': state.latest_transaction_date if state else None,
            'notes': state.notes if state else '',
        }

    not_covered = [row(s.company, s) for s in states if s.status in ('no_data', 'no_symbol')]
    errors = [row(s.company, s) for s in states if s.status == 'error']
    disabled = [row(s.company, s) for s in states if s.status == 'disabled']
    # Pending = a state row waiting for its next visit (a symbol override or
    # re-enable puts a company here) plus companies never visited at all.
    pending = [row(s.company, s) for s in states if s.status == 'pending']
    pending += [row(c) for c in never[:200]]
    return {
        'listed_companies': listed.count(),
        'by_status': by_status,
        'never_fetched': never.count(),
        'not_covered': not_covered,
        'errors': errors,
        'disabled': disabled,
        'pending': pending,
    }
