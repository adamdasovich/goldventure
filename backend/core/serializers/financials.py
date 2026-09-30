"""Serializers for the financial-document pipeline."""

from rest_framework import serializers

from core.models import (
    FinancialDocument,
    FinancialDocumentSection,
    FinancialHuntState,
    FinancialPipelineRun,
)


class FinancialDocumentSectionSerializer(serializers.ModelSerializer):
    section_label = serializers.CharField(source='get_section_type_display', read_only=True)

    class Meta:
        model = FinancialDocumentSection
        fields = ['section_type', 'section_label', 'heading',
                  'first_chunk_index', 'last_chunk_index', 'order']


class FinancialDocumentSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.name', read_only=True)
    company_slug = serializers.CharField(source='company.slug', read_only=True)
    doc_kind_label = serializers.CharField(source='get_doc_kind_display', read_only=True)
    period_label = serializers.CharField(read_only=True)
    title = serializers.SerializerMethodField()
    job_status = serializers.SerializerMethodField()

    class Meta:
        model = FinancialDocument
        fields = [
            'id', 'company', 'company_name', 'company_slug', 'document',
            'doc_kind', 'doc_kind_label', 'fiscal_year', 'fiscal_quarter',
            'period_end', 'period_end_inferred', 'period_label', 'includes_mda',
            'title', 'source_url', 'source_page', 'link_text', 'file_size_mb',
            'status', 'classification_score', 'sections_indexed', 'chunks_count',
            'review_flags', 'needs_review', 'reviewed_flags',
            'error_message', 'job_status', 'discovered_at', 'queued_at', 'processed_at',
        ]
        read_only_fields = fields

    def get_title(self, obj):
        return obj.display_title()

    def get_job_status(self, obj):
        job = obj.processing_job
        return job.status if job else None


class FinancialDocumentDetailSerializer(FinancialDocumentSerializer):
    sections = FinancialDocumentSectionSerializer(many=True, read_only=True)
    classification_reasons = serializers.JSONField(read_only=True)
    context_text = serializers.CharField(read_only=True)

    class Meta(FinancialDocumentSerializer.Meta):
        fields = FinancialDocumentSerializer.Meta.fields + [
            'sections', 'classification_reasons', 'context_text', 'canonical_url',
        ]
        read_only_fields = fields


class FinancialHuntStateSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.name', read_only=True)
    company_website = serializers.CharField(source='company.website', read_only=True)
    hunt_status_label = serializers.CharField(source='get_hunt_status_display', read_only=True)

    class Meta:
        model = FinancialHuntState
        fields = [
            'id', 'company', 'company_name', 'company_website', 'hunt_status',
            'hunt_status_label', 'financials_url', 'fiscal_year_end_month',
            'fiscal_year_end_day', 'fiscal_year_end_locked', 'previous_fiscal_year_end_month',
            'previous_fiscal_year_end_day', 'fiscal_year_end_changed_after',
            'latest_period_end', 'awaiting_period_end',
            'awaiting_deadline', 'crawl_attempts', 'misses_since_deadline',
            'last_crawl_at', 'next_crawl_at', 'last_result', 'documents_found', 'notes',
        ]
        read_only_fields = [f for f in fields if f not in ('hunt_status', 'financials_url', 'notes')]


class FinancialPipelineRunSerializer(serializers.ModelSerializer):
    duration_seconds = serializers.IntegerField(read_only=True)

    class Meta:
        model = FinancialPipelineRun
        fields = [
            'id', 'started_at', 'finished_at', 'duration_seconds', 'status', 'dry_run',
            'companies_selected', 'companies_crawled', 'companies_skipped_resources',
            'pages_fetched', 'candidates_seen', 'documents_new', 'documents_queued',
            'documents_archived', 'mem_available_min_mb', 'mem_available_max_mb',
            'load1_max', 'memory_psi_max', 'resource_waits_seconds', 'stats', 'error_message',
        ]
        read_only_fields = fields
