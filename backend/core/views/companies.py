"""
API Views for GoldVenture Platform
"""

import logging
import re

from rest_framework import viewsets, status, permissions

# Configure logger for views
logger = logging.getLogger(__name__)

from ..constants import CacheTTL, Timeouts

from rest_framework.decorators import api_view, permission_classes, action
from rest_framework.permissions import IsAuthenticated, AllowAny
from ..permissions import IsSuperUser, StaffEditsOrReadOnly
from rest_framework.response import Response
from rest_framework.pagination import PageNumberPagination
from django.db.models import Count, Max, Q





class FlexiblePagePagination(PageNumberPagination):
    """Custom pagination that allows page_size query parameter"""
    page_size = 50
    page_size_query_param = 'page_size'
    # 500, not 100: company pickers (peer comparison, portfolio X-Ray)
    # request page_size=500 to load the full ~390-company roster; the old cap
    # silently truncated them to 100 and three-quarters of companies could
    # never be selected
    max_page_size = 500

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
from claude_integration.client import ClaudeClient
from claude_integration.client_optimized import OptimizedClaudeClient
import requests
from django.conf import settings
from datetime import datetime, timedelta
from django.core.cache import cache
from ..query_guard import GuardedListParamsMixin




# ============================================================================
# COMPANY VIEWSET
# ============================================================================

class CompanyViewSet(GuardedListParamsMixin, viewsets.ModelViewSet):
    """API endpoint for companies"""
    # Verified against the view (commodity, limit, ticker, page, search) and
    # its callers. Warn-only for now: the logs will show anything real that
    # is missing here before this is switched to enforcing.
    ALLOWED_LIST_PARAMS = frozenset({'commodity', 'limit', 'ticker'})
    STRICT_LIST_PARAMS = False
    queryset = Company.objects.all()
    # Reads for anyone; create for any registered account (the submit page,
    # see create() below: the row waits for approval); update / delete for
    # staff. Company representatives edit their own company through the
    # company-portal views, never through this endpoint (core/permissions.py).
    permission_classes = [StaffEditsOrReadOnly]
    pagination_class = FlexiblePagePagination

    def get_serializer_class(self):
        if self.action == 'retrieve':
            return CompanyDetailSerializer
        return CompanySerializer

    def _visible_companies(self):
        """The companies this request may see: active, not soft-deleted, and
        approved unless the caller is a superuser. Shared by the list and
        `lookup`, so who sees what cannot drift between the directory and
        the pickers."""
        queryset = Company.objects.filter(is_active=True, is_deleted=False)
        if not (self.request.user and self.request.user.is_superuser):
            queryset = queryset.filter(approval_status='approved')
        return queryset

    @staticmethod
    def _search_q(term):
        """The list's `search`: name, former name or ticker."""
        return Company.name_q(term) | Q(ticker_symbol__icontains=term)

    def get_queryset(self):
        # is_active and is_deleted are DIFFERENT fields. Soft-deleting a company
        # sets is_deleted=True and leaves is_active alone, so filtering only on
        # is_active kept deleted companies in the directory, the API and the
        # sitemap. Zero soft-deleted rows existed when this was found on
        # 2026-08-31, so it had never fired — it would have on the first delete.
        # The note this replaces said the field "requires migration 0041 to be
        # applied"; 0041 has long since applied, and the filter was never added.
        # Non-superusers see approved companies only (_visible_companies).
        queryset = self._visible_companies()

        # Filter by ticker
        ticker = self.request.query_params.get('ticker')
        if ticker:
            queryset = queryset.filter(ticker_symbol__iexact=ticker)

        # Search by name
        search = self.request.query_params.get('search')
        if search:
            queryset = queryset.filter(self._search_q(search))

        # Filter by commodity - find companies with projects in specified commodity
        commodity = self.request.query_params.get('commodity')
        if commodity:
            # Support comma-separated commodities for multi-select.
            commodities = [c.strip() for c in commodity.split(',') if c.strip()]
            if commodities:
                # Case-insensitive: `__in` is an exact match, but stored
                # primary_commodity values are lowercase while callers pass
                # title-case labels ("Rare Earths", "Lithium"). That mismatch
                # silently returned zero companies and noindexed the commodity
                # landing pages that depend on this filter.
                commodity_q = Q()
                for c in commodities:
                    commodity_q |= Q(projects__primary_commodity__iexact=c)
                queryset = queryset.filter(commodity_q).distinct()

        # Annotate counts to avoid N+1 in serializers.
        #
        # `distinct=True` is REQUIRED. Annotating a Count and a Max over two
        # different multi-valued relations in one call makes Django join both,
        # so every project row is repeated once per news release and the count
        # becomes projects x news_releases. Nuvau reported 50 projects for 2
        # projects and 25 releases. Worse, a company with projects but no news
        # multiplied to ZERO, and the sitemap filter is `project_count > 0`, so
        # it silently dropped those companies from the sitemap entirely.
        queryset = queryset.annotate(
            _project_count=Count(
                'projects', filter=Q(projects__is_active=True), distinct=True
            ),
            # Date of the company's most recent press release. `updated_at` is
            # useless as a freshness signal because the daily scrape rewrites
            # the row whether or not anything changed — 89% of companies carried
            # an updated_at within two days on 2026-08-18. The sitemap needs a
            # date that reflects an actual change to the page.
            _latest_news_date=Max('news_releases__release_date'),
            # Same distinct=True rule as _project_count: this Count shares the
            # join with the project count, so without it the figure would be
            # projects x news_releases.
            # Rows judged not a release are not on the archive page either
            # (NewsRelease.shown_q), so its noindex bar counts without them.
            _news_count=Count('news_releases', filter=NewsRelease.shown_q('news_releases__'), distinct=True),
        )

        # For list views, defer heavy text fields not needed in the list response
        if self.action == 'list':
            queryset = queryset.defer('description', 'presentation', 'rejection_reason')

        # Optimize queries to avoid N+1 - prefetch commonly accessed relations
        # This prevents separate queries for each company's projects/news/documents
        from django.db.models import Prefetch
        # NOT news_releases or documents. Neither serializer reads either
        # relation (latest_news_date and news_count come from the annotations
        # above; documents go through scraped_documents), so those prefetches
        # only loaded every release row - full_text and summary included - for
        # 100 companies per list page: hundreds of MB per request once the
        # 2026-09-14 crawl had filled full_text, and the likeliest reason two
        # gunicorn workers sat at 1.4-1.9GB while the API hung that evening.
        queryset = queryset.prefetch_related(
            'projects',
            # Exclude soft-deleted rounds from the nested serializer —
            # a bare 'financings' prefetch served deleted rows publicly
            Prefetch('financings', queryset=Financing.objects.filter(is_deleted=False)),
        )

        return queryset.order_by('name')

    def paginate_queryset(self, queryset):
        page = super().paginate_queryset(queryset)
        if page and self.action == 'list':
            # The directory's insider badge: one grouped query for the page.
            from core.insider_signals import attach_insider_activity
            attach_insider_activity(page)
        return page

    # The Socrates composer's @company picker (CompanyScope.tsx) used the list
    # endpoint, whose queryset annotates news and project counts over a join
    # of every release, prefetches projects and financings and adds the
    # insider badge: 0.3-1.3 s per keystroke pause for eight names. Same
    # companies, same order, five columns. The tools' full picker list
    # (lib/useCompanyList.ts, ~390 companies) reads it too, at LOOKUP_MAX:
    # 768 KB through the list serializer, a few dozen KB here.
    LOOKUP_LIMIT = 8
    LOOKUP_MAX = 1000

    @action(detail=False, methods=['get'], url_path='lookup')
    def lookup(self, request):
        """Companies matching ?q= by name, former name or ticker (the list's
        `search`), ordered by name: id, name, slug, ticker_symbol, exchange.
        At most ?limit= rows (default 8, at most LOOKUP_MAX); no q lists the
        first."""
        q = (request.query_params.get('q') or '').strip()[:100]
        try:
            limit = min(max(int(request.query_params.get('limit', self.LOOKUP_LIMIT)), 1), self.LOOKUP_MAX)
        except (TypeError, ValueError):
            limit = self.LOOKUP_LIMIT
        qs = self._visible_companies()
        if q:
            qs = qs.filter(self._search_q(q))
        rows = list(qs.order_by('name').values('id', 'name', 'slug', 'ticker_symbol', 'exchange')[:limit])
        return Response({'results': rows})

    RESOLVE_REF = re.compile(r'^[A-Za-z0-9][A-Za-z0-9.\-]{0,99}$')

    @action(detail=False, methods=['get'], url_path=r'resolve/(?P<ref>[^/]+)')
    def resolve(self, request, ref=None):
        """The one company a ticker or a slug names: {id, slug}, else 404.

        frontend/proxy.ts asks this for an address such as /companies/atx,
        /companies/ATX or /companies/atex-resources, which the [id] route
        cannot read (it wants the leading id), and redirects to the
        canonical /companies/<id>-<slug>. The slug is matched exactly, then
        the ticker case-insensitively; two companies under one ticker (the
        same symbol on two exchanges) name neither, and the address stays a
        404. Visible companies only (_visible_companies). Added 2026-12-11:
        an outside SEO audit had guessed /companies/ATX for ATEX."""
        ref = (ref or '').strip()
        if not self.RESOLVE_REF.match(ref):
            return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
        visible = self._visible_companies()
        for qs in (visible.filter(slug=ref.lower()), visible.filter(ticker_symbol__iexact=ref)):
            rows = list(qs.values('id', 'slug')[:2])
            if len(rows) == 1:
                return Response(rows[0])
            if len(rows) > 1:
                break
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['get'])
    def projects(self, request, pk=None):
        """Get all projects for a company"""
        company = self.get_object()
        projects = company.projects.filter(is_active=True)
        serializer = ProjectSerializer(projects, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['patch'], permission_classes=[IsAuthenticated])
    def update_description(self, request, pk=None):
        """
        Update company description.

        PATCH /api/companies/{id}/update_description/

        Only allowed for:
        - Superusers (is_superuser=True)
        - Approved company representatives whose company holds an active
          company subscription

        Request body:
        {
            "description": "New company description text..."
        }
        """
        from ..company_access import access_state

        company = self.get_object()
        state = access_state(request.user, company)

        if not state['can_edit']:
            # A representative who simply hasn't paid gets a different answer
            # from a stranger: theirs is a checkout away, so say so rather than
            # returning a flat "no permission" they cannot act on.
            if state['requires_subscription']:
                return Response(
                    {
                        'error': 'subscription_required',
                        'detail': (
                            f'{company.name} needs an active company subscription '
                            f'before its page can be edited.'
                        ),
                        'requires_subscription': True,
                    },
                    status=status.HTTP_403_FORBIDDEN
                )
            return Response(
                {'error': 'You do not have permission to edit this company description.'},
                status=status.HTTP_403_FORBIDDEN
            )

        # Validate request data
        description = request.data.get('description')
        if description is None:
            return Response(
                {'error': 'Description field is required.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Update the description
        company.description = description
        company.save(update_fields=['description', 'updated_at'])

        return Response({
            'success': True,
            'description': company.description,
            'message': 'Company description updated successfully.'
        })

    @action(detail=True, methods=['patch'], permission_classes=[IsAuthenticated])
    def update_document_link(self, request, pk=None):
        """
        Set the Presentation or Fact Sheet link shown in the company header.

        PATCH /api/companies/{id}/update_document_link/
        {"document_type": "presentation" | "fact_sheet", "url": "https://..."}

        Same editors as update_description: superusers and approved
        representatives of a subscribed company. The header shows the
        CompanyDocument of each type with is_latest set (ties broken by
        date), so the link is stored as one with is_latest=True and every
        other row of that type cleared. The lookup is by URL AND type: the
        same URL may legitimately be filed under another type (a technical
        report pasted as the fact sheet), and that row must be left alone.
        """
        from django.core.validators import URLValidator
        from django.core.exceptions import ValidationError
        from django.utils import timezone
        from ..company_access import access_state
        from ..models import CompanyDocument
        from ..security_utils import is_safe_url

        company = self.get_object()
        state = access_state(request.user, company)

        if not state['can_edit']:
            if state['requires_subscription']:
                return Response(
                    {
                        'error': 'subscription_required',
                        'detail': (
                            f'{company.name} needs an active company subscription '
                            f'before its page can be edited.'
                        ),
                        'requires_subscription': True,
                    },
                    status=status.HTTP_403_FORBIDDEN
                )
            return Response(
                {'error': 'You do not have permission to edit this company.'},
                status=status.HTTP_403_FORBIDDEN
            )

        labels = {'presentation': 'Corporate Presentation', 'fact_sheet': 'Fact Sheet'}
        document_type = request.data.get('document_type')
        if document_type not in labels:
            return Response(
                {'error': 'document_type must be "presentation" or "fact_sheet".'},
                status=status.HTTP_400_BAD_REQUEST
            )

        url = (request.data.get('url') or '').strip()
        if not url:
            return Response({'error': 'A URL is required.'}, status=status.HTTP_400_BAD_REQUEST)
        if len(url) > 200:
            return Response(
                {'error': 'URL is too long (200 characters maximum).'},
                status=status.HTTP_400_BAD_REQUEST
            )
        try:
            URLValidator(schemes=['http', 'https'])(url)
        except ValidationError:
            return Response(
                {'error': 'Enter a full URL starting with http:// or https://.'},
                status=status.HTTP_400_BAD_REQUEST
            )
        safe, reason = is_safe_url(url)
        if not safe:
            return Response({'error': f'URL rejected: {reason}'}, status=status.HTTP_400_BAD_REQUEST)

        today = timezone.localdate()
        rows = CompanyDocument.objects.filter(company=company, document_type=document_type)
        rows.update(is_latest=False)
        # No unique constraint on (company, source_url), so a scraped
        # duplicate must not turn into MultipleObjectsReturned here.
        doc = rows.filter(source_url=url).order_by('-created_at').first()
        if doc is None:
            CompanyDocument.objects.create(
                company=company,
                document_type=document_type,
                source_url=url,
                title=f'{company.name} {labels[document_type]}',
                publication_date=today,
                year=today.year,
                is_latest=True,
            )
        else:
            doc.publication_date = today
            doc.year = today.year
            doc.is_latest = True
            doc.save(update_fields=['publication_date', 'year', 'is_latest', 'updated_at'])

        return Response({
            'success': True,
            'document_type': document_type,
            'url': url,
            'message': f'{labels[document_type]} link updated.',
        })

    @action(detail=True, methods=['get'])
    def can_edit(self, request, pk=None):
        """
        Check if the current user can edit this company.

        GET /api/companies/{id}/can_edit/

        Returns:
        {
            "can_edit": true/false,
            "reason": "superuser" | "company_representative" | null,
            "is_representative": true/false,
            "subscription_active": true/false,
            "requires_subscription": true/false
        }

        `requires_subscription` is the state worth rendering something for: an
        approved representative whose company isn't paying. Everyone else is
        either allowed in or has nothing to do about it.
        """
        from ..company_access import access_state

        return Response(access_state(request.user, self.get_object()))

    def create(self, request, *args, **kwargs):
        """
        Submit a company for approval.

        POST /api/companies/

        Requires authentication. Companies submitted by users will have approval_status='pending_approval'
        and must be approved by a superuser before becoming visible to the public.
        """
        logger.debug(f"CompanyViewSet.create called with data: {request.data}")

        if not request.user.is_authenticated:
            return Response(
                {'error': 'Authentication required to submit a company.'},
                status=status.HTTP_401_UNAUTHORIZED
            )

        # Validate required fields
        name = request.data.get('name', '').strip()
        website_url = request.data.get('website_url', '').strip()
        presentation = request.data.get('presentation', '').strip()
        company_size = request.data.get('company_size', '').strip()
        industry = request.data.get('industry', '').strip()
        location = request.data.get('location', '').strip()
        contact_email = request.data.get('contact_email', '').strip()
        brief_description = request.data.get('brief_description', '').strip()

        errors = {}

        # Validate name
        if not name or len(name) < 2 or len(name) > 100:
            errors['name'] = ['Company name must be between 2 and 100 characters.']

        # Auto-add https:// to website URL if missing
        if website_url and not website_url.startswith(('http://', 'https://')):
            website_url = 'https://' + website_url

        # Validate conditional: website OR presentation (200+ chars)
        if not website_url and (not presentation or len(presentation) < 200):
            errors['_conditional'] = ['Please provide either a website URL or a detailed company presentation (200+ characters).']

        # Validate website URL format if provided.
        # 200 matches the model column (URLField default max_length) — the old
        # 255 limit let 201-255 char URLs through to a DB error rendered as a
        # generic 500 instead of a field error.
        if website_url and len(website_url) > 200:
            errors['website_url'] = ['Website URL must be 200 characters or less.']

        # Validate presentation length if provided
        if presentation and len(presentation) > 2000:
            errors['presentation'] = ['Company presentation must be 2000 characters or less.']

        # Validate company size
        valid_sizes = ['1-10', '11-50', '51-200', '201-500', '501-1000', '1000+']
        if not company_size or company_size not in valid_sizes:
            errors['company_size'] = [f'Company size must be one of: {", ".join(valid_sizes)}']

        # Validate industry
        if not industry or len(industry) < 2 or len(industry) > 100:
            errors['industry'] = ['Industry must be between 2 and 100 characters.']

        # Validate location
        if not location or len(location) < 2 or len(location) > 100:
            errors['location'] = ['Location must be between 2 and 100 characters.']

        # Validate contact email
        if not contact_email:
            errors['contact_email'] = ['Contact email is required.']
        elif len(contact_email) > 255:
            errors['contact_email'] = ['Contact email must be 255 characters or less.']
        elif '@' not in contact_email or '.' not in contact_email:
            errors['contact_email'] = ['Please provide a valid email address.']

        # Validate brief description
        if not brief_description or len(brief_description) < 100 or len(brief_description) > 2000:
            errors['brief_description'] = ['Brief description must be between 100 and 2000 characters.']

        # Check for duplicate company name (case-insensitive) in approved/pending status
        if name:
            existing = Company.objects.filter(
                name__iexact=name,
                approval_status__in=['approved', 'pending_approval']
            ).exists()
            if existing:
                errors['name'] = ['A company with this name already exists or is pending approval.']

        if errors:
            return Response({'errors': errors}, status=status.HTTP_400_BAD_REQUEST)

        # Create the company with pending_approval status
        try:
            company = Company.objects.create(
                name=name,
                website=website_url,
                presentation=presentation,
                company_size=company_size,
                industry=industry,
                headquarters_city=location,
                contact_email=contact_email,
                brief_description=brief_description,
                approval_status='pending_approval',
                is_user_submitted=True,
                submitted_by=request.user,
                status='private',  # Default company status
                is_active=True
            )
        except Exception as e:
            logger.exception(f"Error creating company: {str(e)}")
            return Response({
                'error': 'Failed to create company. Please try again later.'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        return Response({
            'id': company.id,
            'status': 'pending_approval',
            'message': 'Company submitted successfully. It will be reviewed by our team.'
        }, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'], permission_classes=[IsSuperUser], url_path='pending')
    def pending_companies(self, request):
        """
        Get all companies pending approval.

        GET /api/companies/pending/

        Only accessible to superusers.
        """

        try:
            # Clamp to >= 1: page=0 produced a negative slice start, which
            # Django querysets reject with a 500
            page = max(1, int(request.query_params.get('page', 1)))
            limit = max(1, min(int(request.query_params.get('limit', 20)), 100))
        except (ValueError, TypeError):
            return Response({'error': 'Invalid pagination parameters'}, status=status.HTTP_400_BAD_REQUEST)

        queryset = Company.objects.filter(
            approval_status='pending_approval'
        ).select_related('submitted_by').order_by('-created_at')

        # Pagination
        total = queryset.count()
        start = (page - 1) * limit
        end = start + limit
        companies = queryset[start:end]

        data = []
        for company in companies:
            data.append({
                'id': company.id,
                'name': company.name,
                'website_url': company.website,
                'presentation': company.presentation,
                'company_size': company.company_size,
                'industry': company.industry,
                'location': company.headquarters_city,
                'contact_email': company.contact_email,
                'brief_description': company.brief_description,
                'created_at': company.created_at.isoformat() if company.created_at else None,
                'submitter': {
                    'id': company.submitted_by.id if company.submitted_by else None,
                    'username': company.submitted_by.username if company.submitted_by else 'Unknown',
                    'email': company.submitted_by.email if company.submitted_by else ''
                }
            })

        return Response({
            'companies': data,
            'total': total,
            'page': page,
            'limit': limit,
            'total_pages': (total + limit - 1) // limit
        })

    @action(detail=True, methods=['patch'], permission_classes=[IsSuperUser], url_path='approve')
    def approve_company(self, request, pk=None):
        """
        Approve a pending company and trigger onboarding/scraping.

        PATCH /api/companies/{id}/approve/

        Only accessible to superusers.
        """

        company = self.get_object()

        if company.approval_status != 'pending_approval':
            return Response(
                {'error': 'This company is not pending approval.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        from django.utils import timezone

        # Approve the company first
        company.approval_status = 'approved'
        company.reviewed_by = request.user
        company.reviewed_at = timezone.now()
        company.save(update_fields=['approval_status', 'reviewed_by', 'reviewed_at', 'updated_at'])

        # Trigger onboarding/scraping if website URL is provided
        # IMPORTANT: This is now ASYNC - scraping runs in background via Celery
        # Previously this blocked the HTTP request for 60-120 seconds
        if company.website:
            from ..tasks import scrape_and_save_company_task
            from core.models import ScrapingJob

            # Create scraping job record (will be updated by Celery task)
            job = ScrapingJob.objects.create(
                company_name_input=company.name,
                website_url=company.website,
                status='pending',
                sections_to_process=['all'],
                initiated_by=request.user,
                company=company
            )

            # Queue the scraping task - returns immediately
            # The task will: scrape website, save data, run verification, trigger news scrape
            task = scrape_and_save_company_task.delay(
                job_id=job.id,
                user_id=request.user.id
            )

            return Response({
                'success': True,
                'message': f'{company.name} has been approved. Onboarding is now running in the background.',
                'company_id': company.id,
                'onboarding_status': 'in_progress',
                'scraping_job_id': job.id,
                'task_id': task.id,
                'note': 'Check scraping job status for progress. News scraping will be triggered automatically after onboarding completes.'
            })

        # No website URL provided, just approve
        return Response({
            'success': True,
            'message': f'{company.name} has been approved and is now visible to all users.',
            'company_id': company.id,
            'onboarding_completed': False
        })

    @action(detail=True, methods=['patch'], permission_classes=[IsSuperUser], url_path='reject')
    def reject_company(self, request, pk=None):
        """
        Reject a pending company.

        PATCH /api/companies/{id}/reject/

        Request body (optional):
        {
            "reason": "Rejection reason here..."
        }

        Only accessible to superusers.
        """

        company = self.get_object()

        if company.approval_status != 'pending_approval':
            return Response(
                {'error': 'This company is not pending approval.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        from django.utils import timezone

        rejection_reason = request.data.get('reason', '')
        if rejection_reason and len(rejection_reason) > 500:
            return Response(
                {'error': 'Rejection reason must be 500 characters or less.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        company.approval_status = 'rejected'
        company.rejection_reason = rejection_reason
        company.reviewed_by = request.user
        company.reviewed_at = timezone.now()
        company.save(update_fields=['approval_status', 'rejection_reason', 'reviewed_by', 'reviewed_at', 'updated_at'])

        return Response({
            'success': True,
            'message': f'{company.name} has been rejected.',
            'company_id': company.id
        })

    def destroy(self, request, *args, **kwargs):
        """
        Delete a company - only superusers can delete.

        DELETE /api/companies/{id}/

        Only accessible to superusers.
        """
        if not request.user.is_superuser:
            return Response(
                {'error': 'You do not have permission to delete companies.'},
                status=status.HTTP_403_FORBIDDEN
            )

        company = self.get_object()
        company_name = company.name

        # Soft delete by setting is_active=False
        company.is_active = False
        company.save(update_fields=['is_active', 'updated_at'])

        return Response({
            'success': True,
            'message': f'{company_name} has been deleted.'
        }, status=status.HTTP_200_OK)

