"""
JMI market indexes (core/index_calc.py, core/models/indexes.py).

Public (cached 10 minutes):
  GET /api/indexes/                         the five indexes: latest level, changes, members
  GET /api/indexes/<code>/history/          levels for the chart (?days=365, ?overlay=1 adds the metal)
  GET /api/indexes/<code>/constituents/     the current basket with weights
  GET /api/indexes/<code>/events/           reconstitutions, deletions, restatements
  GET /api/indexes/<code>/movers/           what moved it over a day or 7 days (?span=day|week)
  GET /api/indexes/<code>/moved/            the "What moved the JMI" card (core/index_card.py)
  GET /api/indexes/<code>/csv/              every level on file as a CSV download (CC BY 4.0)
  GET /api/companies/<id>/benchmark/        the company's return against its index
  GET /api/indexes/methodology/             the rule thresholds, from index_calc's constants
  GET /api/indexes/year/<year>/             the year in review (core/index_year_review.py): the
                                            stored snapshot, a draft until published (not cached)

Superuser:
  GET  /api/admin/indexes/review/           flagged share counts and companies no sub-index can take
  POST /api/admin/indexes/review/           {company_id, index_commodity}: the override
"""

import logging
from datetime import date, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .. import index_calc as ic
from ..index_card import card_data
from ..index_calc import (
    accept_count, accept_price, benchmark, build_candidates, bump_index_cache, cache_version,
    composition, constituents_on, ensure_definitions, incumbents_by_index, index_summary,
    next_reviews, pending_reference_date, propose, screen, today_et, trading_days,
)
from ..models import IndexConstituent
from ..models import Company, IndexDefinition, IndexEvent, IndexValue, IndexYearReview, MetalPrice, Project
from ..models.indexes import BASE_DATE, BASE_VALUE
from ..permissions import IsSuperUser

logger = logging.getLogger(__name__)

CACHE_TTL = 600
PUBLIC_EVENT_KINDS = ('base', 'proposal', 'reconstitution', 'deletion', 'restatement', 'share_change', 'accept',
                      'correction')
HISTORY_MAX_DAYS = 3660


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
        data = {
            'indexes': [_summary(d) for d in _published()], 'next_reviews': next_reviews(),
            # Published years in review: the sitemap and /indexes link them.
            'year_reviews': [{'year': y, 'through': t.isoformat()} for y, t in
                             IndexYearReview.objects.filter(is_published=True).values_list('year', 'through')],
        }
        cache.set(key, data, CACHE_TTL)
    return Response(data)


@api_view(['GET'])
@permission_classes([AllowAny])
def index_year_review(request, year):
    """The stored year in review, published or a draft: the page reads
    `is_published` for its noindex and draft line. Never the live tables:
    the figures are the ones the command checked and stored."""
    row = get_object_or_404(IndexYearReview, year=year)
    return Response({
        **row.snapshot,
        'year': row.year, 'through': row.through.isoformat(),
        'generated_at': row.generated_at.isoformat(),
        'is_published': row.is_published,
        'published_at': row.published_at.isoformat() if row.published_at else None,
    })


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


@api_view(['GET'])
@permission_classes([AllowAny])
def index_movers(request, code):
    """
    GET /api/indexes/<code>/movers/?span=day|week   (2026-12-02)
    What moved the index: the members that added and took away the most
    index points over its latest day, or the seven days to it
    (index_calc.contributions). Cached with the other public reads.
    """
    idx = _index_or_404(code)
    span = 'week' if request.query_params.get('span') == 'week' else 'day'
    key = f'indexes:{cache_version()}:movers:{code}:{span}'
    data = cache.get(key)
    if data is None:
        latest = IndexValue.objects.filter(index=idx).order_by('-date').first()
        result = None
        if latest is not None:
            if span == 'week':
                since = latest.date - timedelta(days=7)
            else:
                prev = (IndexValue.objects.filter(index=idx, date__lt=latest.date)
                        .order_by('-date').first())
                since = prev.date if prev else latest.date
            result = ic.contributions(idx, since, latest.date)
        data = {'code': idx.code, 'name': idx.name, 'span': span, **(result or {'up': [], 'down': []})}
        cache.set(key, data, CACHE_TTL)
    return Response(data)


@api_view(['GET'])
@permission_classes([AllowAny])
def index_moved(request, code):
    """
    GET /api/indexes/<code>/moved/   (2026-12-04)
    The "What moved the JMI" card (core/index_card.py): the seven days to
    the last published close, the three members by absolute index points,
    one note. `reason` in place of the figures when there is no card.
    """
    idx = _index_or_404(code)
    key = f'indexes:{cache_version()}:moved:{code}'
    data = cache.get(key)
    if data is None:
        data = card_data(idx.code)
        cache.set(key, data, CACHE_TTL)
    return Response(data)


@api_view(['GET'])
@permission_classes([AllowAny])
def index_levels_csv(request, code):
    """
    GET /api/indexes/<code>/csv/   (2026-12-09, SEO plan: Dataset markup)
    Every level on file as a CSV download: date, level, status, and whether
    the day is reconstructed or live. Its first lines, each starting with #
    so an import can skip them, give the source, the base, the method and
    the licence (CC BY 4.0: the levels, not the closing prices underneath).
    """
    import csv
    from io import StringIO

    idx = _index_or_404(code)
    key = f'indexes:{cache_version()}:csv:{code}'
    text = cache.get(key)
    if text is None:
        page = f'https://juniorminingintelligence.com/indexes/{idx.code}'
        out = StringIO()
        writer = csv.writer(out, lineterminator='\n')
        # The notes are written as plain lines: through the csv writer a
        # line with a comma is quoted, and no longer starts with #.
        def note(line):
            out.write(f'# {line}\n')

        note(f'{idx.name}: daily levels')
        note(f'Source: Junior Mining Intelligence, {page}')
        base = f'Base {idx.base_value:,.0f} on {idx.base_date.isoformat()}; Canadian dollars'
        if idx.live_from:
            base += (f'; live from {idx.live_from.isoformat()}, earlier levels are reconstructed'
                     ' from stored closes')
        note(base)
        note('Status: published; carried (under 90% of the weight had a fresh close);'
             ' held (the day is under review)')
        note('Method: https://juniorminingintelligence.com/indexes/methodology')
        note('Licence: CC BY 4.0, https://creativecommons.org/licenses/by/4.0/ (credit the source with a'
             ' link). It covers the index levels, not the closing prices underneath')
        writer.writerow(['date', 'level', 'status', 'basis'])
        values = IndexValue.objects.filter(index=idx).order_by('date').values_list('date', 'level', 'status')
        for day, level, state in values:
            basis = 'reconstructed' if idx.live_from and day < idx.live_from else 'live'
            writer.writerow([day.isoformat(), f'{level:.2f}', state, basis])
        text = out.getvalue()
        cache.set(key, text, CACHE_TTL)
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{idx.code}-levels.csv"'
    response.write('\ufeff')  # Excel reads UTF-8 only with the mark
    response.write(text)
    return response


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
@permission_classes([IsSuperUser])
def admin_index_review(request):
    """GET: the latest day per index, the stored second-Friday proposal (or a
    live one with ?recompute=1), frozen names, share counts that failed
    their sanity check, eligible companies no sub-index can take, and the
    overrides. POST {action, company_id, ...}: `override` sets
    index_commodity, `accept_price` releases a frozen name at its actual
    close, `accept_count` makes the current share count the baseline."""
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
    frozen = [{'index': r.index.code, 'company_id': r.company_id, 'company_slug': r.company.slug,
               'name': r.company.name,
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
    # Each row links its company's profile. The screen's rows come from the
    # candidates, which carry no slug, and are cached without one; one
    # lookup here saves each link the proxy's redirect from the bare id.
    listed = screen_data['flagged_share_counts'] + screen_data['unassigned']
    slugs = dict(Company.objects.filter(id__in={r['company_id'] for r in listed})
                 .values_list('id', 'slug'))
    for r in listed:
        r['company_slug'] = slugs.get(r['company_id'])
    return Response({
        'as_of': today.isoformat(), 'universe': screen_data['universe'], 'eligible': screen_data['eligible'],
        'ineligible_by_reason': screen_data['ineligible_by_reason'],
        'flagged_share_counts': screen_data['flagged_share_counts'], 'unassigned': screen_data['unassigned'],
        'frozen': frozen, 'overrides': overrides, 'commodities': [k for k, _ in Project.COMMODITY_TYPES],
        'proposal': proposal, 'proposal_source': proposal_source, 'latest': latest,
        'definitions': [{'code': d.code, 'live_from': d.live_from.isoformat() if d.live_from else None,
                         'is_published': d.is_published} for d in defs],
    })


# ---------------------------------------------------------------------------
# Methodology: the rule constants, served so /indexes/methodology cannot drift
# from core/index_calc.py (INDEX_REVIEW_3 C31 / C32)
# ---------------------------------------------------------------------------

def _first_trading_day_where(pred, start: date, horizon_days: int = 400):
    for d in trading_days(start, start + timedelta(days=horizon_days)):
        if pred(d):
            return d
    return None


def methodology_rules(today=None) -> dict:
    """Every threshold the methodology page states, read from index_calc's
    constants and the index definitions, plus the reconstructed period's
    feed-age scaling: `history_required` and `continuity_required` ask for
    fewer closes while the feed is younger than their windows, so the
    entry tests in the back-history were lighter than the live rule until
    the dates in `reconstructed.*_full_rule_from`."""
    today = today or today_et()
    defs = ensure_definitions()
    published = [d for d in defs if d.is_published]
    master = next((d for d in defs if d.is_master), None)
    subs = [d for d in defs if not d.is_master]
    live_from = (master.live_from if master and master.live_from else
                 min((d.live_from for d in defs if d.live_from), default=None))
    carried = []
    if master is not None:
        q = IndexValue.objects.filter(index=master, status='carried')
        if live_from:
            q = q.filter(date__lt=live_from)
        carried = [d.isoformat() for d in q.order_by('date').values_list('date', flat=True)]
    history_full = _first_trading_day_where(
        lambda d: ic.history_required(d) >= ic.MIN_HISTORY_CLOSES, ic.FEED_START)
    continuity_full = _first_trading_day_where(
        lambda d: ic.continuity_required(d, False) >= ic.CONTINUITY_MIN, ic.FEED_START)
    return {
        'as_of': today.isoformat(),
        'source': 'core/index_calc.py',
        'exchanges': list(ic.EXCHANGES),
        'currency': 'CAD',
        'base': {'date': BASE_DATE.isoformat(), 'value': float(BASE_VALUE)},
        'market_cap': {
            'entry_min': float(ic.CAP_MIN), 'entry_max': float(ic.CAP_MAX),
            'stay_min': float(ic.CAP_MIN_INCUMBENT), 'stay_max': float(ic.CAP_MAX_INCUMBENT),
        },
        'price': {'entry_min': float(ic.PRICE_MIN), 'stay_min': float(ic.PRICE_MIN_INCUMBENT)},
        'history': {
            'closes': ic.MIN_HISTORY_CLOSES, 'feed_start': ic.FEED_START.isoformat(),
            # The fraction of the feed's trading days asked for while the
            # feed is younger than `closes` (index_calc.history_required).
            'young_feed_fraction': 0.9,
        },
        'continuity': {
            'window': ic.CONTINUITY_WINDOW, 'entry_min': ic.CONTINUITY_MIN,
            'stay_min': ic.CONTINUITY_MIN_INCUMBENT,
        },
        'liquidity': {
            'from': ic.LIQUIDITY_FROM.isoformat(), 'days': ic.LIQUIDITY_DAYS,
            'entry_min': float(ic.LIQUIDITY_MIN), 'stay_min': float(ic.LIQUIDITY_MIN_INCUMBENT),
            'active': today >= ic.LIQUIDITY_FROM,
        },
        'weighting': {
            'master_cap': float(master.cap_weight) if master else None,
            'sub_index_cap': float(subs[0].cap_weight) if subs else None,
            'equal_weight_below': subs[0].equal_weight_below if subs else None,
            'min_members': subs[0].min_members if subs else None,
        },
        'checks': {
            'coverage_min': float(ic.COVERAGE_MIN), 'index_move_max': float(ic.INDEX_MOVE_MAX),
            'freeze_ratio': float(ic.FREEZE_RATIO), 'stale_remove_days': ic.STALE_REMOVE_DAYS,
            'fresh_window_days': ic.FRESH_WINDOW_DAYS,
        },
        'reviews': {
            'months': [3, 6, 9, 12], 'reference_friday': 2, 'effective_friday': 3,
            'next': next_reviews(today),
        },
        'reconstructed': {
            'from': BASE_DATE.isoformat(),
            'live_from': live_from.isoformat() if live_from else None,
            'history_required_at_base': ic.history_required(BASE_DATE),
            'continuity_required_at_base': ic.continuity_required(BASE_DATE, False),
            'continuity_required_incumbent_at_base': ic.continuity_required(BASE_DATE, True),
            'history_full_rule_from': history_full.isoformat() if history_full else None,
            'continuity_full_rule_from': continuity_full.isoformat() if continuity_full else None,
            'carried_days': carried,
        },
        'cap_bands': [{'label': label, 'min': float(lo), 'max': float(hi) if hi is not None else None}
                      for label, lo, hi in ic.CAP_BANDS],
        'indexes': [{
            'code': d.code, 'name': d.name, 'cap_weight': float(d.cap_weight),
            'equal_weight_below': d.equal_weight_below, 'min_members': d.min_members,
            'base_date': d.base_date.isoformat(), 'base_value': float(d.base_value),
            'live_from': d.live_from.isoformat() if d.live_from else None,
        } for d in published],
    }


@api_view(['GET'])
@permission_classes([AllowAny])
def index_methodology(request):
    key = f'indexes:{cache_version()}:methodology:{today_et().isoformat()}'
    data = cache.get(key)
    if data is None:
        data = methodology_rules()
        cache.set(key, data, CACHE_TTL)
    return Response(data)
