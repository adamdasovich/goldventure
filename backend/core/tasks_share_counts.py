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
`adjust_price_history`. Three guards:

- The issuer's name must agree with ours. The symbol candidates fall
  through to the other venue's spelling, so a reassigned symbol would
  otherwise return another issuer's count; a mismatch is reported and
  nothing is written.
- A count set by hand in the last ADMIN_HOLD_DAYS (source 'admin', which
  the Django admin stamps on an edit) outranks the exchange's: TMX lagged
  Strikepoint's receipt conversion by more than a week (7.2M against the
  real 102.2M), and the refresh would have undone the correction every
  Saturday. A held count keeps its provenance too.
- Five TMX errors in a row, or the task's soft time limit, end the run
  with the report so far; one run at a time (a cache lock, as the insider
  fetch has).

The index protects itself separately: it snapshots counts at each review
and flags a 2x move against its snapshot until the admin page accepts it.

Weekly on Saturday morning (`refresh_share_counts_task`, default queue):
~370 small JSON requests. Dry run and one-company runs via
`manage.py refresh_share_counts`.
"""

import logging
import re
import time
import unicodedata
from decimal import Decimal
from typing import Dict, List, Optional

import requests
from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.core.cache import cache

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
ADMIN_HOLD_DAYS = 30
LOCK_KEY = 'share-count-refresh-lock'
LOCK_TTL = 3600

FLAGGED_KINDS = ('consolidation', 'large_drop', 'large_rise')

# Corporate suffixes, and words that say nothing about which issuer a name
# belongs to. (Single letters never reach here: _name_tokens drops them.)
_SUFFIXES = {'inc', 'corp', 'corporation', 'ltd', 'limited', 'co', 'company', 'com', 'cl', 'class', 'sv', 'nv'}
_GENERIC = _SUFFIXES | {
    'the', 'group', 'holdings', 'international', 'mining', 'mines', 'minerals', 'metals', 'metal',
    'resources', 'resource', 'exploration', 'explorations', 'gold', 'silver', 'copper', 'lithium',
    'uranium', 'nickel', 'energy', 'ventures', 'capital',
}
_PREFIX_MIN = 5     # 'strike' / 'strikepoint' agree; 'west' / 'western' do not


# Letters NFKD cannot decompose, spelled as the exchange spells them.
_TRANSLITERATE = str.maketrans({'ø': 'o', 'Ø': 'O', 'æ': 'ae', 'Æ': 'AE', 'œ': 'oe', 'Œ': 'OE',
                                'ł': 'l', 'Ł': 'L', 'ß': 'ss', 'đ': 'd', 'Đ': 'D', 'þ': 'th', 'Þ': 'TH'})
_JOINED = re.compile(r'(?<=[A-Za-z0-9])[-&.](?=[A-Za-z0-9])')


def _name_tokens(name: str) -> List[str]:
    # Accents folded ('Awalé' is 'Awale' on the exchange). A joined word
    # yields both spellings: 'Q-Gold' is the distinctive 'qgold' (not a
    # dropped 'q' and a generic 'gold'), and 'Gold-Bull' still shares
    # 'bull' with 'Gold Bull Resources'.
    folded = unicodedata.normalize('NFKD', (name or '').translate(_TRANSLITERATE))
    folded = folded.encode('ascii', 'ignore').decode().lower()
    split = re.findall(r'[a-z0-9]+', folded)
    glued = re.findall(r'[a-z0-9]+', _JOINED.sub('', folded))
    out = [t for t in glued if t not in split] + split
    return [t for t in out if len(t) >= 2]


def names_agree(ours: str, theirs: str) -> bool:
    """
    Whether the exchange's issuer name is the same company as ours. True on
    a shared distinctive word ('strikepoint', 'bunker') or one that is a
    prefix of the other's, five letters or more ('strike' / 'strikepoint');
    when nothing distinctive is left on either side, the shorter name must
    be the start of the longer, word for word, once the corporate suffixes
    are dropped ('Metals Group' / 'Metals Group Inc', 'Q-Gold' / 'Q-Gold
    Resources Ltd.', but not 'Gold Resources' / 'Gold Mining'). An empty
    name from the exchange cannot be judged and passes.
    """
    a, b = _name_tokens(ours), _name_tokens(theirs)
    if not a or not b:
        return True
    da = [t for t in a if t not in _GENERIC]
    db = [t for t in b if t not in _GENERIC]
    if da and db:
        if set(da) & set(db):
            return True
        return any((x.startswith(y) or y.startswith(x)) and min(len(x), len(y)) >= _PREFIX_MIN
                   for x in da for y in db)
    sa = [t for t in a if t not in _SUFFIXES]
    sb = [t for t in b if t not in _SUFFIXES]
    short, long_ = (sa, sb) if len(sa) <= len(sb) else (sb, sa)
    return bool(short) and long_[:len(short)] == short


def company_names(company) -> List[str]:
    """The names a company is known by here: display, legal, and former
    (one per line). Eastplats is 'Eastern Platinum Limited' on the
    exchange; a renamed issuer keeps its old name in former_names."""
    names = [company.name, getattr(company, 'legal_name', '') or '']
    names += (getattr(company, 'former_names', '') or '').splitlines()
    return [n.strip() for n in names if n and n.strip()]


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
    has it. A TMX answer whose issuer name does not match ours comes back
    with 'mismatch' set and no count. Raises TMXInsiderError on a TMX
    transport problem.
    """
    if company.exchange in TMX_EXCHANGES:
        for symbol in tmx_symbols_for(company):
            q = fetch_share_count(symbol, session=session)
            if not q:
                continue
            if not any(names_agree(ours, q['name']) for ours in company_names(company)):
                return {'mismatch': True, 'name': q['name'], 'symbol': q['symbol'],
                        'shares': q['shares'], 'source': SOURCE_TMX}
            return {'shares': q['shares'], 'price': q['price'], 'name': q['name'],
                    'symbol': q['symbol'], 'source': SOURCE_TMX}
        return None
    from mcp_servers.yahoo_quotes import yahoo_symbol
    symbol = yahoo_symbol(company.ticker_symbol, company.exchange)
    if not symbol or yahoo is None:
        return None
    data = yahoo.quote(symbol, want_mcap=False)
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


def admin_count_holds(company, today) -> bool:
    """A count set by hand in the last ADMIN_HOLD_DAYS is kept over the
    exchange's; after that the exchange's figure resumes."""
    return (company.shares_outstanding_source == 'admin'
            and company.shares_outstanding_as_of is not None
            and (today - company.shares_outstanding_as_of).days < ADMIN_HOLD_DAYS)


def _empty_report(apply: bool) -> Dict:
    return {'checked': 0, 'unchanged': 0, 'updated': 0, 'filled': 0, 'flagged': 0, 'held': 0,
            'mismatch': [], 'no_data': [], 'errors': [], 'changes': [], 'filing_disagrees': [], 'price_jumps': [],
            'applied': apply, 'stopped': '', 'locked': False}


def refresh_share_counts(company_ids: Optional[List[int]] = None, apply: bool = False,
                         delay: float = REQUEST_DELAY_S, session=None, log=None) -> Dict:
    """
    Check every listed company's count against the exchange; write the
    changes when `apply`. Returns the report: counts per outcome and one
    line per company that changed, was flagged, held, mismatched, or could
    not be read. A second run while one holds the lock returns at once
    with 'locked' set.
    """
    log = log or (lambda s: None)
    report = _empty_report(apply)
    if not cache.add(LOCK_KEY, 'running', LOCK_TTL):
        report['locked'] = True
        report['stopped'] = 'another share-count refresh is running'
        log(report['stopped'])
        return report
    try:
        _walk(report, company_ids, apply, delay, session or requests.Session(), log)
    except SoftTimeLimitExceeded:
        report['stopped'] = f"time limit reached after {report['checked']} companies"
        log(report['stopped'])
    else:
        # The issuer's own filing against the count now on file (the
        # exchange's, after the writes above): reads only, reported. Its
        # own guard, so an overrun here is not reported as a cut walk.
        try:
            from .share_count_filings import filing_disagreements
            report['filing_disagrees'] = filing_disagreements(listed_companies(company_ids))
            for d in report['filing_disagrees']:
                log(f"  {d['ticker']:6} filing says {d['filing']:,} vs {d['ours']:,} on file ({d['ratio']:.2f}x)")
            # Closes that stepped 5x in a day: a consolidation nobody
            # restated, found until 2026-11-23 only by reading the answers
            # that quoted the move (core/price_jumps.py).
            from .price_jumps import format_jump, unrestated_jumps
            report['price_jumps'] = unrestated_jumps(listed_companies(company_ids))
            for j in report['price_jumps']:
                log("  jump: " + format_jump(j))
        except SoftTimeLimitExceeded:
            report['stopped'] = ("time limit reached during the filings cross-check; the refresh itself "
                                 f"completed ({report['checked']} companies)")
            log(report['stopped'])
    finally:
        cache.delete(LOCK_KEY)
    return report


def _walk(report: Dict, company_ids, apply: bool, delay: float, session, log) -> None:
    from .models import StockPrice
    yahoo = None
    today = today_et()
    consecutive_errors = 0

    for company in listed_companies(company_ids):
        report['checked'] += 1
        if company.exchange not in TMX_EXCHANGES and yahoo is None:
            from mcp_servers.yahoo_quotes import YahooQuoteClient
            yahoo = YahooQuoteClient(log=log)
        try:
            obs = observe(company, session, yahoo)
            consecutive_errors = 0
        except SoftTimeLimitExceeded:
            raise
        except Exception as exc:
            # A transport problem, or an answer shaped in a way the parser
            # did not expect: the company is reported, the run goes on.
            consecutive_errors += 1
            report['errors'].append(f"{company.ticker_symbol}: {exc}")
            log(f"  {company.ticker_symbol}: error {exc}")
            if isinstance(exc, TMXInsiderError) and consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                report['stopped'] = f"{consecutive_errors} TMX errors in a row; stopped at {company.ticker_symbol}"
                log(report['stopped'])
                break
            time.sleep(delay)
            continue
        time.sleep(delay)
        if obs is None:
            report['no_data'].append(f"{company.ticker_symbol} ({company.exchange})")
            continue
        if obs.get('mismatch'):
            line = (f"{company.ticker_symbol} ({company.exchange}): {obs['symbol']} is "
                    f"'{obs['name']}' on the exchange, not '{company.name}'; nothing written")
            report['mismatch'].append(line)
            log(f"  {line}")
            continue

        old = company.shares_outstanding
        new = obs['shares']
        held = admin_count_holds(company, today)
        if held and old == new:
            # The hand-set count is confirmed; its provenance stays 'admin'.
            report['unchanged'] += 1
            continue
        last_close = (StockPrice.objects.filter(company=company).order_by('-date')
                      .values_list('close_price', flat=True).first())
        kind, note = classify(old, new, obs['price'], last_close)
        if held:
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
            company.save(update_fields=fields)


def format_report(report: Dict) -> str:
    if report.get('locked'):
        return report['stopped']
    lines = [
        f"Share counts checked against the exchange: {report['checked']} companies, "
        f"{report['unchanged']} unchanged, {report['updated']} updated, {report['filled']} filled, "
        f"{report['flagged']} flagged, {report['held']} held (admin count kept), "
        f"{len(report['mismatch'])} name mismatches, {len(report['no_data'])} without data, "
        f"{len(report['errors'])} errors"
        + ("" if report['applied'] else " (dry run, nothing written)"),
    ]
    flagged = [c for c in report['changes'] if c['kind'] in FLAGGED_KINDS]
    if flagged:
        lines.append("\nNeeds a look (the exchange's count is on file; the note says why it stands out):")
        for c in flagged:
            lines.append(f"  {c['name']} ({c['exchange'].upper()}:{c['ticker']}, id {c['company_id']}): "
                         f"{c['old']:,} -> {c['new']:,}; {c['kind']}: {c['note']}")
    held = [c for c in report['changes'] if c['kind'] == 'held']
    if held:
        lines.append("\nHeld (a hand-set count kept over the exchange's):")
        for c in held:
            lines.append(f"  {c['ticker']:6} {c['note']}")
    if report['mismatch']:
        lines.append("\nName mismatches (nothing written; check the symbol or set an override):")
        lines += [f"  {m}" for m in report['mismatch']]
    plain = [c for c in report['changes'] if c['kind'] not in FLAGGED_KINDS and c['kind'] != 'held']
    if plain:
        lines.append("\nUpdated:")
        for c in plain:
            old = f"{c['old']:,}" if c['old'] else "none"
            lines.append(f"  {c['ticker']:6} {old} -> {c['new']:,} {c['note']}")
    filings = report.get('filing_disagrees') or []
    if filings:
        from .share_count_filings import format_disagreement
        lines.append("\nFilings disagree with the count on file (the issuer's own MD&A; the exchange may lag it, "
                     "or the count moved since the filing):")
        for d in filings:
            lines.append("  " + format_disagreement(d))
    jumps = report.get('price_jumps') or []
    if jumps:
        from .price_jumps import format_jump
        lines.append("\nCloses that moved 5x or more in a day, last 400 days (a consolidation not restated, "
                     "or a bad print; restate with manage.py adjust_price_history, or accept on /admin/indexes):")
        for j in jumps:
            lines.append("  " + format_jump(j))
    if report['no_data']:
        lines.append("\nNo count from any source: " + ", ".join(report['no_data']))
    if report['errors']:
        lines.append("\nErrors: " + "; ".join(report['errors'][:20]))
    if report['stopped']:
        lines.append("\n" + report['stopped'])
    return "\n".join(lines)


@shared_task(bind=True, time_limit=3600, soft_time_limit=3500, on_failure=log_task_failure)
def refresh_share_counts_task(self, company_ids=None, dry_run=False):
    """Weekly: every listed company's count from the exchange; a mail when
    anything changed or stands out."""
    from mcp_servers.stock_price_scraper import _email_admin
    report = refresh_share_counts(company_ids=company_ids, apply=not dry_run, log=logger.info)
    text = format_report(report)
    logger.info(text)
    emailed = False
    noteworthy = (report['changes'] or report['mismatch'] or report['errors'] or report['stopped']
                  or report['filing_disagrees'] or report['price_jumps'])
    if not dry_run and not report['locked'] and noteworthy:
        emailed = _email_admin(
            f"Share counts: {report['updated'] + report['filled']} updated, {report['flagged']} flagged, "
            f"{len(report['mismatch'])} mismatches, {len(report['filing_disagrees'])} filings disagree, "
            f"{len(report['price_jumps'])} 5x price steps", text)
    return {'checked': report['checked'], 'updated': report['updated'], 'filled': report['filled'],
            'flagged': report['flagged'], 'held': report['held'], 'mismatch': len(report['mismatch']),
            'no_data': len(report['no_data']), 'errors': len(report['errors']), 'emailed': emailed,
            'stopped': report['stopped'], 'locked': report['locked']}
