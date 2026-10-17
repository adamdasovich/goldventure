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
    accept_count, accept_price, benchmark, build_candidates, bump_index_cache, cache_version,
    composition, constituents_on, ensure_definitions, incumbents_by_index, index_summary,
    next_reviews, pending_reference_date, propose, screen, today_et,
)
from ..models import IndexConstituent
from ..models import Company, IndexDefinition, IndexEvent, IndexValue, MetalPrice, Project

logger = logging.getLogger(__name__)

CACHE_TTL = 600
PUBLIC_EVENT_KINDS = ('base', 'proposal', 'reconstitution', 'deletion', 'restatement', 'share_change', 'accept',
                      'correction')
HISTORY_MAX_DAYS = 3660


def _superuser(request):
    if not request.user.is_superuser:
        return Response({'error': 'Superuser only'}, status=status.HTTP_403_FORBIDDEN)
    return None


def _published():
    return [d for d in ensure_definitions() if d.is_published]


def _index_or_404(code: str) -> IndexDefinition:
    """An index the public can see: the admin's is_published switch hides
    one from every public endpoint, the pages, the tools and the report."""
    return get_object_or_404(IndexDefinition, code=code, is_published=True)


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
    s = index_summary(idx)
    out['latest'] = {
        'date': latest.date.isoformat(), 'level': float(latest.level),
        'status': latest.status if s['active'] else 'not calculated',
        'note': latest.note, 'day_change': s['day_change'], 'month_change': s['month_change'],
        'since_base': s['since_base'], 'members': s['members'],
        'fresh_weight': float(latest.fresh_weight), 'carried': latest.carried,
        'reconstructed': s['reconstructed'], 'small_sample': s['small_sample'],
        'weighting': s['weighting'],
    }
    return out


@api_view(['GET'])
@permission_classes([AllowAny])
def indexes_list(request):
    key = f'indexes:{cache_version()}:list'
    data = cache.get(key)
    if data is None:
        data = {'indexes': [_summary(d) for d in _published()], 'next_reviews': next_reviews()}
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
    key = f'indexes:{cache_version()}:history:{code}:{days}:{int(overlay)}'
    data = cache.get(key)
    if data is None:
        since = today_et() - timedelta(days=days)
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
    key = f'indexes:{cache_version()}:constituents:{code}'
    data = cache.get(key)
    if data is None:
        latest = IndexValue.objects.filter(index=idx).order_by('-date').first()
        as_of = latest.date if latest else today_et()
        basket = constituents_on(idx, as_of)
        out = []
        for m in basket['rows']:
            c, r = m['company'], m['row']
            out.append({
                'company_id': c.id, 'name': c.name, 'ticker': c.ticker_symbol, 'exchange': c.exchange,
                'path': c.profile_path, 'commodity': r.commodity, 'weight': float(m['weight']),
                'price': float(m['price']), 'price_date': m['price_date'].isoformat(),
                'change_percent': float(m['change_percent']) if m['change_percent'] is not None else None,
                'market_cap': float(m['market_cap']), 'capped': m['capped'],
                'member_since': r.effective_from.isoformat(),
            })
        data = {'code': idx.code, 'name': idx.name, 'as_of': as_of.isoformat(), 'count': len(out),
                'weighting': basket['weighting'], 'cap_weight': float(idx.cap_weight), 'constituents': out}
        cache.set(key, data, CACHE_TTL)
    return Response(data)


@api_view(['GET'])
@permission_classes([AllowAny])
def index_composition(request, code):
    idx = _index_or_404(code)
    key = f'indexes:{cache_version()}:composition:{code}'
    data = cache.get(key)
    if data is None:
        latest = IndexValue.objects.filter(index=idx).order_by('-date').first()
        as_of = latest.date if latest else today_et()
        data = {'code': idx.code, 'name': idx.name, **composition(idx, as_of)}
        cache.set(key, data, CACHE_TTL)
    return Response(data)


def _public_detail(e: IndexEvent) -> dict:
    d = e.detail or {}
    if e.kind in ('reconstitution', 'base', 'proposal'):
        return {k: d.get(k) for k in ('members', 'weighting', 'too_small', 'adds', 'drops',
                                      'effective_date', 'reference_date') if k in d}
    if e.kind == 'accept':
        return {k: d.get(k) for k in ('name', 'frozen_at', 'accepted_close', 'close_date') if k in d}
    if e.kind == 'deletion':
        return {'removed': d.get('removed', [])}
    if e.kind == 'share_change':
        return {k: d.get(k) for k in ('name', 'marker', 'shares_before', 'shares_after') if k in d}
    if e.kind == 'correction':
        # The page promises every restatement, and a price or count
        # correction (index_calc.correct_price) is one. The replaced
        # closes series (old_closes, one entry a day) is the replay's
        # business, not the reader's; the rest says what changed and why.
        return {k: d.get(k) for k in ('name', 'corrected_on', 'note', 'old_close', 'new_close', 'close_date',
                                      'shares_before', 'shares_after', 'spell_from', 'spell_closed') if k in d}
    return d


@api_view(['GET'])
@permission_classes([AllowAny])
def index_events(request, code):
    idx = _index_or_404(code)
    key = f'indexes:{cache_version()}:events:{code}'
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
    key = f'indexes:{cache_version()}:benchmark:{company_id}'
    data = cache.get(key)
    if data is None:
        data = {'benchmark': benchmark(company)}
        cache.set(key, data, CACHE_TTL)
    return Response(data)


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def admin_index_review(request):
    """GET: the latest day per index, the stored second-Friday proposal (or a
    live one with ?recompute=1), frozen names, share counts that failed
    their sanity check, eligible companies no sub-index can take, and the
    overrides. POST {action, company_id, ...}: `override` sets
    index_commodity, `accept_price` releases a frozen name at its actual
    close, `accept_count` makes the current share count the baseline."""
    denied = _superuser(request)
    if denied:
        return denied
    if request.method == 'POST':
        try:
            company = Company.objects.get(pk=int(request.data.get('company_id')), is_deleted=False)
        except (Company.DoesNotExist, TypeError, ValueError):
            return Response({'error': 'company_id'}, status=status.HTTP_400_BAD_REQUEST)
        action = (request.data.get('action') or 'override').strip()
        note = (request.data.get('note') or '')[:200]
        if action == 'accept_price':
            return Response({'company_id': company.id, 'accepted': accept_price(company.id, note)})
        if action == 'accept_count':
            return Response({'company_id': company.id, 'snapshot': accept_count(company.id, note)})
        if action != 'override':
            return Response({'error': f'unknown action {action}'}, status=status.HTTP_400_BAD_REQUEST)
        commodity = (request.data.get('index_commodity') or '').strip().lower()
        if commodity and commodity not in dict(Project.COMMODITY_TYPES):
            return Response({'error': f'unknown commodity {commodity}'}, status=status.HTTP_400_BAD_REQUEST)
        company.index_commodity = commodity
        company.save(update_fields=['index_commodity', 'updated_at'])
        bump_index_cache()
        return Response({'company_id': company.id, 'index_commodity': commodity})

    today = today_et()
    defs = ensure_definitions()
    recompute = request.query_params.get('recompute') in ('1', 'true')
    # An override is permanent: it wins over any flagship project added
    # later, so each one is shown with the flagship's own commodity when
    # the two disagree (a pivot the override would otherwise mask).
    overrides = []
    for c in Company.objects.filter(is_deleted=False).exclude(index_commodity='').order_by('name'):
        flagship = (c.projects.filter(is_active=True, is_flagship=True)
                    .exclude(primary_commodity='').order_by('id').first())
        row = {'company_id': c.id, 'name': c.name, 'index_commodity': c.index_commodity,
               'flagship': flagship.name if flagship else None,
               'flagship_commodity': flagship.primary_commodity if flagship else None}
        row['disagrees'] = bool(flagship and flagship.primary_commodity != c.index_commodity)
        overrides.append(row)
    frozen = [{'index': r.index.code, 'company_id': r.company_id, 'name': r.company.name,
               'ticker': r.company.ticker_symbol, 'held_price': float(r.held_price),
               'held_since': r.held_since.isoformat() if r.held_since else None}
              for r in IndexConstituent.objects.filter(effective_to__isnull=True, held_price__isnull=False)
              .select_related('index', 'company').order_by('index_id', 'company__name')]
    # The stored proposal from the last second Friday, if no review has
    # been applied since; the live one only on request (it is the whole
    # screen plus five basket solutions).
    proposal = {}
    proposal_source = 'stored'
    pending_ref = pending_reference_date(defs[0])
    for d in defs:
        ev = (IndexEvent.objects.filter(index=d, kind='proposal', date=pending_ref).order_by('-id').first()
              if pending_ref else None)
        if ev:
            det = ev.detail or {}
            proposal[d.code] = {'name': d.name, 'reference_date': ev.date.isoformat(),
                                'effective_date': det.get('effective_date'), 'members': det.get('members'),
                                'weighting': det.get('weighting'), 'too_small': det.get('too_small'),
                                'adds': det.get('adds', []), 'drops': det.get('drops', []),
                                'commodity_changes': det.get('commodity_changes', [])}
    need_live = recompute or not proposal
    # The screen (the universe built, screened and, when asked, proposed
    # on) is the expensive part: ~3 s of queries for ~400 companies. It
    # is computed once per data version and day; every admin action and
    # index run bumps the version, so a reload after one is fresh and a
    # reload for its own sake is free.
    # An explicit recompute always rebuilds: the edits an admin makes to
    # clear a flag (a share count, a project, is_active in the Django admin)
    # do not bump the version.
    key = f'indexes:{cache_version()}:admin-screen:{today.isoformat()}:{int(need_live)}'
    screen_data = None if recompute else cache.get(key)
    if screen_data is None:
        inc = incumbents_by_index(today, defs)
        cands = build_candidates(today, inc.get(defs[0].code, set()))
        for c in cands:
            screen(c, today)
        reasons = {}
        for c in cands:
            if not c.eligible:
                reasons[c.reason] = reasons.get(c.reason, 0) + 1
        screen_data = {
            'universe': len(cands), 'eligible': sum(1 for c in cands if c.eligible),
            'ineligible_by_reason': reasons,
            'flagged_share_counts': [
                {'company_id': c.company_id, 'name': c.name, 'ticker': c.ticker, 'exchange': c.exchange,
                 'shares': c.shares, 'price': float(c.price) if c.price is not None else None,
                 'flags': c.flags} for c in cands if c.flags],
            'unassigned': [
                {'company_id': c.company_id, 'name': c.name, 'ticker': c.ticker,
                 'commodity_how': c.commodity_how, 'cap': float(c.cap) if c.cap else None}
                for c in cands if c.eligible and not c.commodity],
            'live_proposal': None,
        }
        if need_live:
            live = {}
            for p_code, p in propose(today, inc, defs, cands=cands).items():
                live[p_code] = {
                    'name': p.index.name, 'reference_date': today.isoformat(), 'effective_date': None,
                    'members': len(p.members), 'weighting': p.weighting, 'too_small': p.too_small,
                    'adds': [{'company_id': a['company_id'], 'name': a['name'], 'ticker': a['ticker'],
                              'weight': float(a['weight'])} for a in p.adds],
                    'drops': p.drops, 'commodity_changes': p.commodity_changes,
                }
            screen_data['live_proposal'] = live
        cache.set(key, screen_data, CACHE_TTL)
    if need_live:
        proposal_source = 'live'
        proposal = screen_data['live_proposal'] or {}
    latest = {}
    for d in defs:
        sm = index_summary(d)
        v = sm['latest']
        latest[d.code] = ({'date': v.date.isoformat(), 'level': float(v.level),
                           'status': v.status if sm['active'] else 'not calculated',
                           'note': v.note, 'members': sm['members'], 'fresh_weight': float(v.fresh_weight),
                           'carried': v.carried, 'held': v.held_names} if v else None)
    return Response({
        'as_of': today.isoformat(), 'universe': screen_data['universe'], 'eligible': screen_data['eligible'],
        'ineligible_by_reason': screen_data['ineligible_by_reason'],
        'flagged_share_counts': screen_data['flagged_share_counts'], 'unassigned': screen_data['unassigned'],
        'frozen': frozen, 'overrides': overrides, 'commodities': [k for k, _ in Project.COMMODITY_TYPES],
        'proposal': proposal, 'proposal_source': proposal_source, 'latest': latest,
        'definitions': [{'code': d.code, 'live_from': d.live_from.isoformat() if d.live_from else None,
                         'is_published': d.is_published} for d in defs],
    })
