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
from ..query_guard import guard_query_params
from .query_params import date_param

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
# CLOSED FINANCINGS API (For /closed-financings page)
# ============================================================================

@api_view(['GET'])
@permission_classes([IsAuthenticated])
@guard_query_params("company", "date_from", "date_to", "financing_type", "sort_by", "sort_order")
def closed_financings_list(request):
    """
    List all closed financings for display on the /closed-financings page.

    GET /api/closed-financings/

    Query Parameters:
    - company: Filter by company name (partial match)
    - financing_type: Filter by financing type
    - date_from: Filter by closing date (YYYY-MM-DD)
    - date_to: Filter by closing date (YYYY-MM-DD)
    - sort_by: Sort field (closed_at, company, amount, closing_date)
    - sort_order: asc or desc (default: desc)

    Access Control:
    - Currently: All authenticated users can access
    - Future: Set CLOSED_FINANCINGS_REQUIRES_SUBSCRIPTION = True to restrict to paying users
    """
    from core.models import Company, Financing
    from django.db.models import Q

    # ========== ACCESS CONTROL ==========
    # Set this to True to restrict access to paying users only
    CLOSED_FINANCINGS_REQUIRES_SUBSCRIPTION = False

    if CLOSED_FINANCINGS_REQUIRES_SUBSCRIPTION:
        # Check if user has an active subscription
        # TODO: Implement subscription check when payment system is ready
        # Example: if not request.user.has_active_subscription:
        #     return Response({'error': 'Subscription required'}, status=403)
        pass
    # ====================================

    # Base queryset - only closed financings
    queryset = (
        Financing.objects.filter(is_closed=True, is_deleted=False)
        .select_related('company', 'closed_by', 'source_news_flag__news_release')
        .defer('source_news_flag__news_release__search_vector')
        .prefetch_related('structures', 'amendments__source_news_flag__news_release', 'amendments__created_by')
    )

    # Apply filters
    company_filter = request.query_params.get('company')
    if company_filter:
        queryset = queryset.filter(Company.name_q(company_filter, 'company__'))

    financing_type_filter = request.query_params.get('financing_type')
    if financing_type_filter:
        queryset = queryset.filter(financing_type=financing_type_filter)

    # 2026-10-24: a malformed date raised inside the ORM (a 500); 400 now.
    date_from = date_param(request.query_params, 'date_from')
    if date_from:
        queryset = queryset.filter(closing_date__gte=date_from)

    date_to = date_param(request.query_params, 'date_to')
    if date_to:
        queryset = queryset.filter(closing_date__lte=date_to)

    # Sorting
    sort_by = request.query_params.get('sort_by', 'closed_at')
    sort_order = request.query_params.get('sort_order', 'desc')

    sort_mapping = {
        'closed_at': 'closing_date',
        'company': 'company__name',
        'amount': 'amount_raised_usd',
        'closing_date': 'closing_date',
        'announced_date': 'announced_date',
    }

    sort_field = sort_mapping.get(sort_by, 'closed_at')
    if sort_order == 'desc':
        sort_field = f'-{sort_field}'

    queryset = queryset.order_by(sort_field)

    # One serializer shared with /open-financings (FinancingRowSerializer):
    # the two hand-built dicts that lived here and there had drifted apart.
    from ..insider_signals import participation_by_financing
    from ..serializers import FinancingRowSerializer
    financings = list(queryset)
    # Insider take-up per round, one query for the page.
    context = {'insider_participation': participation_by_financing(financings)}
    data = []
    for financing in financings:
        row = FinancingRowSerializer(financing, context=context).data
        row['company_id'] = financing.company_id
        data.append(row)

    # Get available financing types for filter dropdown
    financing_types = [
        {'value': ft[0], 'label': ft[1]}
        for ft in Financing.FINANCING_TYPES
    ]

    return Response({
        'count': len(data),
        'results': data,
        'financing_types': financing_types,
    })




@api_view(['POST'])
@permission_classes([IsAuthenticated])
def create_closed_financing(request):
    """
    Record a closed financing.

    POST /api/closed-financings/create/
    {
        "company_id": 123,
        "closes_financing_id": 404,        // optional: the OPEN round this release closes
        "supersede_ids": [386],            // optional: other open rounds this closing makes redundant
        "source_news_flag_id": 456,        // optional: the flag being reviewed
        "financing_type": "private_placement",
        "is_life": true,
        "amount_raised_usd": 5000000,
        "structures": [
            {"kind": "wc_units", "amount": 3000000, "price": 0.15, "warrants_per_unit": 0.5,
             "warrant_strike_price": 0.20, "warrant_expiry_date": "2028-01-15"},
            {"kind": "ft_shares", "amount": 2000000, "price": 0.18}
        ],
        "announced_date": "2024-12-01", "closing_date": "2024-12-15",
        "lead_agent": "...", "use_of_proceeds": "...", "press_release_url": "...", "notes": "..."
    }

    With closes_financing_id the named open round is closed IN PLACE: every
    field sent overwrites the announced term, the announced terms go on a
    'close' amendment, and the response carries `comparison` (announced vs
    closed). Without it a new row is created already closed (a round that
    was never tracked while open). Nothing is soft-deleted unless it is
    named in supersede_ids; the old ±30-day auto-delete is gone.

    Superuser access required.
    """
    from core import financing_lifecycle as lifecycle
    from core.models import Financing, Company, NewsReleaseFlag

    if not request.user.is_superuser:
        return Response(
            {'error': 'Only superusers can add closed financings'},
            status=status.HTTP_403_FORBIDDEN
        )

    company_id = request.data.get('company_id')
    if not company_id:
        return Response({'error': 'company_id is required'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        company = Company.objects.get(id=company_id)
    except (Company.DoesNotExist, ValueError, TypeError):
        return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)

    target = None
    closes_id = request.data.get('closes_financing_id')
    if closes_id:
        target = Financing.objects.filter(id=closes_id, is_deleted=False).first()
        if target is None:
            return Response({'error': 'closes_financing_id: financing not found'}, status=status.HTTP_404_NOT_FOUND)

    source_news_flag = None
    flag_id = request.data.get('source_news_flag_id')
    if flag_id:
        source_news_flag = NewsReleaseFlag.objects.filter(id=flag_id).first()
        if source_news_flag is None:
            logger.warning(f"NewsReleaseFlag {flag_id} not found")

    supersede_ids = request.data.get('supersede_ids') or []
    if not isinstance(supersede_ids, list):
        return Response({'error': 'supersede_ids must be a list'}, status=status.HTTP_400_BAD_REQUEST)

    raw_structures = request.data.get('structures')
    try:
        structures = lifecycle.parse_structures(raw_structures) if raw_structures is not None else None
        # A brand-new closed row must say what it sold; the type decides
        # whether structures are needed, and validate() checks that.
        if target is None and structures is None:
            structures = []
        financing, amendment, comparison = lifecycle.close(
            target, company, request.data, structures, request.user,
            source_flag=source_news_flag, supersede_ids=supersede_ids,
        )
    except lifecycle.FinancingError as exc:
        return Response({'error': 'validation', 'detail': exc.errors}, status=status.HTTP_400_BAD_REQUEST)
    except Exception as e:
        logger.exception(f"Error creating closed financing: {e}; request data: {request.data}")
        return Response({'error': f'Failed to create financing: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    return Response({
        'message': 'Financing closed' if target is not None else 'Closed financing created successfully',
        'financing': FinancingSerializer(financing, context={'request': request}).data,
        'closed_in_place': target is not None,
        'comparison': comparison,
        'amendment_id': amendment.id if amendment else None,
        # Kept for older clients that print "(N duplicate round(s) removed)".
        'duplicates_removed': len(comparison.get('superseded_ids') or []),
        'news_flag_updated': source_news_flag is not None,
    }, status=status.HTTP_201_CREATED)




@api_view(['PUT', 'PATCH'])
@permission_classes([IsAuthenticated])
def update_closed_financing(request, financing_id):
    """
    Update an existing closed financing.

    PUT/PATCH /api/closed-financings/<id>/update/

    Request Body (all fields optional for PATCH):
    {
        "financing_type": "private_placement",
        "amount_raised_usd": 5000000,
        "price_per_share": 0.15,
        "shares_issued": 33333333,
        "has_warrants": true,
        "warrant_strike_price": 0.20,
        "warrant_expiry_date": "2026-01-15",
        "announced_date": "2024-12-01",
        "closing_date": "2024-12-15",
        "lead_agent": "Agent Name",
        "use_of_proceeds": "Exploration activities",
        "press_release_url": "https://...",
        "notes": "Optional notes",
        "status": "announced" | "closing" | "closed" | "cancelled",
        "is_closed": true
    }

    Despite the name, this operates on ANY financing by id — there is no
    is_closed filter on the lookup — so /open-financings edits through it too.
    `is_closed` is what decides which of the two pages a row appears on;
    setting it true here stamps closed_at/closed_by and moves the row from
    /open-financings to /closed-financings.

    Superuser access required.
    """
    from core.models import Financing
    from decimal import Decimal
    from django.utils import timezone

    # Superuser check
    if not request.user.is_superuser:
        return Response(
            {'error': 'Only superusers can update financings'},
            status=status.HTTP_403_FORBIDDEN
        )

    # Get the financing
    try:
        financing = Financing.objects.get(id=financing_id)
    except Financing.DoesNotExist:
        return Response({'error': 'Financing not found'}, status=status.HTTP_404_NOT_FOUND)

    try:
        # Parse dates if provided
        from datetime import datetime

        # Update fields if provided
        if 'financing_type' in request.data:
            valid_types = [choice[0] for choice in Financing.FINANCING_TYPES]
            if request.data['financing_type'] not in valid_types:
                # An unchecked string here is how a 'convertible' row got in.
                return Response(
                    {'error': f"Invalid financing_type. Expected one of: {', '.join(valid_types)}"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            financing.financing_type = request.data['financing_type']

        if 'is_life' in request.data:
            financing.is_life = bool(request.data['is_life'])

        if 'amount_raised_usd' in request.data:
            financing.amount_raised_usd = Decimal(str(request.data['amount_raised_usd']))

        if 'price_per_share' in request.data:
            price = request.data['price_per_share']
            financing.price_per_share = Decimal(str(price)) if price else None

        if 'shares_issued' in request.data:
            financing.shares_issued = request.data['shares_issued'] or None

        if 'has_warrants' in request.data:
            financing.has_warrants = request.data['has_warrants']

        if 'warrant_strike_price' in request.data:
            price = request.data['warrant_strike_price']
            financing.warrant_strike_price = Decimal(str(price)) if price else None

        if 'warrant_expiry_date' in request.data:
            date_str = request.data['warrant_expiry_date']
            if date_str and isinstance(date_str, str):
                financing.warrant_expiry_date = datetime.strptime(date_str, '%Y-%m-%d').date()
            else:
                financing.warrant_expiry_date = None

        if 'announced_date' in request.data:
            date_str = request.data['announced_date']
            if date_str and isinstance(date_str, str):
                financing.announced_date = datetime.strptime(date_str, '%Y-%m-%d').date()

        if 'closing_date' in request.data:
            date_str = request.data['closing_date']
            if date_str and isinstance(date_str, str):
                financing.closing_date = datetime.strptime(date_str, '%Y-%m-%d').date()

        if 'lead_agent' in request.data:
            financing.lead_agent = request.data['lead_agent'] or ''

        if 'use_of_proceeds' in request.data:
            financing.use_of_proceeds = request.data['use_of_proceeds'] or ''

        if 'press_release_url' in request.data:
            financing.press_release_url = request.data['press_release_url'] or ''

        if 'notes' in request.data:
            financing.notes = request.data['notes'] or ''

        if 'status' in request.data:
            new_status = request.data['status']
            valid = [choice[0] for choice in Financing.STATUS_CHOICES]
            if new_status not in valid:
                return Response(
                    {'error': f"Invalid status. Expected one of: {', '.join(valid)}"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            financing.status = new_status

        # is_closed is the flag the two public pages split on, so flipping it
        # is what moves a row between /open-financings and /closed-financings.
        # Only stamp closed_at/closed_by on the transition — re-saving an
        # already-closed financing must not rewrite who closed it or when.
        if 'is_closed' in request.data:
            now_closed = bool(request.data['is_closed'])
            if now_closed and not financing.is_closed:
                financing.closed_at = timezone.now()
                financing.closed_by = request.user
            elif not now_closed and financing.is_closed:
                financing.closed_at = None
                financing.closed_by = None
            financing.is_closed = now_closed

        # Structures, when sent, replace the round's structures and refresh
        # the flat per-share columns. The edit modals on the two public
        # pages send the flat columns only: then an amount change is carried
        # into a single structure, and a multi-structure round refuses it
        # (the modal cannot say how the new total splits). Decided before
        # the save so a refusal leaves the row untouched.
        from core import financing_lifecycle as lifecycle
        from django.db import transaction
        structures = None
        try:
            if request.data.get('structures') is not None:
                structures = lifecycle.parse_structures(request.data['structures'])
            elif 'amount_raised_usd' in request.data:
                structures = lifecycle.refit_structures(
                    lifecycle.structures_as_inputs(financing), financing.amount_raised_usd,
                )
            if structures is not None:
                lifecycle.validate(
                    financing.financing_type, structures, financing.amount_raised_usd,
                    financing.is_life, financing.announced_date, financing.closing_date,
                )
        except lifecycle.FinancingError as exc:
            return Response({'error': 'validation', 'detail': exc.errors}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            financing.save()
            if structures:
                lifecycle._write_structures(financing, structures)

        return Response({
            'message': 'Financing updated successfully',
            'financing': {
                'id': financing.id,
                'company_name': financing.company.name,
                'company_ticker': financing.company.ticker_symbol,
                'financing_type': financing.financing_type,
                'amount_raised_usd': str(financing.amount_raised_usd),
                'closing_date': financing.closing_date.isoformat() if financing.closing_date else None,
                'status': financing.status,
                'is_closed': financing.is_closed,
            }
        }, status=status.HTTP_200_OK)

    except Exception as e:
        logger.error(f"Error updating financing {financing_id}: {str(e)}")
        return Response({'error': 'Failed to update financing. Please try again later.'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

