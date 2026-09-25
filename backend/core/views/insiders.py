"""
Insider activity API (SEDI filings via TMX Money).

  company_insider_activity   GET /api/companies/<id>/insider-activity/
                             The profile tab: buying vs selling over 30/90/
                             365 days, placement participation, and the
                             filings. Prospector feature: below that tier
                             the windows are redacted and only the first
                             FREE_PREVIEW_COUNT filings survive intact.
                             Free for everyone while BETA_FREE_ACCESS is on
                             (resolve_effective_tier short-circuits).
  insider_activity_board     GET /api/insiders/recent/?days=30
                             Cross-company: biggest net open-market buyers
                             and sellers. Same gate; rows past the preview
                             keep only the company identity.
  InsiderPipelineViewSet     superuser: status, coverage (the companies TMX
                             does not answer for, with their market), run
                             history, fetch-now, per-company state edits.
"""

import logging

from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from core.entitlements import FREE_PREVIEW_COUNT, meets_tier, resolve_effective_tier, tier_gated
from core.models import Company, InsiderCoverageState, InsiderFetchRun, InsiderFiling
from core.serializers.insiders import (
    InsiderCoverageStateSerializer,
    InsiderFetchRunSerializer,
    InsiderFilingSerializer,
)

from .query_params import int_param

logger = logging.getLogger(__name__)

FILINGS_PAGE_MAX = 500


def _locked_windows(windows):
    """Keep the 30-day buy/sell counts as a teaser; null everything else."""
    out = {}
    for days, w in (windows or {}).items():
        if days == '30':
            out[days] = {
                'buys': {'count': w['buys']['count'], 'units': None, 'value': None,
                         'insiders': None, 'foreign_count': None},
                'sells': {'count': w['sells']['count'], 'units': None, 'value': None,
                          'insiders': None, 'foreign_count': None},
                'net_units': None, 'net_value': None,
                'placements': {'count': w['placements']['count'], 'value': None,
                               'insiders': None, 'foreign_count': None},
            }
        else:
            out[days] = None
    return out


def _price_series(company, entitled: bool):
    """A year of closes with the open-market trades placed on them, for the
    price overlay. Below Prospector the trade dates and direction survive;
    price, size and who are not."""
    from datetime import timedelta
    from core.insider_signals import to_float
    from core.models import StockPrice
    today = timezone.localdate()
    since = today - timedelta(days=365)
    closes = list(StockPrice.objects.filter(company=company, date__gte=since)
                  .order_by('date').values_list('date', 'close_price'))
    trades = list(InsiderFiling.objects.signal()
                  .filter(company=company, transaction_date__gte=since)
                  .order_by('transaction_date')
                  .values('transaction_date', 'amount', 'unit_price', 'price_currency', 'market_value',
                          'insider_name', 'insider_number'))
    buys = [t for t in trades if t['amount'] > 0 and t['unit_price'] and (t['price_currency'] or 'CAD') == 'CAD']
    sells = [t for t in trades if t['amount'] < 0 and t['unit_price'] and (t['price_currency'] or 'CAD') == 'CAD']

    def vwap(rows):
        units = sum(r['amount'] for r in rows)
        if not units:
            return None
        return to_float(sum(r['amount'] * r['unit_price'] for r in rows) / units)

    prices = [to_float(p) for _, p in closes]
    avg_sell = vwap(sells)
    return {
        'prices': [[d.isoformat(), to_float(p)] for d, p in closes],
        'trades': [{
            'date': t['transaction_date'].isoformat(),
            'is_buy': t['amount'] > 0,
            'price': to_float(t['unit_price']) if entitled else None,
            'units': to_float(abs(t['amount'])) if entitled else None,
            'value': to_float(t['market_value']) if entitled else None,
            'insider': t['insider_name'] if entitled else None,
            'insider_number': t['insider_number'] if entitled else None,
        } for t in trades],
        'avg_buy_price': vwap(buys) if entitled else None,
        'avg_sell_price': abs(avg_sell) if (entitled and avg_sell) else None,
        'current_price': to_float(company.current_price) if company.current_price else (prices[-1] if prices else None),
        'low_52w': min(prices) if prices else None,
        'high_52w': max(prices) if prices else None,
        'currency': 'CAD',
    }


@api_view(['GET'])
@permission_classes([AllowAny])
@tier_gated(stub=('filings',))
def company_insider_activity(request, company_id):
    """
    GET /api/companies/<id>/insider-activity/?limit=100&category=open_market
    GET /api/companies/<id>/insider-activity/?summary=1   (no filings; the Overview row)
    """
    from core.tasks_insiders import company_insider_summary

    company = (Company.objects.filter(pk=company_id, is_deleted=False)
               .only('id', 'name', 'slug', 'ticker_symbol', 'exchange', 'current_price').first())
    if not company:
        return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)

    coverage = InsiderCoverageState.objects.filter(company=company).first()
    summary = company_insider_summary(company.id)
    entitled = meets_tier(request.user)
    if not entitled:
        summary['windows'] = _locked_windows(summary['windows'])
        if summary.get('cluster'):
            # The fact of a cluster is the teaser; the dollars and names are not.
            summary['cluster'] = {**summary['cluster'], 'value': None, 'names': None}
        if summary.get('conviction'):
            # The score and its label are the teaser; the breakdown is not.
            summary['conviction'] = {k: v for k, v in summary['conviction'].items()
                                     if k in ('score', 'label', 'window_days', 'as_of')}

    base = InsiderFiling.objects.filter(company=company)
    qs = base
    category = request.query_params.get('category')
    if category:
        qs = qs.filter(category=category)
    if request.query_params.get('common') == '1':
        qs = qs.common_shares()
    limit = int_param(request.query_params, 'limit', 100, 1, FILINGS_PAGE_MAX)
    summary_only = request.query_params.get('summary') == '1'
    filings = [] if summary_only else list(qs.order_by('-transaction_date', '-tmx_transaction_id')[:limit])
    total = base.count()

    series = None
    if request.query_params.get('series') == '1':
        # A year of closes plus the trades: cached with the summary's
        # generation so a reclassification or refetch rebuilds it.
        from django.core.cache import cache
        from core.tasks_insiders import SUMMARY_CACHE_GEN_KEY
        skey = (f"insider-series:{company.id}:{int(entitled)}:{cache.get(SUMMARY_CACHE_GEN_KEY, 0)}:"
                f"{coverage.last_fetch_at.timestamp() if coverage and coverage.last_fetch_at else 0}")
        series = cache.get(skey)
        if series is None:
            series = _price_series(company, entitled)
            cache.set(skey, series, 3600)

    return Response({
        'series': series,
        'company': {'id': company.id, 'name': company.name, 'slug': company.slug,
                    'ticker_symbol': company.ticker_symbol, 'exchange': company.exchange},
        'coverage': {
            'status': coverage.status if coverage else 'pending',
            'tmx_symbol': coverage.tmx_symbol if coverage else '',
            'last_fetch_at': coverage.last_fetch_at if coverage else None,
            'latest_filing_date': coverage.latest_filing_date if coverage else None,
        },
        'summary': summary,
        'filings': InsiderFilingSerializer(filings, many=True).data,
        # On record for the company; `matching_filings` is what the filter left.
        'total_filings': total,
        'matching_filings': total if qs is base else qs.count(),
        'user_tier': resolve_effective_tier(request.user),
        'source': {'name': 'SEDI via TMX Money', 'url': 'https://www.sedi.ca/'},
    })


@api_view(['GET'])
@permission_classes([AllowAny])
@tier_gated(stub=('buyers', 'sellers', 'cluster_buys'))
def insider_activity_board(request):
    """
    GET /api/insiders/recent/?days=30&limit=50&exchange=tsxv
    Open-market common-share buying and selling per company: net buyers and
    net sellers as two lists, biggest first.
    """
    from core.insider_signals import cluster_buys, cluster_json
    from core.tasks_insiders import recent_insider_activity

    days = int_param(request.query_params, 'days', 30, 7, 365)
    limit = int_param(request.query_params, 'limit', 50, 1, 200)
    exchange = (request.query_params.get('exchange') or '').strip().lower()
    by_conviction = request.query_params.get('sort') == 'conviction'
    # Sorting by conviction must see every company in the window, not the
    # top-N by dollars; the cut to `limit` happens after that sort.
    board = recent_insider_activity(days=days, limit=(1000 if by_conviction else limit), exchange=exchange)
    # The cluster scan walks every open-market buy in the window in Python;
    # cached per window and market like the other tools' heavy queries.
    from django.core.cache import cache
    cache_key = f"insider_clusters_{days}_{exchange or 'all'}"
    clusters = cache.get(cache_key)
    if clusters is None:
        clusters = [cluster_json(c) for c in cluster_buys(since_days=days)
                    if not exchange or c['exchange'] == exchange]
        cache.set(cache_key, clusters, 900)
    clusters = clusters[:limit]
    # Conviction score per row, one query; `?sort=conviction` orders by it.
    ids = [r['company_id'] for r in board['buyers'] + board['sellers']]
    scores = dict(InsiderCoverageState.objects.filter(company_id__in=ids)
                  .values_list('company_id', 'conviction_score'))
    for r in board['buyers'] + board['sellers']:
        r['conviction_score'] = scores.get(r['company_id'])
    if by_conviction:
        board['buyers'].sort(key=lambda r: (r['conviction_score'] or 0, r['net_value']), reverse=True)
        board['sellers'].sort(key=lambda r: (r['conviction_score'] if r['conviction_score'] is not None else 100,
                                             r['net_value']))
        board['buyers'] = board['buyers'][:limit]
        board['sellers'] = board['sellers'][:limit]
    covered = (InsiderCoverageState.objects
               .filter(status='covered', company__is_active=True, company__is_deleted=False)
               .count())
    latest_run = InsiderFetchRun.objects.filter(status='completed', dry_run=False).first()
    return Response({
        'days': days,
        'count': len(board['buyers']) + len(board['sellers']),
        'companies_covered': covered,
        'as_of': latest_run.finished_at if latest_run else None,
        'buyers': board['buyers'],
        'sellers': board['sellers'],
        'cluster_buys': clusters,
        'user_tier': resolve_effective_tier(request.user),
        'preview_count': FREE_PREVIEW_COUNT,
        'source': {'name': 'SEDI via TMX Money', 'url': 'https://www.sedi.ca/'},
    })


class InsiderPipelineViewSet(viewsets.ViewSet):
    """Superuser-only pipeline administration."""

    permission_classes = [IsAuthenticated]

    def _denied(self):
        return Response({'error': 'Superuser access required'}, status=status.HTTP_403_FORBIDDEN)

    def list(self, request):
        """GET /api/admin/insider-pipeline/ — the status board."""
        if not request.user.is_superuser:
            return self._denied()
        from core.tasks_insiders import due_states, listed_companies, pipeline_config

        now = timezone.now()
        # Same population as coverage_report, so the tiles add up to the tables.
        by_status = dict(InsiderCoverageState.objects
                         .filter(company__in=listed_companies()).order_by()
                         .values_list('status').annotate(n=Count('id')))
        by_category = dict(InsiderFiling.objects.order_by()
                           .values_list('category').annotate(n=Count('id')))
        return Response({
            'listed_companies': listed_companies().count(),
            'never_fetched': listed_companies().filter(insider_coverage__isnull=True).count(),
            'coverage_by_status': by_status,
            'companies_due_now': due_states(now).count(),
            'filings_total': InsiderFiling.objects.count(),
            'filings_by_category': by_category,
            'companies_with_filings': InsiderFiling.objects.values('company').distinct().count(),
            'recent_runs': InsiderFetchRunSerializer(InsiderFetchRun.objects.all()[:10], many=True).data,
            'config': pipeline_config(),
        })

    @action(detail=False, methods=['get'])
    def coverage(self, request):
        """GET .../coverage/ — the companies TMX Money does not answer for, with market."""
        if not request.user.is_superuser:
            return self._denied()
        from core.tasks_insiders import coverage_report
        return Response(coverage_report())

    @action(detail=False, methods=['get'])
    def states(self, request):
        """GET .../states/?status=no_data&q=gold&limit=200"""
        if not request.user.is_superuser:
            return self._denied()
        qs = InsiderCoverageState.objects.select_related('company')
        state = request.query_params.get('status')
        if state:
            qs = qs.filter(status=state)
        exchange = request.query_params.get('exchange')
        if exchange:
            qs = qs.filter(company__exchange=exchange)
        search = request.query_params.get('q')
        if search:
            qs = qs.filter(company__name__icontains=search)
        limit = int_param(request.query_params, 'limit', 200, 1, 1000)
        qs = qs.order_by('company__exchange', 'company__name')[:limit]
        return Response(InsiderCoverageStateSerializer(qs, many=True).data)

    @action(detail=False, methods=['get'])
    def companies(self, request):
        """GET .../companies/?q=&status=&exchange=&limit=1000 — every listed
        company with its coverage row (or none), conviction and filings."""
        if not request.user.is_superuser:
            return self._denied()
        from core.insider_conviction import label_for
        from core.tasks_insiders import listed_companies
        qs = listed_companies()
        search = (request.query_params.get('q') or '').strip()
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(ticker_symbol__icontains=search)
                           | Q(ceo_name__icontains=search))
        exchange = request.query_params.get('exchange')
        if exchange:
            qs = qs.filter(exchange=exchange)
        state = request.query_params.get('status')
        if state == 'pending':
            qs = qs.filter(Q(insider_coverage__isnull=True) | Q(insider_coverage__status='pending'))
        elif state:
            qs = qs.filter(insider_coverage__status=state)
        limit = int_param(request.query_params, 'limit', 1000, 1, 2000)
        rows = (qs.order_by('exchange', 'name')
                .values('id', 'name', 'slug', 'ticker_symbol', 'exchange', 'ceo_name',
                        'insider_coverage__id', 'insider_coverage__status', 'insider_coverage__tmx_symbol',
                        'insider_coverage__symbol_override', 'insider_coverage__filings_count',
                        'insider_coverage__conviction_score', 'insider_coverage__latest_transaction_date',
                        'insider_coverage__last_fetch_at', 'insider_coverage__next_fetch_at',
                        'insider_coverage__last_result')[:limit])
        return Response([{
            'company_id': r['id'], 'name': r['name'], 'slug': r['slug'],
            'ticker_symbol': r['ticker_symbol'], 'exchange': r['exchange'], 'ceo_name': r['ceo_name'],
            'state_id': r['insider_coverage__id'],
            'status': r['insider_coverage__status'] or 'pending',
            'tmx_symbol': r['insider_coverage__tmx_symbol'] or '',
            'symbol_override': r['insider_coverage__symbol_override'] or '',
            'filings_count': r['insider_coverage__filings_count'] or 0,
            'conviction_score': r['insider_coverage__conviction_score'],
            'conviction_label': label_for(r['insider_coverage__conviction_score']),
            'latest_transaction_date': r['insider_coverage__latest_transaction_date'],
            'last_fetch_at': r['insider_coverage__last_fetch_at'],
            'next_fetch_at': r['insider_coverage__next_fetch_at'],
            'last_result': r['insider_coverage__last_result'] or '',
        } for r in rows])

    @action(detail=False, methods=['get'])
    def runs(self, request):
        """GET .../runs/?limit=30"""
        if not request.user.is_superuser:
            return self._denied()
        limit = int_param(request.query_params, 'limit', 30, 1, 500)
        return Response(InsiderFetchRunSerializer(InsiderFetchRun.objects.all()[:limit], many=True).data)

    @action(detail=False, methods=['post'], url_path='fetch-now')
    def fetch_now(self, request):
        """POST .../fetch-now/ {"company_ids": [1, 2], "months": 36, "dry_run": false}"""
        if not request.user.is_superuser:
            return self._denied()
        from django.core.cache import cache
        from core.tasks_insiders import LOCK_KEY, fetch_insider_filings_task, listed_companies
        company_ids = request.data.get('company_ids') or []
        running = cache.get(LOCK_KEY)
        if running and not company_ids:
            # A second walk of the due set has nothing to add; an explicit
            # list is dispatched and waits for the lock in the task.
            return Response({'error': 'An insider fetch is already running; try again when it finishes'},
                            status=status.HTTP_409_CONFLICT)
        if not isinstance(company_ids, list) or not all(isinstance(i, int) for i in company_ids):
            return Response({'error': 'company_ids must be a list of integers'},
                            status=status.HTTP_400_BAD_REQUEST)
        if len(company_ids) > 50:
            return Response({'error': 'At most 50 companies per manual fetch'},
                            status=status.HTTP_400_BAD_REQUEST)
        if company_ids:
            # The task only visits listed companies; say so here instead of
            # reporting a dispatch that will select nothing.
            listed_ids = set(listed_companies().filter(id__in=company_ids).values_list('id', flat=True))
            missing = [i for i in company_ids if i not in listed_ids]
            if missing:
                return Response({'error': 'Only active public companies with a ticker are fetched; '
                                          'these are not: ' + ', '.join(map(str, missing)),
                                 'company_ids': missing}, status=status.HTTP_400_BAD_REQUEST)
        months = request.data.get('months')
        if months is not None and (not isinstance(months, int) or not 1 <= months <= 120):
            return Response({'error': 'months must be 1-120'}, status=status.HTTP_400_BAD_REQUEST)
        dry_run = bool(request.data.get('dry_run', False))
        task = fetch_insider_filings_task.delay(company_ids=company_ids or None,
                                                limit=len(company_ids) or None,
                                                months=months, dry_run=dry_run)
        logger.info(f"[INSIDERS-ADMIN] {request.user.username} dispatched an insider fetch "
                    f"for {company_ids or 'the due set'} (task {task.id})"
                    f"{' behind the running fetch' if running else ''}")
        return Response({'task_id': task.id, 'company_ids': company_ids, 'months': months,
                         'dry_run': dry_run, 'queued_behind_running': bool(running)})

    @action(detail=False, methods=['post'], url_path='state')
    def set_state(self, request):
        """
        POST .../state/ {"company_id": 1, "status": "disabled"|"pending",
                         "symbol_override": "ABC:CNX", "notes": "..."}
        Setting a symbol override or re-enabling makes the company due now.
        """
        if not request.user.is_superuser:
            return self._denied()
        company_id = request.data.get('company_id')
        if not isinstance(company_id, int):
            return Response({'error': 'company_id is required'}, status=status.HTTP_400_BAD_REQUEST)
        if not Company.objects.filter(pk=company_id).exists():
            return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)
        state, _ = InsiderCoverageState.objects.get_or_create(company_id=company_id)
        new_status = request.data.get('status')
        if new_status:
            if new_status not in dict(InsiderCoverageState.STATUS_CHOICES):
                return Response({'error': 'invalid status'}, status=status.HTTP_400_BAD_REQUEST)
            state.status = new_status
            state.next_fetch_at = None if new_status == 'disabled' else timezone.now()
            state.consecutive_empty = 0
        if 'symbol_override' in request.data:
            state.symbol_override = (request.data.get('symbol_override') or '').strip().upper()[:24]
            if state.status != 'disabled':
                state.status = 'pending'
                state.next_fetch_at = timezone.now()
        if 'notes' in request.data:
            state.notes = (request.data.get('notes') or '')[:2000]
        state.save()
        return Response(InsiderCoverageStateSerializer(state).data)
