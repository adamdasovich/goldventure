"""
API Views for GoldVenture Platform
"""

import logging
import secrets
from django.contrib.auth import authenticate
from django.db import IntegrityError, transaction
from django.utils.text import slugify
from rest_framework_simplejwt.tokens import RefreshToken

from rest_framework import viewsets, status, permissions

# Configure logger for views
logger = logging.getLogger(__name__)

from ..constants import CacheTTL, Timeouts

from rest_framework.decorators import api_view, permission_classes, action
from rest_framework.permissions import IsAuthenticated, AllowAny, IsAuthenticatedOrReadOnly
from rest_framework.response import Response
from rest_framework.pagination import PageNumberPagination
from django.db.models import Count, Q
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







# Handles a new account may not take bare: a visitor who types one of these
# as their name gets it with a number, as a name already taken does.
_RESERVED_HANDLES = frozenset({
    'admin', 'administrator', 'editor', 'moderator', 'staff', 'support',
    'socrates', 'system', 'root', 'member',
})


def _username_candidates(full_name: str):
    """
    Usernames to try, in order, for an account whose form asked for none.

    Since 2026-11-26 the sign-up form asks for a name, an email and a
    password: 27 of the 38 visitors who reached the six-field form with a
    question saved for Socrates left without finishing. The username is
    still the public @handle (forums, events), so it is built from the name
    the visitor typed, which those pages show beside it anyway, and never
    from the email address, which they do not show.

    "Jane Doe" -> jane-doe, then jane-doe-2, jane-doe-3 ... for the next
    people of that name; a name with no Latin letters, and a reserved word,
    get a number from the start (member-48213). Taken handles are compared
    without case, as login matches them.
    """
    base = slugify(full_name)[:30].strip('-') or 'member'
    taken = {
        name.lower() for name in
        User.objects.filter(username__istartswith=base).values_list('username', flat=True)
    }
    if base not in _RESERVED_HANDLES:
        if base not in taken:
            yield base
        for n in range(2, 30):
            if f'{base}-{n}' not in taken:
                yield f'{base}-{n}'
    for _ in range(30):
        yield f'{base}-{secrets.randbelow(90000) + 10000}'


@api_view(['POST'])
@permission_classes([AllowAny])
def register_user(request):
    """
    Register a new user account
    POST /api/auth/register/
    Body: {
        "email": "string",
        "password": "string",
        "full_name": "string",
        "user_type": "investor|mining_company|prospector|broker|student" (required),
        "username": "string"  (optional since 2026-11-26: the form no longer
                               asks; built from full_name when absent)
    }
    Returns: {
        "user": {...},
        "access": "token",
        "refresh": "token"
    }
    """
    username = request.data.get('username')
    email = request.data.get('email')
    # 2026-10-24: stored as typed, duplicates checked case-sensitively, while
    # login and password reset match with iexact — so Adam@x.com and
    # adam@x.com could both register and neither could then log in by email.
    if isinstance(email, str):
        email = email.strip().lower()
    password = request.data.get('password')
    full_name = request.data.get('full_name', '')
    # One space between words, none around: the name is shown in forums and
    # at events, and the handle is built from it when no username is sent.
    full_name = ' '.join(full_name.split()) if isinstance(full_name, str) else ''
    username = username.strip() if isinstance(username, str) else ''
    user_type = request.data.get('user_type', '')

    # Validation. A username is optional: the form stopped asking for one on
    # 2026-11-26 (see _username_candidates). One sent by a page that was open
    # in a browser before that deploy, or by a script, is used as before.
    if not email or not password or not (username or full_name):
        return Response(
            {'error': 'Name, email and password are required'},
            status=status.HTTP_400_BAD_REQUEST
        )
    if len(full_name) > 100:
        return Response(
            {'error': 'That name is too long. Please use 100 characters or fewer.'},
            status=status.HTTP_400_BAD_REQUEST
        )

    # Validate user_type is required and valid
    valid_user_types = ['investor', 'mining_company', 'prospector', 'broker', 'student']
    if not user_type:
        return Response(
            {'error': 'User type is required. Please select: Investor, Mining Company, Prospector, or Broker / Advisor'},
            status=status.HTTP_400_BAD_REQUEST
        )
    if user_type not in valid_user_types:
        return Response(
            {'error': f'Invalid user type. Must be one of: {", ".join(valid_user_types)}'},
            status=status.HTTP_400_BAD_REQUEST
        )

    # Check if username already exists (only one the caller chose: a built
    # one moves on to the next candidate instead)
    if username and User.objects.filter(username=username).exists():
        return Response(
            {'error': 'Username already exists'},
            status=status.HTTP_400_BAD_REQUEST
        )

    # Check if email already exists
    if User.objects.filter(email__iexact=email).exists():
        return Response(
            {'error': 'Email already exists'},
            status=status.HTTP_400_BAD_REQUEST
        )

    # Validate password strength using Django's built-in validators
    from django.contrib.auth.password_validation import validate_password
    from django.core.exceptions import ValidationError as DjangoValidationError
    try:
        validate_password(password)
    except DjangoValidationError as e:
        return Response(
            {'error': ' '.join(e.messages)},
            status=status.HTTP_400_BAD_REQUEST
        )

    # Create user
    try:
        user = None
        for candidate in ([username] if username else _username_candidates(full_name)):
            try:
                # A savepoint, so a handle taken between the check above and
                # the insert costs one more candidate, not the request.
                with transaction.atomic():
                    user = User.objects.create_user(
                        username=candidate,
                        email=email,
                        password=password,
                        user_type=user_type
                    )
                break
            except IntegrityError:
                if username:
                    raise
        if user is None:
            raise RuntimeError('no free username for a new account')

        # Set full name (split into first and last name)
        if full_name:
            name_parts = full_name.strip().split(' ', 1)
            user.first_name = name_parts[0]
            if len(name_parts) > 1:
                user.last_name = name_parts[1]
            user.save()

        # The A/B arms this browser was in (its jmi_ab_* cookies; the page
        # and the API share a host, so they come with the request). Known
        # tests and arms only (core/ab_tests.py).
        from ..ab_tests import arms_from_cookies
        ab_arms = arms_from_cookies(request.COOKIES)
        if ab_arms:
            user.ab_arms = ab_arms
            user.save(update_fields=['ab_arms'])

        # Generate JWT tokens
        refresh = RefreshToken.for_user(user)

        # Welcome the user: grant the early-access free month + send the welcome
        # email. Must never break registration, so failures are swallowed here.
        try:
            from ..welcome_service import deliver_welcome
            deliver_welcome(user)
        except Exception as e:
            logger.error(f"deliver_welcome failed for user {user.id}: {str(e)}")

        # Get full name
        user_full_name = f"{user.first_name} {user.last_name}".strip() or user.username

        return Response({
            'user': {
                'id': user.id,
                'username': user.username,
                'email': user.email,
                'full_name': user_full_name,
                'user_type': user.user_type,
                'email_briefing_enabled': user.email_briefing_enabled,
            },
            'access': str(refresh.access_token),
            'refresh': str(refresh),
        }, status=status.HTTP_201_CREATED)

    except Exception as e:
        logger.error(f"register_user error: {str(e)}")
        return Response(
            {'error': 'Registration failed. Please try again later.'},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )




@api_view(['POST'])
@permission_classes([AllowAny])
def login_user(request):
    """
    Login and get JWT tokens
    POST /api/auth/login/
    Body: {
        "username": "string",
        "password": "string"
    }
    Returns: {
        "user": {...},
        "access": "token",
        "refresh": "token"
    }
    """
    username = request.data.get('username')
    password = request.data.get('password')

    if not username or not password:
        return Response(
            {'error': 'Username and password are required'},
            status=status.HTTP_400_BAD_REQUEST
        )

    # Authenticate user. The field is labelled "username" but people type the
    # email address they registered with (phones autofill a plus-addressed
    # variant into the username box, so they never know it). If the value
    # contains an @ and no username matches, fall back to the account whose
    # email it is. Email is not unique on the model: only an unambiguous
    # single active match is tried.
    user = authenticate(username=username, password=password)

    if user is None and isinstance(username, str) and '@' in username:
        matches = list(
            User.objects.filter(email__iexact=username.strip(), is_active=True)[:2]
        )
        if len(matches) == 1:
            user = authenticate(username=matches[0].username, password=password)

    if user is None:
        return Response(
            {'error': 'Invalid credentials'},
            status=status.HTTP_401_UNAUTHORIZED
        )

    # Generate JWT tokens
    refresh = RefreshToken.for_user(user)

    # Get full name
    user_full_name = f"{user.first_name} {user.last_name}".strip() or user.username

    # Get subscription tier
    login_sub_data = _subscription_payload(user)

    return Response({
        'user': {
            'id': user.id,
            'username': user.username,
            'email': user.email,
            'full_name': user_full_name,
            'user_type': user.user_type,
            'email_briefing_enabled': user.email_briefing_enabled,
            'is_staff': user.is_staff,
            'is_superuser': user.is_superuser,
            'subscription': login_sub_data,
        },
        'access': str(refresh.access_token),
        'refresh': str(refresh),
    }, status=status.HTTP_200_OK)




def _subscription_payload(user):
    """Tier/features payload for a user.

    Superusers always receive the top tier (Prospector, since Miner was
    retired), even if they have no PlatformSubscription row. effective_tier on
    the model also enforces this, so any code path that reads it stays
    consistent.
    """
    from ..models import PlatformSubscription
    try:
        sub = PlatformSubscription.objects.get(user=user)
    except Exception:
        tier = 'prospector' if user.is_superuser else 'explorer'
        sub = PlatformSubscription(user=user, tier=tier, status='active')
    return {
        'tier': sub.tier,
        'effective_tier': sub.effective_tier,
        'features': sub.features,
    }


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_current_user(request):
    """
    Get current authenticated user info
    GET /api/auth/me/
    Headers: Authorization: Bearer <access_token>
    Returns: {
        "id": int,
        "username": "string",
        "email": "string",
        "full_name": "string",
        "user_type": "string",
        "company_id": int | null,
        "company_name": "string" | null
    }
    """
    user = request.user

    # Get full name
    user_full_name = f"{user.first_name} {user.last_name}".strip() or user.username

    # Get subscription tier
    subscription_data = _subscription_payload(user)

    return Response({
        'id': user.id,
        'username': user.username,
        'email': user.email,
        'full_name': user_full_name,
        'user_type': user.user_type,
        'email_briefing_enabled': user.email_briefing_enabled,
        'date_joined': user.date_joined.isoformat() if user.date_joined else None,
        'is_staff': user.is_staff,
        'is_superuser': user.is_superuser,
        'company_id': user.company_id,
        'company_name': user.company.name if user.company else None,
        'company_slug': user.company.slug if user.company else None,
        'subscription': subscription_data,
    }, status=status.HTTP_200_OK)


# ============================================================================
# FINANCIAL HUB API
# ============================================================================

from ..models import (
    EducationalModule, ModuleCompletion, AccreditedInvestorQualification,
    SubscriptionAgreement, InvestmentTransaction, FinancingAggregate,
    PaymentInstruction, DRSDocument
)
from ..serializers import (
    EducationalModuleSerializer, ModuleCompletionSerializer,
    AccreditedInvestorQualificationSerializer, SubscriptionAgreementSerializer,
    SubscriptionAgreementDetailSerializer, InvestmentTransactionSerializer,
    FinancingAggregateSerializer, PaymentInstructionSerializer, DRSDocumentSerializer
)
from django.utils import timezone

