"""
API Views for GoldVenture Platform
"""

import logging
from django.core.cache import cache
from django.utils import timezone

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
from ..permissions import IsSuperUser
from rest_framework.response import Response
from rest_framework.pagination import PageNumberPagination
from django.db.models import Count, Q





# =============================================================================
# NEWS RELEASE FINANCING FLAG VIEWS
# =============================================================================

# A flag for an earlier step of a round already on file (its announcement, an
# upsize, a tranche) is not a false positive: the release WAS a financing. Until
# 2026-09-28 the only way to clear one was to dismiss it, which wrote the title
# to DismissedNewsURL; on 2026-09-26 alone 10 announcements, 7 upsizes and 2
# tranche closings went that way. "Superseded" links the flag to its round
# instead and writes no suppression row.
ROUND_WINDOW_DAYS = 240   # a step may follow its round's announcement by this much (supersede_recorded_flags)
ROUND_SLACK_DAYS = 21     # date slack either side, as supersede_recorded_flags allows for closings

# Linking records nothing the release says. That is safe for a CLOSED round,
# which already holds every earlier step (the rule supersede_recorded_flags
# follows), and for the announcement of an open round, whose terms are fixed
# once announced. An upsize, a tranche or the final closing of an OPEN round
# changes it: linked here, Perseverance's 09-17 upsize to C$10M would leave
# round #425 reading C$8,000,005, and a closing flag would leave the round open.
OPEN_ROUND_STAGES = ('announcement',)


def _open_round_refusal(financing, stage):
    step = {
        'upsize': 'this upsize', 'tranche_closing': 'this tranche',
        'final_closing': 'this closing', 'other': 'this release',
    }.get(stage, 'this unread release')
    return (
        f'Financing #{financing.id} is still open, and linking {step} would leave the round '
        'unchanged. Record it through the upsize / tranche / close flow instead: '
        'Create Financing for an upsize, + Add Closed Financing for a tranche or the closing.'
    )


def _as_decimal(value):
    from decimal import Decimal, InvalidOperation
    if value in (None, ''):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _same_amount(a, b):
    from decimal import Decimal
    return a is not None and b is not None and abs(a - b) <= max(Decimal('1'), a * Decimal('0.02'))


def match_round(flag):
    """
    The recorded round this flag's release is a step of.

    Returns (financing or None, reason). A match needs exactly one candidate:
    the company's non-deleted rounds announced up to ROUND_WINDOW_DAYS before
    the release and still running on its date. The stage Claude read narrows
    that further. An announcement (or an unread release, which may be one)
    belongs only to a round announced within ROUND_SLACK_DAYS of it: a company
    announcing a placement seven months after its last one has a new round,
    and matching on company and date alone (the queue's old "select
    superseded") folded such rounds together. Where an announcement or a
    final closing carries an amount, the round's amount must agree too.
    Any other step matches only a closed round (OPEN_ROUND_STAGES). A loan
    or credit facility or notes headline with no placement word never
    matches an equity round (`facility_headline`, the rule
    supersede_recorded_flags applies since 30ca0adc).
    """
    from datetime import timedelta
    from core.models import Financing
    from core.management.commands.supersede_recorded_flags import facility_headline

    release = flag.news_release
    d0 = release.release_date
    terms = flag.extracted_terms or {}
    stage = terms.get('stage')
    read_by = 'Claude'
    if stage is None:
        read_by = 'Jev'
        # Not read by Claude (a found-late flag, or the auto-read off): Jev's
        # financing step on the release, in Claude's words, at its gate
        # (core.release_signals). Until 2026-12-08 such a flag was matched
        # as an announcement whatever it said.
        from core.release_signals import financing_step
        stage = {'announcement': 'announcement', 'amendment': 'upsize', 'tranche_closing': 'tranche_closing',
                 'final_closing': 'final_closing', 'proceeds': 'other'}.get(
            financing_step(getattr(release, 'jev_signals', None)))
    if stage == 'other':
        return None, f'{read_by} read this release as not a step of a financing'
    slack = timedelta(days=ROUND_SLACK_DAYS)
    rounds = Financing.objects.filter(
        company_id=release.company_id, is_deleted=False,
        announced_date__gte=d0 - timedelta(days=ROUND_WINDOW_DAYS),
        announced_date__lte=d0 + slack,
    ).order_by('-announced_date')
    facility = facility_headline(release.title)
    candidates, open_rounds, held = [], [], []
    for f in rounds:
        if f.closing_date and f.closing_date < d0 - slack:
            continue  # closed before this release came out
        if stage in (None, 'announcement') and abs(f.announced_date - d0) > slack:
            continue
        if stage == 'final_closing' and f.closing_date and abs(f.closing_date - d0) > slack:
            continue
        if facility and f.financing_type in Financing.EQUITY_TYPES:
            held.append(f)
            continue
        if not f.is_closed and stage not in OPEN_ROUND_STAGES:
            open_rounds.append(f)  # must be updated, not linked
            continue
        candidates.append(f)
    amount = _as_decimal(terms.get('total_amount'))
    if amount is not None and stage in ('announcement', 'final_closing'):
        candidates = [
            f for f in candidates
            if any(_same_amount(amount, a) for a in (f.amount_raised_usd, f.original_amount, f.amount_closed_to_date))
        ]
    if open_rounds and not candidates:
        return None, _open_round_refusal(open_rounds[0], stage)
    # An open round in reach still counts toward ambiguity: a tranche dated
    # between a round that just closed and one still open is more likely the
    # open one's, and must not be linked to the closed one by elimination.
    matched = len(candidates) + len(open_rounds)
    if matched == 1:
        return candidates[0], ''
    if not matched and held:
        return None, (f'A facility or notes headline: #{held[0].id} is an equity round, '
                      'not a step of this release')
    if not matched:
        return None, 'No recorded round matches this release'
    return None, f'{matched} recorded rounds match this release; pick one'


def _link_superseded(flag, financing, reviewer, notes=''):
    flag.status = 'reviewed_financing'
    flag.reviewed_by = reviewer
    flag.reviewed_at = timezone.now()
    flag.created_financing = financing
    flag.review_notes = notes or (
        f'Superseded: a step of the round recorded as financing #{financing.id} '
        f'(announced {financing.announced_date})'
    )
    flag.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'created_financing', 'review_notes'])
    from core.financing_lifecycle import date_from_linked_announcement
    date_from_linked_announcement(financing)


def _parse_flag_ids(request):
    """(ids, None) or (None, error Response) for the bulk actions."""
    ids = request.data.get('flag_ids') or []
    if not isinstance(ids, list) or not ids or len(ids) > 500:
        return None, Response({'error': 'flag_ids must be a list of 1-500 ids'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        return [int(i) for i in ids], None
    except (TypeError, ValueError):
        return None, Response({'error': 'flag_ids must be integers'}, status=status.HTTP_400_BAD_REQUEST)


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
        ).defer('news_release__search_vector')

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

    @action(detail=True, methods=['post'], url_path='extract-financing', permission_classes=[IsSuperUser])
    def extract_financing(self, request, pk=None):
        """Read the financing terms out of the flagged release with Claude.

        POST /api/news-flags/{id}/extract-financing/   {"refresh": false}

        Returns the normalised terms the review forms pre-fill from (see
        core/financing_extraction.py). Cached on the flag; `refresh` re-runs
        the model. Superusers only: each fresh call costs a few cents.
        """
        from core import financing_extraction as extraction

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

    @action(detail=False, methods=['post'], url_path='bulk-dismiss', permission_classes=[IsSuperUser])
    def bulk_dismiss(self, request):
        """Dismiss many pending flags at once as false positives.

        POST /api/news-flags/bulk-dismiss/  {"flag_ids": [..], "notes": "..."}

        For clearing releases that are not financings at all. Steps of a
        round already on file go through bulk-supersede, which links them to
        the round. Flags that are not pending are skipped, not errored, so a
        stale selection cannot fail the whole batch.

        Writes no DismissedNewsURL rows: a bulk clear is too coarse to feed
        the suppression list. 521 of 624 financing dismissals carried no note,
        clustered on bulk days (115 on 03-29, 95 on 08-06, 77 on 09-17, 49 on
        09-26), and those rows went on to drop later genuine rounds.
        """
        from core.models import NewsReleaseFlag

        ids, error = _parse_flag_ids(request)
        if error:
            return error
        notes = (request.data.get('notes') or 'Dismissed in bulk as false positive')[:500]

        dismissed, skipped = 0, 0
        for flag in NewsReleaseFlag.objects.filter(id__in=ids):
            if flag.status != 'pending':
                skipped += 1
                continue
            flag.dismiss_as_false_positive(reviewer=request.user, notes=notes, suppress=False)
            dismissed += 1
        return Response({'dismissed': dismissed, 'skipped': skipped, 'requested': len(ids)})

    @action(detail=True, methods=['get'], url_path='rounds')
    def rounds(self, request, pk=None):
        """The company's recorded rounds around this release, and the one it matches.

        GET /api/news-flags/{id}/rounds/
        -> {"match_id": 12 | null, "reason": "...", "rounds": [...]}
        """
        from datetime import timedelta
        from core.models import Financing

        flag = self.get_object()
        match, reason = match_round(flag)
        d0 = flag.news_release.release_date
        rounds = Financing.objects.filter(
            company_id=flag.news_release.company_id, is_deleted=False,
            announced_date__gte=d0 - timedelta(days=ROUND_WINDOW_DAYS + 125),
            announced_date__lte=d0 + timedelta(days=ROUND_SLACK_DAYS),
        ).order_by('-announced_date')[:15]
        return Response({
            'match_id': match.id if match else None,
            'reason': reason,
            'rounds': [{
                'id': f.id,
                'financing_type': f.financing_type,
                'announced_date': f.announced_date,
                'closing_date': f.closing_date,
                'amount': str(f.amount_raised_usd) if f.amount_raised_usd is not None else None,
                'is_closed': f.is_closed,
            } for f in rounds],
        })

    @action(detail=True, methods=['post'], url_path='supersede')
    def supersede(self, request, pk=None):
        """Superseded: link this flag to its recorded round, without dismissing it.

        POST /api/news-flags/{id}/supersede/  {"financing_id": 12?, "notes": "..."?}

        Without financing_id the round is found by match_round(); when none
        or several match, nothing changes and the response says why. A
        chosen round that is still open is refused for anything but an
        announcement (OPEN_ROUND_STAGES).
        """
        from core.models import Financing

        flag = self.get_object()
        if flag.status != 'pending':
            return Response({'error': 'This flag has already been reviewed'}, status=status.HTTP_400_BAD_REQUEST)
        financing_id = request.data.get('financing_id')
        if financing_id:
            financing = Financing.objects.filter(id=financing_id, is_deleted=False).first()
            if financing is None or financing.company_id != flag.news_release.company_id:
                return Response(
                    {'error': "That financing is not one of this company's recorded rounds"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            stage = (flag.extracted_terms or {}).get('stage')
            if not financing.is_closed and stage not in OPEN_ROUND_STAGES:
                return Response(
                    {'error': _open_round_refusal(financing, stage)},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        else:
            financing, reason = match_round(flag)
            if financing is None:
                return Response({'error': reason}, status=status.HTTP_400_BAD_REQUEST)
        _link_superseded(flag, financing, request.user, (request.data.get('notes') or '')[:500])
        return Response({'flag_id': flag.id, 'created_financing_id': financing.id})

    @action(detail=False, methods=['post'], url_path='bulk-supersede', permission_classes=[IsSuperUser])
    def bulk_supersede(self, request):
        """Link many pending flags to their recorded rounds.

        POST /api/news-flags/bulk-supersede/  {"flag_ids": [..], "notes": "..."?}

        Each flag is matched on its own (match_round); one with no single
        matching round is left pending and listed in `unmatched`, so a
        selection that spans two rounds cannot fold them into one.
        """
        from core.models import NewsReleaseFlag

        ids, error = _parse_flag_ids(request)
        if error:
            return error
        notes = (request.data.get('notes') or '')[:500]

        linked, skipped, unmatched = 0, 0, []
        flags = (NewsReleaseFlag.objects.filter(id__in=ids)
                 .select_related('news_release__company').defer('news_release__search_vector'))
        for flag in flags:
            if flag.status != 'pending':
                skipped += 1
                continue
            financing, reason = match_round(flag)
            if financing is None:
                unmatched.append({'id': flag.id, 'company_name': flag.news_release.company.name, 'reason': reason})
                continue
            _link_superseded(flag, financing, request.user, notes)
            linked += 1
        return Response({'linked': linked, 'skipped': skipped, 'unmatched': unmatched, 'requested': len(ids)})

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
            if flag.created_financing_id:
                from core.financing_lifecycle import date_from_linked_announcement
                date_from_linked_announcement(flag.created_financing)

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

