"""
JMI index tasks (core/index_calc.py). All on the `default` queue: no
browser, no network, one query batch a day.

  calculate_indexes_task        called at the end of fetch_stock_prices_task,
                                so the day is never computed from half a fetch
  retry_held_indexes_task       6:00 PM ET weekdays: when today's master
                                value is missing or not published, re-run the
                                price fetch once and recalculate
  propose_reconstitution_task   second Friday of Mar/Jun/Sep/Dec after the
                                close: the proposal, stored as an event
  apply_reconstitution_task     third Friday of those months after the close:
                                the proposal recomputed from the reference
                                date and applied

Registered with Celery through the import at the end of core/tasks.py.
"""

import logging
from datetime import date, timedelta

from celery import shared_task
from django.db import OperationalError

from .index_calc import (
    _snapshot_shares, _upsert_event, apply_reconstitution, bump_index_cache, ensure_definitions,
    incumbents_by_index, is_trading_day, nth_friday, propose, review_dates, run_day, run_lock,
    today_et,
)
from .models import IndexEvent, IndexValue
from .tasks import log_task_failure

logger = logging.getLogger(__name__)


def _today() -> date:
    return today_et()


@shared_task(bind=True, max_retries=2, default_retry_delay=300, time_limit=900,
             soft_time_limit=840, on_failure=log_task_failure)
def calculate_indexes_task(self, day: str = None, force: bool = False):
    day = date.fromisoformat(day) if day else _today()
    if not is_trading_day(day):
        return {'day': day.isoformat(), 'skipped': 'not a trading day'}
    try:
        values = run_day(day, force=force)
    except OperationalError as exc:
        # A dropped connection or a lock timeout, not a data problem: the run
        # lock is released on the way out and the day recomputes whole. Any
        # other error is the data and would fail the same way (2026-10-24).
        raise self.retry(exc=exc)
    out = {'day': day.isoformat()}
    for code, v in values.items():
        out[code] = None if v is None else {
            'level': float(v.level), 'status': v.status, 'members': v.constituents,
            'fresh_weight': float(v.fresh_weight), 'carried': v.carried, 'note': v.note,
        }
    logger.info('Indexes %s: %s', day, out)
    return out


@shared_task(bind=True, time_limit=1800, soft_time_limit=1740, on_failure=log_task_failure)
def retry_held_indexes_task(self):
    day = _today()
    if not is_trading_day(day):
        return {'day': day.isoformat(), 'skipped': 'not a trading day'}
    defs = ensure_definitions()
    if not IndexValue.objects.filter(index=defs[0]).exists():
        return {'day': day.isoformat(), 'skipped': 'no base yet (run index_backfill)'}
    master = IndexValue.objects.filter(index=defs[0], date=day).first()
    if master is not None and master.status == 'published':
        return {'day': day.isoformat(), 'skipped': 'already published'}
    if master is not None and master.status == 'held':
        # An 8% move or a reconciliation failure is not a missing close; a
        # second fetch of 400 quotes would reproduce it. The admin looks.
        return {'day': day.isoformat(), 'skipped': f'held for review: {master.note}'}
    from mcp_servers.stock_price_scraper import fetch_and_save_stock_prices
    fetched = fetch_and_save_stock_prices()
    if fetched.get('locked'):
        # The 4:30 PM task is still fetching (or retrying a feed outage);
        # it dispatches the calculation itself when it finishes.
        return {'day': day.isoformat(), 'skipped': 'the daily price fetch is still running'}
    logger.info('Index retry: price fetch %s successful, %s skipped',
                fetched.get('successful'), fetched.get('skipped'))
    return calculate_indexes_task(day=day.isoformat(), force=True)


@shared_task(bind=True, time_limit=900, soft_time_limit=840, on_failure=log_task_failure)
def propose_reconstitution_task(self):
    """Second Friday after the close: store the proposal as an event per index."""
    ref = _today()
    if ref != nth_friday(ref.year, ref.month, 2):
        return {'skipped': f'{ref} is not a second Friday'}
    defs = ensure_definitions()
    review = review_dates(ref, ref + timedelta(days=10))
    eff = review[0][1] if review else nth_friday(ref.year, ref.month, 3)
    proposals = propose(ref, incumbents_by_index(ref, defs), defs)
    # The reference date's share counts, dated today, so the apply a week
    # later (which recomputes from the reference date) uses these, not the
    # counts of the apply day.
    master = proposals[defs[0].code]
    _snapshot_shares([{'company_id': c.company_id, 'shares': c.shares}
                      for c in master.candidates if c.shares and not c.flags], ref, 'reference')
    for code, p in proposals.items():
        detail = p.summary()
        detail['effective_date'] = eff.isoformat()
        _upsert_event(p.index, ref, 'proposal', detail=detail)
    bump_index_cache()
    return {code: {'members': len(p.members), 'adds': len(p.adds), 'drops': len(p.drops)}
            for code, p in proposals.items()}


@shared_task(bind=True, time_limit=900, soft_time_limit=840, on_failure=log_task_failure)
def apply_reconstitution_task(self):
    """Third Friday after the close and after the day's calculation."""
    eff = _today()
    review = review_dates(eff, eff)
    if not review:
        return {'skipped': f'{eff} is not a review effective date'}
    defs = ensure_definitions()
    if IndexEvent.objects.filter(index=defs[0], date=eff, kind='reconstitution').exists():
        return {'skipped': 'already applied'}
    if not IndexValue.objects.filter(index=defs[0], date=eff).exists():
        # The day's run applies the review itself on an effective date.
        calculate_indexes_task(day=eff.isoformat())
        if IndexEvent.objects.filter(index=defs[0], date=eff, kind='reconstitution').exists():
            return {'applied_by': 'the daily calculation'}
    if not IndexValue.objects.filter(index=defs[0], date=eff).exists():
        return {'skipped': f'no value on {eff}; the price fetch has not produced closes'}
    ref = review[0][0]
    with run_lock(f'review {eff.isoformat()}') as acquired:
        if not acquired:
            return {'skipped': 'another index run holds the lock; the daily run applies the review itself'}
        if IndexEvent.objects.filter(index=defs[0], date=eff, kind='reconstitution').exists():
            return {'skipped': 'already applied'}
        proposals = propose(ref, incumbents_by_index(eff, defs), defs)
        apply_reconstitution(proposals, eff)
    bump_index_cache()
    return {code: {'members': len(p.members), 'adds': len(p.adds), 'drops': len(p.drops)}
            for code, p in proposals.items()}
