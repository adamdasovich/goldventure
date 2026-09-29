"""
Financial-document pipeline API.

Two viewsets:

  FinancialDocumentViewSet   public, read-only. The catalogue of annual
                             reports, financial statements and MD&A per
                             company, with the section index of processed
                             documents. Rejected rows are hidden.
  FinancialPipelineViewSet   superuser. Pipeline status (counts, queue, last
                             runs, live resource readings), hunt states,
                             run history, and the actions a reviewer needs:
                             requeue, reject, hunt a company now.
"""

import logging

from django.db import connection
from django.db.models import Count
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from core.models import (
    FINANCIAL_JOB_TYPES,
    Company,
    DocumentProcessingJob,
    FinancialDocument,
    FinancialHuntState,
    FinancialPipelineRun,
)
from core.serializers.financials import (
    FinancialDocumentDetailSerializer,
    FinancialDocumentSerializer,
    FinancialHuntStateSerializer,
    FinancialPipelineRunSerializer,
)

logger = logging.getLogger(__name__)


from .query_params import int_param as _int_param  # noqa: E402


def _flag_counts():
    """{flag: rows} over the catalogue, aggregated in Postgres rather than
    pulling every flagged row's JSON into Python — the catalogue is already
    in the thousands and this endpoint backs the status-board page."""
    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT flag, COUNT(*) FROM (
                SELECT jsonb_array_elements_text(review_flags) AS flag
                FROM financial_documents
                WHERE review_flags <> '[]'::jsonb
            ) flags
            GROUP BY flag
            ORDER BY COUNT(*) DESC
            """
        )
        return dict(cur.fetchall())


class FinancialDocumentViewSet(viewsets.ReadOnlyModelViewSet):
    """
    GET /api/financial-documents/?company=<id>&doc_kind=interim_fs&fiscal_year=2026
        &status=processed&section=cash_flow&ordering=-period_end
    GET /api/financial-documents/<id>/   (includes the section index)
    """

    permission_classes = [AllowAny]
    serializer_class = FinancialDocumentSerializer

    def get_serializer_class(self):
        if self.action == 'retrieve':
            return FinancialDocumentDetailSerializer
        return FinancialDocumentSerializer

    def get_queryset(self):
        qs = (FinancialDocument.objects
              .exclude(status='rejected')
              .select_related('company', 'processing_job')
              .prefetch_related('sections'))
        params = self.request.query_params
        company = params.get('company')
        if company:
            if company.isdigit():
                qs = qs.filter(company_id=int(company))
            else:
                qs = qs.filter(company__slug=company)
        for key in ('doc_kind', 'status'):
            value = params.get(key)
            if value:
                qs = qs.filter(**{key: value})
        if params.get('needs_review') == '1':
            qs = qs.filter(needs_review=True)
        for key in ('fiscal_year', 'fiscal_quarter'):
            value = _int_param(params, key)
            if value is not None:
                qs = qs.filter(**{key: value})
        section = params.get('section')
        if section:
            qs = qs.filter(sections__section_type=section).distinct()
        if params.get('processed') == '1':
            qs = qs.filter(status='processed')
        ordering = params.get('ordering', '-period_end')
        allowed = {'period_end', '-period_end', 'fiscal_year', '-fiscal_year',
                   'discovered_at', '-discovered_at', 'processed_at', '-processed_at'}
        if ordering in allowed:
            qs = qs.order_by(ordering, '-discovered_at')
        return qs


class FinancialPipelineViewSet(viewsets.ViewSet):
    """Superuser-only pipeline administration."""

    permission_classes = [IsAuthenticated]

    def _denied(self):
        return Response({'error': 'Superuser access required'}, status=status.HTTP_403_FORBIDDEN)

    def list(self, request):
        """GET /api/admin/financial-pipeline/ — the status board."""
        if not request.user.is_superuser:
            return self._denied()
        from core.resource_guard import check_headroom, snapshot
        from core.tasks_financials import due_hunt_states, pipeline_config

        now = timezone.now()
        by_status = dict(FinancialDocument.objects.values_list('status').annotate(n=Count('id')))
        by_kind = dict(
            FinancialDocument.objects.filter(status='processed')
            .values_list('doc_kind').annotate(n=Count('id'))
        )
        hunt = dict(FinancialHuntState.objects.values_list('hunt_status').annotate(n=Count('id')))
        due = due_hunt_states(now).count()
        jobs = dict(
            DocumentProcessingJob.objects
            .filter(document_type__in=FINANCIAL_JOB_TYPES)
            .values_list('status').annotate(n=Count('id'))
        )
        companies_with_docs = (FinancialDocument.objects.filter(status='processed')
                               .values('company').distinct().count())
        recent_runs = FinancialPipelineRun.objects.all()[:10]
        snap = snapshot()
        ok, reason = check_headroom(snap)
        cfg = pipeline_config()
        return Response({
            'documents_by_status': by_status,
            'processed_by_kind': by_kind,
            'companies_with_processed_documents': companies_with_docs,
            'hunt_states': hunt,
            'companies_due_now': due,
            'gpu_jobs_by_status': jobs,
            'recent_runs': FinancialPipelineRunSerializer(recent_runs, many=True).data,
            'resources': {'snapshot': snap, 'headroom': ok, 'reason': reason},
            'config': {k: v for k, v in cfg.items()},
            'needs_review': FinancialDocument.review_queue().count(),
            'review_flag_counts': _flag_counts(),
            'recent_failures': FinancialDocumentSerializer(
                FinancialDocument.objects.filter(status__in=['failed', 'rejected'])
                .select_related('company', 'processing_job').order_by('-updated_at')[:20],
                many=True,
            ).data,
        })

    @action(detail=False, methods=['get'], url_path='hunt-states')
    def hunt_states(self, request):
        """GET .../hunt-states/?status=active&due=1&limit=100"""
        if not request.user.is_superuser:
            return self._denied()
        qs = FinancialHuntState.objects.select_related('company')
        hunt_status = request.query_params.get('status')
        if hunt_status:
            qs = qs.filter(hunt_status=hunt_status)
        if request.query_params.get('due') == '1':
            from core.tasks_financials import due_hunt_states
            qs = qs.filter(id__in=due_hunt_states(timezone.now()).values('id'))
        search = request.query_params.get('q')
        if search:
            qs = qs.filter(company__name__icontains=search)
        limit = _int_param(request.query_params, 'limit', 100, 1, 1000)
        qs = qs.order_by('next_crawl_at', 'company__name')[:limit]
        return Response(FinancialHuntStateSerializer(qs, many=True).data)

    @action(detail=False, methods=['get'])
    def runs(self, request):
        """GET .../runs/?limit=30 — run history with resource readings."""
        if not request.user.is_superuser:
            return self._denied()
        limit = _int_param(request.query_params, 'limit', 30, 1, 500)
        qs = FinancialPipelineRun.objects.all()[:limit]
        return Response(FinancialPipelineRunSerializer(qs, many=True).data)

    @action(detail=False, methods=['get'])
    def documents(self, request):
        """GET .../documents/?status=failed&company=<id>&limit=100 — includes rejected rows."""
        if not request.user.is_superuser:
            return self._denied()
        qs = FinancialDocument.objects.select_related('company', 'processing_job')
        status_value = request.query_params.get('status')
        for key in ('status', 'doc_kind'):
            value = request.query_params.get(key)
            if value:
                qs = qs.filter(**{key: value})
        if request.query_params.get('needs_review') == '1':
            # The review queue: archived and rejected rows keep their flags
            # as data but are not listed (FinancialDocument.review_queue).
            qs = qs.filter(needs_review=True).exclude(status__in=FinancialDocument.OUT_OF_REVIEW_STATUSES)
        fiscal_year = _int_param(request.query_params, 'fiscal_year')
        if fiscal_year is not None:
            qs = qs.filter(fiscal_year=fiscal_year)
        company = _int_param(request.query_params, 'company')
        if company is not None:
            qs = qs.filter(company_id=company)
        name = (request.query_params.get('q') or '').strip()
        if name:
            qs = qs.filter(company__name__icontains=name)
        limit = _int_param(request.query_params, 'limit', 100, 1, 1000)
        # Processed filings read best newest-processed first; everything
        # else by last change.
        order = '-processed_at' if status_value == 'processed' else '-updated_at'
        qs = qs.order_by(order, '-id')[:limit]
        return Response(FinancialDocumentSerializer(qs, many=True).data)

    @action(detail=True, methods=['post'])
    def requeue(self, request, pk=None):
        """POST .../<financial_document_id>/requeue/"""
        if not request.user.is_superuser:
            return self._denied()
        from core.tasks_financials import requeue_financial_document
        fd = FinancialDocument.objects.select_related('company', 'processing_job').filter(pk=pk).first()
        if not fd:
            return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
        result = requeue_financial_document(fd, user=request.user)
        if 'error' in result:
            return Response(result, status=status.HTTP_400_BAD_REQUEST)
        logger.info(f"[FIN-ADMIN] {request.user.username} requeued financial document {fd.id}: {result}")
        return Response({'document': FinancialDocumentSerializer(fd).data, **result})

    @action(detail=True, methods=['post'])
    def reject(self, request, pk=None):
        """POST .../<financial_document_id>/reject/  {"reason": "..."}"""
        if not request.user.is_superuser:
            return self._denied()
        from core.tasks_financials import reject_financial_document
        fd = FinancialDocument.objects.select_related('company', 'processing_job').filter(pk=pk).first()
        if not fd:
            return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
        reason = (request.data.get('reason') or '')[:500]
        result = reject_financial_document(fd, reason, user=request.user)
        logger.info(f"[FIN-ADMIN] {request.user.username} rejected financial document {fd.id}: {reason}")
        return Response({'document': FinancialDocumentSerializer(fd).data, **result})

    @action(detail=True, methods=['post'], url_path='mark-reviewed')
    def mark_reviewed(self, request, pk=None):
        """
        POST .../<financial_document_id>/mark-reviewed/ — the row's current
        hard flags are seen and fine. They stop setting needs_review, and
        stay cleared through every replay and hunt; a new flag still asks.
        """
        if not request.user.is_superuser:
            return self._denied()
        from core.financial_quirks import HARD_FLAGS, merge_flags, needs_review
        fd = FinancialDocument.objects.select_related('company', 'processing_job').filter(pk=pk).first()
        if not fd:
            return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
        cleared = [f for f in (fd.review_flags or []) if f in HARD_FLAGS]
        fd.reviewed_flags = merge_flags(fd.reviewed_flags, cleared)
        fd.needs_review = needs_review(fd.review_flags, fd.reviewed_flags)
        fd.save(update_fields=['reviewed_flags', 'needs_review', 'updated_at'])
        logger.info(f"[FIN-ADMIN] {request.user.username} marked financial document {fd.id} "
                    f"reviewed: {cleared}")
        return Response({'document': FinancialDocumentSerializer(fd).data, 'cleared': cleared})

    @action(detail=False, methods=['post'], url_path='hunt-now')
    def hunt_now(self, request):
        """POST .../hunt-now/ {"company_ids": [1, 2], "dry_run": false} — dispatch a hunt."""
        if not request.user.is_superuser:
            return self._denied()
        from core.tasks_financials import hunt_financial_documents_task
        company_ids = request.data.get('company_ids') or []
        if not isinstance(company_ids, list) or not all(isinstance(i, int) for i in company_ids):
            return Response({'error': 'company_ids must be a list of integers'},
                            status=status.HTTP_400_BAD_REQUEST)
        if len(company_ids) > 20:
            return Response({'error': 'At most 20 companies per manual hunt'},
                            status=status.HTTP_400_BAD_REQUEST)
        dry_run = bool(request.data.get('dry_run', False))
        task = hunt_financial_documents_task.delay(company_ids=company_ids or None,
                                                   limit=len(company_ids) or None, dry_run=dry_run)
        logger.info(f"[FIN-ADMIN] {request.user.username} dispatched a financial hunt "
                    f"for {company_ids or 'the due set'} (task {task.id})")
        return Response({'task_id': task.id, 'company_ids': company_ids, 'dry_run': dry_run})

    @action(detail=False, methods=['post'], url_path='hunt-state')
    def set_hunt_state(self, request):
        """POST .../hunt-state/ {"company_id": 1, "hunt_status": "disabled"|"pending", "financials_url": "..."}"""
        if not request.user.is_superuser:
            return self._denied()
        company_id = request.data.get('company_id')
        if not isinstance(company_id, int):
            return Response({'error': 'company_id is required'}, status=status.HTTP_400_BAD_REQUEST)
        if not Company.objects.filter(pk=company_id).exists():
            return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)
        state, _ = FinancialHuntState.objects.get_or_create(company_id=company_id)
        hunt_status = request.data.get('hunt_status')
        if hunt_status:
            if hunt_status not in dict(FinancialHuntState.HUNT_STATUS_CHOICES):
                return Response({'error': 'invalid hunt_status'}, status=status.HTTP_400_BAD_REQUEST)
            state.hunt_status = hunt_status
            if hunt_status == 'disabled':
                state.next_crawl_at = None
            elif hunt_status == 'pending' or state.next_crawl_at is None:
                # Anything re-enabled is due now; a NULL is also treated as
                # due by the hunt's selection, this just makes it explicit.
                state.next_crawl_at = timezone.now()
                state.misses_since_deadline = 0
        if 'financials_url' in request.data:
            state.financials_url = (request.data.get('financials_url') or '')[:2000]
        if 'notes' in request.data:
            state.notes = (request.data.get('notes') or '')[:2000]
        state.save()
        return Response(FinancialHuntStateSerializer(state).data)
