"""
API Views for GoldVenture Platform
"""

import logging
from django.core.cache import cache
from django.utils import timezone

from rest_framework import viewsets, status, permissions

from ..models import (
    Company, Project, ResourceEstimate, EconomicStudy,
    Financing, Investor, MarketData, NewsRelease, Document,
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
    FinancingSerializer, InvestorSerializer,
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





# =============================================================================
# NEWS RELEASE FINANCING FLAG VIEWS
# =============================================================================

class NewsReleaseFlagViewSet(viewsets.ReadOnlyModelViewSet):
    """
    ViewSet for reviewing news releases flagged for potential financing announcements.
    Superusers can review and create financing records from flagged news.
    """
    permission_classes = [IsAuthenticated]
    serializer_class = None  # Will define serializer inline
    queryset = None  # Will define in get_queryset()

    def get_queryset(self):
        from core.models import NewsReleaseFlag

        # Only superusers can access
        if not self.request.user.is_superuser:
            return NewsReleaseFlag.objects.none()

        queryset = NewsReleaseFlag.objects.all().select_related(
            'news_release__company',
            'reviewed_by',
            'created_financing'
        )

        # The status filter only applies to the list view. Detail actions
        # (mark-reviewed, dismiss, close-financing) must be able to look up a
        # flag in ANY status — otherwise get_object() 404s on, e.g., a
        # reviewed_financing flag because the default filter is 'pending'.
        if self.action == 'list':
            status_filter = self.request.query_params.get('status', 'pending')
            if status_filter:
                queryset = queryset.filter(status=status_filter)
            # The "Reviewed Financing" tab is a work queue of confirmed
            # financings that are still open. Once a financing is closed it
            # belongs on /closed-financings, so drop its flag from the queue.
            # A soft-deleted (superseded) financing is not open either; its
            # flag used to sit here forever with a live Close button.
            if status_filter == 'reviewed_financing':
                queryset = queryset.exclude(created_financing__is_closed=True)
                queryset = queryset.exclude(created_financing__is_deleted=True)

        return queryset

    def list(self, request, *args, **kwargs):
        """List all flagged news releases with filtering"""
        flags = self.get_queryset()

        # Build response
        data = []
        for flag in flags:
            data.append({
                'id': flag.id,
                'company_name': flag.news_release.company.name,
                'company_id': flag.news_release.company.id,
                'news_release_id': flag.news_release.id,
                'news_title': flag.news_release.title,
                'news_url': flag.news_release.url,
                'news_date': flag.news_release.release_date,
                'detected_keywords': flag.detected_keywords,
                'detection_source': flag.detection_source,
                'jev_probability': flag.jev_probability,
                'jev_financing_type': flag.jev_financing_type,
                'jev_stage': flag.jev_stage,
                # Claude's read of the release, if it has been run (the form
                # runs it on open; extract_financing_terms runs it in bulk).
                'extracted_stage': (flag.extracted_terms or {}).get('stage'),
                'extracted_confidence': (flag.extracted_terms or {}).get('confidence'),
                'extracted_total_amount': (flag.extracted_terms or {}).get('total_amount'),
                # Where the text came from: full_text / fetched / browser /
                # summary. 'summary' is a title-only read, which the queue
                # filters on and `--title-only` re-runs.
                'extracted_source': (flag.extracted_terms or {}).get('source'),
                'extracted_at': flag.extracted_at,
                'status': flag.status,
                'flagged_at': flag.flagged_at,
                'reviewed_by': flag.reviewed_by.username if flag.reviewed_by else None,
                'reviewed_at': flag.reviewed_at,
                'created_financing_id': flag.created_financing.id if flag.created_financing else None,
                'review_notes': flag.review_notes
            })

        return Response(data)

    # The create-financing action that used to live here was dead: the queue
    # posts to /api/financings/ with source_news_flag_id, and the lifecycle
    # links the flag in that same transaction (core/financing_lifecycle.py).

    @action(detail=True, methods=['post'], url_path='extract-financing')
    def extract_financing(self, request, pk=None):
        """Read the financing terms out of the flagged release with Claude.

        POST /api/news-flags/{id}/extract-financing/   {"refresh": false}

        Returns the normalised terms the review forms pre-fill from (see
        core/financing_extraction.py). Cached on the flag; `refresh` re-runs
        the model. Superusers only: each fresh call costs a few cents.
        """
        from core import financing_extraction as extraction

        if not request.user.is_superuser:
            return Response({'error': 'Superuser access required'}, status=status.HTTP_403_FORBIDDEN)
        flag = self.get_object()
        refresh = bool(request.data.get('refresh'))
        try:
            terms, cached = extraction.extract_for_flag(flag, refresh=refresh)
        except extraction.ExtractionError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
        except Exception as exc:
            logger.exception('Extraction failed for flag %s', flag.id)
            return Response({'error': f'Extraction failed: {exc}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        public = {k: v for k, v in terms.items() if k != 'raw'}
        return Response({'extraction': public, 'cached': cached, 'flag_id': flag.id})

    @action(detail=True, methods=['post'], url_path='dismiss')
    def dismiss_flag(self, request, pk=None):
        """
        Dismiss a flagged news release as a false positive.
        """
        from core.models import NewsReleaseFlag

        flag = self.get_object()

        if flag.status != 'pending':
            return Response(
                {'error': 'This flag has already been reviewed'},
                status=status.HTTP_400_BAD_REQUEST
            )

        notes = request.data.get('notes', 'Dismissed as false positive')

        try:
            flag.dismiss_as_false_positive(
                reviewer=request.user,
                notes=notes
            )

            return Response({
                'message': 'Flag dismissed successfully',
                'flag_id': flag.id
            }, status=status.HTTP_200_OK)

        except Exception as e:
            logger.error(f"Error dismissing flag {flag.id}: {str(e)}")
            return Response(
                {'error': 'Failed to dismiss flag. Please try again later.'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['post'], url_path='bulk-dismiss')
    def bulk_dismiss(self, request):
        """Dismiss many pending flags at once as false positives.

        POST /api/news-flags/bulk-dismiss/  {"flag_ids": [..], "notes": "..."}

        Exists for the review queue after a historical backfill, where one
        round shows up as an announcement, a repricing and a closing: the
        reviewer approves the closing and clears the rest in one click.
        Flags that are not pending are skipped, not errored, so a stale
        selection cannot fail the whole batch.
        """
        from core.models import NewsReleaseFlag

        if not request.user.is_superuser:
            return Response({'error': 'Superuser access required'}, status=status.HTTP_403_FORBIDDEN)
        ids = request.data.get('flag_ids') or []
        if not isinstance(ids, list) or not ids or len(ids) > 500:
            return Response({'error': 'flag_ids must be a list of 1-500 ids'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            ids = [int(i) for i in ids]
        except (TypeError, ValueError):
            return Response({'error': 'flag_ids must be integers'}, status=status.HTTP_400_BAD_REQUEST)
        notes = (request.data.get('notes') or 'Dismissed in bulk as false positive')[:500]

        dismissed, skipped = 0, 0
        for flag in NewsReleaseFlag.objects.filter(id__in=ids):
            if flag.status != 'pending':
                skipped += 1
                continue
            flag.dismiss_as_false_positive(reviewer=request.user, notes=notes)
            dismissed += 1
        return Response({'dismissed': dismissed, 'skipped': skipped, 'requested': len(ids)})

    @action(detail=True, methods=['post'], url_path='mark-reviewed')
    def mark_reviewed(self, request, pk=None):
        """
        Mark a flagged news release as reviewed after financing was created separately.
        Used when CreateFinancingModal creates financing via /api/financings/ endpoint.
        """
        from core.models import NewsReleaseFlag

        flag = self.get_object()

        if flag.status != 'pending':
            return Response(
                {'error': 'This flag has already been reviewed'},
                status=status.HTTP_400_BAD_REQUEST
            )

        notes = request.data.get('notes', 'Financing created from news flag')
        financing_id = request.data.get('financing_id')

        try:
            # Mark as reviewed and link the created financing record so the
            # flag <-> financing relationship matches the company-page flow.
            # Without this link the "Close Financing" action cannot find the
            # financing, leaving it stuck on the homepage Financing Opportunities.
            flag.status = 'reviewed_financing'
            flag.reviewed_by = request.user
            flag.reviewed_at = timezone.now()
            flag.review_notes = notes

            if financing_id:
                from core.models import Financing
                try:
                    financing = Financing.objects.get(id=financing_id)
                    flag.created_financing = financing
                    # Back-link the source flag on the financing too, so the
                    # closed-financings page can surface the source news.
                    if not financing.source_news_flag:
                        financing.source_news_flag = flag
                        financing.save(update_fields=['source_news_flag'])
                except Financing.DoesNotExist:
                    logger.warning(
                        f"Financing {financing_id} not found when marking flag {flag.id} reviewed"
                    )

            flag.save()

            # An externally-created financing was linked through this path;
            # the homepage card may have missed it on the previous tick.
            cache.delete('hero_section_data')

            return Response({
                'message': 'Flag marked as reviewed',
                'flag_id': flag.id,
                'created_financing_id': flag.created_financing.id if flag.created_financing else None
            }, status=status.HTTP_200_OK)

        except Exception as e:
            logger.error(f"Error marking flag {flag.id} as reviewed: {str(e)}")
            return Response(
                {'error': 'Failed to mark flag as reviewed. Please try again later.'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['post'], url_path='close-financing')
    def close_financing(self, request, pk=None):
        """
        Mark an existing financing as closed and remove from the news-flags queue.
        Used when a financing announcement has been confirmed closed.

        The financing record is NOT deleted - it's marked as closed with is_closed=True
        and will appear on the /closed-financings page.
        """
        from core.models import NewsReleaseFlag, Financing

        flag = self.get_object()

        # Check if flag has a linked financing
        if not flag.created_financing:
            return Response(
                {'error': 'This flag does not have an associated financing record. Create a financing first.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        from core import financing_lifecycle as lifecycle

        financing = flag.created_financing
        if not financing.is_open:
            return Response(
                {'error': 'That financing is already closed'},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            # Same path as the full closing form, with the announced terms
            # kept: this button only supplies the date. It still leaves a
            # 'close' amendment, so the audit trail is complete either way.
            closing_date = request.data.get('closing_date') or flag.news_release.release_date
            financing, amendment, _ = lifecycle.close(
                financing, financing.company,
                {'closing_date': closing_date},
                structures=None, user=request.user,
                # This flag is the one that produced the round; the flag that
                # announced the closing, if any, is a separate pending flag.
                source_flag=None,
            )

            notes = request.data.get('notes', '')
            if notes:
                flag.review_notes = (flag.review_notes or '') + f'\n[Closed] {notes}'
                flag.save(update_fields=['review_notes'])

            return Response({
                'message': 'Financing marked as closed successfully',
                'financing_id': financing.id,
                'flag_id': flag.id,
                'closed_at': financing.closed_at.isoformat() if financing.closed_at else None,
                'amendment_id': amendment.id if amendment else None,
            }, status=status.HTTP_200_OK)

        except lifecycle.FinancingError as exc:
            # This button supplies a date only; if the round's announced
            # terms do not pass (a unit structure with no warrant terms on
            # a row that predates 0085, a closing date before the
            # announcement) the reviewer has to enter the terms, and the
            # full form is where that happens.
            problems = '; '.join(f'{k}: {v}' for k, v in exc.errors.items())
            return Response({
                'error': (
                    f'This round cannot be closed with a date alone ({problems}). '
                    'Use "+ Add Closed Financing" on the closing release to enter the closing terms.'
                ),
                'detail': exc.errors,
            }, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error closing financing for flag {flag.id}: {str(e)}")
            return Response(
                {'error': 'Failed to close financing. Please try again later.'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

