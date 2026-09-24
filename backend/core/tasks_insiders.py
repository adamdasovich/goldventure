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
import time
from datetime import timedelta
from decimal import Decimal
from typing import Dict, List, Optional

import requests
from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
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
}


def pipeline_config() -> Dict:
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(getattr(settings, 'INSIDER_PIPELINE', {}) or {})
    return cfg


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------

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

def _upsert_filings(company, rows: List[Dict], dry_run: bool) -> Dict:
    """Write the normalised rows; returns counts and the latest dates seen."""
    from .models import InsiderFiling
    out = {'new': 0, 'updated': 0, 'skipped': 0, 'latest_tx': None, 'latest_filing': None}
    for row in rows:
        fields = normalise_row(row)
        if fields is None:
            out['skipped'] += 1
            continue
        if out['latest_tx'] is None or fields['transaction_date'] > out['latest_tx']:
            out['latest_tx'] = fields['transaction_date']
        fd = fields['filing_date']
        if fd and (out['latest_filing'] is None or fd > out['latest_filing']):
            out['latest_filing'] = fd
        if dry_run:
            continue
        tx_id = fields.pop('tmx_transaction_id')
        _, created = InsiderFiling.objects.update_or_create(
            company=company, tmx_transaction_id=tx_id, defaults=fields)
        out['new' if created else 'updated'] += 1
    return out


def fetch_company(company, state, cfg: Dict, session, dry_run: bool, stats: Dict, now):
    """
    Ask TMX for one company, write the filings, set the coverage verdict
    and the next visit. Returns the number of HTTP requests made.
    """
    from .models import InsiderFiling

    if state.symbol_override:
        symbols = [state.symbol_override]
    elif state.status == 'covered' and state.tmx_symbol:
        # The spelling that answered last time; no second guess on a refresh.
        symbols = [state.tmx_symbol]
    else:
        symbols = tmx_symbol_candidates(company.ticker_symbol, company.exchange)
    state.fetch_attempts += 1
    state.last_fetch_at = now
    if not symbols:
        state.status = 'no_symbol'
        state.tmx_symbol = ''
        state.last_result = (f"no TMX symbol: ticker={company.ticker_symbol!r} "
                             f"exchange={company.exchange or '-'} (TMX quotes {', '.join(TMX_EXCHANGES)})")
        state.next_fetch_at = now + timedelta(days=cfg['NO_DATA_RECHECK_DAYS'])
        stats['no_symbol'] += 1
        return 0

    already = bool(state.filings_count or InsiderFiling.objects.filter(company=company).exists())
    # Covered companies get the short window; every seventh empty refresh in
    # a row asks for the full history again, so a symbol that quietly moved
    # is caught without paying the full window nightly.
    full_window = (not already or state.status != 'covered'
                   or (state.consecutive_empty + 1) % 7 == 0)
    months = cfg['INITIAL_MONTHS'] if full_window else cfg['REFRESH_MONTHS']

    requests_made = 0
    rows: List[Dict] = []
    answered = ''
    last_error = ''
    for symbol in symbols:
        requests_made += 1
        try:
            rows = fetch_insider_transactions(symbol, months, session=session)
        except TMXInsiderError as exc:
            last_error = str(exc)
            logger.warning(f"[INSIDERS] {company.name}: {exc}")
            time.sleep(cfg['REQUEST_DELAY_S'])
            continue
        if rows:
            answered = symbol
            break
        # Empty: try the other spelling before concluding no_data.
        time.sleep(cfg['REQUEST_DELAY_S'])

    if not rows and last_error and not answered:
        # Every candidate failed at transport level: not a coverage verdict.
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
        if already:
            # A quiet company, not a coverage gap: nothing filed inside the
            # refresh window. Stays covered, keeps its nightly visit.
            state.status = 'covered'
            state.last_result = f"{state.tmx_symbol}: no filings in the last {months} months"
            state.next_fetch_at = now + timedelta(days=cfg['REFRESH_DAYS'])
            stats['covered'] += 1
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
        state.filings_count = InsiderFiling.objects.filter(company=company).count()
        agg = InsiderFiling.objects.filter(company=company).aggregate(
            tx=Max('transaction_date'), fd=Max('filing_date'))
        state.latest_transaction_date = agg['tx']
        state.latest_filing_date = agg['fd']
    else:
        state.latest_transaction_date = written['latest_tx'] or state.latest_transaction_date
        state.latest_filing_date = written['latest_filing'] or state.latest_filing_date
    state.last_result = (f"{answered}: {len(rows)} row(s) over {months} months, "
                         f"{written['new']} new, {written['updated']} updated")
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

    now = timezone.now()
    limit = limit or cfg['MAX_COMPANIES_PER_RUN']
    companies = _select_companies(now, company_ids, limit)
    run = InsiderFetchRun.objects.create(dry_run=dry_run, companies_selected=len(companies))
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
            if state.status == 'disabled' and not company_ids:
                continue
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
            if not dry_run:
                state.save()
            time.sleep(cfg['REQUEST_DELAY_S'])
        run.status = 'completed'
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

SIGNAL_CATEGORIES = ('open_market', 'private')


def _window_stats(qs) -> Dict:
    """Buys vs sells over a queryset of open-market common-share filings."""
    buys = qs.filter(amount__gt=0)
    sells = qs.filter(amount__lt=0)
    b = buys.aggregate(n=Count('id'), units=Sum('amount'), value=Sum('market_value'),
                       insiders=Count('insider_number', distinct=True))
    s = sells.aggregate(n=Count('id'), units=Sum('amount'), value=Sum('market_value'),
                        insiders=Count('insider_number', distinct=True))
    bu, su = b['units'] or Decimal(0), -(s['units'] or Decimal(0))
    bv, sv = b['value'] or Decimal(0), s['value'] or Decimal(0)
    return {
        'buys': {'count': b['n'], 'units': bu, 'value': bv, 'insiders': b['insiders']},
        'sells': {'count': s['n'], 'units': su, 'value': sv, 'insiders': s['insiders']},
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
    from .models import InsiderFiling
    today = today or timezone.localdate()
    base = InsiderFiling.objects.filter(company_id=company_id)
    signal = base.filter(category='open_market', security_designation__istartswith='common')
    placements = base.filter(category='private', amount__gt=0,
                             security_designation__istartswith='common')
    windows = {}
    for days in (30, 90, 365):
        since = today - timedelta(days=days)
        w = _window_stats(signal.filter(transaction_date__gte=since))
        p = placements.filter(transaction_date__gte=since).aggregate(
            n=Count('id'), value=Sum('market_value'), insiders=Count('insider_number', distinct=True))
        w['placements'] = {'count': p['n'], 'value': p['value'] or Decimal(0), 'insiders': p['insiders']}
        windows[str(days)] = w
    currencies = sorted(set(base.exclude(price_currency='').values_list('price_currency', flat=True)))
    latest = base.order_by('-transaction_date').values_list('transaction_date', flat=True).first()
    return {
        'filings_count': base.count(),
        'latest_transaction_date': latest,
        'currencies': currencies,
        'windows': windows,
    }


def recent_insider_activity(days: int = 30, limit: int = 50, exchange: str = '') -> List[Dict]:
    """
    Cross-company board: open-market common-share buying and selling per
    company over the window. Returns up to `limit` net buyers (biggest
    first) followed by up to `limit` net sellers (biggest first), so neither
    end of the table is lost to the other. Filter by exchange before the
    cut, not after.
    """
    from .models import InsiderFiling
    since = timezone.localdate() - timedelta(days=days)
    qs = (InsiderFiling.objects
          .filter(category='open_market', security_designation__istartswith='common',
                  transaction_date__gte=since,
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
                buy_value=Sum('market_value', filter=Q(amount__gt=0)),
                sell_value=Sum('market_value', filter=Q(amount__lt=0)),
                buyers=Count('insider_number', distinct=True, filter=Q(amount__gt=0)),
                sellers=Count('insider_number', distinct=True, filter=Q(amount__lt=0)),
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
            'last_transaction_date': r['last_date'],
        })
    buyers = sorted((r for r in out if r['net_value'] >= 0),
                    key=lambda r: (r['net_value'], r['buy_value']), reverse=True)
    sellers = sorted((r for r in out if r['net_value'] < 0),
                     key=lambda r: (r['net_value'], -r['sell_value']))
    return buyers[:limit] + sellers[:limit]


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
    return {
        'listed_companies': listed.count(),
        'by_status': by_status,
        'never_fetched': never.count(),
        'not_covered': not_covered,
        'errors': errors,
        'disabled': disabled,
        'pending': [row(c) for c in never[:200]],
    }
