"""
Weekly report section: insider activity.

What the platform's insiders did with their own money in the report week —
net open-market buyers and sellers, cluster buys (two or more insiders buying
within ten days), and insiders taking up placements — from SEDI filings via
TMX Money. Sits beside the financial-filings section in
core/reports/weekly_industry.py.

Everything returned is JSON-safe (floats, ISO dates) so it can live in
WeeklyIndustryReport.data_snapshot and be rendered by both the PDF template
and the web page.
"""

from datetime import date, timedelta
from typing import Any

from django.db.models import Count, Q, Sum

from core.entitlements import FREE_PREVIEW_COUNT
from core.insider_signals import (
    cluster_buys, participation_by_financing, to_float as _f, top_movers,
)
from core.models import Financing, InsiderCoverageState, InsiderFiling
from core.tasks_insiders import CAD

PLACEMENT_LOOKBACK_DAYS = 90
TOP_N = 8

# Lists the insider endpoints redact for callers below Prospector:
# insider_activity_board stubs buyers/sellers/cluster_buys, and
# insider_placements stubs its rounds.
GATED_LISTS = ('buyers', 'sellers', 'cluster_buys', 'placements')


def public_insider_view(section: dict[str, Any] | None) -> dict[str, Any] | None:
    """The insider block trimmed to what a signed-out reader may see.

    The insider endpoints keep the first FREE_PREVIEW_COUNT rows and redact
    the rest below Prospector. The weekly report is public, ISR-cached and
    indexed, so it cannot gate per reader: it publishes the free-tier slice
    to everyone. The snapshot itself keeps the full lists, so this is applied
    where the report is served and rendered, not where it is collected.

    Aggregates (buy_value, buyer_count, companies_active) are not gated on
    those endpoints and stay, so the page can say how many were withheld.
    """
    if not section:
        return section
    out = dict(section)
    for key in GATED_LISTS:
        rows = out.get(key) or []
        out[key] = rows[:FREE_PREVIEW_COUNT]
        out[f'{key}_withheld'] = max(0, len(rows) - FREE_PREVIEW_COUNT)
    return out


def _iso(d) -> str | None:
    return d.isoformat() if d else None


def _mover(m: dict) -> dict:
    return {
        'company_id': m['company_id'], 'company_name': m['company_name'],
        'slug': m['company_slug'], 'ticker': m['ticker_symbol'], 'exchange': m['exchange'],
        'buy_count': m['buy_count'], 'sell_count': m['sell_count'],
        'buy_value': _f(m['buy_value']), 'sell_value': _f(m['sell_value']),
        'net_value': _f(m['net_value']), 'insiders': m['insiders'],
    }


def get_insider_activity(week_ending: date, window_days: int = 7) -> dict[str, Any]:
    """The section's data for the week ending `week_ending` (inclusive)."""
    end = week_ending
    start = end - timedelta(days=window_days - 1)

    movers = top_movers(start, end, limit=TOP_N)

    totals = (InsiderFiling.objects.signal()
              .filter(transaction_date__gte=start, transaction_date__lte=end,
                      company__is_active=True, company__is_deleted=False)
              .order_by()
              .aggregate(
                  buy_count=Count('id', filter=Q(amount__gt=0)),
                  sell_count=Count('id', filter=Q(amount__lt=0)),
                  buy_value=Sum('market_value', filter=Q(amount__gt=0) & CAD),
                  sell_value=Sum('market_value', filter=Q(amount__lt=0) & CAD),
                  companies=Count('company_id', distinct=True),
                  insiders=Count('insider_number', distinct=True),
              ))
    buy_value = _f(totals['buy_value'] or 0)
    sell_value = _f(totals['sell_value'] or 0)

    # Clusters whose last buy falls inside the week.
    clusters = [
        {
            'company_id': c['company_id'], 'company_name': c['company_name'],
            'slug': c['company_slug'], 'ticker': c['ticker_symbol'], 'exchange': c['exchange'],
            'insiders': c['insiders'], 'filings': c['filings'], 'value': _f(c['value']),
            'first_date': _iso(c['first_date']), 'last_date': _iso(c['last_date']),
            'names': c['names'],
        }
        for c in cluster_buys(since_days=window_days, window_days=10, today=end)
        if start <= c['last_date'] <= end
    ][:TOP_N]

    # Rounds from the last three months where an insider filed a placement
    # take-up inside the week.
    recent = list(Financing.objects
                  .filter(is_deleted=False, company__is_active=True, company__is_deleted=False,
                          announced_date__gte=end - timedelta(days=PLACEMENT_LOOKBACK_DAYS),
                          announced_date__lte=end)
                  .select_related('company'))
    participation = participation_by_financing(recent)
    placements = []
    for fin in recent:
        p = participation.get(fin.id)
        if not p or not (start <= p['last_date'] <= end):
            continue
        placements.append({
            'financing_id': fin.id, 'company_id': fin.company_id, 'company_name': fin.company.name,
            'slug': fin.company.slug, 'ticker': fin.company.ticker_symbol, 'exchange': fin.company.exchange,
            'financing_type': fin.financing_type, 'announced_date': _iso(fin.announced_date),
            'amount': _f(fin.amount_raised_usd), 'insider_value': _f(p['value']),
            'insiders': p['insiders'], 'share_of_round': _f(p['share_of_round']),
        })
    placements.sort(key=lambda r: r['insider_value'] or 0, reverse=True)

    covered = (InsiderCoverageState.objects
               .filter(status='covered', company__is_active=True, company__is_deleted=False)
               .count())

    return {
        'window_start': _iso(start),
        'window_end': _iso(end),
        'buy_count': totals['buy_count'],
        'sell_count': totals['sell_count'],
        'buy_value': buy_value,
        'sell_value': sell_value,
        'net_value': buy_value - sell_value,
        'companies_active': totals['companies'],
        'insiders_active': totals['insiders'],
        'buyers': [_mover(m) for m in movers['buyers']],
        'sellers': [_mover(m) for m in movers['sellers']],
        # Totals behind the capped lists above.
        'buyer_count': movers['buyer_count'],
        'seller_count': movers['seller_count'],
        'cluster_buys': clusters,
        'placements': placements[:TOP_N],
        'coverage': {'companies_covered': covered},
    }
