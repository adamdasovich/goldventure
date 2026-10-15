"""
Share counts from the exchange, refreshed weekly.

Why this exists
---------------
`Company.shares_outstanding` drives the daily market cap, the profile's
"Market capitalisation" line, the screeners, and the JMI's weights at each
review. It was written once at onboarding (from the company's website) or
by `backfill_market_cap` (Yahoo), then never again. On 2026-10-14, checking
every active listing against the exchange, 40 of 375 counts were off by
more than 10%: about 35 predated a financing (10 to 55% low), and four were
pre-consolidation counts 10x to 29x too high (CopperEx, Bunker Hill, Vision
Lithium, Strikepoint). Yahoo was no cure: it had Generation Mining right
(698M, ours 323M) and Strikepoint wrong (102M, the exchange's 7.2M), so a
blind Yahoo overwrite would have corrupted correct counts.

The source
----------
TMX Money's quote (`mcp_servers.tmx_insider_client.fetch_share_count`)
carries the exchange's own listed-share count for every TSX, TSX-V and CSE
issuer (CSE symbols with ':CNX'), the figure TMX publishes from the
issuer's own filings. That is the authority for the 370 Canadian listings.
Yahoo is the source only for ASX and US names, which TMX does not quote.
TMX is symbol-keyed and misses a renamed issuer under its old symbol; the
insider feed's `symbol_override` is honoured here too. TMX Money's terms
are non-commercial, as for the insider feed (docs/INSIDER_ACTIVITY.md).

Rules
-----
Every count is written with its source and date (`shares_outstanding_source`
/ `_as_of`). The exchange's count is applied whatever the change, because
it is the count; but a move of 2x or more is reported for a look, and a
drop that the exchange's price mirrors (shares down k-fold, price up about
k-fold against our last close) is reported as a consolidation the price
history has not caught up with, to be restated with
`adjust_price_history`. The index protects itself separately: it snapshots
counts at each review and flags a 2x move against its snapshot until the
admin page accepts it.

Weekly on Saturday morning (`refresh_share_counts_task`, default queue):
~370 small JSON requests. Dry run and one-company runs via
`manage.py refresh_share_counts`.
"""

import logging
import time
from decimal import Decimal
from typing import Dict, List, Optional

import requests
from celery import shared_task
from django.db import transaction

from core.trading_calendar import today_et
from mcp_servers.tmx_insider_client import (TMX_EXCHANGES, TMXInsiderError, fetch_share_count,
                                            tmx_symbol_candidates)

from .tasks import log_task_failure

logger = logging.getLogger(__name__)

SOURCE_TMX = 'tmx'
SOURCE_YAHOO = 'yahoo'
LARGE_CHANGE = Decimal('2')        # a change this big (either way) is reported
CONSOLIDATION_TOLERANCE = Decimal('1.5')   # price ratio within this factor of the share ratio
REQUEST_DELAY_S = 0.3
MAX_CONSECUTIVE_ERRORS = 5         # an outage, not five unlucky companies

FLAGGED_KINDS = ('consolidation', 'large_drop', 'large_rise')


def listed_companies(company_ids: Optional[List[int]] = None):
    from .models import Company
    qs = (Company.objects
          .filter(is_active=True, is_deleted=False, status__in=['public', 'public_cpc'])
          .exclude(ticker_symbol='')
          .order_by('id'))
    if company_ids:
        qs = qs.filter(id__in=company_ids)
    return qs


def tmx_symbols_for(company) -> List[str]:
    """The insider feed's override first, else the client's candidates."""
    from .models import InsiderCoverageState
    override = (InsiderCoverageState.objects.filter(company=company)
                .values_list('symbol_override', flat=True).first() or '')
    if override:
        return [override]
    return tmx_symbol_candidates(company.ticker_symbol, company.exchange)


def observe(company, session, yahoo) -> Optional[Dict]:
    """
    The exchange's current count for a company, or None when no source
    has it. Raises TMXInsiderError on a TMX transport problem.
    """
    if company.exchange in TMX_EXCHANGES:
        for symbol in tmx_symbols_for(company):
            q = fetch_share_count(symbol, session=session)
            if q:
                return {'shares': q['shares'], 'price': q['price'], 'name': q['name'],
                        'symbol': q['symbol'], 'source': SOURCE_TMX}
        return None
    from mcp_servers.yahoo_quotes import yahoo_symbol
    symbol = yahoo_symbol(company.ticker_symbol, company.exchange)
    if not symbol or yahoo is None:
        return None
    data = yahoo.quote(symbol)
    if not data or not data[0]:
        return None
    shares, _, _, price = data
    return {'shares': int(shares), 'price': Decimal(str(price)) if price else None,
            'name': '', 'symbol': symbol, 'source': SOURCE_YAHOO}


def classify(old: Optional[int], new: int, exchange_price, last_close) -> tuple:
    """(kind, note) for a count moving from `old` to `new`."""
    if not old:
        return 'filled', ''
    if old == new:
        return 'unchanged', ''
    ratio = Decimal(new) / Decimal(old)
    if ratio <= 1 / LARGE_CHANGE:
        k = Decimal(old) / Decimal(new)
        if exchange_price and last_close and last_close > 0:
            price_ratio = Decimal(str(exchange_price)) / Decimal(str(last_close))
            if k / CONSOLIDATION_TOLERANCE <= price_ratio <= k * CONSOLIDATION_TOLERANCE:
                return 'consolidation', (
                    f"{k:.1f}:1 consolidation the feed has not caught up with: exchange price "
                    f"{exchange_price} vs our last close {last_close}; restate with adjust_price_history")
        return 'large_drop', f"{k:.1f}x fewer shares than on file"
    if ratio >= LARGE_CHANGE:
        return 'large_rise', f"{ratio:.1f}x more shares than on file"
    return 'updated', f"{(ratio - 1) * 100:+.1f}%"


def refresh_share_counts(company_ids: Optional[List[int]] = None, apply: bool = False,
                         delay: float = REQUEST_DELAY_S, session=None, log=None) -> Dict:
    """
    Check every listed company's count against the exchange; write the
    changes when `apply`. Returns the report: counts per outcome and one
    line per company that changed, was flagged, or could not be read.
    """
    from .models import StockPrice
    log = log or (lambda s: None)
    session = session or requests.Session()
    yahoo = None
    today = today_et()
    report = {'checked': 0, 'unchanged': 0, 'updated': 0, 'filled': 0, 'flagged': 0, 'held': 0,
              'no_data': [], 'errors': [], 'changes': [], 'applied': apply, 'stopped': ''}
    consecutive_errors = 0

    for company in listed_companies(company_ids):
        report['checked'] += 1
        if company.exchange not in TMX_EXCHANGES and yahoo is None:
            from mcp_servers.yahoo_quotes import YahooQuoteClient
            yahoo = YahooQuoteClient(log=log)
        try:
            obs = observe(company, session, yahoo)
            consecutive_errors = 0
        except TMXInsiderError as exc:
            consecutive_errors += 1
            report['errors'].append(f"{company.ticker_symbol}: {exc}")
            log(f"  {company.ticker_symbol}: error {exc}")
            if consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                report['stopped'] = f"{consecutive_errors} TMX errors in a row; stopped at {company.ticker_symbol}"
                log(report['stopped'])
                break
            time.sleep(delay)
            continue
        time.sleep(delay)
        if obs is None:
            report['no_data'].append(f"{company.ticker_symbol} ({company.exchange})")
            continue

        old = company.shares_outstanding
        new = obs['shares']
        last_close = (StockPrice.objects.filter(company=company).order_by('-date')
                      .values_list('close_price', flat=True).first())
        kind, note = classify(old, new, obs['price'], last_close)
        if kind != 'unchanged' and admin_count_holds(company, today):
            # A count someone set by hand recently outranks the exchange's
            # for a while: TMX lagged Strikepoint's receipt conversion by
            # more than a week (7.2M against the real 102.2M), and the
            # refresh would have undone the correction every Saturday.
            kind, note = 'held', (f"admin count of {company.shares_outstanding_as_of} kept; "
                                  f"the exchange says {new:,} ({note})")
        if kind in FLAGGED_KINDS:
            report['flagged'] += 1
        else:
            report[kind] += 1
        if kind != 'unchanged':
            change = {'company_id': company.id, 'ticker': company.ticker_symbol,
                      'exchange': company.exchange, 'name': company.name, 'old': old, 'new': new,
                      'kind': kind, 'note': note, 'source': obs['source'], 'symbol': obs['symbol']}
            report['changes'].append(change)
            log(f"  {company.ticker_symbol:6} {kind:13} {old} -> {new} {note}")

        if apply and kind != 'held':
            fields = ['shares_outstanding_source', 'shares_outstanding_as_of']
            company.shares_outstanding_source = obs['source']
            company.shares_outstanding_as_of = today
            if kind != 'unchanged':
                company.shares_outstanding = new
                fields.append('shares_outstanding')
            with transaction.atomic():
                company.save(update_fields=fields)
    return report


ADMIN_HOLD_DAYS = 30


def admin_count_holds(company, today) -> bool:
    """A count set by hand in the last ADMIN_HOLD_DAYS is kept over the
    exchange's; after that the exchange's figure resumes."""
    return (company.shares_outstanding_source == 'admin'
            and company.shares_outstanding_as_of is not None
            and (today - company.shares_outstanding_as_of).days < ADMIN_HOLD_DAYS)


def format_report(report: Dict) -> str:
    lines = [
        f"Share counts checked against the exchange: {report['checked']} companies, "
        f"{report['unchanged']} unchanged, {report['updated']} updated, {report['filled']} filled, "
        f"{report['flagged']} flagged, {report['held']} held (admin count kept), "
        f"{len(report['no_data'])} without data, {len(report['errors'])} errors"
        + ("" if report['applied'] else " (dry run, nothing written)"),
    ]
    flagged = [c for c in report['changes'] if c['kind'] in FLAGGED_KINDS]
    if flagged:
        lines.append("\nNeeds a look (the exchange's count is on file; the note says why it stands out):")
        for c in flagged:
            lines.append(f"  {c['name']} ({c['exchange'].upper()}:{c['ticker']}, id {c['company_id']}): "
                         f"{c['old']:,} -> {c['new']:,}; {c['kind']}: {c['note']}")
    plain = [c for c in report['changes'] if c['kind'] not in FLAGGED_KINDS]
    if plain:
        lines.append("\nUpdated:")
        for c in plain:
            old = f"{c['old']:,}" if c['old'] else "none"
            lines.append(f"  {c['ticker']:6} {old} -> {c['new']:,} {c['note']}")
    if report['no_data']:
        lines.append("\nNo count from any source: " + ", ".join(report['no_data']))
    if report['errors']:
        lines.append("\nErrors: " + "; ".join(report['errors'][:20]))
    if report['stopped']:
        lines.append("\n" + report['stopped'])
    return "\n".join(lines)


@shared_task(bind=True, time_limit=1800, soft_time_limit=1700, on_failure=log_task_failure)
def refresh_share_counts_task(self, company_ids=None, dry_run=False):
    """Weekly: every listed company's count from the exchange; a mail when
    anything changed or stands out."""
    from mcp_servers.stock_price_scraper import _email_admin
    report = refresh_share_counts(company_ids=company_ids, apply=not dry_run, log=logger.info)
    text = format_report(report)
    logger.info(text)
    emailed = False
    if not dry_run and (report['changes'] or report['errors'] or report['stopped']):
        emailed = _email_admin(
            f"Share counts: {report['updated'] + report['filled']} updated, {report['flagged']} flagged", text)
    return {'checked': report['checked'], 'updated': report['updated'], 'filled': report['filled'],
            'flagged': report['flagged'], 'no_data': len(report['no_data']),
            'errors': len(report['errors']), 'emailed': emailed, 'stopped': report['stopped']}
