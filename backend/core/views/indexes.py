"""
JMI market indexes (core/index_calc.py, core/models/indexes.py).

Public (cached 10 minutes):
  GET /api/indexes/                         the five indexes: latest level, changes, members
  GET /api/indexes/<code>/history/          levels for the chart (?days=365, ?overlay=1 adds the metal)
  GET /api/indexes/<code>/constituents/     the current basket with weights
  GET /api/indexes/<code>/events/           reconstitutions, deletions, restatements
  GET /api/companies/<id>/benchmark/        the company's return against its index

Superuser:
  GET  /api/admin/indexes/review/           flagged share counts and companies no sub-index can take
  POST /api/admin/indexes/review/           {company_id, index_commodity}: the override
"""

import logging
from datetime import date, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from ..index_calc import (
    basket_on, benchmark, build_candidates, closes_as_of, composition, ensure_definitions,
    incumbents_by_index, level_on_or_before, propose, screen,
)
from ..models import Company, IndexDefinition, IndexEvent, IndexValue, MetalPrice, Project, StockPrice

logger = logging.getLogger(__name__)

CACHE_TTL = 600
PUBLIC_EVENT_KINDS = ('base', 'reconstitution', 'deletion', 'restatement', 'share_change')
HISTORY_MAX_DAYS = 3660


def _superuser(request):
    if not request.user.is_superuser:
        return Response({'error': 'Superuser only'}, status=status.HTTP_403_FORBIDDEN)
    return None


def _pct(a, b):
    """a / b - 1 as a float, or None."""
    if a is None or b is None or not b:
        return None
    return float(Decimal(a) / Decimal(b) - 1)


def _index_or_404(code: str) -> IndexDefinition:
    return get_object_or_404(IndexDefinition, code=code)


def _summary(idx: IndexDefinition) -> dict:
    latest = IndexValue.objects.filter(index=idx).order_by('-date').first()
    out = {
        'code': idx.code, 'name': idx.name, 'commodity': idx.commodity,
        'cap_weight': float(idx.cap_weight), 'base_date': idx.base_date.isoformat(),
        'base_value': float(idx.base_value), 'live_from': idx.live_from.isoformat() if idx.live_from else None,
        'metal_symbol': idx.metal_symbol, 'is_published': idx.is_published,
        'latest': None,
    }
    if latest is None:
        return out
    prev = IndexValue.objects.filter(index=idx, date__lt=latest.date).order_by('-date').first()
    month = level_on_or_before(idx, latest.date - timedelta(days=30))
    members = basket_on(idx, latest.date).count()
    out['latest'] = {
        'date': latest.date.isoformat(), 'level': float(latest.level), 'status': latest.status,
        'note': latest.note, 'day_change': _pct(latest.level, prev.level if prev else None),
        'month_change': _pct(latest.level, month.level if month else None),
        'since_base': _pct(latest.level, idx.base_value),
        'members': members, 'fresh_weight': float(latest.fresh_weight), 'carried': latest.carried,
        'reconstructed': idx.live_from is None or latest.date < idx.live_from,
        'small_sample': (not idx.is_master) and members < idx.equal_weight_below,
        'weighting': 'equal' if (not idx.is_master and members < idx.equal_weight_below) else 'cap',
    }
    return out


@api_view(['GET'])
@permission_classes([AllowAny])
def indexes_list(request):
    key = 'indexes:list'
    data = cache.get(key)
    if data is None:
        data = {'indexes': [_summary(d) for d in ensure_definitions()]}
        cache.set(key, data, CACHE_TTL)
    return Response(data)


@api_view(['GET'])
@permission_classes([AllowAny])
def index_history(request, code):
    idx = _index_or_404(code)
    try:
        days = min(max(int(request.query_params.get('days', 365)), 7), HISTORY_MAX_DAYS)
    except (TypeError, ValueError):
        days = 365
    overlay = request.query_params.get('overlay') in ('1', 'true')
    key = f'indexes:history:{code}:{days}:{int(overlay)}'
    data = cache.get(key)
    if data is None:
        since = date.today() - timedelta(days=days)
        values = (IndexValue.objects.filter(index=idx, date__gte=since).order_by('date')
                  .values_list('date', 'level', 'status'))
        data = {
            'code': idx.code, 'name': idx.name, 'base_date': idx.base_date.isoformat(),
            'base_value': float(idx.base_value),
            'live_from': idx.live_from.isoformat() if idx.live_from else None,
            'values': [{'date': d.isoformat(), 'level': float(lv), 'status': st} for d, lv, st in values],
            'events': [
                {'date': e.date.isoformat(), 'kind': e.kind}
                for e in IndexEvent.objects.filter(index=idx, date__gte=since,
                                                   kind__in=('base', 'reconstitution')).order_by('date')
            ],
            'metal': None,
        }
        if overlay and idx.metal_symbol:
            rows = MetalPrice.get_daily_series(idx.metal_symbol, days)
            data['metal'] = {
                'symbol': idx.metal_symbol, 'name': dict(MetalPrice.METAL_CHOICES).get(idx.metal_symbol, ''),
                'unit': rows[-1].unit if rows else '',
                'values': [{'date': r.day.isoformat(), 'price': float(r.mid_price)} for r in rows],
            }
        cache.set(key, data, CACHE_TTL)
    return Response(data)


@api_view(['GET'])
@permission_classes([AllowAny])
def index_constituents(request, code):
    idx = _index_or_404(code)
    key = f'indexes:constituents:{code}'
    data = cache.get(key)
    if data is None:
        latest = IndexValue.objects.filter(index=idx).order_by('-date').first()
        as_of = latest.date if latest else date.today()
        rows = list(basket_on(idx, as_of))
        ids = [r.company_id for r in rows]
        closes = closes_as_of(ids, as_of)
        changes = dict(StockPrice.objects.filter(company_id__in=ids, date=as_of)
                       .values_list('company_id', 'change_percent'))
        items = []
        total = Decimal(0)
        for r in rows:
            p = closes.get(r.company_id, (None, None, ''))[0]
            if p is None:
                continue
            mv = Decimal(p) * r.shares * Decimal(r.cap_factor)
            total += mv
            items.append((r, Decimal(p), closes[r.company_id][1], mv))
        out = []
        for r, p, pd, mv in items:
            c = r.company
            out.append({
                'company_id': c.id, 'name': c.name, 'ticker': c.ticker_symbol, 'exchange': c.exchange,
                'path': c.profile_path, 'commodity': r.commodity,
                'weight': float(mv / total) if total else 0.0,
                'price': float(p), 'price_date': pd.isoformat(),
                'change_percent': float(changes[r.company_id]) if r.company_id in changes else None,
                'market_cap': float(p * r.shares), 'capped': Decimal(r.cap_factor) < 1,
                'member_since': r.effective_from.isoformat(),
            })
        out.sort(key=lambda x: x['weight'], reverse=True)
        data = {'code': idx.code, 'name': idx.name, 'as_of': as_of.isoformat(), 'count': len(out),
                'weighting': 'equal' if (not idx.is_master and len(out) < idx.equal_weight_below) else 'cap',
                'cap_weight': float(idx.cap_weight), 'constituents': out}
        cache.set(key, data, CACHE_TTL)
    return Response(data)


@api_view(['GET'])
@permission_classes([AllowAny])
def index_composition(request, code):
    idx = _index_or_404(code)
    key = f'indexes:composition:{code}'
    data = cache.get(key)
    if data is None:
        latest = IndexValue.objects.filter(index=idx).order_by('-date').first()
        as_of = latest.date if latest else date.today()
        data = {'code': idx.code, 'name': idx.name, **composition(idx, as_of)}
        cache.set(key, data, CACHE_TTL)
    return Response(data)


def _public_detail(e: IndexEvent) -> dict:
    d = e.detail or {}
    if e.kind in ('reconstitution', 'base'):
        return {k: d.get(k) for k in ('members', 'weighting', 'too_small', 'adds', 'drops',
                                      'effective_date', 'reference_date') if k in d}
    if e.kind == 'deletion':
        return {'removed': d.get('removed', [])}
    if e.kind == 'share_change':
        return {k: d.get(k) for k in ('name', 'marker', 'shares_before', 'shares_after') if k in d}
    return d


@api_view(['GET'])
@permission_classes([AllowAny])
def index_events(request, code):
    idx = _index_or_404(code)
    key = f'indexes:events:{code}'
    data = cache.get(key)
    if data is None:
        events = IndexEvent.objects.filter(index=idx, kind__in=PUBLIC_EVENT_KINDS).order_by('-date', '-id')[:50]
        data = {'code': idx.code, 'events': [
            {'date': e.date.isoformat(), 'kind': e.kind, 'level': float(e.level) if e.level is not None else None,
             'detail': _public_detail(e)} for e in events
        ]}
        cache.set(key, data, CACHE_TTL)
    return Response(data)


@api_view(['GET'])
@permission_classes([AllowAny])
def company_benchmark(request, company_id):
    company = get_object_or_404(Company, pk=company_id, is_deleted=False)
    key = f'indexes:benchmark:{company_id}'
    data = cache.get(key)
    if data is None:
        data = {'benchmark': benchmark(company)}
        cache.set(key, data, CACHE_TTL)
    return Response(data)


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def admin_index_review(request):
    denied = _superuser(request)
    if denied:
        return denied
    if request.method == 'POST':
        try:
            company = Company.objects.get(pk=int(request.data.get('company_id')), is_deleted=False)
        except (Company.DoesNotExist, TypeError, ValueError):
            return Response({'error': 'company_id'}, status=status.HTTP_400_BAD_REQUEST)
        commodity = (request.data.get('index_commodity') or '').strip().lower()
        if commodity and commodity not in dict(Project.COMMODITY_TYPES):
            return Response({'error': f'unknown commodity {commodity}'}, status=status.HTTP_400_BAD_REQUEST)
        company.index_commodity = commodity
        company.save(update_fields=['index_commodity', 'updated_at'])
        cache.delete_pattern('indexes:*') if hasattr(cache, 'delete_pattern') else None
        return Response({'company_id': company.id, 'index_commodity': commodity})

    today = date.today()
    defs = ensure_definitions()
    cands = build_candidates(today, incumbents_by_index(today, defs).get(defs[0].code, set()))
    for c in cands:
        screen(c, today)
    flagged = [{'company_id': c.company_id, 'name': c.name, 'ticker': c.ticker, 'exchange': c.exchange,
                'shares': c.shares, 'price': float(c.price) if c.price is not None else None,
                'flags': c.flags} for c in cands if c.flags]
    unassigned = [{'company_id': c.company_id, 'name': c.name, 'ticker': c.ticker,
                   'commodity_how': c.commodity_how, 'cap': float(c.cap) if c.cap else None}
                  for c in cands if c.eligible and not c.commodity]
    reasons = {}
    for c in cands:
        if not c.eligible:
            reasons[c.reason] = reasons.get(c.reason, 0) + 1
    overrides = [{'company_id': c.id, 'name': c.name, 'index_commodity': c.index_commodity}
                 for c in Company.objects.filter(is_deleted=False).exclude(index_commodity='').order_by('name')]
    # What the next review would do with today's data: the same proposal
    # the second-Friday task stores, computed live.
    proposal = {}
    for p_code, p in propose(today, incumbents_by_index(today, defs), defs).items():
        proposal[p_code] = {
            'name': p.index.name, 'members': len(p.members), 'weighting': p.weighting,
            'too_small': p.too_small,
            'adds': [{'company_id': a['company_id'], 'name': a['name'], 'ticker': a['ticker'],
                      'weight': float(a['weight'])} for a in p.adds],
            'drops': p.drops, 'commodity_changes': p.commodity_changes,
        }
    latest = {d.code: IndexValue.objects.filter(index=d).order_by('-date').first() for d in defs}
    return Response({
        'as_of': today.isoformat(), 'universe': len(cands), 'eligible': sum(1 for c in cands if c.eligible),
        'ineligible_by_reason': reasons, 'flagged_share_counts': flagged, 'unassigned': unassigned,
        'overrides': overrides, 'commodities': [k for k, _ in Project.COMMODITY_TYPES],
        'proposal': proposal,
        'latest': {code: ({'date': v.date.isoformat(), 'level': float(v.level), 'status': v.status,
                           'note': v.note, 'members': v.constituents, 'fresh_weight': float(v.fresh_weight),
                           'carried': v.carried, 'held': v.held_names} if v else None)
                   for code, v in latest.items()},
        'definitions': [{'code': d.code, 'live_from': d.live_from.isoformat() if d.live_from else None,
                         'is_published': d.is_published} for d in defs],
    })
