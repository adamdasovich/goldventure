"""
API Views for GoldVenture Platform
"""

import logging
import json
import requests
from django.core.cache import cache

from rest_framework import viewsets, status, permissions

from ..models import (
    Company, Project, ResourceEstimate, EconomicStudy,
    Financing, MarketData, NewsRelease, Document,
    SpeakerEvent, EventSpeaker, EventRegistration, EventQuestion, EventReaction,
    # Property Exchange models
    ProspectorProfile, PropertyListing, PropertyMedia, PropertyInquiry,
    PropertyWatchlist, SavedPropertySearch, ProspectorCommissionAgreement,
    InquiryMessage, FeaturedPropertyConfig,
    # News models
    NewsSource, NewsArticle, NewsScrapeJob,
    # Company Portal models
    CompanyResource, SpeakingEvent, CompanySubscription, SubscriptionInvoice,
    CompanyAccessRequest,
    # Investment Interest models
    InvestmentInterest, InvestmentInterestAggregate,
    # Store models
    StoreCategory, StoreProduct, StoreProductImage, StoreProductVariant,
    StoreDigitalAsset, StoreCart, StoreCartItem, StoreOrder, StoreOrderItem,
    StoreShippingRate, StoreProductShare, StoreRecentPurchase,
    StoreProductInquiry, UserStoreBadge,
    # Glossary
    GlossaryTerm, GlossaryTermSubmission,
    # Additional models for this module
    User,

)

from ..serializers import (
    CompanySerializer, CompanyDetailSerializer,
    ProjectSerializer, ProjectDetailSerializer,
    ResourceEstimateSerializer, EconomicStudySerializer,
    FinancingSerializer,
    MarketDataSerializer, NewsReleaseSerializer, DocumentSerializer,
    SpeakerEventListSerializer, SpeakerEventDetailSerializer,
    SpeakerEventCreateSerializer, EventQuestionSerializer, EventReactionSerializer,
    # Property Exchange serializers
    ProspectorProfileSerializer, PropertyListingListSerializer,
    PropertyListingDetailSerializer, PropertyListingCreateSerializer,
    PropertyMediaSerializer, PropertyInquirySerializer, PropertyWatchlistSerializer,
    SavedPropertySearchSerializer, PropertyChoicesSerializer,
    ProspectorCommissionAgreementSerializer, ProspectorCommissionAgreementCreateSerializer,
    # Inquiry message serializers
    InquiryMessageSerializer, InquiryMessageCreateSerializer, PropertyInquiryWithMessagesSerializer,
    # Company Portal serializers
    CompanyResourceSerializer, CompanyResourceCreateSerializer, CompanyResourceChoicesSerializer,
    SpeakingEventSerializer, SpeakingEventCreateSerializer, SpeakingEventListSerializer,
    SpeakingEventChoicesSerializer, CompanySubscriptionSerializer, CompanySubscriptionStatusSerializer,
    SubscriptionInvoiceSerializer,
    # Company Access Request serializers
    CompanyAccessRequestSerializer, CompanyAccessRequestCreateSerializer,
    CompanyAccessRequestReviewSerializer, CompanyAccessRequestChoicesSerializer,
    # Investment Interest serializers
    InvestmentInterestSerializer, InvestmentInterestCreateSerializer,
    InvestmentInterestAggregateSerializer, InvestmentInterestStatusSerializer,
    # Store serializers
    StoreCategorySerializer, StoreProductListSerializer, StoreProductDetailSerializer,
    StoreCartSerializer, StoreCartItemSerializer, StoreOrderSerializer,
    StoreShippingRateSerializer, StoreRecentPurchaseSerializer,
    StoreProductShareSerializer, StoreProductInquirySerializer,
    StoreProductInquiryCreateSerializer, UserStoreBadgeSerializer,
    AddToCartSerializer, UpdateCartItemSerializer, CheckoutSerializer,
    # Store Admin serializers
    StoreCategoryAdminSerializer, StoreProductAdminListSerializer,
    StoreProductAdminDetailSerializer, StoreProductAdminCreateSerializer,
    StoreProductImageAdminSerializer, StoreProductVariantAdminSerializer,
    StoreDigitalAssetAdminSerializer, StoreOrderAdminSerializer,
    # Glossary serializers
    GlossaryTermSerializer, GlossaryTermSubmissionSerializer,
    GlossaryTermSubmissionCreateSerializer,
)


# Configure logger for views
logger = logging.getLogger(__name__)

from ..constants import CacheTTL, Timeouts
from ..trading_calendar import today_et
from .query_params import int_param

from rest_framework.decorators import api_view, permission_classes, action
from rest_framework.permissions import IsAuthenticated, AllowAny, IsAuthenticatedOrReadOnly
from rest_framework.response import Response
from rest_framework.pagination import PageNumberPagination
from django.db.models import Count, Q





# ============================================================================
# STOCK QUOTE API
# ============================================================================

# Exchange suffix mapping for Yahoo Finance / Alpha Vantage ticker formats
_EXCHANGE_SUFFIXES = {
    'TSXV': '.V', 'TSX VENTURE': '.V', 'TSX-V': '.V', 'TSXVENTURE': '.V',
    'TSX': '.TO', 'TORONTO': '.TO', 'TORONTO STOCK EXCHANGE': '.TO',
    'CSE': '.CN', 'CANADIAN SECURITIES EXCHANGE': '.CN',
    'ASX': '.AX', 'AUSTRALIAN SECURITIES EXCHANGE': '.AX',
    'AIM': '.L', 'LSE': '.L', 'LONDON STOCK EXCHANGE': '.L',
}
# Canonical exchange code mapping
_EXCHANGE_CODES = {
    'TSXV': 'TSXV', 'TSX VENTURE': 'TSXV', 'TSX-V': 'TSXV', 'TSXVENTURE': 'TSXV',
    'TSX': 'TSX', 'TORONTO': 'TSX', 'TORONTO STOCK EXCHANGE': 'TSX',
    'CSE': 'CSE', 'CANADIAN SECURITIES EXCHANGE': 'CSE',
    'ASX': 'ASX', 'AUSTRALIAN SECURITIES EXCHANGE': 'ASX',
}


def _normalize_exchange(exchange: str) -> tuple:
    """Return (yahoo_ticker_suffix, exchange_code) for a given exchange string."""
    upper = exchange.upper() if exchange else ''
    suffix = _EXCHANGE_SUFFIXES.get(upper, '')
    code = _EXCHANGE_CODES.get(upper, upper)
    return suffix, code


def _build_quote_response(company, price, change, change_pct, volume, date_str, source, cache_ttl=300,
                          week_52_high=None, week_52_low=None):
    """Build, cache, and return a stock quote response.

    The 52-week range comes only from Yahoo; the other sources leave it null
    rather than approximating it from stored history, which for many
    companies covers less than a year.
    """
    response_data = {
        'ticker': company.ticker_symbol,
        'exchange': company.exchange,
        'price': price,
        'change': change,
        'change_percent': change_pct,
        'volume': volume,
        'week_52_high': week_52_high,
        'week_52_low': week_52_low,
        'date': date_str,
        'source': source,
        'cached': False,
    }
    cache_key = f'stock_quote_{company.id}'
    cache.set(cache_key, response_data, cache_ttl)
    return Response(response_data)


def _get_stockwatch_quote(ticker_symbol: str, exchange: str) -> dict:
    """
    Fetch real-time stock quote from StockWatch.com for Canadian stocks.
    StockWatch provides excellent coverage for TSX, TSXV, and CSE stocks.

    Data format from StockWatch table row:
    CSE - C | 0.5 | 0.98 | · | 0.99 | 1.0 | 0.99 | +0.06 | 6.5 | 189.7 | 183 | 98 | ...
    [exch] | [bid_size] | [bid] | [·] | [ask] | [ask_size] | [last] | [chg] | [%ch] | [vol] | ...
    """
    import requests
    from bs4 import BeautifulSoup
    import re

    try:
        # Build StockWatch URL based on exchange
        exchange_upper = exchange.upper() if exchange else ''
        if exchange_upper == 'CSE':
            stockwatch_symbol = f"C:{ticker_symbol}"
            exchange_prefix = 'CSE - C'
        elif exchange_upper == 'TSXV':
            stockwatch_symbol = f"V:{ticker_symbol}"
            exchange_prefix = 'TSX-V - V'
        elif exchange_upper == 'TSX':
            stockwatch_symbol = f"T:{ticker_symbol}"
            exchange_prefix = 'TSX - T'
        else:
            return {'error': f'StockWatch does not support exchange: {exchange}'}

        url = f"https://www.stockwatch.com/Quote/Detail?{stockwatch_symbol}"

        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
        }

        response = requests.get(url, headers=headers, timeout=Timeouts.DEFAULT)
        response.raise_for_status()

        soup = BeautifulSoup(response.text, 'html.parser')

        # Parse the quote data from StockWatch HTML
        price = None
        change = None
        change_percent = None
        volume = None

        # Find the data row for the primary exchange
        for row in soup.find_all('tr'):
            cells = row.find_all(['td', 'th'])
            if len(cells) >= 10:
                first_cell = cells[0].get_text(strip=True)

                # Match exchange pattern like "CSE - C" or similar
                if exchange_prefix in first_cell:
                    # Extract all cell text values
                    cell_texts = [c.get_text(strip=True) for c in cells]

                    # Based on observed format:
                    # 0: "CSE - C", 1: bid_size, 2: bid, 3: "·", 4: ask, 5: ask_size,
                    # 6: last, 7: change, 8: %change, 9: volume, 10: $volume, 11: trades

                    try:
                        # Last price is typically at index 6
                        if len(cell_texts) > 6:
                            price_text = cell_texts[6]
                            price_match = re.search(r'(\d+\.?\d*)', price_text)
                            if price_match:
                                price = float(price_match.group(1))

                        # Change is at index 7 (has +/- prefix)
                        if len(cell_texts) > 7:
                            change_text = cell_texts[7]
                            change_match = re.search(r'([+-]?\d+\.?\d*)', change_text)
                            if change_match:
                                change = float(change_match.group(1))

                        # Percent change is at index 8
                        if len(cell_texts) > 8:
                            pct_text = cell_texts[8]
                            pct_match = re.search(r'([+-]?\d+\.?\d*)', pct_text)
                            if pct_match:
                                change_percent = float(pct_match.group(1))

                        # Volume is at index 9 (in thousands)
                        if len(cell_texts) > 9:
                            vol_text = cell_texts[9].replace(',', '')
                            vol_match = re.search(r'(\d+\.?\d*)', vol_text)
                            if vol_match:
                                volume = int(float(vol_match.group(1)) * 1000)

                        if price:
                            break
                    except (ValueError, IndexError):
                        pass

        if not price:
            return {'error': f'Could not parse price from StockWatch for {ticker_symbol}'}

        return {
            'price': round(price, 4),
            'change': round(change, 4) if change else 0,
            'change_percent': round(change_percent, 2) if change_percent else 0,
            'volume': volume or 0,
            'day_high': price,
            'day_low': price,
            'source': 'stockwatch'
        }

    except requests.exceptions.RequestException as e:
        return {'error': f'StockWatch request error: {str(e)}'}
    except Exception as e:
        return {'error': f'StockWatch parsing error: {str(e)}'}




def _get_yahoo_finance_quote(ticker_symbol: str) -> dict:
    """
    Fetch real-time stock quote from Yahoo Finance using direct API.
    The yfinance library has issues with some Canadian stocks, so we use
    direct HTTP requests to the Yahoo Finance API instead.
    Returns dict with quote data or error.
    """
    try:
        url = f'https://query1.finance.yahoo.com/v8/finance/chart/{ticker_symbol}'
        params = {'interval': '1d', 'range': '5d'}
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}

        response = requests.get(url, params=params, headers=headers, timeout=Timeouts.DEFAULT)
        data = response.json()

        # Check for valid response
        if 'chart' not in data or 'result' not in data['chart'] or not data['chart']['result']:
            error_msg = data.get('chart', {}).get('error', {}).get('description', 'No data found')
            return {'error': f'Yahoo Finance: {error_msg}'}

        result = data['chart']['result'][0]
        meta = result.get('meta', {})

        price = meta.get('regularMarketPrice', 0)
        if not price or price <= 0:
            return {'error': f'No price data for {ticker_symbol}'}

        # `chartPreviousClose` is the close before the requested range, so with
        # range=5d it is a week old and the "daily" change came out as a 5-day
        # move (BAY showed -7.14% on a flat day). Change and previous close
        # are derived from `regularMarketChangePercent`, the same family as
        # `regularMarketPrice`, so the three agree; the `fullday*` keys take
        # in pre/post-market on US listings and can differ from it in sign.
        # Without the percent, the prior session is the second-to-last close
        # in the 5-day series, never chartPreviousClose (`meta.previousClose`
        # is null for TSXV symbols). Before the open, both paths describe the
        # previous session, as the stored StockPrice row for the day does.
        pct = meta.get('regularMarketChangePercent')
        if pct is not None and pct > -100:
            previous_close = price / (1 + pct / 100)
            change = price - previous_close
            change_percent = pct
        else:
            closes = [
                c for c in (result.get('indicators', {}).get('quote') or [{}])[0].get('close') or []
                if c is not None
            ]
            previous_close = closes[-2] if len(closes) >= 2 else None
            change = price - previous_close if previous_close else 0
            change_percent = (change / previous_close * 100) if previous_close else 0
            previous_close = previous_close or price

        volume = meta.get('regularMarketVolume', 0)
        day_high = meta.get('regularMarketDayHigh', price)
        day_low = meta.get('regularMarketDayLow', price)
        week_52_high = meta.get('fiftyTwoWeekHigh')
        week_52_low = meta.get('fiftyTwoWeekLow')

        return {
            'price': round(float(price), 4),
            'previous_close': round(float(previous_close), 4),
            'change': round(float(change), 4),
            'change_percent': round(float(change_percent), 2),
            'volume': int(volume) if volume else 0,
            'day_high': round(float(day_high), 4),
            'day_low': round(float(day_low), 4),
            'week_52_high': round(float(week_52_high), 4) if week_52_high else None,
            'week_52_low': round(float(week_52_low), 4) if week_52_low else None,
            'source': 'yahoo_finance'
        }
    except requests.RequestException as e:
        return {'error': f'Yahoo Finance request error: {str(e)}'}
    except (KeyError, ValueError, TypeError) as e:
        return {'error': f'Yahoo Finance parse error: {str(e)}'}




@api_view(['GET'])
@permission_classes([AllowAny])
def stock_quote(request, company_id):
    """
    Get real-time stock quote for a company.
    Tries: cache -> Yahoo Finance -> StockWatch -> Alpha Vantage -> database.

    2026-10-24: the live chain runs for signed-in callers only. An anonymous
    page view (or a crawl of every company page) used to make up to three
    outbound calls per company and could exhaust the 25-call-a-day Alpha
    Vantage key by breakfast; anonymous callers now get the stored close.
    """
    try:
        company = Company.objects.get(id=company_id)
    except Company.DoesNotExist:
        return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)

    if not company.ticker_symbol:
        return Response({'error': 'No ticker symbol configured for this company'}, status=status.HTTP_400_BAD_REQUEST)

    # Check cache first (5 minute TTL)
    cache_key = f'stock_quote_{company_id}'
    cached_data = cache.get(cache_key)
    if cached_data:
        cached_data['cached'] = True
        return Response(cached_data)

    # Toronto's date, not the droplet's UTC clock (a day ahead from 8 PM ET).
    today = today_et()
    ticker = company.ticker_symbol
    suffix, exchange_code = _normalize_exchange(company.exchange)
    api_ticker = f"{ticker}{suffix}" if suffix else ticker

    logger.debug(f"Stock quote lookup: {company.name} - exchange='{exchange_code}' ticker='{api_ticker}'")

    live = request.user.is_authenticated

    # 1. Yahoo Finance
    if live:
        result = _get_yahoo_finance_quote(api_ticker)
        if 'error' not in result and result.get('price', 0) > 0:
            return _build_quote_response(company, result['price'], result['change'],
                                         result['change_percent'], result['volume'], str(today), 'yahoo_finance',
                                         week_52_high=result.get('week_52_high'),
                                         week_52_low=result.get('week_52_low'))

    # 2. StockWatch (Canadian stocks only)
    if live and exchange_code in ('CSE', 'TSXV', 'TSX'):
        result = _get_stockwatch_quote(ticker, exchange_code)
        if 'error' not in result and result.get('price', 0) > 0:
            return _build_quote_response(company, result['price'], result['change'],
                                         result['change_percent'], result['volume'], str(today), 'stockwatch')

    # 3. Alpha Vantage (not CSE)
    if live and exchange_code != 'CSE':
        from mcp_servers.alpha_vantage import AlphaVantageServer
        quote_result = AlphaVantageServer(company_id=company_id)._get_quote(api_ticker)
        if 'error' not in quote_result and quote_result.get('price', 0) > 0:
            return _build_quote_response(
                company, quote_result.get('price', 0), quote_result.get('change', 0),
                float(quote_result.get('change_percent', '0')), quote_result.get('volume', 0),
                quote_result.get('latest_trading_day', str(today)), 'alpha_vantage')

    # 4. Database fallback (the only path for anonymous callers)
    # The latest stored close on or before today: the feed writes no row on
    # an exchange holiday or a weekend (2026-10-12), so an exact-date lookup
    # would miss exactly when the live sources are quietest.
    market_data = MarketData.objects.filter(company=company, date__lte=today).order_by('-date').first()
    if market_data:
        yesterday = MarketData.objects.filter(company=company, date__lt=market_data.date).order_by('-date').first()
        change, change_pct = 0.0, 0.0
        if yesterday and yesterday.close_price and yesterday.close_price > 0:
            change = float(market_data.close_price - yesterday.close_price)
            change_pct = (change / float(yesterday.close_price)) * 100
        return _build_quote_response(
            company, float(market_data.close_price), round(change, 4),
            round(change_pct, 2), market_data.volume, str(market_data.date),
            'database_fallback', cache_ttl=CacheTTL.SHORT)

    # No data from any source
    logger.warning(f"Stock quote failed for {company.name} ({ticker}:{exchange_code})")
    return Response(
        {'error': 'Unable to fetch stock data', 'ticker': ticker, 'exchange': company.exchange},
        status=status.HTTP_503_SERVICE_UNAVAILABLE
    )


@api_view(['GET'])
@permission_classes([AllowAny])
def top_movers(request):
    """
    Get top stock price movers (biggest % change) from the last trading session.

    GET /api/market/top-movers/?limit=5&days=1
    """
    from collections import defaultdict
    from datetime import timedelta
    from django.utils import timezone
    from ..models import MarketData, StockPrice

    limit = int_param(request.query_params, 'limit', default=5, lo=1, hi=20)
    days = int_param(request.query_params, 'days', default=7, lo=1, hi=30)

    cached = cache.get(f'top_movers_{limit}_{days}')
    if cached:
        cached['cached'] = True
        return Response(cached)

    # Toronto's date, not the droplet's UTC clock.
    today = today_et()

    # How far below the window start we will reach for the comparison price.
    # Covers weekends, holidays and a missed scrape, so a one-day change still
    # finds the previous session rather than giving up.
    GRACE_DAYS = 7

    # A "mover" has to be a comparison of two prices for the same company, in
    # the same currency, both recent enough to mean anything. Without these
    # three guards the endpoint happily divided a USD close by a CAD one and
    # reported -99.93% for Rocky Shore Gold, and because the result is sorted
    # by absolute change, that bad row led the homepage ticker.
    MAX_STALENESS_DAYS = 5
    stale_before = today - timedelta(days=MAX_STALENESS_DAYS)
    skipped = {'stale': 0, 'currency': 0, 'no_earlier': 0}

    companies = list(Company.objects.filter(
        is_active=True,
        ticker_symbol__isnull=False,
    ).exclude(ticker_symbol='').only('id', 'slug', 'name', 'ticker_symbol', 'exchange'))
    company_ids = [c.id for c in companies]

    # 2026-10-24: four queries for the whole market instead of up to four per
    # company (~1,600 on a cold cache). The latest row per company comes
    # from one DISTINCT ON query per table; the comparison rows from one
    # windowed query per table. A company whose latest close is stale is
    # skipped before its comparison row is looked for, so the window never
    # has to reach further back than `floor` — that moves a stale company
    # with no comparison row from the no_earlier bucket to the stale one,
    # which is the truer label anyway.
    row_fields = ('company_id', 'date', 'close_price', 'volume', 'currency')

    def latest_by_company(model):
        return {
            row['company_id']: row
            for row in model.objects.filter(company_id__in=company_ids)
            .order_by('company_id', '-date').distinct('company_id').values(*row_fields)
        }

    floor = stale_before - timedelta(days=days + GRACE_DAYS)

    def history_by_company(model):
        out = defaultdict(list)
        for row in model.objects.filter(
            company_id__in=company_ids, date__gte=floor,
        ).order_by('company_id', '-date').values(*row_fields):
            out[row['company_id']].append(row)
        return out

    latest_md, latest_sp = latest_by_company(MarketData), latest_by_company(StockPrice)
    history_md, history_sp = history_by_company(MarketData), history_by_company(StockPrice)

    def earlier_row(rows, window_floor, window_start):
        for row in rows:  # newest first
            if window_floor <= row['date'] <= window_start:
                return row
        return None

    movers = []
    for company in companies:
        latest = latest_md.get(company.id) or latest_sp.get(company.id)
        if not latest:
            continue

        # A price from three weeks ago is not a mover, and presenting it in a
        # live ticker states something untrue about right now.
        if latest['date'] < stale_before:
            skipped['stale'] += 1
            continue

        # Anchor the comparison window to the latest trading date we actually
        # hold, not to today's calendar date. Markets close at weekends and
        # holidays, and scrapes can miss a day; with days=1 on a Monday a
        # calendar-anchored window lands on the same row as `latest` and
        # reports 0.00% for the entire market. Anchoring to latest.date makes
        # "1 day" mean "the previous session we have", which is what the
        # metals ticker shows.
        window_start = latest['date'] - timedelta(days=days)
        window_floor = window_start - timedelta(days=GRACE_DAYS)

        earlier = earlier_row(history_md.get(company.id, ()), window_floor, window_start)
        if not earlier:
            earlier = earlier_row(history_sp.get(company.id, ()), window_floor, window_start)

        if not earlier or not earlier['close_price'] or float(earlier['close_price']) == 0:
            skipped['no_earlier'] += 1
            continue

        # Currency is per-row, not per-company: some records carry USD and some
        # CAD for the same ticker. Dividing across them produces a number that
        # means nothing. Note this is not "USD is wrong" — Equinox Gold is
        # legitimately USD-quoted with 144 valid rows.
        latest_currency = latest.get('currency')
        earlier_currency = earlier.get('currency')
        if latest_currency and earlier_currency and latest_currency != earlier_currency:
            skipped['currency'] += 1
            continue

        latest_price = float(latest['close_price'])
        earlier_price = float(earlier['close_price'])
        if earlier_price == 0:
            continue

        pct_change = ((latest_price - earlier_price) / earlier_price) * 100
        ticker = company.ticker_symbol or ''
        exchange = company.exchange or ''

        # Some ticker_symbol values already carry their exchange suffix, so
        # appending unconditionally produced labels like "VRR.V.TSXV" in the
        # homepage ticker. Only add the exchange when the symbol has none.
        if ticker and exchange and '.' not in ticker:
            display_ticker = f"{ticker}.{exchange.upper()}"
        else:
            display_ticker = ticker

        movers.append({
            'company_id': company.id,
            'company_slug': company.slug,
            'company_name': company.name,
            'ticker': display_ticker,
            'price': round(latest_price, 4),
            'change_percent': round(pct_change, 2),
            'change_amount': round(latest_price - earlier_price, 4),
            'volume': latest['volume'],
            'currency': latest.get('currency') or 'CAD',
            'date': latest['date'].isoformat(),
        })

    # Sort by absolute change for "biggest movers"
    movers.sort(key=lambda x: abs(x['change_percent']), reverse=True)

    result = {
        'movers': movers[:limit],
        'period_days': days,
        'total_analyzed': len(movers),
        # Reported so a collapse in coverage is visible rather than looking
        # like a quiet market.
        'skipped': skipped,
        'timestamp': timezone.now().isoformat(),
    }

    cache.set(f'top_movers_{limit}_{days}', result, 300)
    return Response(result)

