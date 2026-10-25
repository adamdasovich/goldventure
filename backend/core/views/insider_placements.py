"""
Insider Placement Tracker: which rounds insiders took up, and how much.

  GET /api/tools/insider-placements/?days=365&exchange=tsxv&min_share=0.1&company_id=12&limit=100

For every financing announced inside the window, the placement filings
(an insider — director, officer or 10% holder — acquiring equity under a
prospectus, a prospectus exemption or privately) matched to that round by
company, date window and price. Rows with no take-up are omitted unless
`include_empty=1`. Prospector tool: rows past the preview are stubbed to
the company identity.
"""

from datetime import timedelta
from statistics import median

from django.core.cache import cache
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from core.entitlements import tier_gated
from core.insider_signals import participation_by_financing, participation_json, to_float
from core.models import Financing

from .query_params import int_param

MAX_DAYS = 730
MAX_LIMIT = 200


@api_view(['GET'])
@permission_classes([AllowAny])
@tier_gated(stub=('rounds',))
def insider_placements(request):
    params = request.query_params
    days = int_param(params, 'days', 365, 30, MAX_DAYS)
    limit = int_param(params, 'limit', 100, 1, MAX_LIMIT)
    exchange = (params.get('exchange') or '').strip().lower()
    company_id = int_param(params, 'company_id')
    include_empty = params.get('include_empty') == '1'
    try:
        min_share = max(0.0, min(float(params.get('min_share') or 0), 1.0))
    except ValueError:
        min_share = 0.0
    # One computation per filter combination every 15 minutes; the tier gate
    # redacts a copy of the cached payload, never the cached object. Keyed on
    # the parsed parameters (2026-10-24), not the raw query string.
    cache_key = (
        f"insider_placements_{days}_{limit}_{exchange[:10]}_{company_id or ''}"
        f"_{int(include_empty)}_{min_share}"
    )
    cached = cache.get(cache_key)
    if cached is not None:
        return Response(cached)

    today = timezone.localdate()
    qs = (Financing.objects
          .filter(is_deleted=False, company__is_active=True, company__is_deleted=False,
                  announced_date__gte=today - timedelta(days=days), announced_date__lte=today)
          .select_related('company')
          .order_by('-announced_date'))
    if exchange:
        qs = qs.filter(company__exchange=exchange)
    if company_id:
        qs = qs.filter(company_id=company_id)
    financings = list(qs)
    participation = participation_by_financing(financings)

    rows = []
    for fin in financings:
        p = participation_json(participation.get(fin.id))
        if not p and not include_empty:
            continue
        # An unknown round size cannot fail a share threshold; only a known
        # share below it does.
        if p and min_share and p['share_of_round'] is not None and p['share_of_round'] < min_share:
            continue
        rows.append({
            'financing_id': fin.id,
            'company_id': fin.company_id,
            'company_name': fin.company.name,
            'company_slug': fin.company.slug,
            'ticker': fin.company.ticker_symbol,
            'exchange': fin.company.exchange,
            'financing_type': fin.financing_type,
            'financing_type_display': fin.get_financing_type_display(),
            'status': fin.status,
            'is_closed': fin.is_closed,
            'announced_date': fin.announced_date.isoformat(),
            'closing_date': fin.closing_date.isoformat() if fin.closing_date else None,
            'amount': to_float(fin.amount_raised_usd),
            'price_per_share': to_float(fin.price_per_share),
            'insider_participation': p,
        })
    rows.sort(key=lambda r: ((r['insider_participation'] or {}).get('value') or 0), reverse=True)

    with_takeup = [r for r in rows if r['insider_participation']]
    shares = [r['insider_participation']['share_of_round'] for r in with_takeup
              if r['insider_participation']['share_of_round'] is not None]
    summary = {
        'rounds_checked': len(financings),
        'rounds_with_take_up': len(with_takeup),
        'total_insider_value': round(sum(r['insider_participation']['value'] or 0 for r in with_takeup), 2),
        'median_share_of_round': round(median(shares), 3) if shares else None,
        'rounds_majority_insider': sum(1 for s in shares if s >= 0.5),
        'window_days': days,
    }
    data = {
        'summary': summary,
        'rounds': rows[:limit],
        'rounds_truncated': max(0, len(rows) - limit),
        'method': {
            'match': 'placement filings for the company dated from 7 days before the announcement to '
                     '45 days after the closing (capped at ~6 months), priced within 15% of the round '
                     'when both prices are known',
            'currency': 'CAD; filings in other currencies counted, not summed',
            'source': 'SEDI filings as published by TMX Money',
        },
    }
    cache.set(cache_key, data, 900)
    return Response(data)
