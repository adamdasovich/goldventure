from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.utils.html import format_html
from django.urls import path
from django.shortcuts import render, redirect
from django.contrib import messages
from django.http import HttpResponseForbidden
from .security_utils import is_safe_document_url
from .models import (
    User, Company, Project, ResourceEstimate, EconomicStudy,
    Financing, FinancingStructure, FinancingAmendment,
    MarketData, CommodityPrice,
    NewsRelease, Document,
    Watchlist, DocumentProcessingJob,
    SpeakerEvent, EventSpeaker, EventRegistration, EventQuestion, EventReaction,
    # Financial Hub models
    EducationalModule, ModuleCompletion, AccreditedInvestorQualification,
    SubscriptionAgreement, InvestmentTransaction, FinancingAggregate,
    PaymentInstruction, DRSDocument,
    # Company Portal models
    CompanyResource, SpeakingEvent, CompanySubscription, SubscriptionInvoice,
    CompanyAccessRequest,
    # Company Onboarding models
    CompanyPerson, CompanyDocument, ScrapingJob, FailedCompanyDiscovery,
    ManagementScrapeState,
    # Glossary
    GlossaryTerm, GlossaryTermSubmission,
    # Educational guides (assistant-readable copy of /guides/* pages)
    Guide,
    # Platform access tiers
    PlatformSubscription,
    # Subscriber CSV exports
    ExportLog, ExportSuspension,
)


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ['username', 'email', 'user_type', 'company', 'is_staff']
    list_select_related = ['company']
    list_filter = ['user_type', 'is_staff', 'is_superuser']
    fieldsets = BaseUserAdmin.fieldsets + (
        ('Additional Info', {'fields': ('user_type', 'company', 'phone', 'linkedin_url', 'bio')}),
    )


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ['name', 'ticker_symbol', 'exchange', 'status', 'is_active']
    list_filter = ['status', 'exchange', 'is_active', 'use_egress_proxy', 'files_exchange_forms']
    search_fields = ['name', 'former_names', 'ticker_symbol']
    readonly_fields = ['shares_outstanding_source', 'shares_outstanding_as_of',
                       'us_symbol_source', 'us_symbol_seen_on', 'us_symbol_checked_at']

    def has_delete_permission(self, request, obj=None):
        # Soft delete (Company.soft_delete) is the path. A hard delete
        # cascaded through financings, price history, index spells and
        # insider filings, and the published index levels built on them
        # stopped being reproducible (audit 2026-10-24). The financial FKs
        # are PROTECT now as well, so the button would mostly 500 anyway.
        return False

    def save_model(self, request, obj, form, change):
        # A share count edited here is a hand correction: the weekly
        # exchange refresh keeps it for 30 days (core/tasks_share_counts.py
        # admin_count_holds), which only works if the edit is marked.
        if 'shares_outstanding' in form.changed_data:
            from .trading_calendar import today_et
            obj.shares_outstanding_source = 'admin'
            obj.shares_outstanding_as_of = today_et()
        # A US symbol or market typed here is the editor's: the weekly read
        # of the releases (core/us_listing.py) leaves it alone. Emptying
        # both hands the company back to the weekly read.
        if 'us_symbol' in form.changed_data or 'us_market' in form.changed_data:
            obj.us_symbol = (obj.us_symbol or '').strip().upper()
            obj.us_symbol_source = 'admin' if obj.us_symbol else ''
            if not obj.us_symbol:
                obj.us_market = ''
        super().save_model(request, obj, form, change)


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ['name', 'company', 'project_stage', 'primary_commodity', 'country', 'is_flagship']
    list_select_related = ['company']
    list_filter = ['project_stage', 'primary_commodity', 'country', 'is_flagship']
    search_fields = ['name', 'company__name']


@admin.register(ResourceEstimate)
class ResourceEstimateAdmin(admin.ModelAdmin):
    list_display = ['project', 'category', 'gold_ounces', 'tonnes', 'report_date']
    list_select_related = ['project']
    list_filter = ['category', 'standard']
    search_fields = ['project__name']


@admin.register(EconomicStudy)
class EconomicStudyAdmin(admin.ModelAdmin):
    list_display = ['project', 'study_type', 'currency', 'npv_5_usd', 'irr_percent', 'release_date']
    list_select_related = ['project']
    list_filter = ['study_type']
    search_fields = ['project__name']


class FinancingStructureInline(admin.TabularInline):
    model = FinancingStructure
    extra = 0
    fields = ['kind', 'amount', 'price', 'securities_count',
              'warrants_per_unit', 'warrant_strike_price', 'warrant_expiry_date', 'sort_order']


class FinancingAmendmentInline(admin.TabularInline):
    model = FinancingAmendment
    extra = 0
    can_delete = False
    fields = ['kind', 'previous_amount', 'new_amount', 'effective_date', 'source_news_flag', 'created_by', 'created_at']
    readonly_fields = fields


@admin.register(Financing)
class FinancingAdmin(admin.ModelAdmin):
    list_display = ['company', 'financing_type', 'amount_raised_usd', 'announced_date', 'status', 'is_life', 'is_closed']
    list_select_related = ['company']
    list_filter = ['financing_type', 'status', 'is_life', 'receipts_in_escrow', 'is_closed', 'is_deleted']
    search_fields = ['company__name']
    inlines = [FinancingStructureInline, FinancingAmendmentInline]
    # The flat per-share columns mirror the primary structure; edit the inline.
    readonly_fields = ['price_per_share', 'shares_issued', 'has_warrants',
                       'warrant_strike_price', 'warrant_expiry_date', 'original_amount']

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        form.instance.sync_legacy_columns(save=True)


@admin.register(MarketData)
class MarketDataAdmin(admin.ModelAdmin):
    list_display = ['company', 'date', 'close_price', 'volume']
    list_select_related = ['company']
    list_filter = ['company', 'date']
    search_fields = ['company__name']


@admin.register(CommodityPrice)
class CommodityPriceAdmin(admin.ModelAdmin):
    list_display = ['commodity', 'date', 'price']
    list_filter = ['commodity']


class JevItemKindFilter(admin.SimpleListFilter):
    """Review list: rows still shown that Jev, at its gate, reads as
    something other than a press release (core.release_signals.item_kind,
    2026-12-08). The verdict is the editor's: select and use "Not a
    release". A headline under a former name the company record lacks reads
    as 'unrelated'; add the name to the company instead."""
    title = 'Jev: not a press release'
    parameter_name = 'jev_kind'

    def lookups(self, request, model_admin):
        from core.release_signals import ITEM_KINDS
        return [('any', 'Any of these')] + [(k, k.replace('_', ' ')) for k in ITEM_KINDS if k != 'press_release']

    def queryset(self, request, queryset):
        from django.conf import settings
        from core.release_signals import ITEM_KINDS
        value = self.value()
        if not value:
            return queryset
        kinds = [k for k in ITEM_KINDS if k != 'press_release'] if value == 'any' else [value]
        cut = float(getattr(settings, 'JEV', {}).get('ITEM_KIND_MIN_CONFIDENCE', 0.75))
        return (queryset.filter(NewsRelease.shown_q(), jev_signals__item_kind__choice__in=kinds,
                                jev_signals__item_kind__confidence__gte=cut)
                .exclude(summary_model='editor_not_a_release'))


class JevIdentityFilter(admin.SimpleListFilter):
    """Review list: headlines Jev reads as an identity event at
    JEV['IDENTITY_MIN'] (a share consolidation, a name or symbol change, a
    takeover or merger, a halt, cease trade, delisting or exchange move):
    the company record, its ticker or its index membership may need a
    change (core.release_signals, 2026-12-08)."""
    title = 'Jev: identity event'
    parameter_name = 'jev_identity'

    def lookups(self, request, model_admin):
        from core.release_signals import IDENTITY_LABELS
        return list(IDENTITY_LABELS.items())

    def queryset(self, request, queryset):
        from django.conf import settings
        from core.release_signals import IDENTITY_LABELS
        value = self.value()
        if value not in IDENTITY_LABELS:
            return queryset
        cut = float(getattr(settings, 'JEV', {}).get('IDENTITY_MIN', 0.85))
        return queryset.filter(**{f'jev_signals__{value}__gte': cut})


@admin.register(NewsRelease)
class NewsReleaseAdmin(admin.ModelAdmin):
    list_display = ['title', 'company', 'release_type', 'release_date', 'is_material', 'jev_reading']
    list_select_related = ['company']
    list_filter = ['release_type', 'is_material', JevItemKindFilter, JevIdentityFilter]

    @admin.display(description='Jev reads')
    def jev_reading(self, obj):
        """What the further per-release questions found, when anything:
        not a press release, a report event, an identity event."""
        from core.release_signals import IDENTITY_LABELS, choice_of, identity_events
        sig = obj.jev_signals or {}
        parts = []
        kind = choice_of(sig, 'item_kind', 0.75)
        if kind and kind != 'press_release':
            parts.append(kind.replace('_', ' '))
        status = choice_of(sig, 'report_status', 0.75)
        if status in ('filed', 'results'):
            parts.append(f'report {status}')
        parts += [IDENTITY_LABELS[e] for e in identity_events(sig)]
        return '; '.join(parts) or '-'
    search_fields = ['title', 'company__name']
    actions = ['mark_not_a_release']

    @admin.action(description='Not a release (newsletter, deck, media piece, copy): take it off every list',
                  permissions=['change'])
    def mark_not_a_release(self, request, queryset):
        """An editor's verdict (news_bodies.reject_by_hand): text, summary
        and chunks removed, `rejected` with the editor's mark, so no public
        list, briefing, alert or Socrates search shows it and no fetch reads
        it back; the row stays, so the crawl knows its address and does not
        store it again. Rows tied to a financing flag or round are left for
        the financing review. The rows and chunks are backed up first; the
        undo is "retry" for the release on /admin/news-bodies (2026-12-04)."""
        from core import news_bodies
        from core.management.commands._release_backup import rows_as_dicts, write_backup
        from core.models import Financing, NewsChunk, NewsReleaseFlag
        from core.news_summaries import EDITOR_REJECTED_MARK

        rows = list(queryset.select_related('company'))
        flagged = set(NewsReleaseFlag.objects.filter(news_release__in=rows).values_list('news_release_id', flat=True))
        funded = set(Financing.objects.filter(press_release_url__in=[r.url for r in rows if r.url],
                                              is_deleted=False).values_list('press_release_url', flat=True))
        done = [r for r in rows if r.summary_model == EDITOR_REJECTED_MARK and r.body_status == 'rejected']
        held = [r for r in rows if r.id in flagged or (r.url and r.url in funded)]
        todo = [r for r in rows if r not in done and r not in held]
        if todo:
            write_backup('admin_not_a_release', {
                'rows': rows_as_dicts(todo),
                'chunks': rows_as_dicts(list(NewsChunk.objects.filter(news_release__in=todo))),
                'by': request.user.get_username()})
            for r in todo:
                news_bodies.reject_by_hand(r)
            self._drop_cached_pages(request, {r.company_id for r in todo})
            self.message_user(request, f'{len(todo)} row(s) marked not a release.', level=messages.SUCCESS)
        if done:
            self.message_user(request, f'{len(done)} row(s) were already marked.', level=messages.INFO)
        if held:
            self.message_user(
                request, 'Left as they are, tied to a financing flag or round (settle it in the financing review '
                'first): ' + ', '.join(f'R{r.id} {r.title[:50]}' for r in held), level=messages.WARNING)

    def save_model(self, request, obj, form, change):
        # A hand edit of the type or materiality is final. Without the
        # 'manual' stamp the nightly catch-up re-typed a corrected row
        # whose source was still '' (code review 3, B8). Compared against
        # the stored row, not the form's initial data, so it also holds
        # when the form is stale; a new row is saved as entered.
        stored = None
        if change and obj.pk:
            try:
                stored = NewsRelease.objects.only(
                    'release_type', 'is_material', 'release_date', 'title', 'url', 'company_id').get(pk=obj.pk)
            except NewsRelease.DoesNotExist:
                stored = None
            if stored is not None and (stored.release_type != obj.release_type
                                       or stored.is_material != obj.is_material):
                obj.release_type_source = 'manual'
        super().save_model(request, obj, form, change)
        # A date, headline, address or company changed by hand shows on the
        # company's cached pages at once, not after their hour (2026-11-29).
        if stored is not None and (stored.release_date, stored.title, stored.url, stored.company_id) != (
                obj.release_date, obj.title, obj.url, obj.company_id):
            self._drop_cached_pages(request, {stored.company_id, obj.company_id})
        # Its news chunks carry a copy of all four (core/news_chunk_dates.py).
        if stored is not None and (stored.release_date, stored.title, stored.url, stored.company_id) != (
                obj.release_date, obj.title, obj.url, obj.company_id):
            _sync_chunks_after_commit(self, request, [obj.pk])

    def delete_model(self, request, obj):
        company_id = obj.company_id
        super().delete_model(request, obj)
        self._drop_cached_pages(request, {company_id})

    def delete_queryset(self, request, queryset):
        company_ids = set(queryset.values_list('company_id', flat=True))
        super().delete_queryset(request, queryset)
        self._drop_cached_pages(request, company_ids)

    def _drop_cached_pages(self, request, company_ids):
        from django.contrib import messages
        from django.db import transaction

        from core.frontend_cache import revalidate_companies, summary

        def drop():
            result = revalidate_companies(company_ids)
            if not result['ok']:
                self.message_user(request, summary(result), level=messages.WARNING)
        # After the admin's transaction commits, or a page could be rebuilt
        # from the row as it was.
        transaction.on_commit(drop)


def _sync_chunks_after_commit(model_admin, request, release_ids):
    """Bring the releases' news chunks back to their date, headline, address
    and company once the admin's write commits; the admin is told what is
    left (core/news_chunk_dates.py)."""
    from django.contrib import messages

    from core.news_chunk_dates import sync_after_commit, sync_summary
    sync_after_commit(release_ids, on_left=lambda result: model_admin.message_user(
        request, sync_summary(result), level=messages.WARNING))


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ['title', 'company', 'document_type', 'document_date', 'is_public']
    list_select_related = ['company']
    list_filter = ['document_type', 'is_public']
    search_fields = ['title', 'company__name']


@admin.register(Watchlist)
class WatchlistAdmin(admin.ModelAdmin):
    list_display = ['name', 'user', 'is_default']
    list_select_related = ['user']
    list_filter = ['is_default']
    search_fields = ['name', 'user__username']


@admin.register(DocumentProcessingJob)
class DocumentProcessingJobAdmin(admin.ModelAdmin):
    """Admin interface for document processing with batch capabilities"""

    list_display = [
        'id', 'status_badge', 'url_display', 'document_type',
        'company_name', 'duration_display', 'results_display', 'created_at'
    ]
    list_filter = ['status', 'document_type', 'created_at']
    search_fields = ['url', 'company_name', 'project_name', 'error_message']
    readonly_fields = [
        'status', 'progress_message', 'error_message',
        'document', 'resources_created', 'chunks_created',
        'started_at', 'completed_at', 'processing_time_seconds',
        'created_at', 'created_by'
    ]

    fieldsets = (
        ('Job Details', {
            'fields': ('url', 'document_type', 'company_name', 'project_name')
        }),
        ('Status', {
            'fields': ('status', 'progress_message', 'error_message')
        }),
        ('Results', {
            'fields': ('document', 'resources_created', 'chunks_created')
        }),
        ('Timing', {
            'fields': ('created_at', 'started_at', 'completed_at', 'processing_time_seconds')
        }),
        ('Metadata', {
            'fields': ('created_by',)
        }),
    )

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path('batch-add/', self.batch_add_view, name='core_documentprocessingjob_batch_add'),
            path('process-queue/', self.process_queue_view, name='core_documentprocessingjob_process_queue'),
        ]
        return custom_urls + urls

    def batch_add_view(self, request):
        """View for adding multiple URLs at once.

        Security features:
        - Explicit permission check (has_add_permission)
        - SSRF protection via is_safe_document_url
        - Rate limiting (max 100 URLs per batch)
        """
        # SECURITY: Explicit permission check
        if not self.has_add_permission(request):
            return HttpResponseForbidden("You don't have permission to add documents.")

        # Maximum URLs per batch to prevent abuse
        MAX_BATCH_SIZE = 100

        if request.method == 'POST':
            urls_text = request.POST.get('urls', '')
            urls = [url.strip() for url in urls_text.split('\n') if url.strip()]

            # SECURITY: Limit batch size
            if len(urls) > MAX_BATCH_SIZE:
                messages.error(request, f'Too many URLs. Maximum {MAX_BATCH_SIZE} per batch.')
                return redirect('.')

            company_name = request.POST.get('company_name', '').strip()
            project_name = request.POST.get('project_name', '').strip()
            document_type = request.POST.get('document_type', 'ni43101')

            created_count = 0
            skipped_count = 0
            ssrf_blocked = 0

            for url in urls:
                # SECURITY: Validate URL with SSRF protection
                is_safe, reason = is_safe_document_url(url)
                if not is_safe:
                    ssrf_blocked += 1
                    continue

                DocumentProcessingJob.objects.create(
                    url=url,
                    document_type=document_type,
                    company_name=company_name,
                    project_name=project_name,
                    created_by=request.user
                )
                created_count += 1

            msg = f'Created {created_count} processing jobs.'
            if ssrf_blocked > 0:
                msg += f' Blocked {ssrf_blocked} URLs for security reasons.'
            msg += ' Jobs will be processed automatically by the GPU Orchestrator.'
            messages.success(request, msg)
            return redirect('..')

        context = {
            'title': 'Batch Add Document URLs',
            'opts': self.model._meta,
            'has_permission': self.has_add_permission(request),
        }
        return render(request, 'admin/core/documentprocessingjob/batch_add.html', context)

    def process_queue_view(self, request):
        """Show GPU processing status - manual CPU processing disabled.

        Security: Explicit permission check required.
        """
        # SECURITY: Explicit permission check
        if not self.has_change_permission(request):
            return HttpResponseForbidden("You don't have permission to manage the processing queue.")

        pending_jobs = DocumentProcessingJob.objects.filter(status='pending').count()

        if request.method == 'POST':
            # CPU processing disabled - GPU Orchestrator handles all document processing
            # This prevents 100% CPU usage and ensures efficient GPU processing
            messages.warning(
                request,
                f'{pending_jobs} pending jobs will be processed automatically by the GPU Orchestrator. '
                'Manual CPU processing is disabled to prevent system overload.'
            )
            return redirect('..')

        context = {
            'title': 'Process Document Queue',
            'pending_jobs': pending_jobs,
            # Computed here: the template previously used a `mul` filter that
            # doesn't exist in Django (TemplateSyntaxError -> 500 on every
            # page load, even with zero pending jobs)
            'est_minutes_min': max(0, (pending_jobs - 1)) * 40 + 30 if pending_jobs else 0,
            'est_minutes_max': pending_jobs * 90,
            'opts': self.model._meta,
            'has_permission': self.has_change_permission(request),
        }
        return render(request, 'admin/core/documentprocessingjob/process_queue.html', context)

    def save_model(self, request, obj, form, change):
        if not change:  # Only set on creation
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    def status_badge(self, obj):
        colors = {
            'pending': 'gray',
            'processing': 'blue',
            'completed': 'green',
            'failed': 'red',
        }
        color = colors.get(obj.status, 'gray')
        return format_html(
            '<span style="background-color:{}; color:white; padding:3px 10px; border-radius:3px;">{}</span>',
            color, obj.get_status_display()
        )
    status_badge.short_description = 'Status'

    def url_display(self, obj):
        return format_html('<a href="{}" target="_blank">{}</a>', obj.url, obj.url[:60] + '...')
    url_display.short_description = 'URL'

    def results_display(self, obj):
        if obj.status == 'completed':
            return format_html(
                '{} resources, {} chunks',
                obj.resources_created, obj.chunks_created
            )
        return '-'
    results_display.short_description = 'Results'

    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}
        extra_context['pending_count'] = DocumentProcessingJob.objects.filter(status='pending').count()
        extra_context['processing_count'] = DocumentProcessingJob.objects.filter(status='processing').count()
        return super().changelist_view(request, extra_context=extra_context)


# ============================================================================
# GUEST SPEAKER EVENT ADMIN
# ============================================================================

class EventSpeakerInline(admin.TabularInline):
    """Inline admin for event speakers"""
    model = EventSpeaker
    extra = 1
    fields = ['user', 'title', 'bio', 'is_primary']


@admin.register(SpeakerEvent)
class SpeakerEventAdmin(admin.ModelAdmin):
    """Admin interface for speaker events"""
    list_display = [
        'title', 'company', 'status', 'format', 'scheduled_start',
        'registered_count', 'attended_count', 'created_by'
    ]
    list_select_related = ['company', 'created_by']
    list_filter = ['status', 'format', 'company', 'scheduled_start']
    search_fields = ['title', 'description', 'topic', 'company__name']
    readonly_fields = ['created_by', 'registered_count', 'attended_count', 'questions_count', 'created_at', 'updated_at']
    inlines = [EventSpeakerInline]

    fieldsets = (
        ('Event Details', {
            'fields': ('company', 'title', 'description', 'topic')
        }),
        ('Scheduling', {
            'fields': ('scheduled_start', 'scheduled_end', 'duration_minutes', 'registration_deadline')
        }),
        ('Format & Capacity', {
            'fields': ('format', 'max_participants', 'video_url', 'banner_image')
        }),
        ('Status', {
            'fields': ('status', 'actual_start', 'actual_end')
        }),
        ('Statistics', {
            'fields': ('registered_count', 'attended_count', 'questions_count')
        }),
        ('Metadata', {
            'fields': ('created_by', 'created_at', 'updated_at')
        }),
    )

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(EventSpeaker)
class EventSpeakerAdmin(admin.ModelAdmin):
    """Admin interface for event speakers"""
    list_display = ['user', 'event', 'title', 'is_primary']
    list_select_related = ['user', 'event']
    list_filter = ['is_primary', 'event']
    search_fields = ['user__username', 'event__title', 'title']


@admin.register(EventRegistration)
class EventRegistrationAdmin(admin.ModelAdmin):
    """Admin interface for event registrations"""
    list_display = ['user', 'event', 'status', 'registered_at', 'reminder_sent']
    list_select_related = ['user', 'event']
    list_filter = ['status', 'reminder_sent', 'registered_at']
    search_fields = ['user__username', 'event__title']
    readonly_fields = ['registered_at', 'joined_at', 'left_at']


@admin.register(EventQuestion)
class EventQuestionAdmin(admin.ModelAdmin):
    """Admin interface for event questions"""
    list_display = ['content_preview', 'event', 'user', 'status', 'upvotes', 'is_featured', 'created_at']
    list_select_related = ['event', 'user']
    list_filter = ['status', 'is_featured', 'event']
    search_fields = ['content', 'user__username', 'event__title']
    readonly_fields = ['upvotes', 'created_at', 'answered_at']

    def content_preview(self, obj):
        return obj.content[:50] + '...' if len(obj.content) > 50 else obj.content
    content_preview.short_description = 'Question'


@admin.register(EventReaction)
class EventReactionAdmin(admin.ModelAdmin):
    """Admin interface for event reactions"""
    list_display = ['user', 'event', 'reaction_type', 'timestamp']
    list_select_related = ['user', 'event']
    list_filter = ['reaction_type', 'event', 'timestamp']
    search_fields = ['user__username', 'event__title']
    readonly_fields = ['timestamp']


# ============================================================================
# FINANCIAL HUB ADMIN
# ============================================================================

@admin.register(EducationalModule)
class EducationalModuleAdmin(admin.ModelAdmin):
    """Admin interface for educational modules"""
    list_display = ['title', 'module_type', 'is_published', 'is_required', 'sort_order', 'estimated_read_time_minutes']
    list_filter = ['module_type', 'is_published', 'is_required']
    search_fields = ['title', 'description']
    readonly_fields = ['created_at', 'updated_at']

    fieldsets = (
        ('Module Details', {
            'fields': ('module_type', 'title', 'description')
        }),
        ('Content', {
            'fields': ('content', 'estimated_read_time_minutes')
        }),
        ('Settings', {
            'fields': ('is_published', 'is_required', 'sort_order')
        }),
        ('Metadata', {
            'fields': ('created_by', 'created_at', 'updated_at')
        }),
    )

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(ModuleCompletion)
class ModuleCompletionAdmin(admin.ModelAdmin):
    """Admin interface for module completions"""
    list_display = ['user', 'module', 'started_at', 'completed_at', 'time_spent_seconds', 'passed']
    list_select_related = ['user', 'module']
    list_filter = ['module', 'passed', 'completed_at']
    search_fields = ['user__username', 'module__title']
    readonly_fields = ['started_at']


@admin.register(AccreditedInvestorQualification)
class AccreditedInvestorQualificationAdmin(admin.ModelAdmin):
    """Admin interface for accredited investor qualifications"""
    list_display = ['user', 'status', 'criteria_met', 'qualified_at', 'expires_at', 'reviewed_by']
    list_select_related = ['user', 'reviewed_by']
    list_filter = ['status', 'criteria_met', 'documents_verified']
    search_fields = ['user__username', 'review_notes']
    readonly_fields = ['created_at', 'updated_at']

    fieldsets = (
        ('User & Status', {
            'fields': ('user', 'status', 'criteria_met')
        }),
        ('Questionnaire', {
            'fields': ('questionnaire_responses',)
        }),
        ('Documentation', {
            'fields': ('documents_submitted', 'documents_verified')
        }),
        ('Review', {
            'fields': ('reviewed_by', 'reviewed_at', 'review_notes')
        }),
        ('Validity', {
            'fields': ('qualified_at', 'expires_at')
        }),
        ('Audit', {
            'fields': ('created_at', 'updated_at')
        }),
    )


@admin.register(SubscriptionAgreement)
class SubscriptionAgreementAdmin(admin.ModelAdmin):
    """Admin interface for subscription agreements.

    SECURITY: IP addresses are masked for GDPR compliance (PII).
    Only superusers can see full IP addresses.
    """
    list_display = [
        'investor', 'company', 'financing', 'total_investment_amount',
        'num_shares', 'status', 'investor_signed_at', 'shares_issued'
    ]
    list_select_related = ['investor', 'company', 'financing']
    list_filter = ['status', 'company', 'accreditation_verified', 'kyc_completed', 'shares_issued']
    search_fields = ['investor__username', 'company__name', 'docusign_envelope_id']
    readonly_fields = ['created_at', 'updated_at', 'masked_ip_address']

    def get_fieldsets(self, request, obj=None):
        """Show masked IP to regular admins, full IP to superusers only."""
        base_fieldsets = [
            ('Parties', {
                'fields': ('investor', 'financing', 'company')
            }),
            ('Investment Details', {
                'fields': ('num_shares', 'price_per_share', 'total_investment_amount', 'currency')
            }),
            ('Warrants', {
                'fields': ('includes_warrants', 'warrant_shares', 'warrant_strike_price', 'warrant_expiry_date'),
                'classes': ('collapse',)
            }),
            ('Agreement Status', {
                'fields': ('status', 'agreement_pdf_url', 'docusign_envelope_id')
            }),
            ('Payment', {
                'fields': ('payment_instructions_sent_at', 'payment_received_at', 'payment_reference')
            }),
            ('Share Issuance', {
                'fields': ('shares_issued', 'shares_issued_at', 'drs_statement_sent_at', 'certificate_number')
            }),
            ('Compliance', {
                'fields': ('accreditation_verified', 'kyc_completed', 'aml_check_completed')
            }),
            ('Notes', {
                'fields': ('notes', 'rejection_reason')
            }),
            ('Audit', {
                'fields': ('created_at', 'updated_at')
            }),
        ]

        # SECURITY: Show masked or full IP based on user privilege
        if request.user.is_superuser:
            signatures_fieldset = ('Signatures', {
                'fields': ('investor_signed_at', 'investor_ip_address', 'company_accepted_at', 'company_accepted_by')
            })
        else:
            signatures_fieldset = ('Signatures', {
                'fields': ('investor_signed_at', 'masked_ip_address', 'company_accepted_at', 'company_accepted_by')
            })

        # Insert signatures after Agreement Status
        return base_fieldsets[:4] + [signatures_fieldset] + base_fieldsets[4:]

    def masked_ip_address(self, obj):
        """Display masked IP address for GDPR compliance."""
        if obj.investor_ip_address:
            parts = obj.investor_ip_address.split('.')
            if len(parts) == 4:
                # IPv4: show first two octets, mask last two
                return f"{parts[0]}.{parts[1]}.xxx.xxx"
            elif ':' in obj.investor_ip_address:
                # IPv6: show first segment, mask rest
                return obj.investor_ip_address.split(':')[0] + ':xxxx:...'
        return '-'
    masked_ip_address.short_description = 'Investor IP (Masked)'


@admin.register(InvestmentTransaction)
class InvestmentTransactionAdmin(admin.ModelAdmin):
    """Admin interface for investment transactions"""
    list_display = ['user', 'financing', 'amount', 'status', 'payment_date', 'shares_allocated']
    list_select_related = ['user', 'financing']
    list_filter = ['status', 'financing', 'payment_date']
    search_fields = ['user__username', 'payment_reference']
    readonly_fields = ['created_at', 'updated_at']


@admin.register(FinancingAggregate)
class FinancingAggregateAdmin(admin.ModelAdmin):
    """Admin interface for financing aggregates"""
    list_display = [
        'financing', 'total_subscriptions', 'total_subscribers',
        'total_committed_amount', 'total_funded_amount', 'last_calculated_at'
    ]
    list_select_related = ['financing']
    list_filter = ['last_calculated_at']
    search_fields = ['financing__company__name']
    readonly_fields = ['last_calculated_at']


@admin.register(PaymentInstruction)
class PaymentInstructionAdmin(admin.ModelAdmin):
    """Admin interface for payment instructions.

    SECURITY: Sensitive banking fields are masked to prevent unauthorized access.
    Only superusers can see full account details.
    """
    list_display = ['subscription_agreement', 'company', 'payment_method', 'sent_to_investor_at', 'viewed_by_investor_at']
    list_select_related = ['subscription_agreement', 'company']
    list_filter = ['payment_method', 'company']
    search_fields = ['reference_code', 'bank_name']
    readonly_fields = ['created_at', 'updated_at', 'masked_account_number', 'masked_routing_number', 'masked_swift_code']

    def get_fieldsets(self, request, obj=None):
        """Show masked banking fields to regular admins, full details to superusers only."""
        base_fieldsets = [
            ('Agreement & Company', {
                'fields': ('subscription_agreement', 'company', 'payment_method')
            }),
            ('Instructions', {
                'fields': ('reference_code', 'special_instructions')
            }),
            ('Tracking', {
                'fields': ('sent_to_investor_at', 'viewed_by_investor_at')
            }),
            ('Audit', {
                'fields': ('created_at', 'updated_at')
            }),
        ]

        if request.user.is_superuser:
            # Superusers see full banking details
            banking_fieldset = ('Banking Details (Full Access)', {
                'fields': ('bank_name', 'bank_account_name', 'bank_account_number', 'routing_number', 'swift_code'),
                'description': 'SECURITY: Full banking details visible only to superusers.'
            })
        else:
            # Regular admins see masked banking details
            banking_fieldset = ('Banking Details (Masked)', {
                'fields': ('bank_name', 'bank_account_name', 'masked_account_number', 'masked_routing_number', 'masked_swift_code'),
                'description': 'Banking details are masked for security. Contact a superuser for full access.'
            })

        return [base_fieldsets[0], banking_fieldset] + base_fieldsets[1:]

    def masked_account_number(self, obj):
        """Display masked bank account number."""
        if obj.bank_account_number:
            visible_chars = min(4, len(obj.bank_account_number))
            return '*' * (len(obj.bank_account_number) - visible_chars) + obj.bank_account_number[-visible_chars:]
        return '-'
    masked_account_number.short_description = 'Account Number'

    def masked_routing_number(self, obj):
        """Display masked routing number."""
        if obj.routing_number:
            visible_chars = min(3, len(obj.routing_number))
            return '*' * (len(obj.routing_number) - visible_chars) + obj.routing_number[-visible_chars:]
        return '-'
    masked_routing_number.short_description = 'Routing Number'

    def masked_swift_code(self, obj):
        """Display masked SWIFT code."""
        if obj.swift_code:
            # SWIFT codes are typically 8-11 chars, show first 4 (bank code)
            return obj.swift_code[:4] + '*' * (len(obj.swift_code) - 4)
        return '-'
    masked_swift_code.short_description = 'SWIFT Code'


@admin.register(DRSDocument)
class DRSDocumentAdmin(admin.ModelAdmin):
    """Admin interface for DRS documents"""
    list_display = [
        'user', 'company', 'document_type', 'num_shares',
        'delivery_status', 'sent_at', 'delivered_at'
    ]
    list_select_related = ['user', 'company', 'subscription_agreement']
    list_filter = ['document_type', 'delivery_status', 'company']
    search_fields = ['user__username', 'certificate_number', 'document_hash']
    readonly_fields = ['created_at', 'updated_at']

    fieldsets = (
        ('Document & Parties', {
            'fields': ('subscription_agreement', 'user', 'company', 'document_type')
        }),
        ('Document Details', {
            'fields': ('document_url', 'document_hash')
        }),
        ('Share Details', {
            'fields': ('num_shares', 'certificate_number', 'issue_date')
        }),
        ('Delivery', {
            'fields': ('delivery_status', 'delivery_method', 'sent_at', 'delivered_at')
        }),
        ('Audit', {
            'fields': ('created_at', 'updated_at')
        }),
    )


# ============================================================================
# COMPANY PORTAL ADMIN
# ============================================================================

@admin.register(CompanyResource)
class CompanyResourceAdmin(admin.ModelAdmin):
    """Admin interface for company resources"""
    list_display = ['title', 'company', 'resource_type', 'category', 'is_public', 'uploaded_at']
    list_select_related = ['company']
    list_filter = ['resource_type', 'category', 'is_public', 'company']
    search_fields = ['title', 'description', 'company__name']
    readonly_fields = ['uploaded_at', 'uploaded_by']


@admin.register(SpeakingEvent)
class SpeakingEventAdmin(admin.ModelAdmin):
    """Admin interface for speaking events"""
    list_display = ['title', 'company', 'event_type', 'start_datetime', 'status', 'is_featured']
    list_select_related = ['company']
    list_filter = ['event_type', 'status', 'is_featured', 'company']
    search_fields = ['title', 'description', 'company__name', 'location']
    readonly_fields = ['created_at', 'updated_at', 'created_by']


@admin.register(CompanySubscription)
class CompanySubscriptionAdmin(admin.ModelAdmin):
    """Admin interface for company subscriptions"""
    list_display = ['company', 'status', 'is_active', 'trial_end', 'current_period_end', 'cancel_at_period_end']
    list_select_related = ['company']
    list_filter = ['status', 'cancel_at_period_end']
    search_fields = ['company__name', 'stripe_customer_id', 'stripe_subscription_id']
    readonly_fields = ['created_at', 'updated_at']


@admin.register(SubscriptionInvoice)
class SubscriptionInvoiceAdmin(admin.ModelAdmin):
    """Admin interface for subscription invoices"""
    list_display = ['subscription', 'status', 'amount_cents', 'invoice_date', 'paid_at']
    list_select_related = ['subscription']
    list_filter = ['status', 'invoice_date']
    search_fields = ['stripe_invoice_id', 'subscription__company__name']
    readonly_fields = ['created_at']


@admin.register(CompanyAccessRequest)
class CompanyAccessRequestAdmin(admin.ModelAdmin):
    """Admin interface for company access requests with approval workflow"""
    list_display = [
        'user', 'company', 'status_badge', 'role', 'job_title',
        'work_email', 'created_at', 'reviewer'
    ]
    list_select_related = ['user', 'company', 'reviewer']
    list_filter = ['status', 'role', 'company', 'created_at']
    search_fields = ['user__username', 'user__email', 'company__name', 'job_title', 'work_email']
    readonly_fields = ['user', 'created_at', 'updated_at', 'reviewed_at']
    actions = ['approve_requests', 'reject_requests']

    fieldsets = (
        ('Request Details', {
            'fields': ('user', 'company', 'status', 'role', 'job_title')
        }),
        ('Justification', {
            'fields': ('work_email', 'justification')
        }),
        ('Review', {
            'fields': ('reviewer', 'review_notes', 'reviewed_at')
        }),
        ('Audit', {
            'fields': ('created_at', 'updated_at')
        }),
    )

    def status_badge(self, obj):
        colors = {
            'pending': '#f59e0b',    # amber
            'approved': '#10b981',   # green
            'rejected': '#ef4444',   # red
            'cancelled': '#6b7280',  # gray
        }
        color = colors.get(obj.status, '#6b7280')
        return format_html(
            '<span style="background-color:{}; color:white; padding:3px 10px; border-radius:3px;">{}</span>',
            color, obj.get_status_display()
        )
    status_badge.short_description = 'Status'

    @admin.action(description='Approve selected requests')
    def approve_requests(self, request, queryset):
        pending = queryset.filter(status='pending')
        count = 0
        for access_request in pending:
            access_request.approve(reviewer=request.user, notes='Bulk approved via admin')
            count += 1
        self.message_user(request, f'{count} request(s) approved.')

    @admin.action(description='Reject selected requests')
    def reject_requests(self, request, queryset):
        # Route through the model's reject() like approve_requests does —
        # the bulk .update() skipped reviewed_at and any reject() side effects
        pending = queryset.filter(status='pending')
        count = 0
        for access_request in pending:
            access_request.reject(reviewer=request.user, notes='Bulk rejected via admin')
            count += 1
        self.message_user(request, f'{count} request(s) rejected.')


# ============================================================================
# COMPANY ONBOARDING ADMIN
# ============================================================================

class CompanyPersonAdminForm(forms.ModelForm):
    """Two checks a plain form would not make: an edit a read overtook (the
    row changed after the form was opened, and saving it would put back what
    the read changed, locked), and a new person who already has a row. Plus
    the one way to put an unverified row on the tab: 'Show on the tab'."""
    loaded_version = forms.CharField(widget=forms.HiddenInput, required=False)
    show_on_tab = forms.BooleanField(
        required=False, label='Show on the tab',
        help_text="For a row the extractor has never verified (an onboarding row, or one added here): "
                  "show it on the Management tab, locked against reads.")

    class Meta:
        model = CompanyPerson
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance.updated_at:
            self.fields['loaded_version'].initial = self.instance.updated_at.isoformat()
        if self.instance.pk and self.instance.last_seen_at is not None:
            self.fields['show_on_tab'].disabled = True
            self.fields['show_on_tab'].help_text = 'Already on the tab while current.'
        if not self.instance.pk and 'display_order' in self.fields:
            # Blank (the default) puts a new person after everyone on the
            # tab; a number, 0 included, is the admin's own place for them.
            self.fields['display_order'].required = False
            self.fields['display_order'].help_text = 'Blank: after everyone already on the tab.'
            self.initial['display_order'] = None

    def clean(self):
        from django.db import transaction

        from core.management_extraction import clean_name, name_key, row_key
        cleaned = super().clean()
        loaded = cleaned.get('loaded_version')
        if self.instance.pk and loaded:
            # Locked until the save commits (the admin's change view is one
            # transaction), so no read can slip in between check and save.
            rows = CompanyPerson.objects.filter(pk=self.instance.pk)
            if transaction.get_connection().in_atomic_block:
                rows = rows.select_for_update()
            current = rows.values_list('updated_at', flat=True).first()
            if current and loaded != current.isoformat():
                raise forms.ValidationError('A read changed this person while the form was open. '
                                            'Reload the page and make the edit again.')
        if not self.instance.pk and cleaned.get('company') and cleaned.get('full_name'):
            key = name_key(clean_name(cleaned['full_name']))
            for row in CompanyPerson.objects.filter(company=cleaned['company']).only(
                    'id', 'full_name', 'read_name_key', 'last_seen_at'):
                if key in (row_key(row), name_key(clean_name(row.full_name))):
                    hint = " and tick 'Show on the tab'" if row.last_seen_at is None else ''
                    raise forms.ValidationError(f'This company already has a row for {row.full_name} '
                                                f'(id {row.pk}): edit that one instead{hint}.')
        return cleaned


@admin.register(CompanyPerson)
class CompanyPersonAdmin(admin.ModelAdmin):
    """Admin interface for company people (scraped). Only rows with a
    last_seen_at and is_current are on the Management tab."""
    form = CompanyPersonAdminForm
    list_display = ['full_name', 'company', 'role_type', 'title', 'is_director', 'is_current',
                    'admin_locked', 'last_seen_at', 'display_order']
    list_select_related = ['company']
    list_filter = ['is_current', 'admin_locked', 'role_type', 'is_director', 'last_seen_at']
    search_fields = ['full_name', 'title', 'company__name']
    readonly_fields = ['extracted_at', 'last_seen_at', 'read_name_key']
    raw_id_fields = ['company']
    # An edit to what the tab shows locks the row against the next read
    # (core.management_extraction.apply_people), which would otherwise put
    # the site's version back. Clearing admin_locked hands it back.
    LOCKING_FIELDS = {'full_name', 'title', 'role_type', 'is_director', 'is_current', 'credentials',
                      'biography', 'photo_url', 'linkedin_url'}

    def save_model(self, request, obj, form, change):
        from django.db.models import Max
        from django.utils import timezone

        from core.management_extraction import clean_name, name_key
        publish = not change or bool(getattr(form, 'cleaned_data', {}).get('show_on_tab'))
        if not change:
            # A person the extractor missed, added by hand: shown at once and
            # kept by every read. Keyed as the extractor would key the name.
            obj.admin_locked = True
            obj.read_name_key = obj.read_name_key or name_key(clean_name(obj.full_name))
        elif (self.LOCKING_FIELDS & set(form.changed_data) and 'admin_locked' not in form.changed_data) \
                or publish:
            obj.admin_locked = True
        if change and 'full_name' in form.changed_data and not obj.read_name_key:
            # Reads match the row by the name as the site spells it: keep the
            # one before this correction.
            obj.read_name_key = name_key(clean_name(form.initial.get('full_name') or ''))
        if change and publish:
            # 'Show on the tab' means shown: a retired onboarding row too
            # (left not current, it would be locked and hidden, and every
            # read would skip the person as one the admin took off).
            obj.is_current = True
        # A place the admin gave: a number on the add form (blank is none),
        # or a changed one on an edit.
        placed = (obj.display_order is not None if not change
                  else 'display_order' in getattr(form, 'changed_data', []))
        if publish and obj.is_current and obj.last_seen_at is None and not placed:
            # After everyone already on the tab: the tab orders by
            # display_order, and 0 would put a hand-added VP ahead of the
            # CEO, for good if the site never lists them (reads reorder only
            # the people they find).
            top = (CompanyPerson.displayed(obj.company_id).exclude(pk=obj.pk)
                   .aggregate(m=Max('display_order'))['m'])
            obj.display_order = top + 1 if top is not None else 0
        if obj.display_order is None:
            obj.display_order = 0
        if publish and obj.is_current and obj.last_seen_at is None:
            # On the tab (displayed() needs last_seen_at), dated like the
            # company's other cards (the tab's "confirmed" date is a read's;
            # with no card yet the API shows none). Otherwise an unverified
            # row stays off the tab: a locking edit alone never publishes one.
            obj.read_name_key = obj.read_name_key or name_key(clean_name(obj.full_name))
            latest = CompanyPerson.displayed(obj.company_id).aggregate(m=Max('last_seen_at'))['m']
            obj.last_seen_at = latest or timezone.now()
        super().save_model(request, obj, form, change)


@admin.register(ManagementScrapeState)
class ManagementScrapeStateAdmin(admin.ModelAdmin):
    """Management-tab schedule per company (core/tasks_management.py).

    Only the admin's own fields are editable: `enabled`, team_url_override
    (for a site whose team page discovery misses) and notes. Everything else
    is written by reads and the news sweep, and a save writes only the fields
    the form changed, so it cannot revert a read that finished while the form
    was open. 'Read on the next run' brings a company due."""
    list_display = ['company', 'enabled', 'status', 'people_found', 'last_crawl_at', 'next_crawl_at',
                    'watch_until', 'last_result']
    list_select_related = ['company']
    list_filter = ['enabled', 'status']
    search_fields = ['company__name', 'last_result']
    raw_id_fields = ['company']
    readonly_fields = ['status', 'people_found', 'last_result', 'next_crawl_at', 'watch_until',
                       'trigger_release', 'team_urls', 'team_urls_website', 'content_hash',
                       'content_outcome', 'pending_change', 'read_without_bios', 'last_crawl_at',
                       'last_extracted_at',
                       'consecutive_failures', 'model', 'input_tokens', 'output_tokens', 'updated_at']
    actions = ['read_on_next_run']

    def get_readonly_fields(self, request, obj=None):
        # The company too, once the state exists: moving a state moves one
        # company's memory and schedule onto another (or 500s on the
        # one-to-one).
        return self.readonly_fields + (['company'] if obj is not None else [])

    def save_model(self, request, obj, form, change):
        if change and form.changed_data:
            obj.save(update_fields=list(form.changed_data) + ['updated_at'])
        elif not change:
            obj.save()

    @admin.action(description='Read on the next run')
    def read_on_next_run(self, request, queryset):
        # A century back (core.tasks_management.read_now_mark): ahead of
        # every company already overdue, and different on every press, so a
        # read in flight sees the press and keeps it.
        from core.tasks_management import read_now_mark
        n = queryset.update(next_crawl_at=read_now_mark())
        self.message_user(request, f'{n} company(ies) will be read on the next nightly run.')


@admin.register(CompanyDocument)
class CompanyDocumentAdmin(admin.ModelAdmin):
    """Admin interface for company documents (scraped)"""
    list_display = ['title', 'company', 'document_type', 'year', 'extracted_at']
    list_select_related = ['company']
    list_filter = ['document_type', 'company', 'year']
    search_fields = ['title', 'company__name']
    readonly_fields = ['extracted_at']


@admin.register(ScrapingJob)
class ScrapingJobAdmin(admin.ModelAdmin):
    """Admin interface for scraping jobs"""
    list_display = [
        'company_name_input', 'status_badge', 'company',
        'people_found', 'documents_found', 'news_found',
        'started_at', 'initiated_by'
    ]
    list_select_related = ['company', 'initiated_by']
    list_filter = ['status', 'started_at']
    search_fields = ['company_name_input', 'website_url', 'company__name']
    readonly_fields = [
        'started_at', 'completed_at', 'company',
        'data_extracted', 'error_traceback'
    ]

    fieldsets = (
        ('Job Details', {
            'fields': ('company_name_input', 'website_url', 'status')
        }),
        ('Timing', {
            'fields': ('started_at', 'completed_at')
        }),
        ('Results', {
            'fields': ('company', 'people_found', 'documents_found', 'news_found')
        }),
        ('Sections', {
            'fields': ('sections_to_process', 'sections_completed')
        }),
        ('Errors', {
            'fields': ('error_messages', 'error_traceback'),
            'classes': ('collapse',)
        }),
        ('Raw Data', {
            'fields': ('data_extracted',),
            'classes': ('collapse',)
        }),
        ('Metadata', {
            'fields': ('initiated_by',)
        }),
    )

    def status_badge(self, obj):
        colors = {
            'pending': '#6b7280',
            'running': '#3b82f6',
            'success': '#10b981',
            'failed': '#ef4444',
        }
        color = colors.get(obj.status, '#6b7280')
        return format_html(
            '<span style="background-color:{}; color:white; padding:3px 10px; border-radius:3px;">{}</span>',
            color, obj.status.title()
        )
    status_badge.short_description = 'Status'


@admin.register(FailedCompanyDiscovery)
class FailedCompanyDiscoveryAdmin(admin.ModelAdmin):
    """Admin interface for failed company discoveries"""
    list_display = ['company_name', 'website_url', 'attempts', 'resolved', 'last_attempted_at']
    list_filter = ['resolved', 'last_attempted_at']
    search_fields = ['company_name', 'website_url']
    readonly_fields = ['created_at', 'last_attempted_at']

    fieldsets = (
        ('Company Details', {
            'fields': ('company_name', 'website_url')
        }),
        ('Failure Info', {
            'fields': ('failure_reason', 'attempts')
        }),
        ('Resolution', {
            'fields': ('resolved', 'resolved_at', 'resolution_notes')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'last_attempted_at')
        }),
    )


# ============================================================================
# GLOSSARY ADMIN
# ============================================================================

@admin.register(GlossaryTerm)
class GlossaryTermAdmin(admin.ModelAdmin):
    """Admin interface for mining glossary terms"""
    list_display = ['term', 'category', 'first_letter', 'created_at', 'updated_at']
    list_filter = ['category', 'created_at']
    search_fields = ['term', 'definition', 'keywords']
    readonly_fields = ['created_at', 'updated_at', 'created_by']

    fieldsets = (
        ('Term Details', {
            'fields': ('term', 'definition', 'category')
        }),
        ('Related Links', {
            'fields': ('related_links',),
            'description': 'Add related links as JSON: [{"text": "Link text", "url": "/path"}]'
        }),
        ('SEO', {
            'fields': ('keywords',),
            'description': 'Comma-separated keywords for SEO optimization'
        }),
        ('Metadata', {
            'fields': ('created_by', 'created_at', 'updated_at')
        }),
    )

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(Guide)
class GuideAdmin(admin.ModelAdmin):
    """
    Read-only view of the guide text the assistant searches. The pages
    under frontend/app/guides/ are the source; re-run
    `manage.py import_guides` after editing one. Only is_active is editable
    here, to pull a guide out of the assistant's results without a deploy.
    """
    list_display = ['title', 'slug', 'word_count', 'chunk_count', 'is_active', 'last_imported_at']
    list_filter = ['is_active']
    search_fields = ['title', 'slug', 'body_text']
    readonly_fields = ['slug', 'title', 'url', 'description', 'sections', 'body_text',
                       'word_count', 'content_hash', 'chunk_count',
                       'created_at', 'updated_at', 'last_imported_at']

    def has_add_permission(self, request):
        return False


@admin.register(GlossaryTermSubmission)
class GlossaryTermSubmissionAdmin(admin.ModelAdmin):
    """Admin interface for user-submitted glossary terms with approval workflow"""
    list_display = ['term', 'status_badge', 'category', 'submitted_by', 'submitted_at', 'reviewed_by']
    list_select_related = ['submitted_by', 'reviewed_by']
    list_filter = ['status', 'category', 'submitted_at']
    search_fields = ['term', 'definition', 'submitted_by__username']
    readonly_fields = ['submitted_by', 'submitted_at', 'reviewed_by', 'reviewed_at', 'approved_term']
    actions = ['approve_submissions', 'reject_submissions']
    ordering = ['-submitted_at']

    fieldsets = (
        ('Submitted Term', {
            'fields': ('term', 'definition', 'category')
        }),
        ('Additional Information', {
            'fields': ('related_links', 'keywords'),
            'description': 'Optional: Related links as JSON and comma-separated keywords'
        }),
        ('Submission Details', {
            'fields': ('submitted_by', 'submitted_at')
        }),
        ('Review Status', {
            'fields': ('status', 'reviewed_by', 'reviewed_at', 'rejection_reason', 'approved_term')
        }),
    )

    def status_badge(self, obj):
        """Display status with color-coded badge"""
        colors = {
            'pending': '#ffc107',  # Yellow
            'approved': '#28a745',  # Green
            'rejected': '#dc3545',  # Red
        }
        return format_html(
            '<span style="background-color: {}; color: white; padding: 3px 10px; border-radius: 3px; font-weight: bold;">{}</span>',
            colors.get(obj.status, '#6c757d'),
            obj.get_status_display()
        )
    status_badge.short_description = 'Status'

    def approve_submissions(self, request, queryset):
        """Bulk approve selected submissions"""
        approved_count = 0
        for submission in queryset.filter(status='pending'):
            try:
                submission.approve(reviewer=request.user)
                approved_count += 1
            except Exception as e:
                self.message_user(request, f'Error approving "{submission.term}": {str(e)}', level='error')

        if approved_count > 0:
            self.message_user(request, f'Successfully approved {approved_count} submission(s)', level='success')
    approve_submissions.short_description = 'Approve selected submissions'

    def reject_submissions(self, request, queryset):
        """Bulk reject selected submissions"""
        rejected_count = 0
        for submission in queryset.filter(status='pending'):
            try:
                submission.reject(reviewer=request.user, reason='Rejected by admin action')
                rejected_count += 1
            except Exception as e:
                self.message_user(request, f'Error rejecting "{submission.term}": {str(e)}', level='error')

        if rejected_count > 0:
            self.message_user(request, f'Successfully rejected {rejected_count} submission(s)', level='success')
    reject_submissions.short_description = 'Reject selected submissions'

    def get_queryset(self, request):
        """Optimize queryset with related fields"""
        qs = super().get_queryset(request)
        return qs.select_related('submitted_by', 'reviewed_by', 'approved_term')


@admin.register(PlatformSubscription)
class PlatformSubscriptionAdmin(admin.ModelAdmin):
    """
    Platform access tiers (Explorer free / Prospector / Miner).

    To comp a colleague free full access: click "Add platform subscription",
    pick the user, set Tier = Prospector and Status = Active, and leave all the
    Stripe fields blank. They get full access and are never billed. To revoke,
    delete the record or use the "Revoke to Explorer" action.

    Do NOT use Miner: it was retired on 2026-08-31 and reads as Prospector
    anyway. This action used to comp Miner, which is how 39 readers ended up
    holding a tier that no longer exists.
    """
    list_display = [
        'user', 'tier', 'status', 'effective_tier', 'is_active',
        'price_cents', 'current_period_end', 'created_at',
    ]
    list_select_related = ['user']
    list_filter = ['tier', 'status', 'plan_interval']
    search_fields = ['user__username', 'user__email', 'stripe_customer_id', 'stripe_subscription_id']
    autocomplete_fields = ['user']
    readonly_fields = ['created_at', 'updated_at']
    actions = ['comp_full_access', 'revoke_to_explorer']

    @admin.action(description='Comp full (Prospector) access — no billing')
    def comp_full_access(self, request, queryset):
        n = queryset.update(tier='prospector', status='active')
        self.message_user(request, f'{n} subscription(s) set to comped Prospector access.')

    @admin.action(description='Revoke to free (Explorer) tier')
    def revoke_to_explorer(self, request, queryset):
        # Refuse rows with a live Stripe subscription: revoking them locally
        # keeps the customer BILLED, and the next customer.subscription.updated
        # webhook rewrites the tier right back — the revoke silently undoes
        # itself. Cancel in Stripe first (billing portal or cancel endpoint).
        with_stripe = queryset.exclude(stripe_subscription_id='').exclude(
            stripe_subscription_id__isnull=True
        ).count()
        if with_stripe:
            self.message_user(
                request,
                f'{with_stripe} selected subscription(s) have a live Stripe '
                'subscription — cancel those in Stripe first; they were skipped.',
                level='warning',
            )
        from django.db.models import Q
        n = queryset.filter(
            Q(stripe_subscription_id='') | Q(stripe_subscription_id__isnull=True)
        ).update(tier='explorer', status='active')
        self.message_user(request, f'{n} subscription(s) reverted to Explorer.')


from .models import NewsReportFlag

@admin.register(NewsReportFlag)
class NewsReportFlagAdmin(admin.ModelAdmin):
    list_display = ["id", "_company", "_title", "status", "report_type", "flagged_at"]
    list_filter = ["status", "report_type"]
    search_fields = ["news_release__title", "news_release__company__name"]
    readonly_fields = ["flagged_at", "reviewed_at"]
    list_select_related = ["news_release__company", "reviewed_by", "processing_job"]

    def get_queryset(self, request):
        # select_related copies every news_release column; the 13 kB
        # tsvector is not wanted on a changelist row.
        return super().get_queryset(request).defer("news_release__search_vector")

    def _company(self, obj):
        return obj.news_release.company.name
    _company.short_description = "Company"

    def _title(self, obj):
        return obj.news_release.title[:80]
    _title.short_description = "News title"


from .models import EditorQuestionThread, EditorQuestionMessage


class EditorQuestionMessageInline(admin.TabularInline):
    model = EditorQuestionMessage
    extra = 0
    readonly_fields = ["sender", "is_from_editor", "content", "is_read", "created_at"]
    can_delete = False
    ordering = ["created_at"]

    def has_add_permission(self, request, obj=None):
        # Replies belong in /admin/ask-editor, which pushes them over the
        # WebSocket. A row typed in here would never reach the reader's widget.
        return False


@admin.register(EditorQuestionThread)
class EditorQuestionThreadAdmin(admin.ModelAdmin):
    list_display = ["id", "_user", "_preview", "unread_for_editor", "is_resolved", "last_message_at"]
    list_filter = ["is_resolved", "last_message_at"]
    search_fields = ["user__username", "user__email", "user__first_name",
                     "user__last_name", "messages__content"]
    readonly_fields = ["user", "last_message_at", "last_message_preview",
                       "unread_for_editor", "unread_for_user", "created_at", "updated_at"]
    list_select_related = ["user"]
    inlines = [EditorQuestionMessageInline]

    def _user(self, obj):
        return obj.user.get_full_name() or obj.user.username
    _user.short_description = "Reader"

    def _preview(self, obj):
        return obj.last_message_preview[:80]
    _preview.short_description = "Last message"


# ---------------------------------------------------------------------------
# Financial-document pipeline (core/tasks_financials.py)
# ---------------------------------------------------------------------------

from .models import FinancialDocument, FinancialHuntState, FinancialPipelineRun


@admin.register(FinancialDocument)
class FinancialDocumentAdmin(admin.ModelAdmin):
    list_display = ["id", "_company", "doc_kind", "fiscal_year", "fiscal_quarter",
                    "period_end", "status", "classification_score", "chunks_count", "discovered_at"]
    list_filter = ["status", "doc_kind", "fiscal_year", "period_end_inferred"]
    search_fields = ["company__name", "link_text", "source_url"]
    readonly_fields = ["canonical_url", "classification_reasons", "sections_indexed",
                       "chunks_count", "discovered_at", "queued_at", "processed_at", "updated_at"]
    list_select_related = ["company", "processing_job", "document"]
    raw_id_fields = ["company", "document", "processing_job"]
    actions = ["requeue", "reject"]

    def _company(self, obj):
        return obj.company.name
    _company.short_description = "Company"

    @admin.action(description="Requeue for GPU processing")
    def requeue(self, request, queryset):
        from .tasks_financials import requeue_financial_document
        n = 0
        refused = 0
        for fd in queryset.select_related("company"):
            if 'error' in requeue_financial_document(fd, user=request.user):
                refused += 1
            else:
                n += 1
        self.message_user(request, f"{n} document(s) requeued" + (f", {refused} refused (URL too long)." if refused else "."))

    @admin.action(description="Reject (never auto-queue again)")
    def reject(self, request, queryset):
        from .tasks_financials import reject_financial_document
        n = 0
        for fd in queryset:
            reject_financial_document(fd, "rejected from Django admin", user=request.user)
            n += 1
        self.message_user(request, f"{n} document(s) rejected.")


@admin.register(FinancialHuntState)
class FinancialHuntStateAdmin(admin.ModelAdmin):
    list_display = ["id", "_company", "hunt_status", "latest_period_end", "awaiting_period_end",
                    "awaiting_deadline", "next_crawl_at", "documents_found", "crawl_attempts"]
    list_filter = ["hunt_status"]
    search_fields = ["company__name", "financials_url"]
    readonly_fields = ["crawl_attempts", "last_crawl_at", "last_result", "documents_found", "updated_at"]
    list_select_related = ["company"]
    raw_id_fields = ["company"]

    def _company(self, obj):
        return obj.company.name
    _company.short_description = "Company"


@admin.register(FinancialPipelineRun)
class FinancialPipelineRunAdmin(admin.ModelAdmin):
    list_display = ["id", "started_at", "status", "companies_crawled", "documents_new",
                    "documents_queued", "mem_available_min_mb", "load1_max", "resource_waits_seconds"]
    list_filter = ["status", "dry_run"]
    readonly_fields = [f.name for f in FinancialPipelineRun._meta.fields]


# ---------------------------------------------------------------------------
# Insider activity (core/tasks_insiders.py)
# ---------------------------------------------------------------------------

from .models import InsiderCoverageState, InsiderFetchRun, InsiderFiling


@admin.register(InsiderFiling)
class InsiderFilingAdmin(admin.ModelAdmin):
    list_display = ["id", "_company", "transaction_date", "insider_name", "relationship",
                    "category", "security_designation", "amount", "unit_price", "market_value"]
    list_filter = ["category", "price_currency", "ownership_type", "is_amendment"]
    search_fields = ["company__name", "insider_name", "insider_number"]
    readonly_fields = [f.name for f in InsiderFiling._meta.fields]
    list_select_related = ["company"]
    raw_id_fields = ["company"]
    date_hierarchy = "transaction_date"

    def _company(self, obj):
        return obj.company.name
    _company.short_description = "Company"


@admin.register(InsiderCoverageState)
class InsiderCoverageStateAdmin(admin.ModelAdmin):
    list_display = ["id", "_company", "_exchange", "_ticker", "status", "tmx_symbol",
                    "symbol_override", "filings_count", "latest_transaction_date", "next_fetch_at"]
    list_filter = ["status", "company__exchange"]
    search_fields = ["company__name", "company__ticker_symbol", "tmx_symbol"]
    readonly_fields = ["fetch_attempts", "consecutive_empty", "last_fetch_at", "last_window_months",
                       "filings_count", "latest_transaction_date", "latest_filing_date",
                       "last_result", "last_error", "updated_at"]
    list_select_related = ["company"]
    raw_id_fields = ["company"]

    def _company(self, obj):
        return obj.company.name
    _company.short_description = "Company"

    def _exchange(self, obj):
        return obj.company.get_exchange_display() if obj.company.exchange else "-"
    _exchange.short_description = "Market"

    def _ticker(self, obj):
        return obj.company.ticker_symbol
    _ticker.short_description = "Ticker"


@admin.register(InsiderFetchRun)
class InsiderFetchRunAdmin(admin.ModelAdmin):
    list_display = ["id", "started_at", "status", "companies_fetched", "requests_made",
                    "filings_new", "filings_updated", "companies_covered", "companies_no_data", "errors"]
    list_filter = ["status", "dry_run"]
    readonly_fields = [f.name for f in InsiderFetchRun._meta.fields]


# ---------------------------------------------------------------------------
# Ask Socrates: saved dialogues, to look at. Nothing is published here: the
# only place is /admin/socrates-answers (the queue reads the text, checks
# consent, refuses an empty answer and clears the list cache; this form did
# none of that, and re-ticking `is_public` on a page taken down brought it
# back without the turns asked since). Since 2026-11-23 the publishing fields
# and the reader's consent are read-only to everyone (code review of that
# day); a staff member who is not a superuser cannot change the dialogue or
# its turns either, since a public page shows them.
# ---------------------------------------------------------------------------
from .models import SocratesDialogue, SocratesTurn


class SocratesTurnInline(admin.TabularInline):
    model = SocratesTurn
    extra = 0
    fields = ["role", "mode", "content", "follow_up", "created_at"]
    readonly_fields = ["created_at"]

    def get_readonly_fields(self, request, obj=None):
        if not request.user.is_superuser:
            return list(self.fields)
        return super().get_readonly_fields(request, obj)

    def has_add_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_add_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_delete_permission(request, obj)


@admin.register(SocratesDialogue)
class SocratesDialogueAdmin(admin.ModelAdmin):
    list_display = ["id", "title", "user", "company", "is_public", "public_slug",
                    "listed_in_agora", "updated_at"]
    list_filter = ["is_public", "listed_in_agora"]
    search_fields = ["title", "user__username", "user__email", "company__name", "public_slug"]
    raw_id_fields = ["user", "company"]
    list_select_related = ["user", "company"]
    inlines = [SocratesTurnInline]
    # The queue's, for everyone: publishing, the heading, the Pass mark. And
    # the reader's consent, which is theirs alone to give (the privacy policy:
    # a reader's dialogue is published only if they offered it).
    PUBLISHING_FIELDS = ["is_public", "public_slug", "public_title", "publish_passed_at",
                         "published_at", "published_by", "publish_consent"]
    # What a public page shows, closed to staff who are not superusers.
    CONTENT_FIELDS = ["title", "user", "company"]

    def get_readonly_fields(self, request, obj=None):
        fields = ["created_at", "updated_at"] + self.PUBLISHING_FIELDS
        if not request.user.is_superuser:
            fields += self.CONTENT_FIELDS
        return fields


# ---------------------------------------------------------------------------
# The Core Shack: the paid featured-company card. /admin/core-shack in the
# Next.js admin is the working form (company picker, live preview); this is
# the fallback.
# ---------------------------------------------------------------------------
from .models import CoreShackFeature


@admin.register(CoreShackFeature)
class CoreShackFeatureAdmin(admin.ModelAdmin):
    list_display = ["id", "company", "headline", "start_date", "end_date", "is_active", "created_by"]
    list_filter = ["is_active"]
    search_fields = ["company__name", "headline"]
    raw_id_fields = ["company", "flagship_project", "created_by"]
    readonly_fields = ["created_at", "updated_at"]
    list_select_related = ["company"]


# ---------------------------------------------------------------------------
# JMI market indexes (core/models/indexes.py, core/index_calc.py)
# ---------------------------------------------------------------------------
from .models import IndexConstituent, IndexDefinition, IndexEvent, IndexValue, ShareCountSnapshot  # noqa: E402


@admin.register(IndexDefinition)
class IndexDefinitionAdmin(admin.ModelAdmin):
    list_display = ['code', 'name', 'commodity', 'cap_weight', 'base_date', 'live_from', 'is_published']
    list_editable = ['live_from', 'is_published']


@admin.register(IndexConstituent)
class IndexConstituentAdmin(admin.ModelAdmin):
    list_display = ['index', 'company', 'effective_from', 'effective_to', 'shares', 'cap_factor',
                    'weight', 'weighting', 'commodity', 'held_price', 'held_since', 'entry_reason',
                    'exit_reason']
    list_select_related = ['index', 'company']
    list_filter = ['index', 'entry_reason', 'exit_reason', 'commodity']
    search_fields = ['company__name', 'company__ticker_symbol']
    raw_id_fields = ['company']


@admin.register(IndexValue)
class IndexValueAdmin(admin.ModelAdmin):
    list_display = ['index', 'date', 'level', 'day_return', 'constituents', 'fresh_weight', 'carried', 'status']
    list_select_related = ['index']
    list_filter = ['index', 'status']
    date_hierarchy = 'date'
    readonly_fields = ['divisor', 'divisor_after', 'created_at', 'updated_at']


@admin.register(IndexEvent)
class IndexEventAdmin(admin.ModelAdmin):
    list_display = ['index', 'date', 'kind', 'divisor_before', 'divisor_after', 'level']
    list_select_related = ['index']
    list_filter = ['index', 'kind']
    date_hierarchy = 'date'


@admin.register(ShareCountSnapshot)
class ShareCountSnapshotAdmin(admin.ModelAdmin):
    list_display = ['company', 'date', 'shares', 'source']
    list_select_related = ['company']
    search_fields = ['company__name', 'company__ticker_symbol']
    raw_id_fields = ['company']


from .models import ShareConsolidation  # noqa: E402


@admin.register(ShareConsolidation)
class ShareConsolidationAdmin(admin.ModelAdmin):
    """Consolidations whose price history carries no 'split-adj' marker
    (core/share_terms.py): the Dilution Tracker and Socrates' dilution
    history count a round before one in today's shares. The index never
    reads this table."""
    list_display = ['company', 'old_shares', 'new_shares', 'last_old_day', 'source', 'created_at']
    list_select_related = ['company']
    search_fields = ['company__name', 'company__ticker_symbol']
    raw_id_fields = ['company']


@admin.register(ExportLog)
class ExportLogAdmin(admin.ModelAdmin):
    """Every export request, served or refused (docs/DATA_EXPORTS.md §2.5).
    Read-only: the rows are what the limits and the abuse alerts count."""
    list_display = ['started_at', 'user', 'export_key', 'status', 'rows', 'bytes', 'duration_ms',
                    'filtered', 'full_text', 'ip']
    list_select_related = ['user']
    list_filter = ['status', 'export_key', 'filtered', 'full_text']
    search_fields = ['user__email', 'user__username', 'ip', 'export_key']
    date_hierarchy = 'started_at'
    readonly_fields = [f.name for f in ExportLog._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ExportSuspension)
class ExportSuspensionAdmin(admin.ModelAdmin):
    """Stop one user's exports, until a date or until lifted (delete the row)."""
    list_display = ['user', 'until', 'reason', 'created_by', 'created_at']
    list_select_related = ['user', 'created_by']
    search_fields = ['user__email', 'user__username']
    raw_id_fields = ['user']
    readonly_fields = ['created_by', 'created_at']

    def save_model(self, request, obj, form, change):
        if not obj.created_by_id:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


from .models import NewsCrawlCheck


@admin.register(NewsCrawlCheck)
class NewsCrawlCheckAdmin(admin.ModelAdmin):
    """Read-only: the rows are written by core/news_crawl_health.py."""
    list_display = ["company", "verdict", "checked_at", "items", "dated", "missing",
                    "newest_on_site", "newest_on_file", "wide_scrape_at"]
    list_filter = ["verdict"]
    search_fields = ["company__name"]
    list_select_related = ["company"]
    readonly_fields = [f.name for f in NewsCrawlCheck._meta.fields]

    def has_add_permission(self, request):
        return False


from .models import HeldNewsItem  # noqa: E402


@admin.register(HeldNewsItem)
class HeldNewsItemAdmin(admin.ModelAdmin):
    """What a company's own website listed that the crawl did not store
    (core/news_guard.py). The rows are written by the crawl; a person rules
    on them here. Allow stores the item as a release at once and lets every
    later crawl pass it; Dismiss settles it as not a release. Neither
    deletes anything."""
    list_display = ["company", "short_title", "reason", "status", "release_date",
                    "first_seen", "times_seen", "open_link"]
    list_filter = ["status", "reason"]
    search_fields = ["company__name", "title", "url"]
    list_select_related = ["company"]
    readonly_fields = ["company", "url", "title", "release_date", "reason", "first_seen",
                       "last_seen", "times_seen", "reviewed_by", "reviewed_at"]
    actions = ["allow", "dismiss", "hold_again"]
    date_hierarchy = "first_seen"

    def has_add_permission(self, request):
        return False

    @admin.display(description="Headline")
    def short_title(self, obj):
        return obj.title[:90]

    @admin.display(description="Page")
    def open_link(self, obj):
        return format_html('<a href="{}" target="_blank" rel="noopener noreferrer">open</a>', obj.url)

    def _rule(self, request, queryset, status, said):
        from django.utils import timezone
        n = queryset.update(status=status, reviewed_by=request.user, reviewed_at=timezone.now())
        self.message_user(request, f"{n} item(s) {said}.")

    @admin.action(description="Allow: a real release, store it now")
    def allow(self, request, queryset):
        from django.contrib import messages
        from django.utils import timezone

        from core.news_guard import store_allowed
        # The ids first: the changelist's own filter (status = held) is part
        # of `queryset`, which is empty once the rows are allowed.
        ids = list(queryset.values_list("pk", flat=True))
        HeldNewsItem.objects.filter(pk__in=ids).update(
            status="allowed", reviewed_by=request.user, reviewed_at=timezone.now())
        done = store_allowed(HeldNewsItem.objects.filter(pk__in=ids).select_related("company"))
        cache = ""
        if done["created"]:
            from core.frontend_cache import revalidate_companies, summary
            cache = " " + summary(revalidate_companies(
                set(HeldNewsItem.objects.filter(pk__in=ids).values_list("company_id", flat=True))))
        self.message_user(
            request, f"{len(ids)} item(s) allowed: {done['created']} stored as releases now, "
                     f"{done['on_file']} already on file.{cache}")
        for error in done["errors"][:5]:
            self.message_user(request, error, level=messages.WARNING)

    @admin.action(description="Dismiss: not a release")
    def dismiss(self, request, queryset):
        self._rule(request, queryset, "dismissed", "dismissed")

    @admin.action(description="Hold again")
    def hold_again(self, request, queryset):
        self._rule(request, queryset, "held", "put back to held")


from .models import ReleaseDateFlag  # noqa: E402


@admin.register(ReleaseDateFlag)
class ReleaseDateFlagAdmin(admin.ModelAdmin):
    """Releases whose stored date and the dateline of their own text fall on
    the same day of the year in different years (core/release_date_flags.py):
    often a year a listing never printed, sometimes the dateline's own typo.
    Read the release, then set its date to the dateline or dismiss the flag;
    nothing changes a date by itself."""
    list_display = ["company", "release_link", "stored_date", "dateline_date", "address_date", "status",
                    "created_at"]
    list_filter = ["status"]
    search_fields = ["company__name", "release__title"]
    list_select_related = ["company", "release"]
    readonly_fields = ["release", "company", "stored_date", "dateline_date", "address_date", "created_at",
                       "reviewed_by", "reviewed_at"]
    actions = ["set_to_dateline", "dismiss"]

    def has_add_permission(self, request):
        return False

    @admin.display(description="Release")
    def release_link(self, obj):
        return format_html('<a href="{}" target="_blank" rel="noopener noreferrer">{}</a>',
                           obj.release.url, obj.release.title[:80])

    @admin.action(description="Set the release's date to its dateline")
    def set_to_dateline(self, request, queryset):
        from django.utils import timezone

        from core.frontend_cache import company_paths, revalidate
        from core.models import NewsRelease
        done, companies, redated = 0, {}, []
        for flag in queryset.filter(status="open").select_related("company"):
            NewsRelease.objects.filter(id=flag.release_id).update(release_date=flag.dateline_date)
            flag.status, flag.reviewed_by, flag.reviewed_at = "applied", request.user, timezone.now()
            flag.save(update_fields=["status", "reviewed_by", "reviewed_at"])
            companies[flag.company_id] = flag.company
            redated.append(flag.release_id)
            done += 1
        # The releases' news chunks carry the date too (core/news_chunk_dates.py).
        _sync_chunks_after_commit(self, request, redated)
        paths = [p for c in companies.values() for p in company_paths(c)]
        cache = revalidate(list(dict.fromkeys(paths))) if paths else {"ok": True}
        self.message_user(request, f"{done} release date(s) set to the dateline"
                                   + ("" if cache["ok"] else "; the cached pages may show the old date for up to an hour"))

    @admin.action(description="Dismiss: the stored date stands")
    def dismiss(self, request, queryset):
        from django.utils import timezone
        n = queryset.filter(status="open").update(status="dismissed", reviewed_by=request.user,
                                                  reviewed_at=timezone.now())
        self.message_user(request, f"{n} flag(s) dismissed.")


from .models.users import GrowthSnapshot  # noqa: E402


@admin.register(GrowthSnapshot)
class GrowthSnapshotAdmin(admin.ModelAdmin):
    """The growth plan's weekly reading (core/growth_cohorts.record),
    written by the Monday quality task. Read-only: a reading is a record."""
    list_display = ('taken_on', 'returning_watchers', 'watching_5', 'seen_7d', 'readers',
                    'saturday_off', 'alerts_off')
    ordering = ('-taken_on',)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


from .models.reports import MonthlyFinancingReport  # noqa: E402


@admin.register(MonthlyFinancingReport)
class MonthlyFinancingReportAdmin(admin.ModelAdmin):
    """The monthly financing reports on file (core/financing_month.py): which
    months are stored, when each was counted and whether it was counted
    again. Read-only: a report is rebuilt by `manage.py
    financing_month_report --month YYYY-MM --apply --force`, never edited."""
    list_display = ('month_label', 'equity_rounds', 'equity_amount', 'life_rounds', 'generated_at', 'revised_at')
    ordering = ('-month',)
    readonly_fields = ('month', 'data', 'checks', 'generated_at', 'revised_at')

    @admin.display(description='Month', ordering='month')
    def month_label(self, obj):
        return (obj.data or {}).get('label') or obj.month.strftime('%B %Y')

    @admin.display(description='Equity rounds')
    def equity_rounds(self, obj):
        return ((obj.data or {}).get('equity') or {}).get('rounds')

    @admin.display(description='Equity raised (C$)')
    def equity_amount(self, obj):
        amount = ((obj.data or {}).get('equity') or {}).get('amount')
        return f'{amount:,.0f}' if amount is not None else ''

    @admin.display(description='LIFE rounds')
    def life_rounds(self, obj):
        return ((obj.data or {}).get('life') or {}).get('rounds')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
