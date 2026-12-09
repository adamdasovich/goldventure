"""
DRF Serializers for GoldVenture Platform
Convert Django models to/from JSON
"""

from django.db.models import Max
from rest_framework import serializers
from ..models import (
    User, Company, Project, ResourceEstimate, EconomicStudy,
    Financing, FinancingStructure, FinancingAmendment,
    MarketData, NewsRelease, Document,
    SpeakerEvent, EventSpeaker, EventRegistration, EventQuestion, EventReaction,
    # Financial Hub models
    EducationalModule, ModuleCompletion, AccreditedInvestorQualification,
    SubscriptionAgreement, InvestmentTransaction, FinancingAggregate,
    PaymentInstruction, DRSDocument,
    # Property Exchange models
    ProspectorProfile, PropertyListing, PropertyMedia, PropertyInquiry,
    PropertyWatchlist, ProspectorCommissionAgreement,
    InquiryMessage,
    # Company Portal models
    CompanyResource, SpeakingEvent, CompanySubscription, SubscriptionInvoice,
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







class CompanySerializer(serializers.ModelSerializer):
    """Serializer for Company model"""
    project_count = serializers.SerializerMethodField()
    latest_news_date = serializers.SerializerMethodField()
    news_count = serializers.SerializerMethodField()
    insider_activity = serializers.SerializerMethodField()
    insider_conviction = serializers.SerializerMethodField()

    # The JMI sub-index override (core/index_calc.py); set through the
    # superuser review endpoint, read-only here.
    index_commodity = serializers.CharField(read_only=True)

    class Meta:
        model = Company
        fields = [
            'id', 'name', 'slug', 'legal_name', 'former_names', 'ticker_symbol', 'exchange', 'status',
            'incorporation_date', 'jurisdiction', 'website', 'news_url',
            'headquarters_city', 'headquarters_country',
            'ceo_name', 'cfo_name', 'ir_contact_name', 'ir_contact_email', 'ir_contact_phone',
            'market_cap_usd', 'shares_outstanding', 'shares_outstanding_source',
            'shares_outstanding_as_of', 'current_price', 'index_commodity',
            'us_symbol', 'us_market',
            'description', 'logo_url', 'is_active',
            'tagline', 'logo_file', 'data_completeness_score',
            'general_email', 'media_email', 'general_phone',
            'linkedin_url', 'twitter_url', 'facebook_url', 'youtube_url',
            'street_address', 'postal_code',
            'approval_status', 'company_size', 'industry', 'contact_email',
            'brief_description', 'is_user_submitted',
            'created_at', 'updated_at', 'project_count', 'latest_news_date', 'news_count',
            'insider_activity', 'insider_conviction',
        ]
        read_only_fields = ['id', 'slug', 'former_names', 'created_at', 'updated_at', 'data_completeness_score',
                            # Provenance is written by the refresh and the admin, never by a client.
                            'shares_outstanding_source', 'shares_outstanding_as_of',
                            # Read from the company's releases (core/us_listing.py).
                            'us_symbol', 'us_market']
        extra_kwargs = {
            # Optional for user submissions, but with an explicit default:
            # the model field has none, so an omitted status stored '' — an
            # invalid choice that rendered blank wherever the display is used
            'status': {'required': False, 'default': 'private'},
            # 2026-10-24: the submitter's own address, for the admin review
            # queue (which reads it off the model directly), not the public
            # company payload.
            'contact_email': {'write_only': True},
        }

    def get_project_count(self, obj):
        if hasattr(obj, '_project_count'):
            return obj._project_count
        return obj.projects.filter(is_active=True).count()

    def get_insider_activity(self, obj):
        """90-day open-market insider buying vs selling, or None when quiet.

        Attached per page by CompanyViewSet.paginate_queryset (one grouped
        query); absent on other paths so a detail read costs nothing extra.
        """
        from core.insider_signals import activity_json
        return activity_json(getattr(obj, '_insider_activity', None))

    def get_insider_conviction(self, obj):
        """{'score': 0-100, 'label': 'Buying'} for the directory row, or None.

        Read off the score attach_insider_activity already put on the page
        (no extra query), labelled by insider_conviction.label_for so the
        directory and the profile name a score the same way. Score and label
        only: the profile treats those two as public and gates the
        components, and the components never reach this payload.
        """
        activity = getattr(obj, '_insider_activity', None)
        score = activity.get('conviction_score') if activity else None
        if score is None:
            return None
        from core.insider_conviction import label_for
        return {'score': score, 'label': label_for(score)}

    def get_latest_news_date(self, obj):
        """Date of the most recent press release, or None.

        Exists so the sitemap can emit a truthful `lastmod`. `updated_at` is
        rewritten by the daily scrape regardless of whether anything changed,
        which makes every company page look modified every day — the pattern
        that causes Google to distrust and ignore lastmod entirely.
        """
        if hasattr(obj, '_latest_news_date'):
            latest = obj._latest_news_date
        else:
            latest = obj.news_releases.aggregate(d=Max('release_date'))['d']
        return latest.isoformat() if latest else None

    def get_news_count(self, obj):
        """Stored press releases. The sitemap and the profile use it to decide
        whether /companies/{slug}/news is worth linking and indexing."""
        if hasattr(obj, '_news_count'):
            return obj._news_count
        return obj.news_releases.count()








class ProjectSerializer(serializers.ModelSerializer):
    """Serializer for Project model"""
    company_name = serializers.CharField(source='company.name', read_only=True)
    company_ticker = serializers.CharField(source='company.ticker_symbol', read_only=True)
    resource_count = serializers.SerializerMethodField()

    class Meta:
        model = Project
        fields = [
            'id', 'company', 'company_name', 'company_ticker',
            'name', 'project_stage', 'primary_commodity',
            'country', 'province_state', 'latitude', 'longitude',
            'description', 'ownership_percentage',
            'acquisition_date', 'last_drill_program',
            'is_flagship', 'is_active',
            'created_at', 'updated_at', 'resource_count',
            'location_verified',
        ]
        # The location check's (core/project_locations.py), never an editor's.
        read_only_fields = ['id', 'created_at', 'updated_at', 'location_verified']

    def get_resource_count(self, obj):
        if hasattr(obj, '_resource_count'):
            return obj._resource_count
        return obj.resources.count()






class ResourceEstimateSerializer(serializers.ModelSerializer):
    """Serializer for ResourceEstimate model"""
    project_name = serializers.CharField(source='project.name', read_only=True)

    class Meta:
        model = ResourceEstimate
        fields = [
            'id', 'project', 'project_name',
            'category', 'standard',
            'tonnes', 'gold_grade_gpt', 'gold_ounces',
            'silver_grade_gpt', 'silver_ounces', 'copper_grade_pct',
            'report_date', 'cutoff_grade', 'effective_date',
            'qualified_person', 'report_url',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']






class EconomicStudySerializer(serializers.ModelSerializer):
    """Serializer for EconomicStudy model"""
    project_name = serializers.CharField(source='project.name', read_only=True)

    class Meta:
        model = EconomicStudy
        fields = [
            'id', 'project', 'project_name',
            'study_type', 'release_date', 'currency',
            'npv_5_usd', 'irr_percent', 'payback_years',
            'annual_production_oz', 'mine_life_years',
            'aisc_per_oz', 'initial_capex_usd',
            'gold_price_assumption', 'exchange_rate_assumption',
            'report_url', 'qualified_person', 'notes',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']






class FinancingStructureSerializer(serializers.ModelSerializer):
    """One offering structure (hard-dollar or flow-through, shares or units)."""
    kind_display = serializers.CharField(source='get_kind_display', read_only=True)
    is_units = serializers.BooleanField(read_only=True)
    is_flow_through = serializers.BooleanField(read_only=True)

    class Meta:
        model = FinancingStructure
        fields = [
            'id', 'kind', 'kind_display', 'is_units', 'is_flow_through',
            'amount', 'price', 'securities_count',
            'warrants_per_unit', 'warrant_strike_price', 'warrant_expiry_date',
            'sort_order',
        ]
        read_only_fields = ['id']
        # Validation lives in financing_lifecycle.validate, which sees the
        # whole round (sum of amounts, equity type, LIFE); a lone structure
        # cannot judge itself.
        extra_kwargs = {
            'amount': {'required': False},
            'sort_order': {'required': False},
        }


class FinancingAmendmentSerializer(serializers.ModelSerializer):
    """One dated change to a round: the audit trail, read-only over the API."""
    kind_display = serializers.CharField(source='get_kind_display', read_only=True)
    created_by = serializers.CharField(source='created_by.username', read_only=True, default=None)
    source_news_title = serializers.CharField(
        source='source_news_flag.news_release.title', read_only=True, default=None,
    )

    class Meta:
        model = FinancingAmendment
        fields = [
            'id', 'kind', 'kind_display', 'previous_amount', 'new_amount',
            'effective_date', 'press_release_url', 'notes',
            'source_news_flag', 'source_news_title', 'created_by', 'created_at',
        ]
        read_only_fields = fields


class FinancingSerializer(serializers.ModelSerializer):
    """Serializer for Financing model.

    Writes go through core.financing_lifecycle so the round, its structures
    and the news flag that produced it are saved in one transaction. The
    flat per-share columns are read-only over the API: they mirror the
    primary structure (Financing.sync_legacy_columns), so a client that
    wants to change the price changes the structure.
    """
    company_name = serializers.CharField(source='company.name', read_only=True)
    financing_type_display = serializers.CharField(source='get_financing_type_display', read_only=True)
    structures = FinancingStructureSerializer(many=True, required=False)
    amendments = FinancingAmendmentSerializer(many=True, read_only=True)
    # Review-queue clients pass the flag that produced the round; the
    # lifecycle links both directions inside the same transaction.
    source_news_flag_id = serializers.IntegerField(write_only=True, required=False, allow_null=True)
    # The Unimpressed mark on this round's terms (core/terms_mark.py), or
    # null. Read-only: the hourly sweep writes it.
    terms_mark = serializers.SerializerMethodField()

    class Meta:
        model = Financing
        fields = [
            'id', 'company', 'company_name',
            'financing_type', 'financing_type_display', 'status', 'is_life',
            'announced_date', 'closing_date',
            'amount_raised_usd', 'original_amount', 'amount_closed_to_date',
            'price_per_share', 'shares_issued',
            'has_warrants', 'warrant_strike_price', 'warrant_expiry_date',
            'structures', 'amendments',
            'use_of_proceeds', 'lead_agent',
            'press_release_url', 'notes',
            'is_closed', 'closed_at', 'source_news_flag', 'source_news_flag_id',
            'terms_mark',
            'created_at', 'updated_at',
        ]
        read_only_fields = [
            'id', 'created_at', 'updated_at', 'closed_at', 'is_closed',
            'original_amount', 'amount_closed_to_date', 'source_news_flag',
        ]
        extra_kwargs = {
            # The lifecycle decides these from the structures.
            'status': {'required': False},
            'price_per_share': {'required': False},
            'shares_issued': {'required': False},
            'has_warrants': {'required': False},
            'warrant_strike_price': {'required': False},
            'warrant_expiry_date': {'required': False},
        }

    def get_terms_mark(self, obj):
        from ..terms_mark import served
        return served(obj)

    def _lifecycle_error(self, exc):
        from ..financing_lifecycle import FinancingError
        if isinstance(exc, FinancingError):
            raise serializers.ValidationError(exc.errors)
        raise exc

    def create(self, validated_data):
        from .. import financing_lifecycle as lifecycle
        from ..models import NewsReleaseFlag

        structures = lifecycle.parse_structures(validated_data.pop('structures', None))
        flag_id = validated_data.pop('source_news_flag_id', None)
        company = validated_data.pop('company')
        status = validated_data.pop('status', 'announced') or 'announced'
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        flag = NewsReleaseFlag.objects.filter(id=flag_id).first() if flag_id else None
        try:
            return lifecycle.announce(
                company, validated_data, structures, user, source_flag=flag,
                status='closed' if status == 'closed' else 'announced',
            )
        except Exception as exc:  # FinancingError -> 400, anything else re-raised
            self._lifecycle_error(exc)

    def update(self, instance, validated_data):
        from django.db import transaction
        from .. import financing_lifecycle as lifecycle

        raw_structures = validated_data.pop('structures', None)
        validated_data.pop('source_news_flag_id', None)
        validated_data.pop('company', None)
        try:
            with transaction.atomic():
                fields = lifecycle.coerce_fields(validated_data)
                for name, value in fields.items():
                    setattr(instance, name, value)
                if 'status' in validated_data:
                    instance.status = validated_data['status']
                if raw_structures is not None:
                    structures = lifecycle.parse_structures(raw_structures)
                else:
                    structures = lifecycle.structures_as_inputs(instance)
                    if 'amount_raised_usd' in fields:
                        # An amount change without structures: one structure
                        # follows it, several must be sent explicitly.
                        structures = lifecycle.refit_structures(structures, instance.amount_raised_usd)
                lifecycle.validate(
                    instance.financing_type, structures, instance.amount_raised_usd,
                    instance.is_life, instance.announced_date, instance.closing_date,
                )
                instance.save()
                if structures or raw_structures is not None:
                    lifecycle._write_structures(instance, structures)
            return instance
        except Exception as exc:
            self._lifecycle_error(exc)


class FinancingRowSerializer(FinancingSerializer):
    """A financing as the /open-financings and /closed-financings pages list it.

    Both pages used to build this dict by hand in their views, and the two
    copies drifted (the closed list gained press_release_url and the logo,
    the open list did not). One serializer, same keys on both pages.
    """
    company_slug = serializers.CharField(source='company.slug', read_only=True)
    company_ticker = serializers.CharField(source='company.ticker_symbol', read_only=True)
    company_exchange = serializers.CharField(source='company.exchange', read_only=True)
    company_logo_url = serializers.SerializerMethodField()
    closed_by = serializers.CharField(source='closed_by.username', read_only=True, default=None)
    source_news_url = serializers.SerializerMethodField()
    source_news_title = serializers.SerializerMethodField()
    source_news_date = serializers.SerializerMethodField()
    is_locked = serializers.SerializerMethodField()
    insider_participation = serializers.SerializerMethodField()

    class Meta(FinancingSerializer.Meta):
        fields = FinancingSerializer.Meta.fields + [
            'company_slug', 'company_ticker', 'company_exchange', 'company_logo_url',
            'closed_by', 'source_news_url', 'source_news_title', 'source_news_date',
            'is_locked', 'insider_participation',
        ]

    def _release(self, obj):
        flag = obj.source_news_flag
        return flag.news_release if flag is not None and flag.news_release_id else None

    def get_company_logo_url(self, obj):
        return obj.company.logo_url or None

    def get_source_news_url(self, obj):
        release = self._release(obj)
        if release is not None and release.url:
            return release.url
        return obj.press_release_url or None

    def get_source_news_title(self, obj):
        release = self._release(obj)
        return release.title if release is not None else None

    def get_source_news_date(self, obj):
        release = self._release(obj)
        return release.release_date.isoformat() if release is not None and release.release_date else None

    def get_is_locked(self, obj):
        return False

    def get_insider_participation(self, obj):
        """Insider take-up of this round (SEDI placement filings), or None.

        The view computes participation_by_financing() once for the page and
        passes the map in the context; without it the field is None.
        """
        from core.insider_signals import participation_json
        mapping = self.context.get('insider_participation')
        return participation_json(mapping.get(obj.id)) if mapping else None

    # Everything a free user may not see on /open-financings. Company
    # identity and type stay, so the teaser can still name the round.
    LOCKED_FIELDS = (
        'status', 'is_life', 'amount_raised_usd', 'original_amount', 'amount_closed_to_date',
        'price_per_share', 'shares_issued', 'has_warrants',
        'warrant_strike_price', 'warrant_expiry_date', 'structures', 'amendments',
        'announced_date', 'closing_date', 'lead_agent', 'use_of_proceeds',
        'press_release_url', 'notes', 'source_news_url', 'source_news_title',
        'source_news_date', 'closed_by', 'closed_at', 'insider_participation', 'terms_mark',
    )

    @classmethod
    def locked(cls, row: dict) -> dict:
        """Redact a serialized row for a viewer below the paywall."""
        out = dict(row)
        for name in cls.LOCKED_FIELDS:
            if name in out:
                out[name] = [] if name in ('structures', 'amendments') else None
        out['is_locked'] = True
        return out










class MarketDataSerializer(serializers.ModelSerializer):
    """Serializer for MarketData model"""
    company_name = serializers.CharField(source='company.name', read_only=True)
    ticker = serializers.CharField(source='company.ticker_symbol', read_only=True)

    class Meta:
        model = MarketData
        fields = [
            'id', 'company', 'company_name', 'ticker',
            'date', 'open_price', 'high_price', 'low_price', 'close_price',
            'volume', 'change_amount', 'change_percent',
            'currency', 'source', 'market_cap_usd',
            'created_at',
        ]
        read_only_fields = ['id', 'created_at']






class NewsReleaseSerializer(serializers.ModelSerializer):
    """Serializer for NewsRelease model"""
    company_name = serializers.CharField(source='company.name', read_only=True)

    class Meta:
        model = NewsRelease
        fields = [
            'id', 'company', 'company_name', 'project',
            'title', 'release_type', 'release_date',
            'summary', 'full_text', 'url',
            'is_material',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']






class DocumentSerializer(serializers.ModelSerializer):
    """Serializer for Document model"""
    company_name = serializers.CharField(source='company.name', read_only=True)

    class Meta:
        model = Document
        fields = [
            'id', 'company', 'company_name', 'project',
            'title', 'document_type', 'document_date',
            'file_url', 'file_size_mb',
            'description', 'is_public',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']






class ProjectDetailSerializer(serializers.ModelSerializer):
    """Detailed project serializer with nested resources and studies"""
    company = CompanySerializer(read_only=True)
    resources = ResourceEstimateSerializer(many=True, read_only=True)
    economic_studies = EconomicStudySerializer(many=True, read_only=True)

    class Meta:
        model = Project
        fields = [
            'id', 'company',
            'name', 'project_stage', 'primary_commodity',
            'country', 'province_state', 'latitude', 'longitude',
            'description', 'ownership_percentage',
            'acquisition_date', 'last_drill_program',
            'is_flagship', 'is_active',
            'created_at', 'updated_at', 'location_verified',
            # Nested serializers
            'resources', 'economic_studies',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'location_verified']










# Nested serializers for detailed views
class CompanyDetailSerializer(serializers.ModelSerializer):
    """Detailed company serializer with nested projects"""
    projects = ProjectSerializer(many=True, read_only=True)
    financings = FinancingSerializer(many=True, read_only=True)
    # Mirrors CompanySerializer so callers can read the same field off either
    # endpoint — the frontend's indexability check relied on it being here.
    project_count = serializers.SerializerMethodField()
    news_count = serializers.SerializerMethodField()
    presentation_url = serializers.SerializerMethodField()
    fact_sheet_url = serializers.SerializerMethodField()
    technical_report_url = serializers.SerializerMethodField()
    # Whether the profile shows its Management and Financial Statements tabs.
    has_management = serializers.SerializerMethodField()
    has_financial_filings = serializers.SerializerMethodField()

    # The JMI sub-index override (core/index_calc.py); set through the
    # superuser review endpoint, read-only here.
    index_commodity = serializers.CharField(read_only=True)

    class Meta:
        model = Company
        fields = [
            'id', 'name', 'slug', 'legal_name', 'former_names', 'ticker_symbol', 'exchange', 'status',
            'incorporation_date', 'jurisdiction', 'website', 'news_url',
            'headquarters_city', 'headquarters_country',
            'ceo_name', 'cfo_name', 'ir_contact_name', 'ir_contact_email', 'ir_contact_phone',
            'market_cap_usd', 'shares_outstanding', 'shares_outstanding_source',
            'shares_outstanding_as_of', 'current_price', 'index_commodity',
            'us_symbol', 'us_market',
            'description', 'logo_url', 'is_active',
            'tagline', 'logo_file', 'data_completeness_score',
            'general_email', 'media_email', 'general_phone',
            'linkedin_url', 'twitter_url', 'facebook_url', 'youtube_url',
            'street_address', 'postal_code',
            'approval_status', 'company_size', 'industry', 'contact_email',
            'brief_description', 'is_user_submitted',
            'created_at', 'updated_at',
            # Nested serializers
            'projects', 'financings',
            # Method fields
            'project_count', 'news_count',
            'presentation_url', 'fact_sheet_url', 'technical_report_url',
            'has_management', 'has_financial_filings',
        ]
        read_only_fields = ['id', 'slug', 'former_names', 'created_at', 'updated_at', 'data_completeness_score',
                            # Provenance is written by the refresh and the admin, never by a client.
                            'shares_outstanding_source', 'shares_outstanding_as_of',
                            # Read from the company's releases (core/us_listing.py).
                            'us_symbol', 'us_market']
        extra_kwargs = {'contact_email': {'write_only': True}}

    def get_has_management(self, obj):
        from core.models import CompanyPerson
        return CompanyPerson.displayed(obj.id).exists()

    def get_has_financial_filings(self, obj):
        from core.models import FinancialDocument
        return FinancialDocument.public_filings(obj.id).exists()

    def get_project_count(self, obj):
        if hasattr(obj, '_project_count'):
            return obj._project_count
        return obj.projects.filter(is_active=True).count()

    def get_news_count(self, obj):
        if hasattr(obj, '_news_count'):
            return obj._news_count
        return obj.news_releases.count()

    @staticmethod
    def _latest_doc(obj, doc_type):
        # is_latest decides: update_document_link sets it on the link an
        # editor chose and clears it on every other row of that type, so the
        # chosen link wins regardless of dates. Scraped rows all default to
        # True, so among themselves the date keys still decide.
        # nulls_last: Postgres puts NULL first on '-year', so an undated
        # scraped document was outranking every dated one.
        from django.db.models import F
        return obj.scraped_documents.filter(document_type=doc_type).order_by(
            '-is_latest',
            F('publication_date').desc(nulls_last=True),
            F('year').desc(nulls_last=True), '-created_at'
        ).first()

    def get_presentation_url(self, obj):
        """Get the latest corporate presentation URL"""
        doc = self._latest_doc(obj, 'presentation')
        return doc.source_url if doc else None

    def get_fact_sheet_url(self, obj):
        """Get the latest fact sheet URL"""
        doc = self._latest_doc(obj, 'fact_sheet')
        return doc.source_url if doc else None

    def get_technical_report_url(self, obj):
        """Get the latest NI 43-101 technical report URL"""
        doc = self._latest_doc(obj, 'ni43101')
        return doc.source_url if doc else None
