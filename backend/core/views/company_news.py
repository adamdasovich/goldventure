"""
API Views for GoldVenture Platform
"""

import logging
from datetime import datetime
from django.core.cache import cache

from rest_framework import viewsets, status, permissions

from ..models import (
    Company, Project, ResourceEstimate, EconomicStudy,
    Financing, MarketData, NewsRelease, Document,
    SpeakerEvent, EventSpeaker, EventRegistration, EventQuestion, EventReaction,
    # Property Exchange models
    ProspectorProfile, PropertyListing, PropertyMedia, PropertyInquiry,
    PropertyWatchlist, ProspectorCommissionAgreement,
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
    PropertyChoicesSerializer,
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

from rest_framework.decorators import api_view, permission_classes, action
from rest_framework.permissions import IsAuthenticated, AllowAny, IsAuthenticatedOrReadOnly
from rest_framework.response import Response
from rest_framework.pagination import PageNumberPagination
from django.db.models import Count, Q





# ============================================================================
# NEWS SCRAPING API
# ============================================================================

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def scrape_company_news(request, company_id):
    """
    Scrape and classify company news releases from their website.
    Requires authentication to prevent DoS via repeated scraping.

    POST /api/companies/<company_id>/scrape-news/

    Returns:
        {
            "status": "success",
            "message": "Scraped 10 news releases",
            "financial_count": 3,
            "non_financial_count": 7,
            "last_scraped": "2025-01-15T10:30:00Z"
        }
    """
    try:
        company = Company.objects.get(id=company_id, is_active=True)
    except Company.DoesNotExist:
        return Response(
            {'error': 'Company not found'},
            status=status.HTTP_404_NOT_FOUND
        )

    if not company.website:
        return Response(
            {'error': 'Company website not configured'},
            status=status.HTTP_400_BAD_REQUEST
        )

    # Check cache - don't scrape if done within last 24 hours
    cache_key = f'news_scrape_{company_id}'
    last_scrape_data = cache.get(cache_key)

    if last_scrape_data:
        time_since_scrape = datetime.now() - datetime.fromisoformat(last_scrape_data['timestamp'])
        if time_since_scrape.total_seconds() < 86400:  # 24 hours
            return Response({
                'status': 'cached',
                'message': 'News releases were recently scraped',
                'last_scraped': last_scrape_data['timestamp'],
                'financial_count': last_scrape_data['financial_count'],
                'non_financial_count': last_scrape_data['non_financial_count']
            })

    try:
        # Trigger async Celery task for news scraping
        from ..tasks import scrape_company_news_task

        task = scrape_company_news_task.delay(company_id)

        # Write the throttle marker. Nothing ever set this key before, so the
        # cache check above could never fire and any authenticated user could
        # queue unlimited browser-heavy crawls. A 1-hour TTL blocks the spam
        # loop while keeping the documented manual re-trigger workflow usable.
        cache.set(cache_key, {
            'timestamp': datetime.now().isoformat(),
            'financial_count': 0,
            'non_financial_count': 0,
        }, 3600)

        return Response({
            'status': 'processing',
            'message': 'News scraping started in background',
            'task_id': task.id
        }, status=status.HTTP_202_ACCEPTED)

    except Exception as e:
        logger.error(f"scrape_company_news error for company {company_id}: {str(e)}")
        return Response(
            {'error': 'Failed to start news scraping. Please try again later.'},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )




@api_view(['GET'])
@permission_classes([IsAuthenticated])
def check_scrape_status(request, task_id):
    """
    Check the status of a background news scraping task.

    GET /api/tasks/<task_id>/status/

    Returns:
        {
            "state": "PENDING|STARTED|SUCCESS|FAILURE",
            "result": {...task result if completed...}
        }
    """
    from celery.result import AsyncResult

    task_result = AsyncResult(task_id)

    if task_result.state == 'PENDING':
        response = {
            'state': task_result.state,
            'status': 'Task is waiting to be processed...'
        }
    elif task_result.state == 'STARTED':
        response = {
            'state': task_result.state,
            'status': 'Task is currently running...'
        }
    elif task_result.state == 'SUCCESS':
        response = {
            'state': task_result.state,
            'result': task_result.result
        }
    elif task_result.state == 'FAILURE':
        # SECURITY: Log the actual error but don't expose internal details
        logger.error(f"Task {task_id} failed: {str(task_result.info)}")
        response = {
            'state': task_result.state,
            'error': 'Task processing failed. Please try again later.'
        }
    else:
        response = {
            'state': task_result.state,
            'status': 'Unknown state'
        }

    return Response(response)




# A company with no release on file in this many days gets the quiet line on
# its news tab (2026-12-04, the personality layer's empty states).
QUIET_DAYS = 90


def next_mda_due(company, today):
    """The regulatory deadline of the next MD&A still to come: the first
    fiscal quarter-end whose deadline is today or later and whose filing is
    not in the catalogue yet (an MD&A goes out with every interim and annual
    statement: 60 / 120 days after the period for a venture issuer, 45 / 90
    on the TSX). None when the company's year-end has not been learned.
    The hunt's own `awaiting_deadline` is this date plus ten days of grace
    for the website posting, so it is not the date to print."""
    from datetime import timedelta

    from mcp_servers.financial_hunter import (
        FILING_GRACE_DAYS, filing_deadline, is_venture_issuer, month_end, next_period_end,
    )

    from ..models import FinancialDocument, FinancialHuntState

    state = FinancialHuntState.objects.filter(company=company).first()
    fye = state.fiscal_year_end_month if state else None
    if not fye:
        return None
    venture = is_venture_issuer(company.exchange)
    filed = set(FinancialDocument.objects.filter(company=company, period_end__isnull=False)
                .values_list('period_end', flat=True))
    period = month_end(today.year - 1, fye)
    for _ in range(12):
        due = filing_deadline(period, fye, venture) - timedelta(days=FILING_GRACE_DAYS)
        if due >= today and period not in filed:
            return due
        period = next_period_end(period, fye)
    return None


def quiet_block(company, today=None) -> dict:
    """What the profile's empty lines need, each a fact on file: the newest
    and the oldest release dates, whether the newest is over QUIET_DAYS old
    (or there is none), and then the next MD&A's due date."""
    from django.db.models import Max, Min

    from ..trading_calendar import today_et

    today = today or today_et()
    span = (NewsRelease.objects.filter(NewsRelease.shown_q(), company=company, release_date__isnull=False)
            .aggregate(first=Min('release_date'), last=Max('release_date')))
    first, last = span['first'], span['last']
    quiet = last is None or (today - last).days > QUIET_DAYS
    due = next_mda_due(company, today) if quiet else None
    return {
        'quiet_days': QUIET_DAYS if quiet else None,
        'first_release_date': first.isoformat() if first else None,
        'last_release_date': last.isoformat() if last else None,
        'next_mda_due': due.isoformat() if due else None,
    }


@api_view(['GET'])
@permission_classes([AllowAny])
def company_news_releases(request, company_id):
    """
    Get news releases for a company, separated by financial and company updates.

    GET /api/companies/<company_id>/news-releases/

    Returns:
        {
            "financial": [...5 most recent financing news from NewsRelease...],
            "non_financial": [...20 most recent news...],
            "last_updated": "2025-01-15T10:30:00Z"
        }

    Financial news is the company's releases typed 'financing'.
    Company updates come from NewsRelease (all news).

    `?fields=id,title,...` keeps only those keys on every item of both
    buckets (unknown names are ignored; absent or empty, the items are
    returned whole). The company profile's build-time fetch uses it: the
    `financial` bucket carries `full_text`, which put one company's payload
    at 3.3 MB, over Next's 2 MB fetch-cache ceiling, so the page re-fetched
    the whole list on every revalidation.
    """
    try:
        company = Company.objects.get(id=company_id, is_active=True)
    except Company.DoesNotExist:
        return Response(
            {'error': 'Company not found'},
            status=status.HTTP_404_NOT_FOUND
        )

    # Financing releases only. This filtered on is_material, which is also
    # true of drill, resource, study and M&A releases, so the "financial"
    # bucket carried any recent result (Discovery Silver's showed its drill
    # and award releases).
    financial_releases = NewsRelease.objects.filter(
        NewsRelease.shown_q(),
        company=company,
        release_type='financing',
    ).order_by('-release_date')[:5]
    financial_data = NewsReleaseSerializer(financial_releases, many=True).data

    # Company news from NewsRelease, which the daily scraper writes.
    # A row judged not a release (shown_q) stays out of every public list.
    news_releases = NewsRelease.objects.filter(NewsRelease.shown_q(), company=company).order_by('-release_date')[:20]
    non_financial_data = []
    last_updated = None
    from .. import adjective_assay
    cuts = adjective_assay.cutoffs() or ()

    for news in news_releases:
        news_item = {
            'id': news.id,
            'title': news.title,
            'release_date': str(news.release_date) if news.release_date else None,
            'release_type': news.release_type or 'general',
            'summary': news.summary or '',
            'url': news.url,
            'is_material': news.is_material or False,
            # The Adjective Assay's band (core/adjective_assay.py), or None.
            'assay': adjective_assay.band_info(news.assay_score, cuts, news.assay_version),
        }
        non_financial_data.append(news_item)
    if news_releases.exists():
        latest = news_releases.first()
        last_updated = str(latest.updated_at) if latest and latest.updated_at else None

    wanted = {
        f.strip() for f in (request.query_params.get('fields') or '').split(',')
        if f.strip()
    }
    if wanted:
        financial_data = [
            {k: v for k, v in item.items() if k in wanted} for item in financial_data
        ]
        non_financial_data = [
            {k: v for k, v in item.items() if k in wanted} for item in non_financial_data
        ]

    return Response({
        'financial': financial_data,
        'non_financial': non_financial_data,
        'last_updated': last_updated,
        'financial_count': len(financial_data),
        'non_financial_count': len(non_financial_data),
        **quiet_block(company),
    })



# Word boundary cut for the archive excerpt. 240 characters is about two
# sentences of a press release lead, enough to say what the release is about
# without republishing it.
_EXCERPT_LEN = 240


def _excerpt(text):
    text = ' '.join((text or '').split())
    if not text:
        return ''
    if len(text) <= _EXCERPT_LEN:
        return text
    cut = text[:_EXCERPT_LEN]
    boundary = cut.rfind(' ')
    if boundary > 120:
        cut = cut[:boundary]
    return cut.rstrip(',;:-') + '…'


@api_view(['GET'])
@permission_classes([AllowAny])
def company_news_archive(request, company_id):
    """
    Every stored news release for a company, newest first.

    GET /api/companies/<company_id>/news-archive/

    Backs the server-rendered /companies/{slug}/news page. Unlike
    `company_news_releases` above it is not capped at 20: the page lists the
    whole archive (median 33 releases, maximum ~425 on 2026-09-14), so one
    round trip returns it all rather than paginating a list that fits in a
    single response.

    `summary` is the AI summary from core/news_summaries.py where one has
    been written; `excerpt` is the lead of `full_text` where the crawler
    captured it. The frontend prefers summary, then excerpt.
    """
    try:
        company = Company.objects.get(id=company_id, is_active=True, is_deleted=False)
    except Company.DoesNotExist:
        return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)

    rows = (
        NewsRelease.objects.filter(NewsRelease.shown_q(), company=company)
        .order_by('-release_date', '-id')
        .values('id', 'title', 'release_date', 'release_type', 'url', 'is_material', 'full_text', 'summary',
                'assay_score', 'assay_version')
    )
    from .. import adjective_assay
    cuts = adjective_assay.cutoffs() or ()
    releases = [
        {
            'id': r['id'],
            'title': r['title'],
            'release_date': r['release_date'].isoformat() if r['release_date'] else None,
            'release_type': r['release_type'] or 'other',
            'url': r['url'],
            'is_material': bool(r['is_material']),
            'summary': r['summary'] or '',
            'excerpt': _excerpt(r['full_text']),
            'assay': adjective_assay.band_info(r['assay_score'], cuts, r['assay_version']),
        }
        for r in rows
    ]
    dated = [r['release_date'] for r in releases if r['release_date']]
    return Response({
        'company': {'id': company.id, 'name': company.name, 'slug': company.slug},
        'count': len(releases),
        'newest': max(dated) if dated else None,
        'oldest': min(dated) if dated else None,
        'releases': releases,
    })


# Longest window the cross-company feed will serve. /news reads 7 days and
# the per-commodity pages 30; anything past 90 is an archive question and
# belongs on the per-company pages.
_FEED_MAX_DAYS = 90
_FEED_DEFAULT_DAYS = 7


@api_view(['GET'])
@permission_classes([AllowAny])
def news_release_feed(request):
    """
    Press releases from every active company over the last N days, newest
    first.

    GET /api/news/releases/?days=7

    Backs /news and /news/{commodity}. Each row carries the issuing company
    and the distinct primary commodities of its active projects, so one
    fetch of the 30-day window lets the frontend cut every commodity page
    and count them for the sitemap without a query per facet.
    """
    from datetime import timedelta
    from django.db.models import Prefetch
    from django.db.models.functions import Left
    from ..trading_calendar import today_et

    try:
        days = int(request.query_params.get('days', _FEED_DEFAULT_DAYS))
    except (TypeError, ValueError):
        return Response({'error': 'days must be an integer'}, status=status.HTTP_400_BAD_REQUEST)
    days = max(1, min(days, _FEED_MAX_DAYS))

    # 2026-10-24: cached per window for five minutes. /news and every
    # commodity page call this on each render; the 90-day window used to
    # load every release body in full, uncached, for a 240-character excerpt.
    feed_cache_key = f'news_release_feed_{days}'
    cached = cache.get(feed_cache_key)
    if cached is not None:
        return Response(cached)

    # Toronto's date: the droplet is UTC and a day ahead from 8 PM ET.
    until = today_et()
    since = until - timedelta(days=days)

    rows = (
        NewsRelease.objects.filter(
            NewsRelease.shown_q(),
            release_date__gte=since,
            release_date__lte=until,
            company__is_active=True,
            company__is_deleted=False,
        )
        .select_related('company')
        # The excerpt is cut at 240 characters on a word boundary, so the
        # first 320 of the body are all it can need; the database trims the
        # column instead of shipping whole releases.
        .annotate(excerpt_src=Left('full_text', 320))
        .only(
            'id', 'title', 'release_date', 'release_type', 'url', 'is_material', 'summary',
            'assay_score', 'assay_version',
            'company__id', 'company__name', 'company__slug', 'company__ticker_symbol',
            'company__exchange', 'company__status',
        )
        .prefetch_related(
            Prefetch(
                'company__projects',
                queryset=Project.objects.filter(is_active=True).only('id', 'company_id', 'primary_commodity'),
            )
        )
        .order_by('-release_date', 'company__name', '-id')
    )

    from .. import adjective_assay
    cuts = adjective_assay.cutoffs() or ()
    releases = []
    company_ids = set()
    for r in rows:
        c = r.company
        company_ids.add(c.id)
        commodities = sorted({
            (p.primary_commodity or '').strip().lower()
            for p in c.projects.all()
            if (p.primary_commodity or '').strip()
        })
        releases.append({
            'id': r.id,
            'title': r.title,
            'release_date': r.release_date.isoformat() if r.release_date else None,
            'release_type': r.release_type or 'other',
            'url': r.url,
            'is_material': bool(r.is_material),
            'summary': r.summary or '',
            'excerpt': _excerpt(r.excerpt_src),
            'assay': adjective_assay.band_info(r.assay_score, cuts, r.assay_version),
            'company': {
                'id': c.id,
                'name': c.name,
                'slug': c.slug,
                'ticker_symbol': c.ticker_symbol,
                'exchange': c.exchange,
                'status': c.status,
            },
            'commodities': commodities,
        })

    payload = {
        'days': days,
        'since': since.isoformat(),
        'until': until.isoformat(),
        'count': len(releases),
        'company_count': len(company_ids),
        'releases': releases,
    }
    cache.set(feed_cache_key, payload, 300)
    return Response(payload)
