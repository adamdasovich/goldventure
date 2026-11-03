"""
API Views for GoldVenture Platform
"""

import logging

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

from rest_framework.decorators import api_view, permission_classes, action
from rest_framework.permissions import IsAuthenticated, AllowAny, IsAuthenticatedOrReadOnly
from rest_framework.response import Response
from rest_framework.pagination import PageNumberPagination
from django.db.models import Count, Q





# ============================================================================
# HOMEPAGE PLATFORM STATS
# ============================================================================

# The cache key, named here so check_counts drops the same one it compares
# against: the command deleted 'platform_stats_v2' after the view had moved
# to v4, and reported a stale payload as a data problem on every deploy.
PLATFORM_STATS_CACHE_KEY = 'platform_stats_v4'


@api_view(['GET'])
@permission_classes([AllowAny])
def platform_stats(request):
    """
    GET /api/platform-stats/
    Returns aggregate stats for the homepage. Cached for 10 minutes.
    """
    from django.core.cache import cache

    # Key is versioned: the payload gained fields on 2026-08-31 and the old
    # 10-minute cache would otherwise keep serving the previous shape, which
    # looks exactly like a deploy that did not take.
    # v3 (2026-09-15): corpus-size and freshness fields, so the numbers
    # printed are read, never typed. The counts are on /platform's step list;
    # the release and price stamps on the map's Socrates card.
    # v4 (2026-09-15): glossary_terms, printed on the platform map's Glossary
    # card, which was hardcoded at 110 for about an hour.
    cached = cache.get(PLATFORM_STATS_CACHE_KEY)
    if cached:
        return Response(cached)

    # Excludes soft-deleted rows. Identical today (396 either way) but the
    # unfiltered count silently inflates the moment a company is deleted, and
    # this figure is printed on the homepage.
    company_count = Company.objects.filter(is_deleted=False).count()
    project_count = Project.objects.count()
    financing_count = Financing.objects.filter(is_deleted=False).count()
    open_financing_count = Financing.objects.filter(is_closed=False, is_deleted=False).count()

    # Two different things, and the homepage was showing the smaller one.
    # NewsArticle is the industry feed scraped from outside publishers (~1.9k).
    # NewsRelease is company press releases, which is what the platform is
    # actually built on (~17.9k) and by far the more meaningful figure.
    news_article_count = NewsArticle.objects.count()
    news_release_count = NewsRelease.objects.count()

    from django.db.models import Max
    from core.models import NewsChunk, Document, ResourceEstimate, MarketData

    # Corpus size behind the assistant and the tools. All plain counts on
    # indexed tables; the 10-minute cache keeps them off the request path.
    summary_count = NewsRelease.objects.exclude(summary='').count()
    passage_count = NewsChunk.objects.count()
    document_count = Document.objects.count()
    resource_estimate_count = ResourceEstimate.objects.count()
    price_record_count = MarketData.objects.count()
    glossary_term_count = GlossaryTerm.objects.count()

    # Freshness, as timestamps rather than the word "real-time": when the
    # newest press release was filed, the latest price close on record, and
    # the last industry article scraped. The map's Socrates card prints the
    # first two; nothing prints the third yet.
    last_release_added = NewsRelease.objects.aggregate(t=Max('created_at'))['t']
    last_price_date = MarketData.objects.aggregate(d=Max('date'))['d']
    last_article_at = NewsArticle.objects.aggregate(t=Max('scraped_at'))['t']

    data = {
        'companies': company_count,
        'projects': project_count,
        'financings': financing_count,
        'open_financings': open_financing_count,
        'news_releases': news_release_count,
        # Kept so an older client cannot break on a missing key.
        'news_articles': news_article_count,
        'news_summaries': summary_count,
        'searchable_passages': passage_count,
        'documents': document_count,
        'resource_estimates': resource_estimate_count,
        'price_records': price_record_count,
        'glossary_terms': glossary_term_count,
        'last_release_added': last_release_added.isoformat() if last_release_added else None,
        'last_price_date': last_price_date.isoformat() if last_price_date else None,
        'last_article_at': last_article_at.isoformat() if last_article_at else None,
    }
    cache.set(PLATFORM_STATS_CACHE_KEY, data, 600)  # 10 minutes
    return Response(data)


# ============================================================================
# HOMEPAGE HERO SECTION CARDS API
# ============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
def hero_section_data(request):
    """
    Get data for the three hero section cards on the homepage.
    Cached for 2 minutes to reduce DB load on every page visit.
    """
    from django.utils import timezone
    from django.core.cache import cache

    cached = cache.get('hero_section_data')
    if cached:
        return Response(cached)
    from datetime import timedelta

    now = timezone.now()
    events_window_end = now + timedelta(days=14)
    one_hour_ago = now - timedelta(hours=1)

    # Card 1: Upcoming Speaking Events (next 14 days)
    # Show events scheduled within 14 days, remove events 1 hour after start
    upcoming_events = SpeakerEvent.objects.filter(
        Q(status='scheduled') | Q(status='live'),
        scheduled_start__lte=events_window_end,
        scheduled_start__gte=one_hour_ago
    ).select_related('company').prefetch_related('speakers__user').order_by('scheduled_start')[:5]

    events_data = []
    for event in upcoming_events:
        # Determine if event is live or upcoming
        is_live = event.status == 'live' or (
            event.scheduled_start <= now <= event.scheduled_end if event.scheduled_end else False
        )
        events_data.append({
            'id': event.id,
            'title': event.title,
            'company_id': event.company.id,
            'company_slug': event.company.slug,
            'company_name': event.company.name,
            'company_ticker': event.company.ticker_symbol,
            'scheduled_start': event.scheduled_start.isoformat(),
            'scheduled_end': event.scheduled_end.isoformat() if event.scheduled_end else None,
            'status': 'live' if is_live else 'upcoming',
            'format': event.format,
            'registered_count': event.registrations.count(),
        })

    # Card 2: Active Financing Opportunities
    # Match the admin "Reviewed Financing" definition: any financing that hasn't
    # been explicitly closed. The status enum (announced/closing/closed/cancelled)
    # is independent of the is_closed flag — a curator may flip is_closed without
    # touching status, so is_closed is the source of truth for "still open".
    open_financings_qs = Financing.objects.filter(is_closed=False, is_deleted=False)
    total_open_count = open_financings_qs.count()
    active_financings = open_financings_qs.select_related('company').order_by('-announced_date')[:5]

    financings_data = []
    for financing in active_financings:
        financings_data.append({
            'id': financing.id,
            'company_id': financing.company.id,
            'company_slug': financing.company.slug,
            'company_name': financing.company.name,
            'company_ticker': financing.company.ticker_symbol,
            'financing_type': financing.financing_type,
            'financing_type_display': financing.get_financing_type_display(),
            'amount_raised_usd': float(financing.amount_raised_usd) if financing.amount_raised_usd else None,
            'closing_date': financing.closing_date.isoformat() if financing.closing_date else None,
            'status': financing.status,
        })

    # Card 3: Featured Property Listing
    featured_property = None
    # 2026-10-24: a GET no longer writes on every cache miss. The config row
    # is read as it stands; the rotation (and the first pick, when the row
    # has no listing) runs inside a one-hour cache.add lock, so at most one
    # request an hour does it and a cache-busting crawl cannot rewrite the
    # row per visit.
    config = FeaturedPropertyConfig.objects.select_related('listing').first()
    needs_rotation = config is not None and (
        (config.next_auto_rotation and now >= config.next_auto_rotation and not config.is_manual_selection)
        or not config.listing
    )
    if config is None or needs_rotation:
        if cache.add('hero_featured_rotation_lock', 1, 3600):
            config = FeaturedPropertyConfig.get_current_featured()
            if config.next_auto_rotation and now >= config.next_auto_rotation and not config.is_manual_selection:
                config = FeaturedPropertyConfig.rotate_featured_property()
            # If no property is set but there are active listings, pick one
            if not config.listing:
                active_listings = PropertyListing.objects.filter(status='active')
                if active_listings.exists():
                    from random import choice
                    config.listing = choice(list(active_listings))
                    # Set next rotation to next Monday
                    days_until_monday = (7 - now.weekday()) % 7
                    if days_until_monday == 0:
                        days_until_monday = 7
                    next_monday = (now + timedelta(days=days_until_monday)).replace(
                        hour=0, minute=0, second=0, microsecond=0
                    )
                    config.next_auto_rotation = next_monday
                    config.save()
        elif config is None:
            config = FeaturedPropertyConfig()

    if config.listing:
        listing = config.listing
        # Get primary image
        primary_image = listing.media.filter(media_type='image', is_primary=True).first()
        if not primary_image:
            primary_image = listing.media.filter(media_type='image').first()

        featured_property = {
            'id': listing.id,
            'slug': listing.slug,
            'title': listing.title,
            'summary': listing.summary,
            'location': f"{listing.nearest_town}, {listing.province_state}" if listing.nearest_town else listing.province_state,
            'country': listing.get_country_display(),
            'primary_mineral': listing.get_primary_mineral_display(),
            'total_hectares': float(listing.total_hectares) if listing.total_hectares else None,
            'asking_price': float(listing.asking_price) if listing.asking_price else None,
            'price_currency': listing.price_currency,
            'listing_type': listing.get_listing_type_display(),
            'exploration_stage': listing.get_exploration_stage_display(),
            'primary_image_url': primary_image.file_url if primary_image else None,
            'next_rotation': config.next_auto_rotation.isoformat() if config.next_auto_rotation else None,
            'is_manual_selection': config.is_manual_selection,
        }

    response_data = {
        'upcoming_events': events_data,
        'active_financings': financings_data,
        'total_open_financings': total_open_count,
        'featured_property': featured_property,
    }
    cache.set('hero_section_data', response_data, 120)  # 2 minutes
    return Response(response_data)




@api_view(['POST'])
@permission_classes([IsAuthenticated])
def set_featured_property(request):
    """
    Set a specific property as featured (superuser only).

    POST /api/hero-section/set-featured/
    Body: { "listing_id": 123 }
    """
    if not request.user.is_superuser:
        return Response(
            {'error': 'Only superusers can set featured properties'},
            status=status.HTTP_403_FORBIDDEN
        )

    listing_id = request.data.get('listing_id')
    if not listing_id:
        return Response(
            {'error': 'listing_id is required'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        listing = PropertyListing.objects.get(id=listing_id, status='active')
    except PropertyListing.DoesNotExist:
        return Response(
            {'error': 'Property listing not found or not active'},
            status=status.HTTP_404_NOT_FOUND
        )

    from django.utils import timezone
    from datetime import timedelta

    config = FeaturedPropertyConfig.get_current_featured()
    config.listing = listing
    config.is_manual_selection = True
    config.selected_by = request.user
    # Next auto-rotation is still next Monday, but won't trigger since is_manual_selection=True
    now = timezone.now()
    days_until_monday = (7 - now.weekday()) % 7
    if days_until_monday == 0:
        days_until_monday = 7
    next_monday = (now + timedelta(days=days_until_monday)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    config.next_auto_rotation = next_monday
    config.save()

    return Response({
        'message': f'Featured property set to: {listing.title}',
        'listing_id': listing.id,
        'listing_title': listing.title,
        'next_auto_rotation': config.next_auto_rotation.isoformat(),
    })




@api_view(['POST'])
@permission_classes([IsAuthenticated])
def reset_featured_property(request):
    """
    Reset featured property to auto-rotation mode (superuser only).

    POST /api/hero-section/reset-featured/
    """
    if not request.user.is_superuser:
        return Response(
            {'error': 'Only superusers can reset featured properties'},
            status=status.HTTP_403_FORBIDDEN
        )

    config = FeaturedPropertyConfig.rotate_featured_property()

    return Response({
        'message': 'Featured property reset to auto-rotation',
        'listing_id': config.listing.id if config.listing else None,
        'listing_title': config.listing.title if config.listing else None,
        'next_auto_rotation': config.next_auto_rotation.isoformat() if config.next_auto_rotation else None,
    })

